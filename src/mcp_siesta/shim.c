// mcp-siesta-shim: the per-session side of mcp-siesta. A client (Claude Code, Codex, Cursor, Gemini CLI, Claude
// Desktop, ...) starts it in place of a stdio MCP server (`mcp-siesta-shim <server-key>`). It pipes whole JSON-RPC
// lines between stdio and the shared daemon's unix socket, starts the daemon when none answers, and reconnects
// (without dropping the session) when the daemon is restarted. About 1 MB resident, so one per server per session
// costs little. macOS and Linux.
//
// Build: cc -O2 -Wall -o mcp-siesta-shim shim.c   (the installer passes -DAPP_NAME / -DAPP_ENV_HOME from Python)
#ifndef APP_NAME
#define APP_NAME "mcp-siesta"
#endif
#ifndef APP_ENV_HOME
#define APP_ENV_HOME "MCP_SIESTA_HOME"
#endif
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static char home[1024], sock_path[1100], launcher[1100], cwd[4096];
static const char *server;
static char why_failed[200];  // the last reason open_session failed, for the error message

typedef struct { char *p; size_t len, cap; } buf_t;

static void buf_add(buf_t *b, const char *s, size_t n) {
  if (b->len + n > b->cap) {
    size_t cap = b->cap ? b->cap : 65536;
    while (cap < b->len + n) cap *= 2;
    char *np = realloc(b->p, cap);
    if (!np) _exit(3);
    b->p = np;
    b->cap = cap;
  }
  memcpy(b->p + b->len, s, n);
  b->len += n;
}

// Drop the first n bytes.
static void buf_take(buf_t *b, size_t n) {
  memmove(b->p, b->p + n, b->len - n);
  b->len -= n;
}

static int write_all(int fd, const char *p, size_t n) {
  while (n) {
    ssize_t w = write(fd, p, n);
    if (w < 0) {
      if (errno == EINTR) continue;
      return -1;
    }
    p += w;
    n -= (size_t)w;
  }
  return 0;
}

// Bytes written before an error (n when all of them were).
static size_t write_upto(int fd, const char *p, size_t n) {
  size_t done = 0;
  while (done < n) {
    ssize_t w = write(fd, p + done, n - done);
    if (w < 0) {
      if (errno == EINTR) continue;
      break;
    }
    done += (size_t)w;
  }
  return done;
}

// Length up to and including the last newline, 0 if there is no complete line yet.
static size_t complete(const buf_t *b) {
  for (size_t i = b->len; i > 0; i--)
    if (b->p[i - 1] == '\n') return i;
  return 0;
}

static void json_escape(buf_t *out, const char *s) {
  for (; *s; s++) {
    unsigned char c = (unsigned char)*s;
    if (c == '"' || c == '\\') {
      char e[2] = {'\\', (char)c};
      buf_add(out, e, 2);
    } else if (c < 0x20) {
      char e[8];
      snprintf(e, sizeof e, "\\u%04x", c);
      buf_add(out, e, 6);
    } else
      buf_add(out, (const char *)&c, 1);
  }
}

// ---------------------------------------------------------------- requests in flight
// Every request sent to the daemon is remembered until its answer comes back. If the daemon goes away first
// (restart, crash), a read-only request (initialize, the lists, ping) is sent again after reconnecting; any other
// (a tool call may have run already, and may not be safe to run twice) is answered at once with an error saying
// so, instead of leaving the client waiting until its timeout. Found by evals/stability.py (2026-11-28):
// before this, requests written in the moment the daemon died were silently lost.
typedef struct { char *id; size_t idn; char *line; size_t len; } req_t;
static req_t *pend;
static size_t npend, cappend;
static const char *const RESEND[] = {"\"initialize\"", "\"tools/list\"", "\"prompts/list\"", "\"resources/list\"",
                                     "\"resources/templates/list\"", "\"ping\"", 0};

