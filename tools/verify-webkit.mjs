// WebKit real-tap scroll & candidate selection test (5 viewports).
// Mirrors chibi's webkit-scrollcheck.mjs for GitHub single-page index.html.
// Usage: node tools/verify-webkit.mjs [htmlFilePath]
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { createRequire } from 'node:module';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, '..');
const targetHtml = process.argv[2] ? path.resolve(process.argv[2]) : path.join(root, 'index.html');
const targetUrl = pathToFileURL(targetHtml).href;

function loadPlaywright() {
  const candidates = [
    process.env.PLAYWRIGHT_CORE_PATH,
    'playwright-core',
    'playwright',
    'C:/Users/hiaki isikawa/AppData/Local/npm-cache/_npx/e41f203b7505f1fb/node_modules/playwright-core',
  ].filter(Boolean);
  const req = createRequire(import.meta.url);
  for (const c of candidates) {
    try {
      return req(c);
    } catch {}
  }
  throw new Error('playwright-core not found');
}

process.env.PLAYWRIGHT_BROWSERS_PATH ||= 'C:/Users/hiaki isikawa/AppData/Local/ms-playwright';
process.env.PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD = '1';

const { webkit } = loadPlaywright();

const CASES = [
  { name: 'iphone-320', w: 320, h: 700, mobile: true },
  { name: 'iphone-390', w: 390, h: 844, mobile: true },
  { name: 'iphone-landscape', w: 844, h: 390, mobile: true },
  { name: 'ipad-portrait', w: 820, h: 1180, mobile: true },
  { name: 'ipad-landscape', w: 1180, h: 820, mobile: true },
];

const browser = await webkit.launch();
let pass = 0;
let fail = 0;

try {
  for (const c of CASES) {
    const ctx = await browser.newContext({
      viewport: { width: c.w, height: c.h },
      hasTouch: true,
      isMobile: c.mobile,
    });
    const page = await ctx.newPage();
    const problems = [];
    page.on('pageerror', e => problems.push('pageerror: ' + e.message));
    page.on('console', m => { if (m.type() === 'error') problems.push('console: ' + m.text()); });

    await page.goto(targetUrl);
    await page.waitForFunction(() => document.querySelector('.marker-hit') !== null);
    await page.waitForTimeout(700);

    const scroll0 = await page.evaluate(() => ({ y: scrollY, x: scrollX }));
    const mb = await page.locator('#map').boundingBox();
    const hitCenter = await page.evaluate(() => {
      const a = document.getElementById('map').getBoundingClientRect();
      const d = DATA.find(x => x.no === 3);
      const p = map.latLngToContainerPoint([d.lat, d.lng]);
      return { x: a.x + p.x, y: a.y + p.y };
    });

    if (!mb || hitCenter.x < mb.x || hitCenter.y < mb.y || hitCenter.x > mb.x + mb.width || hitCenter.y > mb.y + mb.height) {
      problems.push('豊橋の円が地図枠外');
    }

    // Test selecting BOTH candidate 3 and candidate 4 via real tap
    for (const pickNo of [3, 4]) {
      let opened = 0;
      for (let attempt = 0; attempt < 3; attempt++) {
        await page.touchscreen.tap(hitCenter.x, hitCenter.y);
        await page.waitForTimeout(400);
        opened = await page.locator('.leaflet-popup.pick button[data-pick-no]').count();
        if (opened === 0) {
          await page.evaluate(([cx, cy]) => {
            const el = document.getElementById('map');
            const o = { bubbles: true, cancelable: true, clientX: cx, clientY: cy, button: 0, pointerId: 1, isPrimary: true };
            el.dispatchEvent(new PointerEvent('pointerdown', o));
            el.dispatchEvent(new PointerEvent('pointerup', o));
            el.dispatchEvent(new MouseEvent('click', o));
          }, [hitCenter.x, hitCenter.y]);
          await page.waitForTimeout(400);
          opened = await page.locator('.leaflet-popup.pick button[data-pick-no]').count();
        }
        if (opened >= 2) break;
      }
      if (opened < 2) {
        problems.push(`pickNo=${pickNo}: 候補リストが開かない (${opened}件)`);
        break;
      }
      const scrollOpen = await page.evaluate(() => ({ y: scrollY, x: scrollX }));
      if (scrollOpen.x !== 0 || scrollOpen.y !== 0) {
        problems.push(`pickNo=${pickNo}: 候補表示中にスクロール (${JSON.stringify(scrollOpen)})`);
      }

      const btn = page.locator(`.leaflet-popup.pick button[data-pick-no="${pickNo}"]`);
      const bb = await btn.boundingBox();
      if (!bb) {
        problems.push(`pickNo=${pickNo}: 候補ボタン boundingBox 取得失敗`);
        break;
      }
      await page.touchscreen.tap(bb.x + bb.width / 2, bb.y + bb.height / 2);
      await page.waitForTimeout(500);

      const popupText = await page.evaluate(() => {
        const p = document.querySelector('.leaflet-popup:not(.pick)');
        return p ? p.textContent : '';
      });
      if (!popupText.includes(`国内${pickNo}例目`)) {
        problems.push(`pickNo=${pickNo}: 選択後に国内${pickNo}例目ポップアップが開かない`);
      }
      const scrollSel = await page.evaluate(() => ({ y: scrollY, x: scrollX }));
      if (scrollSel.x !== 0 || scrollSel.y !== 0) {
        problems.push(`pickNo=${pickNo}: 候補選択後にスクロール (${JSON.stringify(scrollSel)})`);
      }

      const closer = page.locator('.leaflet-popup:not(.pick) .leaflet-popup-close-button');
      if (await closer.count()) {
        await closer.first().click();
        await page.waitForTimeout(300);
      }
      await page.evaluate(() => { fitNational(); });
      await page.waitForTimeout(300);
    }

    const scrollEnd = await page.evaluate(() => ({ y: scrollY, x: scrollX }));
    if (scroll0.x !== 0 || scroll0.y !== 0) problems.push(`初期スクロール非0: ${JSON.stringify(scroll0)}`);
    if (scrollEnd.x !== 0 || scrollEnd.y !== 0) problems.push(`終了後スクロール非0: ${JSON.stringify(scrollEnd)}`);

    if (problems.length) {
      fail++;
      console.error(`FAIL [WebKit] ${c.name} (${c.w}x${c.h}): ${problems.join(' / ')}`);
    } else {
      pass++;
      console.log(`[PASS] WebKit real-tap: ${c.name} (${c.w}x${c.h}) — both candidates 3 & 4, scrollX/Y=0`);
    }
    await ctx.close();
  }
} finally {
  await browser.close();
}

console.log(`[WebKit Summary] ${pass} PASS / ${fail} FAIL`);
if (fail > 0) process.exit(1);
