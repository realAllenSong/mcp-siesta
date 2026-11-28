/**
 * mcp-siesta for Pi: Pi has no MCP of its own (by design). This extension gives Pi the MCP servers you have put
 * behind mcp-siesta, sharing the same sleeping server copies with your Claude Code, Codex, Cursor and Gemini sessions.
 *
 * - Tools are registered at start from mcp-siesta's cache (~/.mcp-siesta/cache), so nothing starts with Pi.
 * - The first call to a server's tool starts one ~1 MB `mcp-siesta-shim` for that server in this session; the shared
 *   daemon starts the real server if it is not running already.
 * - Tool names are `mcp__<server>__<tool>`, as in Claude Code.
 *
 * Install: copy this file to ~/.pi/agent/extensions/mcp-siesta.ts (or run `pi -e ./mcp-siesta.ts`).
 * Choose servers: ~/.pi/agent/mcp-siesta.json  {"servers": ["drawio", "asmo"]}  (default: every enabled server).
 * Command: /siesta (list servers and tools), /siesta call SERVER TOOL {json-arguments}
 */
import type { ExtensionAPI } from "@mariozechner/pi-coding-agent";
import { Type } from "typebox";
import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";

const NAME = "mcp-siesta";
const HOME = process.env.MCP_SIESTA_HOME || join(homedir(), "." + NAME);
const SHIM = join(HOME, "bin", NAME + "-shim");

type Json = any;

function readJson(path: string): Json {
	try {
		return JSON.parse(readFileSync(path, "utf8"));
	} catch {
		return undefined;
	}
}

function cacheFile(key: string): string {
	return join(HOME, "cache", key.replace(/[^A-Za-z0-9_.-]/g, "_") + ".json");
}

function toolName(server: string, tool: string): string {
	const clean = (s: string) => s.replace(/[^A-Za-z0-9_-]/g, "_");
	return `mcp__${clean(server)}__${clean(tool)}`.slice(0, 64);
}

/** One shim process: a JSON-RPC session with one server through the shared daemon. */
class Session {
	private proc?: ChildProcessWithoutNullStreams;
	private buf = "";
	private nextId = 0;
	private waiting = new Map<number, { resolve: (v: Json) => void; reject: (e: Error) => void }>();
	private ready?: Promise<void>;

	constructor(
		readonly key: string,
		private cwd: string,
	) {}

	private start(): Promise<void> {
		if (this.ready) return this.ready;
		this.ready = new Promise<void>((resolve, reject) => {
			if (!existsSync(SHIM)) return reject(new Error(`${SHIM} not found: run \`${NAME} install\``));
			const p = spawn(SHIM, [this.key], { cwd: this.cwd, stdio: ["pipe", "pipe", "pipe"] });
			this.proc = p;
			p.stdout.setEncoding("utf8");
			p.stdout.on("data", (chunk: string) => {
				this.buf += chunk;
				let i: number;
				while ((i = this.buf.indexOf("\n")) >= 0) {
					const line = this.buf.slice(0, i).replace(/\r$/, "");
					this.buf = this.buf.slice(i + 1);
					if (!line.trim()) continue;
					let msg: Json;
					try {
						msg = JSON.parse(line);
					} catch {
						continue;
					}
					if (msg.method === undefined && this.waiting.has(msg.id)) {
						const w = this.waiting.get(msg.id)!;
						this.waiting.delete(msg.id);
						msg.error ? w.reject(new Error(msg.error.message || JSON.stringify(msg.error))) : w.resolve(msg.result);
					}
				}
			});
			let stderr = "";
			p.stderr.on("data", (d) => (stderr += d));
			p.on("exit", () => {
				for (const w of this.waiting.values()) w.reject(new Error(`${NAME} shim exited: ${stderr.trim()}`));
				this.waiting.clear();
				this.proc = undefined;
				this.ready = undefined;
			});
			p.on("error", reject);
			this.request("initialize", {
				protocolVersion: "2025-06-18",
				capabilities: {},
				clientInfo: { name: "pi-" + NAME, version: "0.1.0" },
			}).then(() => {
				this.send({ jsonrpc: "2.0", method: "notifications/initialized" });
				resolve();
			}, reject);
		});
		return this.ready;
	}

	private send(msg: Json) {
		this.proc?.stdin.write(JSON.stringify(msg) + "\n");
	}