static const char *skip_ws(const char *p, const char *e) {
  while (p < e && (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n')) p++;
  return p;
}

static const char *skip_string(const char *p, const char *e) {  // p at the opening quote
  for (p++; p < e; p++) {
    if (*p == '\\') { p++; continue; }
    if (*p == '"') return p + 1;
  }
  return NULL;
}

static const char *skip_value(const char *p, const char *e) {
  if (p >= e) return NULL;
  if (*p == '"') return skip_string(p, e);
  if (*p == '{' || *p == '[') {
    int depth = 0;
    while (p < e) {
      if (*p == '"') {
        if (!(p = skip_string(p, e))) return NULL;
        continue;
      }
      if (*p == '{' || *p == '[') depth++;
      else if ((*p == '}' || *p == ']') && --depth == 0) return p + 1;
      p++;
    }
    return NULL;
  }
  while (p < e && !strchr(",}] \t\r\n", *p)) p++;
  return p;
}

// The raw text of top-level member `key` of the JSON object in p[0..n).
static int member(const char *p, size_t n, const char *key, const char **v, size_t *vn) {
  const char *e = p + n;
  size_t kl = strlen(key);
  p = skip_ws(p, e);
  if (p >= e || *p != '{') return 0;
  for (p++;;) {
    p = skip_ws(p, e);
    if (p >= e || *p != '"') return 0;
    const char *ks = p + 1, *ke = skip_string(p, e);
    if (!ke) return 0;
    p = skip_ws(ke, e);
    if (p >= e || *p != ':') return 0;
    const char *vs = skip_ws(p + 1, e), *ve = skip_value(vs, e);
    if (!ve) return 0;
    if ((size_t)(ke - 1 - ks) == kl && memcmp(ks, key, kl) == 0) {
      *v = vs;
      *vn = (size_t)(ve - vs);
      return 1;
    }
    p = skip_ws(ve, e);
    if (p < e && *p == ',') { p++; continue; }
    return 0;
  }
}

static void track_sent(const char *p, size_t n) {  // n bytes of whole lines just written to the daemon
  for (const char *e = p + n; p < e;) {
    const char *nl = memchr(p, '\n', (size_t)(e - p));
    size_t ln = nl ? (size_t)(nl - p) + 1 : (size_t)(e - p);
    const char *m, *id;
    size_t mn, idn;
    if (member(p, ln, "method", &m, &mn) && member(p, ln, "id", &id, &idn)) {
      if (npend == cappend) {
        cappend = cappend ? cappend * 2 : 16;
        if (!(pend = realloc(pend, cappend * sizeof *pend))) _exit(3);
      }
      req_t *r = &pend[npend++];
      r->id = malloc(idn);
      if (!r->id) _exit(3);
      memcpy(r->id, id, idn);
      r->idn = idn;
      r->line = NULL;
      r->len = 0;
      for (int i = 0; RESEND[i]; i++)
        if (mn == strlen(RESEND[i]) && memcmp(m, RESEND[i], mn) == 0) {
          if (!(r->line = malloc(ln))) _exit(3);
          memcpy(r->line, p, ln);
          r->len = ln;
        }
    }
    p += ln;
  }
}

// JSON string body (between the quotes) decoded into out, \uXXXX (surrogate pairs too) as UTF-8.
static void unescape(const char *p, size_t n, buf_t *out) {
  for (size_t i = 0; i < n; i++) {
    char c = p[i];
    if (c != '\\' || i + 1 >= n) {
      buf_add(out, &c, 1);
      continue;
    }
    c = p[++i];
    const char *simple = strchr("\"\\/bfnrt", c);
    if (simple && c) {
      static const char map[] = "\"\\/\b\f\n\r\t";
      buf_add(out, &map[simple - "\"\\/bfnrt"], 1);
      continue;
    }
    if (c != 'u' || i + 4 >= n) continue;
    char hex[5] = {p[i + 1], p[i + 2], p[i + 3], p[i + 4], 0};
    unsigned long cp = strtoul(hex, NULL, 16);
    i += 4;
    if (cp >= 0xD800 && cp < 0xDC00 && i + 6 < n && p[i + 1] == '\\' && p[i + 2] == 'u') {
      char lo[5] = {p[i + 3], p[i + 4], p[i + 5], p[i + 6], 0};
      unsigned long l = strtoul(lo, NULL, 16);
      if (l >= 0xDC00 && l < 0xE000) {
        cp = 0x10000 + ((cp - 0xD800) << 10) + (l - 0xDC00);
        i += 6;
      }
    }
    char u[4];
    size_t k;
    if (cp < 0x80) { u[0] = (char)cp; k = 1; }
    else if (cp < 0x800) { u[0] = (char)(0xC0 | (cp >> 6)); u[1] = (char)(0x80 | (cp & 0x3F)); k = 2; }
    else if (cp < 0x10000) { u[0] = (char)(0xE0 | (cp >> 12)); u[1] = (char)(0x80 | ((cp >> 6) & 0x3F)); u[2] = (char)(0x80 | (cp & 0x3F)); k = 3; }
    else { u[0] = (char)(0xF0 | (cp >> 18)); u[1] = (char)(0x80 | ((cp >> 12) & 0x3F)); u[2] = (char)(0x80 | ((cp >> 6) & 0x3F)); u[3] = (char)(0x80 | (cp & 0x3F)); k = 4; }
    buf_add(out, u, k);
  }
}

// The daemon decodes an id and writes it back re-encoded, so "\u00e9" may come back as "é" and 1e2 as 100.0:
// compare ids by value.
static int id_eq(const char *a, size_t an, const char *b, size_t bn) {
  if (an == bn && memcmp(a, b, an) == 0) return 1;
  if (an >= 2 && bn >= 2 && a[0] == '"' && b[0] == '"') {
    buf_t x = {0}, y = {0};
    unescape(a + 1, an - 2, &x);
    unescape(b + 1, bn - 2, &y);
    int r = x.len == y.len && (x.len == 0 || memcmp(x.p, y.p, x.len) == 0);
    free(x.p);
    free(y.p);
    return r;
  }
  if (an && bn && a[0] != '"' && b[0] != '"' && an < 64 && bn < 64) {
    char sa[64], sb[64];
    memcpy(sa, a, an);
    sa[an] = 0;
    memcpy(sb, b, bn);
    sb[bn] = 0;
    char *ea, *eb;
    double da = strtod(sa, &ea), db = strtod(sb, &eb);
    return ea != sa && eb != sb && da == db;
  }
  return 0;
}

static void track_answered(const char *p, size_t n) {  // whole lines just passed to the client
  for (const char *e = p + n; p < e;) {
    const char *nl = memchr(p, '\n', (size_t)(e - p));
    size_t ln = nl ? (size_t)(nl - p) + 1 : (size_t)(e - p);
    const char *m, *id;
    size_t mn, idn;
    if (!member(p, ln, "method", &m, &mn) && member(p, ln, "id", &id, &idn))
      for (size_t i = 0; i < npend; i++)
        if (id_eq(pend[i].id, pend[i].idn, id, idn)) {
          free(pend[i].id);
          free(pend[i].line);
          pend[i] = pend[--npend];
          break;
        }
    p += ln;
  }
}

// The daemon went away: answer or queue again everything it had not answered.
static void lost_in_flight(buf_t *in) {
  static const char ERR[] = ",\"error\":{\"code\":-32000,\"message\":\"" APP_NAME ": the gateway restarted while this "
                            "request was in flight, so it may or may not have run. Check, then retry it.\"}}\n";
  buf_t again = {0}, errs = {0};
  for (size_t i = 0; i < npend; i++) {
    if (pend[i].line) {
      buf_add(&again, pend[i].line, pend[i].len);
    } else {
      buf_add(&errs, "{\"jsonrpc\":\"2.0\",\"id\":", 22);
      buf_add(&errs, pend[i].id, pend[i].idn);
      buf_add(&errs, ERR, sizeof ERR - 1);
    }
    free(pend[i].id);
    free(pend[i].line);
  }
  npend = 0;
  if (errs.len) write_all(1, errs.p, errs.len);
  free(errs.p);
  if (again.len) {  // read-only requests first, then whatever was still waiting to be sent
    if (in->len) buf_add(&again, in->p, in->len);
    free(in->p);
    *in = again;
  }
}

// HOME/daemon.sock, or /tmp/APP_NAME-UID/<fnv1a64(HOME)>.sock when that path is too long for sun_path (104 bytes
// on macOS). core.py's sock_path() computes the same.
static void set_sock_path(void) {
  snprintf(sock_path, sizeof sock_path, "%s/daemon.sock", home);
  if (strlen(sock_path) < 100) return;
  uint64_t x = 0xcbf29ce484222325ULL;
  for (const unsigned char *p = (const unsigned char *)home; *p; p++) x = (x ^ *p) * 0x100000001b3ULL;
  snprintf(sock_path, sizeof sock_path, "/tmp/" APP_NAME "-%d/%016llx.sock", (int)getuid(), (unsigned long long)x);
}

// Send the complete lines waiting in `in`. Lines the daemon received whole are tracked as in flight and dropped from
// `in`; a line cut short by an error stays (the daemon ignores half a line) and goes again, whole, after reconnecting.
// So a tool call is never sent twice: it either reached the daemon (and is answered, or told to retry) or it did not.
static int send_lines(int sock, buf_t *in) {
  size_t c = complete(in);
  if (!c) return 0;
  size_t w = write_upto(sock, in->p, c), sent = 0;
  for (size_t i = w; i > 0; i--)
    if (in->p[i - 1] == '\n') {
      sent = i;
      break;
    }
  if (sent) {
    track_sent(in->p, sent);
    buf_take(in, sent);
  }
  return w == c ? 0 : -1;
}

static int connect_sock(void) {
  int fd = socket(AF_UNIX, SOCK_STREAM, 0);
  if (fd < 0) return -1;
  struct sockaddr_un a;
  memset(&a, 0, sizeof a);
  a.sun_family = AF_UNIX;
  size_t n = strlen(sock_path);  // set_sock_path() keeps it under 100 bytes; never copy a longer one
  if (n >= sizeof a.sun_path) { close(fd); return -1; }
  memcpy(a.sun_path, sock_path, n + 1);
  if (connect(fd, (struct sockaddr *)&a, sizeof a) < 0) {
    close(fd);
    return -1;
  }
#ifdef SO_NOSIGPIPE
  int one = 1;
  setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &one, sizeof one);
#endif
  return fd;
}

// Double fork + setsid: the daemon belongs to no session's process tree or group, so closing this session
// (which kills its tree) never takes the daemon and every other session's servers with it.
static void spawn_daemon(void) {
  pid_t p = fork();
  if (p == 0) {
    setsid();
    pid_t q = fork();
    if (q == 0) {
      int n = open("/dev/null", O_RDWR);
      if (n >= 0) {
        dup2(n, 0);
        dup2(n, 1);
        dup2(n, 2);
      }
      for (int fd = 3; fd < 256; fd++) close(fd);
      if (chdir(home) != 0) { /* run from wherever we are */ }
      execl(launcher, launcher, "daemon", (char *)0);
      _exit(127);
    }
    _exit(0);
  }
  if (p > 0) waitpid(p, NULL, 0);
}

static int open_session(int resume) {
  buf_t h = {0};
  buf_add(&h, "{\"hello\":1,\"server\":\"", 21);
  json_escape(&h, server);
  buf_add(&h, "\",\"cwd\":\"", 9);
  json_escape(&h, cwd);
  char tail[96];
  int n = snprintf(tail, sizeof tail, "\",\"ppid\":%d,\"resume\":%s}\n", (int)getppid(), resume ? "true" : "false");
  buf_add(&h, tail, (size_t)n);
  int fd = -1, spawned = 0;
  snprintf(why_failed, sizeof why_failed, "no daemon answered on %.100s within 15 s", sock_path);
  for (int i = 0; i < 150; i++) {  // up to 15 s
    fd = connect_sock();
    if (fd >= 0) {
      if (write_all(fd, h.p, h.len) == 0) break;
      // Connected to a daemon that was dying: when one is killed, the kernel can close our old connection before
      // its listening socket, so an instant reconnect lands in the dying one's backlog. Try again (2026-11-28,
      // 3 of 32 shims gave up this way in evals/stability.py).
      snprintf(why_failed, sizeof why_failed, "sending the session hello failed: %s", strerror(errno));
      close(fd);
      fd = -1;
    } else if (spawned < 2 && (i == 0 || i == 50)) {
      spawn_daemon();
      spawned++;
    }
    usleep(100000);
  }
  free(h.p);
  return fd;
}

int main(int argc, char **argv) {
  if (argc < 2 || !argv[1][0]) {
    fprintf(stderr, "usage: " APP_NAME "-shim <server-key>\n");
    return 2;
  }
  server = argv[1];
  signal(SIGPIPE, SIG_IGN);
  const char *h = getenv(APP_ENV_HOME);
  if (h && *h) {
    snprintf(home, sizeof home, "%s", h);
  } else {
    char hd[1024];
    snprintf(hd, sizeof hd, "%s", getenv("HOME") ? getenv("HOME") : "");
    size_t l = strlen(hd);
    while (l > 1 && hd[l - 1] == '/') hd[--l] = 0;  // as Python's expanduser does
    snprintf(home, sizeof home, "%s/." APP_NAME, hd);
  }
  set_sock_path();
  snprintf(launcher, sizeof launcher, "%s/bin/" APP_NAME "d", home);
  if (!getcwd(cwd, sizeof cwd)) cwd[0] = 0;

  int sock = open_session(0);
  if (sock < 0) {
    fprintf(stderr, APP_NAME ": daemon did not start: %s (see %s/daemon.log)\n", why_failed, home);
    return 1;
  }
  buf_t in = {0}, out = {0};
  time_t recon[6] = {0};
  int nrecon = 0;
  char chunk[65536];
  for (;;) {
    struct pollfd fds[2] = {{0, POLLIN, 0}, {sock, POLLIN, 0}};
    if (poll(fds, 2, -1) < 0) {
      if (errno == EINTR) continue;
      return 1;
    }
    if (fds[0].revents & (POLLIN | POLLHUP | POLLERR)) {
      ssize_t r = read(0, chunk, sizeof chunk);
      if (r < 0 && errno == EINTR) continue;
      if (r <= 0) {  // the client closed us: forward what is complete, wait up to 5 s for answers due, leave
        send_lines(sock, &in);
        time_t until = time(NULL) + 5;
        while (npend && time(NULL) < until) {
          struct pollfd pf = {sock, POLLIN, 0};
          if (poll(&pf, 1, 200) <= 0) continue;
          ssize_t n = read(sock, chunk, sizeof chunk);
          if (n <= 0) break;
          buf_add(&out, chunk, (size_t)n);
          size_t oc = complete(&out);
          if (oc) {
            track_answered(out.p, oc);
            if (write_all(1, out.p, oc) < 0) break;
            buf_take(&out, oc);
          }
        }
        close(sock);
        return 0;
      }
      buf_add(&in, chunk, (size_t)r);
      send_lines(sock, &in);  // on a failed write the lines not received stay in `in` for after reconnecting
    }
    if (fds[1].revents & (POLLIN | POLLHUP | POLLERR)) {
      ssize_t r = read(sock, chunk, sizeof chunk);
      if (r < 0 && errno == EINTR) continue;
      if (r > 0) {
        buf_add(&out, chunk, (size_t)r);
        size_t c = complete(&out);
        if (c) {
          track_answered(out.p, c);
          if (write_all(1, out.p, c) < 0) return 0;  // client gone
          buf_take(&out, c);
        }
        continue;
      }
      // The daemon went away (restart, crash). Reconnect; give up if it keeps happening.
      close(sock);
      out.len = 0;  // a half-received line is lost with the old connection; its request is answered below
      lost_in_flight(&in);
      time_t now = time(NULL);
      if (nrecon == 6) {
        memmove(recon, recon + 1, sizeof recon - sizeof recon[0]);
        nrecon = 5;
      }
      recon[nrecon++] = now;
      if (nrecon == 6 && now - recon[0] < 60) {
        fprintf(stderr, APP_NAME ": daemon keeps closing the connection for %s (see %s/daemon.log)\n", server, home);
        return 1;
      }
      sock = open_session(1);
      if (sock < 0) {
        fprintf(stderr, APP_NAME ": lost the daemon and could not restart it: %s (see %s/daemon.log)\n", why_failed, home);
        return 1;
      }
      send_lines(sock, &in);
    }
  }
}
