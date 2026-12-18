#!/usr/bin/env node
/**
 * Capture a voice-led-film stage page frame by frame in headless Chrome.
 *
 * Uses the DevTools protocol over Node's built-in WebSocket (Node 22+), so it needs no npm
 * packages: Chrome, Node and ffmpeg only. The page must define window.vlfReady and
 * window.VLF.renderAt(t) (stage.html does).
 *
 *   node capture.mjs --url URL --stills 1.2,4.5 --out-dir DIR        PNG stills + metrics.json
 *   node capture.mjs --url URL --from 0 --to 42 --fps 30 --out a.mp4 [--audio wav]
 */
import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const argv = process.argv.slice(2);
const arg = (name, fallback) => {
  const i = argv.indexOf(name);
  return i >= 0 ? argv[i + 1] : fallback;
};
const url = arg("--url");
const [W, H] = (arg("--size", "1920x1080")).split("x").map(Number);
const fps = Number(arg("--fps", "30"));
const timeoutMs = Number(arg("--timeout", "90")) * 1000;
if (!url) fail("--url is required");
if (typeof WebSocket !== "function") fail("Node 22 or newer is required (built-in WebSocket)");

function fail(msg) {
  console.error(`capture: ${msg}`);
  process.exit(1);
}

function chromePath() {
  const candidates = [
    process.env.VLF_CHROME,
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
  ].filter(Boolean);
  const found = candidates.find((p) => fs.existsSync(p));
  if (!found) fail("no Chrome found; set VLF_CHROME to a Chrome or Chromium binary");
  return found;
}

async function launch() {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "vlf-chrome-"));
  const proc = spawn(
    chromePath(),
    [
      "--headless=new",
      "--remote-debugging-port=0",
      `--user-data-dir=${profile}`,
      "--no-first-run",
      "--no-default-browser-check",
      "--hide-scrollbars",
      "--mute-audio",
      "--force-device-scale-factor=1",
      "--force-color-profile=srgb",
      "--disable-background-timer-throttling",
      "--disable-renderer-backgrounding",
      "--disable-backgrounding-occluded-windows",
      `--window-size=${W},${H}`,
      "about:blank",
    ],
    { stdio: ["ignore", "ignore", "pipe"] }
  );
  const wsUrl = await new Promise((resolve, reject) => {
    let buf = "";
    const timer = setTimeout(() => reject(new Error("Chrome did not report a DevTools address")), 30000);
    proc.stderr.on("data", (d) => {
      buf += d.toString();
      const m = buf.match(/DevTools listening on (ws:\/\/\S+)/);
      if (m) {
        clearTimeout(timer);
        resolve(m[1]);
      }
    });
    proc.on("exit", (code) => reject(new Error(`Chrome exited (${code}) before DevTools came up`)));
  });
  // Wait for Chrome to exit before removing its profile, so a failed run leaves nothing behind.
  const cleanup = async () => {
    const exited = proc.exitCode !== null ? Promise.resolve() : new Promise((res) => proc.once("exit", res));
    try {
      proc.kill("SIGTERM");
    } catch {}
    await Promise.race([exited, new Promise((res) => setTimeout(res, 5000))]);
    // Helper processes can still be writing for a moment after the browser exits.
    for (let i = 0; i < 20; i++) {
      try {
        fs.rmSync(profile, { recursive: true, force: true, maxRetries: 3, retryDelay: 100 });
        return;
      } catch {
        await new Promise((res) => setTimeout(res, 250));
      }
    }
    console.error(`capture: could not remove ${profile}`);
  };
  return { wsUrl, cleanup };
}

function connect(wsUrl) {
  const ws = new WebSocket(wsUrl);
  let nextId = 1;
  const pending = new Map();
  const errors = [];
  ws.onmessage = (ev) => {
    const msg = JSON.parse(typeof ev.data === "string" ? ev.data : Buffer.from(ev.data).toString());
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      if (msg.error) reject(new Error(`${msg.error.message} ${msg.error.data || ""}`.trim()));
      else resolve(msg.result);
    } else if (msg.method === "Runtime.exceptionThrown") {
      const d = msg.params.exceptionDetails;
      errors.push((d.exception && d.exception.description) || d.text);
    } else if (msg.method === "Runtime.consoleAPICalled" && msg.params.type === "error") {
      errors.push(msg.params.args.map((a) => a.value ?? a.description ?? "").join(" "));
    } else if (msg.method === "Log.entryAdded" && msg.params.entry.level === "error" && !/favicon\.ico/.test(msg.params.entry.url || "")) {
      errors.push(`${msg.params.entry.text} ${msg.params.entry.url || ""}`.trim());
    }
  };
  const opened = new Promise((resolve, reject) => {
    ws.onopen = resolve;
    ws.onerror = () => reject(new Error("DevTools connection failed"));
  });
  const send = (method, params = {}, sessionId) =>
    new Promise((resolve, reject) => {
      const id = nextId++;
      pending.set(id, { resolve, reject });
      ws.send(JSON.stringify(sessionId ? { id, method, params, sessionId } : { id, method, params }));
    });
  return { ws, opened, send, errors };
}

