"""Render the head-to-head JSON as one SVG for the README: memory (log scale) against open sessions, idle and with
every server in use, one line per design. Extrapolated points are hollow on a dashed segment. Standard library only.

    python3 chart.py results/h2h-realistic-....json ../docs/assets/memory.svg
"""
from __future__ import annotations

import json
import math
import sys

ARMS = [  # fixed order: identity follows the design, never its rank
    ("mcp-siesta", "mcp-siesta", "#2a78d6", "#3987e5"),
    ("ondemand-ref", "mcp-ondemand-style (ref.)", "#eb6834", "#d95926"),
    ("per-session", "proxy per server per session (ref.)", "#1baf7a", "#199e70"),
    ("direct", "no gateway", "#eda100", "#c98500"),
]
W, H = 1100, 500
PANEL_W, TOP, BOTTOM, LEFT, GAP = 400, 100, 425, 80, 130


def fmt_mb(mb: float) -> str:
    if mb >= 1024:
        g = mb / 1024
        return f"{g:.0f} GB" if g == int(g) else f"{g:.1f} GB"
    return f"{mb:.0f} MB"


def main() -> None:
    data = json.load(open(sys.argv[1]))
    rows = data["rows"]
    ks = sorted({r["sessions"] for r in rows})
    vals = [r[p]["total_mb"] for r in rows for p in ("idle", "awake") if p in r]
    ticks = [t for t in (1, 10, 100, 1024, 10240, 102400)]
    lo = max(t for t in ticks if t <= max(1, min(vals)))
    hi = min(t for t in ticks if t >= max(vals))
    ly = lambda mb: TOP + (BOTTOM - TOP) * (1 - (math.log10(max(mb, lo)) - math.log10(lo)) / (math.log10(hi) - math.log10(lo)))  # noqa: E731
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" font-family="-apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif">',
           "<style>",
           ".bg{fill:#fcfcfb}.t1{fill:#0b0b0b}.t2{fill:#52514e}.grid{stroke:#e4e3df}.axis{stroke:#bdbcb6}",
           *[f".s{i}{{stroke:{lt};fill:{lt}}}" for i, (_a, _l, lt, _d) in enumerate(ARMS)],
           "@media (prefers-color-scheme: dark){.bg{fill:#1a1a19}.t1{fill:#f0efec}.t2{fill:#c3c2b7}.grid{stroke:#2e2e2c}.axis{stroke:#4a4a47}"
           + "".join(f".s{i}{{stroke:{dk};fill:{dk}}}" for i, (_a, _l, _lt, dk) in enumerate(ARMS)) + "}",
           ".line{fill:none;stroke-width:2}.dash{stroke-dasharray:5 4}.hollow{fill-opacity:0;stroke-width:2}",
           "text{font-size:13px}.title{font-size:17px;font-weight:600}.sub{font-size:13px}.lab{font-size:12px}",
           "</style>",
           f'<rect class="bg" width="{W}" height="{H}" rx="8"/>',
           f'<text class="t1 title" x="{LEFT - 50}" y="32">Memory of K sessions, each with the same {data["rows"][0].get("servers") or len(data.get("servers", {}))} MCP servers</text>',
           f'<text class="t2 sub" x="{LEFT - 50}" y="54">{data.get("metric", "")} of every process the sessions cause; '
           f'log scale; hollow points on dashed lines are extrapolated (linear in K), not run</text>']
    for pi_, (phase, title) in enumerate((("idle", "Idle (after the handshake)"), ("awake", "Every server used once per session"))):
        x0 = LEFT + pi_ * (PANEL_W + GAP)
        lx = lambda k: x0 + PANEL_W * (math.log2(k) - math.log2(ks[0])) / max(1e-9, math.log2(ks[-1]) - math.log2(ks[0]))  # noqa: E731
        out.append(f'<text class="t1" x="{x0}" y="{TOP - 14}" font-weight="600">{title}</text>')
        for dec in (t for t in ticks if lo <= t <= hi):
            y = ly(dec)
            out.append(f'<line class="grid" x1="{x0}" x2="{x0 + PANEL_W}" y1="{y:.1f}" y2="{y:.1f}"/>')
            out.append(f'<text class="t2" x="{x0 - 8}" y="{y + 4:.1f}" text-anchor="end">{fmt_mb(dec)}</text>')
        out.append(f'<line class="axis" x1="{x0}" x2="{x0 + PANEL_W}" y1="{BOTTOM}" y2="{BOTTOM}"/>')
        for k in ks:
            out.append(f'<text class="t2" x="{lx(k):.1f}" y="{BOTTOM + 18}" text-anchor="middle">{k}</text>')
        out.append(f'<text class="t2" x="{x0 + PANEL_W / 2}" y="{BOTTOM + 38}" text-anchor="middle">open sessions (K)</text>')
        ends = []
        for i, (arm, label, _lt, _dk) in enumerate(ARMS):
            pts = [(r["sessions"], r[phase]["total_mb"], phase in (r.get("extrapolated") or []))
                   for r in sorted(rows, key=lambda r: r["sessions"]) if r["arm"] == arm and phase in r]
            if not pts:
                continue
            for (k1, m1, e1), (k2, m2, e2) in zip(pts, pts[1:]):
                out.append(f'<line class="line s{i}{" dash" if e2 else ""}" x1="{lx(k1):.1f}" y1="{ly(m1):.1f}" '
                           f'x2="{lx(k2):.1f}" y2="{ly(m2):.1f}"/>')
            for k, m, e in pts:
                cls = "hollow" if e else ""
                out.append(f'<circle class="s{i} {cls}" cx="{lx(k):.1f}" cy="{ly(m):.1f}" r="4"><title>{label}, K={k}: '
                           f'{fmt_mb(m)}{" (extrapolated)" if e else ""}</title></circle>')
            ends.append([ly(pts[-1][1]), i, fmt_mb(pts[-1][1])])
        ends.sort()
        for j in range(1, len(ends)):  # keep end labels 15 px apart
            ends[j][0] = max(ends[j][0], ends[j - 1][0] + 15)
        for y, i, txt in ends:
            out.append(f'<text class="t1 lab" x="{x0 + PANEL_W + 8}" y="{y + 4:.1f}">{txt}</text>')
    lx0 = LEFT - 50
    for i, (_arm, label, _lt, _dk) in enumerate(ARMS):  # legend
        x = lx0 + i * 255
        out.append(f'<line class="line s{i}" x1="{x}" x2="{x + 22}" y1="{H - 18}" y2="{H - 18}"/>')
        out.append(f'<text class="t1" x="{x + 28}" y="{H - 14}">{label}</text>')
    out.append("</svg>")
    open(sys.argv[2], "w").write("\n".join(out) + "\n")


if __name__ == "__main__":
    main()