	private request(method: string, params: Json, signal?: AbortSignal): Promise<Json> {
		const id = ++this.nextId;
		return new Promise((resolve, reject) => {
			this.waiting.set(id, { resolve, reject });
			this.send({ jsonrpc: "2.0", id, method, params });
			signal?.addEventListener("abort", () => {
				if (!this.waiting.has(id)) return;
				this.waiting.delete(id);
				this.send({ jsonrpc: "2.0", method: "notifications/cancelled", params: { requestId: id, reason: "aborted in pi" } });
				reject(new Error("aborted"));
			});
		});
	}

	async call(method: string, params: Json, signal?: AbortSignal): Promise<Json> {
		await this.start();
		return this.request(method, params, signal);
	}

	close() {
		this.proc?.stdin.end();
	}
}

export default function mcpSiesta(pi: ExtensionAPI) {
	const sessions = new Map<string, Session>();
	const registered: { server: string; tool: string; name: string }[] = [];

	const session = (key: string, cwd: string) => {
		let s = sessions.get(key);
		if (!s) sessions.set(key, (s = new Session(key, cwd)));
		return s;
	};

	const callTool = async (key: string, tool: string, args: Json, cwd: string, signal?: AbortSignal) => {
		const result = await session(key, cwd).call("tools/call", { name: tool, arguments: args ?? {} }, signal);
		const content = (result?.content ?? []).map((c: Json) =>
			c.type === "text" || c.type === "image" ? c : { type: "text", text: JSON.stringify(c) },
		);
		if (result?.isError) throw new Error(content.map((c: Json) => c.text ?? "").join("\n") || "tool error");
		return { content, details: { server: key, tool, structuredContent: result?.structuredContent } };
	};

	const register = (key: string, tools: Json[]) => {
		for (const t of tools) {
			const name = toolName(key, t.name);
			registered.push({ server: key, tool: t.name, name });
			pi.registerTool({
				name,
				label: `${key}: ${t.title || t.name}`,
				description: t.description || `${t.name} (MCP server ${key})`,
				parameters: Type.Unsafe(t.inputSchema && t.inputSchema.type ? t.inputSchema : { type: "object", properties: {} }),
				async execute(_id: string, params: Json, signal?: AbortSignal, _onUpdate?: Json, ctx?: Json) {
					return callTool(key, t.name, params, ctx?.cwd || process.cwd(), signal);
				},
			});
		}
	};

	const servers = readJson(join(HOME, "servers.json")) || {};
	const chosen: string[] | undefined = readJson(join(homedir(), ".pi", "agent", "mcp-siesta.json"))?.servers;
	const keys = Object.keys(servers).filter((k) => !servers[k].disabled && (!chosen || chosen.includes(k)));
	const missing: string[] = [];
	for (const key of keys) {
		const cache = readJson(cacheFile(key));
		if (cache?.tools) register(key, cache.tools);
		else missing.push(key);
	}

	pi.on("session_start", async (_e, ctx) => {
		// Servers never started yet have no cache: ask through the shim once (this starts them one time).
		for (const key of missing.splice(0)) {
			try {
				const r = await session(key, ctx.cwd).call("tools/list", {});
				register(key, r?.tools ?? []);
			} catch (e) {
				ctx.ui.notify(`${NAME}: ${key}: ${(e as Error).message}`, "warning");
			}
		}
	});

	pi.on("session_shutdown", async () => {
		for (const s of sessions.values()) s.close();
		sessions.clear();
	});

	pi.registerCommand("siesta", {
		description: `MCP servers through ${NAME}: /siesta | /siesta call SERVER TOOL {json}`,
		handler: async (args: string, ctx: Json) => {
			const m = args.trim().match(/^call\s+(\S+)\s+(\S+)\s*([\s\S]*)$/);
			if (!m) {
				const lines = keys.map((k) => `${k}: ${registered.filter((r) => r.server === k).map((r) => r.tool).join(", ")}`);
				ctx.ui.notify(`${NAME} tools (${registered.length}):\n${lines.join("\n")}`, "info");
				return;
			}
			try {
				const r = await callTool(m[1], m[2], m[3] ? JSON.parse(m[3]) : {}, ctx.cwd);
				ctx.ui.notify(r.content.map((c: Json) => c.text ?? `[${c.type}]`).join("\n"), "info");
			} catch (e) {
				ctx.ui.notify(`${NAME}: ${(e as Error).message}`, "error");
			}
		},
	});
}