async function main() {
  const { wsUrl, cleanup } = await launch();
  const cdp = connect(wsUrl);
  try {
    await cdp.opened;
    const { targetId } = await cdp.send("Target.createTarget", { url: "about:blank" });
    const { sessionId } = await cdp.send("Target.attachToTarget", { targetId, flatten: true });
    const page = (m, p) => cdp.send(m, p, sessionId);
    await page("Page.enable");
    await page("Runtime.enable");
    await page("Log.enable");
    await page("Emulation.setDeviceMetricsOverride", { width: W, height: H, deviceScaleFactor: 1, mobile: false });
    await page("Page.navigate", { url });
    const t0 = Date.now();
    for (;;) {
      const r = await page("Runtime.evaluate", {
        expression: "window.vlfError ? 'ERR ' + window.vlfError : window.vlfReady === true",
        returnByValue: true,
      });
      if (r.result.value === true) break;
      if (typeof r.result.value === "string") throw new Error(r.result.value);
      if (Date.now() - t0 > timeoutMs) throw new Error("stage did not become ready (window.vlfReady)");
      await new Promise((res) => setTimeout(res, 100));
    }
    if (cdp.errors.length) throw new Error(`page errors while loading:\n${cdp.errors.join("\n")}`);

    const renderAt = async (t) => {
      const r = await page("Runtime.evaluate", { expression: `JSON.stringify(VLF.renderAt(${t}))`, returnByValue: true });
      if (r.exceptionDetails) throw new Error(`renderAt(${t}): ${r.exceptionDetails.exception?.description || r.exceptionDetails.text}`);
      return JSON.parse(r.result.value);
    };
    const shot = async (format) => {
      const r = await page("Page.captureScreenshot", {
        format,
        quality: format === "jpeg" ? 95 : undefined,
        captureBeyondViewport: false,
        optimizeForSpeed: true,
      });
      return Buffer.from(r.data, "base64");
    };

    const stills = arg("--stills");
    if (stills) {
      const outDir = arg("--out-dir");
      if (!outDir) throw new Error("--out-dir is required with --stills");
      fs.mkdirSync(outDir, { recursive: true });
      const times = stills.split(",").map(Number);
      const metrics = [];
      for (let i = 0; i < times.length; i++) {
        const m = await renderAt(times[i]);
        const file = path.join(outDir, `still-${String(i + 1).padStart(3, "0")}.png`);
        fs.writeFileSync(file, await shot("png"));
        metrics.push({ ...m, file: path.basename(file) });
      }
      fs.writeFileSync(path.join(outDir, "metrics.json"), JSON.stringify(metrics, null, 1));
      if (cdp.errors.length) throw new Error(`page errors:\n${cdp.errors.join("\n")}`);
      console.log(JSON.stringify({ stills: times.length, out_dir: outDir }));
      return;
    }

    const from = Number(arg("--from", "0"));
    const to = Number(arg("--to"));
    const out = arg("--out");
    if (!Number.isFinite(to) || to <= from || !out) throw new Error("--from, --to and --out are required for video");
    const audio = arg("--audio");
    const n = Math.round((to - from) * fps);
    const ff = [
      "-y", "-hide_banner", "-loglevel", "error",
      "-f", "image2pipe", "-framerate", String(fps), "-c:v", "mjpeg", "-i", "-",
    ];
    if (audio) ff.push("-ss", from.toFixed(4), "-t", (n / fps).toFixed(4), "-i", audio);
    ff.push("-map", "0:v");
    if (audio) ff.push("-map", "1:a", "-c:a", "aac", "-b:a", "192k");
    ff.push(
      "-c:v", "libx264", "-preset", arg("--preset", "medium"), "-crf", arg("--crf", "16"),
      "-pix_fmt", "yuv420p", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
      "-movflags", "+faststart", out
    );
    const enc = spawn("ffmpeg", ff, { stdio: ["pipe", "inherit", "inherit"] });
    const encDone = new Promise((resolve, reject) => enc.on("exit", (c) => (c === 0 ? resolve() : reject(new Error(`ffmpeg exited ${c}`)))));
    // Text that stays under the floor; an entrance that scales up from small passes through it briefly.
    const runs = new Map();
    const sustained = new Map();
    const started = Date.now();
    for (let i = 0; i < n; i++) {
      const t = from + i / fps;
      const m = await renderAt(t);
      const now = new Set();
      for (const s of m.small_text || []) {
        now.add(s.text);
        const r = runs.get(s.text) || { frames: 0, start: t, px: s.px };
        r.frames += 1;
        r.px = Math.min(r.px, s.px);
        runs.set(s.text, r);
        const best = sustained.get(s.text);
        if (!best || r.frames > best.frames) sustained.set(s.text, { ...r });
      }
      for (const key of [...runs.keys()]) if (!now.has(key)) runs.delete(key);
      const frame = await shot("jpeg");
      if (!enc.stdin.write(frame)) await new Promise((res) => enc.stdin.once("drain", res));
      if (i % (fps * 5) === 0) process.stderr.write(`\rcapture: ${t.toFixed(1)}s / ${to.toFixed(1)}s`);
      if (cdp.errors.length) throw new Error(`page errors at ${t.toFixed(3)}s:\n${cdp.errors.join("\n")}`);
    }
    enc.stdin.end();
    await encDone;
    process.stderr.write("\n");
    const small = [...sustained.entries()]
      .map(([text, r]) => ({ text, seconds: +(r.frames / fps).toFixed(2), at: +r.start.toFixed(3), px: r.px }))
      .sort((a, b) => b.seconds - a.seconds);
    console.log(JSON.stringify({ frames: n, fps, from, to, out, seconds: +((Date.now() - started) / 1000).toFixed(1), small_text: small.slice(0, 20) }));
  } finally {
    await Promise.race([cdp.send("Browser.close").catch(() => {}), new Promise((res) => setTimeout(res, 3000))]);
    try {
      cdp.ws.close();
    } catch {}
    await cleanup();
  }
}

main().catch((e) => {
  console.error(`capture: ${e.message}`);
  process.exitCode = 1;
});
