const { spawn } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const vm = require('node:vm');
const { pathToFileURL } = require('node:url');
const assert = require('node:assert/strict');

const root = path.resolve(__dirname, '..');
const htmlPath = path.join(root, 'index.html');
const jsonPath = path.join(root, 'hpai_r8_data.json');

// 1. Static check: embedded DATA and META in index.html must match hpai_r8_data.json exactly.
const html = fs.readFileSync(htmlPath, 'utf8');
const jsonData = JSON.parse(fs.readFileSync(jsonPath, 'utf8'));

for (const [name, expected] of [['DATA', jsonData.cases], ['META', jsonData.meta]]) {
  const m = html.match(new RegExp('/\\* ' + name + '_START \\*/([\\s\\S]*?)/\\* ' + name + '_END \\*/'));
  assert(m, `${name}_START..${name}_END block missing in index.html`);
  const value = JSON.parse(vm.runInNewContext(m[1] + ';JSON.stringify(' + name + ')'));
  assert.deepStrictEqual(value, expected, `Embedded ${name} does not match hpai_r8_data.json`);
}

// 2. Data integrity checks (chibi parity + 12/8 -47.pdf).
assert.equal(jsonData.cases.length, 7, 'Expected 7 cases');
assert.equal(jsonData.cases.reduce((s, d) => s + d.culled, 0), 464700, 'Expected total culled 464,700');
const c3 = jsonData.cases.find(d => d.no === 3);
const c4 = jsonData.cases.find(d => d.no === 4);
const c5 = jsonData.cases.find(d => d.no === 5);
const c7 = jsonData.cases.find(d => d.no === 7);
assert.equal(c3.lat, c4.lat, 'Cases 3 & 4 must share Toyohashi lat');
assert.equal(c3.lng, c4.lng, 'Cases 3 & 4 must share Toyohashi lng');
assert(c5.related_facility && c5.related_facility.flock === 20000, 'Case 5 must include related_facility (20,000)');
assert.equal(c5.epidemic_control_end, '12月5日 16時00分', 'Case 5 epidemic_control_end must be 12/5 16:00');
assert.equal(c7.epidemic_control_end, '12月6日 7時00分', 'Case 7 epidemic_control_end must be 12/6 7:00');
assert.equal(c7.culled_actual, null, 'Case 7 culled_actual must be null (unconfirmed/unpublished)');
assert((c7.culled_actual_note || '').includes('未公表'), 'Case 7 culled_actual_note must include 未公表');

console.log('[PASS] Static DATA/META embed match & data integrity checks');

// 3. Headless Chrome responsive + pick-list + related-facility + popup checks.
const chromePath = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const profileDir = fs.mkdtempSync(path.join(os.tmpdir(), 'hpai-verify-'));
const port = 9341;
const chrome = spawn(chromePath, [
  '--headless=new',
  '--no-first-run',
  '--no-default-browser-check',
  `--remote-debugging-port=${port}`,
  `--user-data-dir=${profileDir}`,
  'about:blank',
], { stdio: 'ignore' });

const delay = ms => new Promise(r => setTimeout(r, ms));
let pass = 0;
let fail = 0;
const check = (cond, label) => {
  if (cond) {
    pass++;
  } else {
    fail++;
    console.error('FAIL:', label);
  }
};

