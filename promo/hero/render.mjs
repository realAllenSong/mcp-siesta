// Render promo/hero/hero.html to docs/assets/demo.gif, headless.
//   node promo/hero/render.mjs [--fps 15] [--frames-only] [--at 3,9,14,20]
// Needs playwright-core (any install, e.g. the one inside @playwright/cli: set PLAYWRIGHT_CORE to its path)
// and ffmpeg. Frames go to a temp folder that is removed afterwards.
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, dirname, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { execFileSync } from "node:child_process";

const here = dirname(fileURLToPath(import.meta.url));
const repo = resolve(here, "../..");
const args = process.argv.slice(2);
const opt = (k, d) => { const i = args.indexOf(k); return i >= 0 ? args[i + 1] : d; };
const fps = Number(opt("--fps", 15)), duration = 21;
const { chromium } = await import(process.env.PLAYWRIGHT_CORE ? pathToFileURL(join(process.env.PLAYWRIGHT_CORE, "index.mjs")).href : "playwright-core");

const browser = await chromium.launch({ headless: true });
const page = await browser.newPage({ viewport: { width: 960, height: 540 }, deviceScaleFactor: 1 });
await page.goto(pathToFileURL(join(here, "hero.html")).href + "?static=1");
const at = opt("--at");
if (at) {   // stills for review
  for (const t of at.split(",")) {
    await page.evaluate(x => window.render(x), Number(t));
    await page.screenshot({ path: join(opt("--out", tmpdir()), `hero-${t}.png`) });
  }
  await browser.close();
  process.exit(0);
}
const dir = mkdtempSync(join(tmpdir(), "siesta-hero-"));
try {
  const n = Math.round(duration * fps);
  for (let i = 0; i < n; i++) {
    await page.evaluate(x => window.render(x), i / fps);
    await page.screenshot({ path: join(dir, `f${String(i).padStart(4, "0")}.png`) });
  }
  await browser.close();
  const out = join(repo, "docs/assets/demo.gif");
  execFileSync("ffmpeg", ["-v", "error", "-y", "-framerate", String(fps), "-i", join(dir, "f%04d.png"),
    "-vf", "split[a][b];[a]palettegen=max_colors=48:stats_mode=diff[p];[b][p]paletteuse=dither=none:diff_mode=rectangle",
    "-loop", "0", out], { stdio: "inherit" });
  console.log(`wrote ${out}`);
} finally {
  rmSync(dir, { recursive: true, force: true });
}
