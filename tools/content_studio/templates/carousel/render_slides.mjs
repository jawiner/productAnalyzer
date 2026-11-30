// Shoots every .slide in slides.html as a 1080x1350 JPEG: out/slides/01.jpg, 02.jpg, ...
//   node render_slides.mjs [slides.html] [out/slides]
// Uses a Playwright already on this PC (no install). Waits for the fonts and every picture first.
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";

const PLAYWRIGHTS = [
  "C:/Users/97254/wat-framework/saas/booking-platform/.playwright-cli/package.json",
  "C:/Users/97254/wat-framework/talentflow-promo/package.json",
];

async function loadChromium() {
  for (const anchor of PLAYWRIGHTS) {
    if (!fs.existsSync(anchor)) continue;
    try {
      const require = createRequire(anchor);
      const pw = await import(pathToFileURL(require.resolve("playwright")).href);
      return pw.chromium ?? pw.default.chromium;
    } catch { /* try the next one */ }
  }
  throw new Error("No Playwright found on this PC (looked in booking-platform/.playwright-cli and talentflow-promo).");
}

const html = path.resolve(process.argv[2] || "slides.html");
const outDir = path.resolve(process.argv[3] || "out/slides");
fs.mkdirSync(outDir, { recursive: true });
for (const old of fs.readdirSync(outDir)) if (/\.jpe?g$/i.test(old)) fs.unlinkSync(path.join(outDir, old));

const chromium = await loadChromium();
const browser = await chromium.launch();
try {
  const page = await browser.newPage({ viewport: { width: 1080, height: 1350 }, deviceScaleFactor: 1 });
  await page.goto(pathToFileURL(html).href, { waitUntil: "load", timeout: 120000 });
  await page.evaluate(async () => {
    await document.fonts.ready;
    await Promise.all([...document.images].map((img) => (img.complete ? null : new Promise((r) => { img.onload = img.onerror = r; }))));
  });
  const slides = await page.$$(".slide");
  if (!slides.length) throw new Error("slides.html has no element with class=\"slide\".");
  const problems = await page.evaluate(() => [...document.querySelectorAll(".slide")].flatMap((s, i) => {
    const r = s.getBoundingClientRect();
    const out = [];
    if (Math.round(r.width) !== 1080 || Math.round(r.height) !== 1350) out.push(`slide ${i + 1} is ${Math.round(r.width)}x${Math.round(r.height)}`);
    // Text that runs past its slide's edge.
    for (const el of s.querySelectorAll("*")) {
      const e = el.getBoundingClientRect();
      if (!el.children.length && el.textContent.trim() && (e.right > r.right + 1 || e.left < r.left - 1 || e.bottom > r.bottom + 1 || e.top < r.top - 1)) {
        out.push(`slide ${i + 1}: "${el.textContent.trim().slice(0, 30)}" runs past the edge`);
      }
    }
    return out;
  }));
  for (const [i, slide] of slides.entries()) {
    await slide.screenshot({ path: path.join(outDir, `${String(i + 1).padStart(2, "0")}.jpg`), type: "jpeg", quality: 92 });
  }
  console.log(`${slides.length} slides → ${outDir}`);
  if (problems.length) {
    console.log("CHECK:\n" + problems.map((p) => `- ${p}`).join("\n"));
    process.exitCode = 2;
  }
} finally {
  await browser.close();
}