(async () => {
  let tabs;
  for (let i = 0; i < 60; i++) {
    try {
      tabs = await (await fetch(`http://localhost:${port}/json`)).json();
      break;
    } catch {
      await delay(250);
    }
  }
  assert(tabs && tabs.length, 'Failed to connect to headless Chrome');
  const ws = new WebSocket(tabs.find(t => t.type === 'page').webSocketDebuggerUrl);
  await new Promise(r => ws.addEventListener('open', r, { once: true }));

  let id = 0;
  const pending = new Map();
  const runtimeErrors = [];
  ws.addEventListener('message', e => {
    const m = JSON.parse(e.data);
    if (m.id) {
      const p = pending.get(m.id);
      pending.delete(m.id);
      m.error ? p.reject(m.error) : p.resolve(m.result);
    } else if (m.method === 'Runtime.exceptionThrown') {
      runtimeErrors.push(m.params.exceptionDetails);
    }
  });
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    pending.set(++id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });
  const evaluate = async expression => {
    const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
    if (r.exceptionDetails) throw Error(JSON.stringify(r.exceptionDetails));
    return r.result.value;
  };

  try {
    await send('Page.enable');
    await send('Runtime.enable');

    // Part A: Responsive layout, national bounds, tiles, related marker, popups & detail across 6 viewports
    const viewports = [
      [320, 700, 'iphone-small'],
      [390, 844, 'iphone-portrait'],
      [844, 390, 'iphone-landscape'],
      [820, 1180, 'ipad-portrait'],
      [1180, 820, 'ipad-landscape'],
      [1280, 800, 'desktop'],
    ];

    for (const [width, height, name] of viewports) {
      await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: width < 768 });
      await send('Page.navigate', { url: pathToFileURL(htmlPath).href });
      for (let i = 0; i < 80; i++) {
        await delay(200);
        if (await evaluate('typeof map !== "undefined" && document.querySelectorAll("#table tbody tr").length === DATA.length')) break;
      }
      await delay(1500);

      const rowsData = await evaluate(`(() => {
        const trs = [...document.querySelectorAll('#table tbody tr')];
        return { count: trs.length, nos: trs.map(tr => tr.dataset.no) };
      })()`);
      const expectNos = await evaluate('DATA.map(d => String(d.no))');
      assert.equal(rowsData.count, expectNos.length, `${name}: row count mismatch`);
      assert.deepStrictEqual(rowsData.nos, expectNos, `${name}: row order mismatch`);

      const info = await evaluate(`(() => {
        const rect = e => { const r = e.getBoundingClientRect(); return { x: r.x, y: r.y, width: r.width, height: r.height, bottom: r.bottom }; };
        const area = rect(document.getElementById('map'));
        const points = [[46, 146], [24, 122], [26.21, 127.68], [24.34, 124.16]].map(ll => {
          const p = map.latLngToContainerPoint(ll);
          return { x: p.x, y: p.y, visible: p.x >= 0 && p.x <= area.width && p.y >= 0 && p.y <= area.height && area.y + p.y <= innerHeight };
        });
        const relLabel = document.querySelector('.related-label');
        const tsText = document.getElementById('timestamps').textContent;
        return {
          area,
          credit: rect(document.getElementById('map-credit')),
          points,
          overflow: document.documentElement.scrollWidth > innerWidth,
          tiles: [...document.querySelectorAll('img.leaflet-tile')].filter(i => i.complete && i.naturalWidth > 0).length,
          hits: [...document.querySelectorAll('.marker-hit')].map(rect),
          hitCount: document.querySelectorAll('.marker-hit').length,
          zoomButton: rect(document.querySelector('.leaflet-control-zoom-in')),
          relCount: relatedMarkers.length,
          relText: relLabel ? relLabel.textContent.trim() : null,
          tsText,
        };
      })()`);

      assert(info.points.every(p => p.visible), `${name}: national bounds outside viewport`);
      assert(info.credit.y >= info.area.bottom - 1, `${name}: credit overlaps map`);
      assert(!info.overflow, `${name}: horizontal overflow`);
      assert(info.tiles > 0, `${name}: no GSI tiles loaded`);
      assert.equal(info.hitCount, expectNos.length, `${name}: hit-target count mismatch`);
      assert(info.hits.every(h => h.width >= 43.9 && h.height >= 43.9), `${name}: marker hit target < 44px`);
      assert(info.zoomButton.width >= 44 && info.zoomButton.height >= 44, `${name}: zoom button < 44px`);
      assert.equal(info.relCount, 1, `${name}: related facility marker missing`);
      assert.equal(info.relText, '5関連 2万羽', `${name}: related facility tooltip mismatch (${info.relText})`);
      assert(info.tsText.includes('データ時点: 農林水産省 2026年12月8日 15:00時点'), `${name}: as_of_label missing`);
      assert(info.tsText.includes('最終確認:'), `${name}: checked_at missing`);

      // Check all 7 cases popups & detail panel
      for (const no of [1, 2, 3, 4, 5, 6, 7]) {
        const expectLinks = no === 7 ? 1 : 2;
        if (no === 1 || no === 2) {
          await evaluate(`document.querySelector('tr[data-no="${no}"]').click(); void 0;`);
        } else {
          await evaluate(`openCase(${no}); void 0;`);
        }
        await delay(500);

        if (height === 390 && no === 1) {
          const before = await evaluate(`casePopups[1].options.maxHeight`);
          await send('Emulation.setDeviceMetricsOverride', { width, height: height + 80, deviceScaleFactor: 1, mobile: false });
          await delay(600);
          assert(await evaluate(`casePopups[1].options.maxHeight > ${before}`), `${name}: resize did not increase popup maxHeight`);
          await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: false });
          await delay(600);
          assert.equal(await evaluate(`casePopups[1].options.maxHeight`), before, `${name}: resize did not restore popup maxHeight`);
        }

        const popup = await evaluate(`(() => {
          const content = document.querySelector('.leaflet-popup-content');
          const box = document.querySelector('.leaflet-popup').getBoundingClientRect();
          const area = document.getElementById('map').getBoundingClientRect();
          const r = e => { const b = e.getBoundingClientRect(); return [b.width, b.height]; };
          const det = document.getElementById('detail');
          window.linkActivations = [];
          document.querySelectorAll('.popup a').forEach(a => a.addEventListener('click', e => { e.preventDefault(); window.linkActivations.push(a.href); }));
          return {
            close: r(document.querySelector('.leaflet-popup-close-button')),
            links: [...document.querySelectorAll('.popup a')].map(r),
            badge: document.querySelector('.popup .badge-prelim') ? parseFloat(getComputedStyle(document.querySelector('.popup .badge-prelim')).fontSize) : null,
            text: content.textContent,
            detailText: det.textContent,
            inside: box.top >= area.top - 1 && box.bottom <= area.bottom + 1 && box.left >= area.left - 1 && box.right <= area.right + 1,
          };
        })()`);

        assert(popup.inside, `${name} case ${no}: popup outside map`);
        assert(popup.close.every(x => x >= 44), `${name} case ${no}: close button < 44px`);
        assert.equal(popup.links.length, expectLinks, `${name} case ${no}: link count ${popup.links.length} != ${expectLinks}`);
        assert(popup.links.every(r => r.every(x => x >= 44)), `${name} case ${no}: popup link < 44px`);

        // Verify separated 防疫措置 / 殺処分 / 制限区域 in detail panel
        assert(popup.detailText.includes('防疫措置'), `${name} case ${no}: detail missing 防疫措置`);
        assert(popup.detailText.includes('殺処分'), `${name} case ${no}: detail missing 殺処分`);
        assert(popup.detailText.includes('制限区域'), `${name} case ${no}: detail missing 制限区域`);

        if (no === 2) {
          assert(popup.badge >= 14 && popup.text.includes('41,520羽速報値'), `${name} case 2: missing 速報値 badge`);
        } else if (no === 5) {
          assert(popup.text.includes('62,976羽') && popup.text.includes('速報値') && popup.text.includes('12月5日 16時00分完了'), `${name} case 5: missing actual/completion`);
        } else if (no === 6) {
          assert(popup.text.includes('H5N1') && popup.text.includes('17,504羽'), `${name} case 6: missing H5N1/17,504`);
        } else if (no === 7) {
          assert(popup.text.includes('未公表') && popup.text.includes('12月6日 7時00分完了') && !popup.text.includes('53,000羽（府県'), `${name} case 7: missing 未公表 or 12/6 7:00`);
        }

        // Scroll and tap each popup link on desktop/mobile
        if (no === 1 || no === 2 || no === 7) {
          for (let link = 0; link < expectLinks; link++) {
            const target = await evaluate(`(() => {
              const content = document.querySelector('.leaflet-popup-content');
              const a = document.querySelectorAll('.popup a')[${link}];
              const before = a.getBoundingClientRect(), c = content.getBoundingClientRect();
              content.scrollTop += before.top - c.top;
              const r = a.getBoundingClientRect(), view = content.getBoundingClientRect();
              const x = r.left + r.width / 2, y = r.top + r.height / 2;
              return { x, y, href: a.href, visible: r.top >= view.top - 1 && r.bottom <= view.bottom + 1 && y >= 0 && y < innerHeight, hit: document.elementFromPoint(x, y) === a };
            })()`);
            assert(target.visible && target.hit, `${name} case ${no} link ${link} not tappable`);
            await send('Input.dispatchMouseEvent', { type: 'mousePressed', x: target.x, y: target.y, button: 'left', clickCount: 1 });
            await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: target.x, y: target.y, button: 'left', clickCount: 1 });
            assert(await evaluate(`window.linkActivations.includes(${JSON.stringify(target.href)})`), `${name} case ${no} link ${link} did not fire`);
          }
        }
      }

      await evaluate('map.closePopup(); window.dispatchEvent(new Event("orientationchange")); void 0;');
      await delay(500);
      assert(await evaluate('map.getBounds().contains(bounds)'), `${name}: orientationchange fit failed`);
      console.log(`[PASS] Responsive & popup verification: ${name} (${width}x${height})`);
    }

    // Part B: Candidate (pick) popup checks across 390x844, 320x700, 844x390
    for (const [width, height, name] of [[390, 844, 'mobile'], [320, 700, 'small'], [844, 390, 'landscape']]) {
      const ctx = `pick@${name}`;
      await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: true });
      await send('Page.navigate', { url: pathToFileURL(htmlPath).href });
      for (let i = 0; i < 80; i++) {
        await delay(200);
        if (await evaluate('typeof map !== "undefined" && typeof openPick === "function"')) break;
      }
      await delay(1000);

      const opened = await evaluate(`(() => {
        const d = DATA.find(x => x.no === 3);
        const beforeCenter = map.getCenter();
        openPick([d.lat, d.lng], map.latLngToContainerPoint([d.lat, d.lng]));
        return { beforeCenter: [beforeCenter.lat, beforeCenter.lng] };
      })()`);
      await delay(400);

      const cNow = await evaluate('(() => { const c = map.getCenter(); return [c.lat, c.lng]; })()');
      check(Math.abs(cNow[0] - opened.beforeCenter[0]) < 1e-9 && Math.abs(cNow[1] - opened.beforeCenter[1]) < 1e-9, ctx + ' opening pick panned map');
      check(await evaluate('!!openPickPopup && openPickPopup.options.autoPan === false'), ctx + ' openPickPopup/autoPan');

      const closeBtn = await evaluate(`(() => {
        const m = document.getElementById('map').getBoundingClientRect();
        const b = document.querySelector('#map .leaflet-popup.pick .leaflet-popup-close-button');
        if (!b) return null;
        const r = b.getBoundingClientRect();
        return { x: r.x - m.x, y: r.y - m.y, w: r.width, h: r.height, mapW: m.width, mapH: m.height,
          inside: r.left >= m.left && r.right <= m.right && r.top >= m.top && r.bottom <= m.bottom };
      })()`);
      check(closeBtn && closeBtn.inside && closeBtn.w >= 44 && closeBtn.h >= 44, ctx + ' close button size/bounds');

      const btns = await evaluate(`(() => {
        const m = document.getElementById('map').getBoundingClientRect();
        return [...document.querySelectorAll('#map .leaflet-popup.pick button[data-pick-no]')].map(b => {
          const r = b.getBoundingClientRect();
          return { no: +b.dataset.pickNo, w: r.width, h: r.height, inside: r.left >= m.left && r.right <= m.right && r.top >= m.top && r.bottom <= m.bottom };
        });
      })()`);
      check(btns.length === 2 && btns.every(b => b.inside && b.w >= 44 && b.h >= 44), ctx + ' candidate buttons 3 & 4');

      const sc1 = await evaluate('({sx: scrollX, sy: scrollY})');
      check(sc1.sx === 0 && sc1.sy === 0, ctx + ' scroll while open');

      // Click candidate 4
      await evaluate(`document.querySelector('#map .leaflet-popup.pick button[data-pick-no="4"]').click(); void 0;`);
      await delay(500);
      check(await evaluate('openPickPopup === null && document.querySelector(".leaflet-popup:not(.pick)").textContent.includes("国内4例目")'), ctx + ' candidate 4 click');
      const sc2 = await evaluate('({sx: scrollX, sy: scrollY})');
      check(sc2.sx === 0 && sc2.sy === 0, ctx + ' scroll after candidate click');
      await evaluate('map.closePopup(); void 0;');

      // Tap Toyohashi circle directly
      const tapCoords = await evaluate(`(() => {
        const m = document.getElementById('map').getBoundingClientRect();
        const d = DATA.find(x => x.no === 3);
        const p = map.latLngToContainerPoint([d.lat, d.lng]);
        return { x: m.left + p.x, y: m.top + p.y };
      })()`);
      await evaluate(`(() => {
        const el = document.getElementById('map');
        const o = { bubbles: true, cancelable: true, clientX: ${tapCoords.x}, clientY: ${tapCoords.y}, button: 0, pointerId: 1, isPrimary: true };
        el.dispatchEvent(new PointerEvent('pointerdown', o));
        el.dispatchEvent(new PointerEvent('pointerup', o));
        el.dispatchEvent(new MouseEvent('click', o));
      })()`);
      await delay(400);
      check(await evaluate('!!openPickPopup'), ctx + ' tap on Toyohashi opened pick');
      const sc3 = await evaluate('({sx: scrollX, sy: scrollY})');
      check(sc3.sx === 0 && sc3.sy === 0, ctx + ' scroll after tap');

      // Trusted CDP tap on close button
      const tb = await evaluate(`(() => {
        const b = document.querySelector('#map .leaflet-popup.pick .leaflet-popup-close-button');
        const r = b.getBoundingClientRect();
        return { x: r.x + r.width / 2, y: r.y + r.height / 2 };
      })()`);
      await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: tb.x, y: tb.y, button: 'left', buttons: 0, clickCount: 1 });
      await send('Input.dispatchMouseEvent', { type: 'mousePressed', x: tb.x, y: tb.y, button: 'left', buttons: 1, clickCount: 1 });
      await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: tb.x, y: tb.y, button: 'left', buttons: 0, clickCount: 1 });
      await delay(250);
      check(await evaluate('!openPickPopup && !document.querySelector("#map .leaflet-popup.pick")'), ctx + ' trusted close tap');

      // doubleClickZoom state machine
      await delay(700);
      check(await evaluate('map.doubleClickZoom._enabled === true'), ctx + ' dblclick enabled idle');
      await evaluate('(() => { const d = DATA.find(x => x.no === 3); openPick([d.lat, d.lng], map.latLngToContainerPoint([d.lat, d.lng])); })()');
      await delay(150);
      check(await evaluate('map.doubleClickZoom._enabled === false'), ctx + ' dblclick disabled while open');
      await evaluate('document.querySelector("#map .leaflet-popup.pick .leaflet-popup-close-button").click();');
      await delay(700);
      check(await evaluate('map.doubleClickZoom._enabled === true'), ctx + ' dblclick re-enabled after 600ms');

      console.log(`[PASS] Candidate (pick) popup verification: ${name} (${width}x${height})`);
    }

    assert.equal(runtimeErrors.length, 0, `JS runtime errors: ${JSON.stringify(runtimeErrors)}`);
    assert.equal(fail, 0, `${fail} pickcheck assertions failed`);
    console.log(`[ALL PASS] verify-map.js completed (pickchecks: ${pass} passed, 0 failed, 0 runtime errors)`);
  } finally {
    try { await send('Browser.close'); } catch {}
    ws.close();
    chrome.kill();
    try { fs.rmSync(profileDir, { recursive: true, force: true }); } catch {}
  }
})().catch(e => {
  console.error(e);
  chrome.kill();
  try { fs.rmSync(profileDir, { recursive: true, force: true }); } catch {}
  process.exitCode = 1;
});
