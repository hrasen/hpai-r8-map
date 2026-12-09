const { spawn, spawnSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const vm = require('node:vm');
const { pathToFileURL } = require('node:url');
const assert = require('node:assert/strict');

const root = path.resolve(__dirname, '..');
const args = new Set(process.argv.slice(2));
const skipWebkit = args.has('--skip-webkit');
const skipSnapshot = args.has('--skip-snapshot');

const htmlPath = path.join(root, 'index.html');
const jsonPath = path.join(root, 'hpai_r8_data.json');
const snapshotPath = path.join(__dirname, 'expected-2026-12-08.json');

// =========================================================================
// Part 1: Reusable regression checks (applicable to any version / next PDF)
// =========================================================================
const html = fs.readFileSync(htmlPath, 'utf8');
const jsonData = JSON.parse(fs.readFileSync(jsonPath, 'utf8'));

for (const [name, expected] of [['DATA', jsonData.cases], ['META', jsonData.meta]]) {
  const m = html.match(new RegExp('/\\* ' + name + '_START \\*/([\\s\\S]*?)/\\* ' + name + '_END \\*/'));
  assert(m, `${name}_START..${name}_END block missing in index.html`);
  const value = JSON.parse(vm.runInNewContext(m[1] + ';JSON.stringify(' + name + ')'));
  assert.deepStrictEqual(value, expected, `Embedded ${name} does not match hpai_r8_data.json`);
}

assert(Array.isArray(jsonData.cases) && jsonData.cases.length > 0, 'DATA must be non-empty array');
assert(jsonData.meta && jsonData.meta.as_of && jsonData.meta.as_of_label && jsonData.meta.checked_at, 'META missing timestamps');

for (const d of jsonData.cases) {
  assert(typeof d.no === 'number' && d.no >= 1, `Invalid case no: ${d.no}`);
  assert(/^\d{4}-\d{2}-\d{2}$/.test(d.confirmed_date || ''), `Case ${d.no}: invalid confirmed_date ${d.confirmed_date}`);
  assert(d.source_url && /^https:\/\//.test(d.source_url), `Case ${d.no}: missing/invalid source_url`);
  if (d.culled_actual != null) {
    assert(d.culled_actual_source && /^https:\/\//.test(d.culled_actual_source), `Case ${d.no}: culled_actual without source`);
  }
  if (d.movement_restriction_lifted) {
    assert.equal(d.restriction_zone_status, '解除', `Case ${d.no}: movement_restriction_lifted set but status != 解除`);
  }
  if (d.restriction_zone_status === '解除') {
    assert(d.movement_restriction_lifted, `Case ${d.no}: status is 解除 but movement_restriction_lifted is empty`);
  }
}
console.log('[PASS] Part 1 (Reusable): Embedded DATA/META match & structural invariants');

// =========================================================================
// Part 2: Primary-source snapshot verification (2026-12-08 -47.pdf + 12/9)
// =========================================================================
let snapshot = null;
if (!skipSnapshot && fs.existsSync(snapshotPath)) {
  const candidate = JSON.parse(fs.readFileSync(snapshotPath, 'utf8'));
  if (jsonData.meta.as_of === candidate.meta.as_of || args.has('--snapshot')) {
    snapshot = candidate;
    assert.equal(jsonData.meta.as_of, snapshot.meta.as_of, 'meta.as_of mismatch');
    assert.equal(jsonData.meta.as_of_label, snapshot.meta.as_of_label, 'meta.as_of_label mismatch');
    assert.equal(jsonData.meta.coverage_note, snapshot.meta.coverage_note, 'meta.coverage_note mismatch');
    assert.equal(jsonData.meta.source_pdf, snapshot.meta.source_pdf, 'meta.source_pdf mismatch');
    assert.equal(jsonData.cases.length, snapshot.cases.length, 'Case count mismatch');
    assert.equal(
      jsonData.cases.reduce((s, d) => s + (d.culled || 0), 0),
      snapshot.total_culled,
      'Total culled mismatch',
    );

    const fieldsToCheck = [
      'confirmed_date', 'prefecture', 'address', 'culled',
      'culled_actual', 'culled_actual_status', 'culled_actual_note', 'culled_actual_source',
      'epidemic_control_start', 'epidemic_control_end',
      'culling_start', 'culling_end', 'culling_schedule_source',
      'export_restriction_lifted', 'movement_restriction_lifted',
      'restriction_zone_status', 'restriction_zone_source',
      'subtype', 'subtype_source', 'source_url',
    ];
    for (const exp of snapshot.cases) {
      const actual = jsonData.cases.find(d => d.no === exp.no);
      assert(actual, `Snapshot case ${exp.no} missing`);
      for (const f of fieldsToCheck) {
        assert.deepStrictEqual(
          actual[f] ?? null,
          exp[f] ?? null,
          `Snapshot mismatch case ${exp.no}.${f}: got ${JSON.stringify(actual[f])}, expected ${JSON.stringify(exp[f])}`,
        );
      }
      if (exp.related_facility) {
        assert(actual.related_facility, `Snapshot case ${exp.no}: related_facility missing`);
        for (const [k, v] of Object.entries(exp.related_facility)) {
          assert.deepStrictEqual(
            actual.related_facility[k],
            v,
            `Snapshot mismatch case ${exp.no}.related_facility.${k}`,
          );
        }
      }
    }
    const c3 = jsonData.cases.find(d => d.no === 3);
    const c4 = jsonData.cases.find(d => d.no === 4);
    assert.equal(c3.lat, c4.lat, 'Cases 3 & 4 must share Toyohashi lat');
    assert.equal(c3.lng, c4.lng, 'Cases 3 & 4 must share Toyohashi lng');
    console.log('[PASS] Part 2 (12/8 Snapshot): All 7 cases numbers, times, statuses, subtypes & primary sources match');
  }
}

// =========================================================================
// Part 3: Headless Chrome DOM, Responsive, Link Hrefs & Candidate Popup
// =========================================================================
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
  if (cond) pass++;
  else {
    fail++;
    console.error('FAIL:', label);
  }
};

function expectedFormattedCheckedAt(iso) {
  const d = new Date(iso);
  return d.toLocaleString('ja-JP', {
    timeZone: 'Asia/Tokyo',
    year: 'numeric',
    month: 'numeric',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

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

    const expectedCheckedStr = expectedFormattedCheckedAt(jsonData.meta.checked_at);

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
        if (await evaluate('typeof DATA !== "undefined" && typeof openCase === "function" && document.querySelectorAll("#table tbody tr").length === DATA.length')) break;
      }
      await delay(1400);

      const info = await evaluate(`(() => {
        const rect = e => { const r = e.getBoundingClientRect(); return { x: r.x, y: r.y, width: r.width, height: r.height, bottom: r.bottom }; };
        const area = rect(document.getElementById('map'));
        const points = [[46, 146], [24, 122], [26.21, 127.68], [24.34, 124.16]].map(ll => {
          const p = map.latLngToContainerPoint(ll);
          return { x: p.x, y: p.y, visible: p.x >= 0 && p.x <= area.width && p.y >= 0 && p.y <= area.height && area.y + p.y <= innerHeight };
        });
        const relLabel = document.querySelector('.related-label');
        const trs = [...document.querySelectorAll('#table tbody tr')];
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
          tsText: document.getElementById('timestamps').textContent,
          rowNos: trs.map(tr => tr.dataset.no),
        };
      })()`);

      assert.deepStrictEqual(info.rowNos, jsonData.cases.map(d => String(d.no)), `${name}: row order mismatch`);
      assert(info.points.every(p => p.visible), `${name}: national bounds outside viewport`);
      assert(info.credit.y >= info.area.bottom - 1, `${name}: credit overlaps map`);
      assert(!info.overflow, `${name}: horizontal overflow`);
      assert(info.tiles > 0, `${name}: no GSI tiles loaded`);
      assert.equal(info.hitCount, jsonData.cases.length, `${name}: hit-target count mismatch`);
      assert(info.hits.every(h => h.width >= 43.9 && h.height >= 43.9), `${name}: marker hit target < 44px`);
      assert(info.zoomButton.width >= 44 && info.zoomButton.height >= 44, `${name}: zoom button < 44px`);
      assert(info.tsText.includes(`データ時点: ${jsonData.meta.as_of_label}`), `${name}: as_of_label not rendered`);
      assert(info.tsText.includes(`最終確認: ${expectedCheckedStr}`), `${name}: checked_at (${expectedCheckedStr}) not rendered`);
      if (jsonData.meta.coverage_note) {
        assert(info.tsText.includes(jsonData.meta.coverage_note), `${name}: coverage_note not rendered`);
      }

      const expectedRelCount = jsonData.cases.filter(d => d.related_facility).length;
      assert.equal(info.relCount, expectedRelCount, `${name}: relatedMarkers count mismatch`);
      if (snapshot) {
        assert.equal(info.relText, '5関連 2万羽', `${name}: related facility label mismatch`);
      }

      // Verify ALL cases popup & detail DOM + exact hrefs
      for (const d of jsonData.cases) {
        const no = d.no;
        if (no === 1 || no === 2) {
          await evaluate(`document.querySelector('tr[data-no="${no}"]').click(); void 0;`);
        } else {
          await evaluate(`openCase(${no}); void 0;`);
        }
        await delay(400);

        if (height === 390 && no === 1) {
          const before = await evaluate(`casePopups[1].options.maxHeight`);
          await send('Emulation.setDeviceMetricsOverride', { width, height: height + 80, deviceScaleFactor: 1, mobile: false });
          await delay(500);
          assert(await evaluate(`casePopups[1].options.maxHeight > ${before}`), `${name}: resize did not increase maxHeight`);
          await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: false });
          await delay(500);
          assert.equal(await evaluate(`casePopups[1].options.maxHeight`), before, `${name}: resize did not restore maxHeight`);
        }

        const dom = await evaluate(`(() => {
          const content = document.querySelector('.leaflet-popup-content');
          const box = document.querySelector('.leaflet-popup').getBoundingClientRect();
          const area = document.getElementById('map').getBoundingClientRect();
          const r = e => { const b = e.getBoundingClientRect(); return [b.width, b.height]; };
          const det = document.getElementById('detail');
          window.linkActivations = [];
          document.querySelectorAll('.popup a').forEach(a => a.addEventListener('click', e => { e.preventDefault(); window.linkActivations.push(a.href); }));
          return {
            close: r(document.querySelector('.leaflet-popup-close-button')),
            popupLinks: [...document.querySelectorAll('.popup a')].map(a => ({ href: a.href, rect: r(a) })),
            detailLinks: [...det.querySelectorAll('a')].map(a => ({ href: a.href, text: a.textContent.trim() })),
            badge: document.querySelector('.popup .badge-prelim') ? parseFloat(getComputedStyle(document.querySelector('.popup .badge-prelim')).fontSize) : null,
            popupText: content.textContent,
            detailText: det.textContent,
            inside: box.top >= area.top - 1 && box.bottom <= area.bottom + 1 && box.left >= area.left - 1 && box.right <= area.right + 1,
          };
        })()`);

        assert(dom.inside, `${name} case ${no}: popup outside map`);
        assert(dom.close.every(x => x >= 44), `${name} case ${no}: close button < 44px`);
        assert(dom.popupLinks.every(l => l.rect.every(x => x >= 44)), `${name} case ${no}: popup link < 44px`);

        // Verify exact popup hrefs
        const expectedPopupHrefs = [];
        if (d.culled_actual != null && d.culled_actual_source) expectedPopupHrefs.push(d.culled_actual_source);
        expectedPopupHrefs.push(d.source_url);
        assert.deepStrictEqual(
          dom.popupLinks.map(l => l.href),
          expectedPopupHrefs,
          `${name} case ${no}: popup hrefs mismatch`,
        );

        // Verify exact detail hrefs (on desktop & mobile portrait)
        if (name === 'desktop' || name === 'iphone-portrait') {
          const detailHrefs = dom.detailLinks.map(l => l.href);
          assert(detailHrefs.includes(d.source_url), `${name} case ${no}: detail missing source_url`);
          if (d.culled_actual_source) assert(detailHrefs.includes(d.culled_actual_source), `${name} case ${no}: detail missing culled_actual_source`);
          if (d.culling_schedule_source) assert(detailHrefs.includes(d.culling_schedule_source), `${name} case ${no}: detail missing culling_schedule_source`);
          if (d.subtype_source) assert(detailHrefs.includes(d.subtype_source), `${name} case ${no}: detail missing subtype_source`);
          if (d.restriction_zone_source) assert(detailHrefs.includes(d.restriction_zone_source), `${name} case ${no}: detail missing restriction_zone_source`);
        }

        // Verify separated fields & primary-source content in DOM
        assert(dom.detailText.includes('防疫措置'), `${name} case ${no}: detail missing 防疫措置`);
        assert(dom.detailText.includes('殺処分'), `${name} case ${no}: detail missing 殺処分`);
        assert(dom.detailText.includes('制限区域'), `${name} case ${no}: detail missing 制限区域`);
        assert(dom.popupText.includes(d.subtype), `${name} case ${no}: popup missing subtype ${d.subtype}`);
        assert(dom.detailText.includes(d.subtype), `${name} case ${no}: detail missing subtype ${d.subtype}`);
        if (d.culled_actual != null) {
          assert(dom.popupText.includes(d.culled_actual.toLocaleString('ja-JP') + '羽'), `${name} case ${no}: popup missing culled_actual`);
        } else if (d.culled_actual_note) {
          assert(dom.popupText.includes(d.culled_actual_note), `${name} case ${no}: popup missing culled_actual_note`);
        }
        if (d.culled_actual_note && d.culled_actual != null) {
          assert(dom.badge >= 14, `${name} case ${no}: prelim badge < 14px`);
        }

        // Tap each popup link on representative cases
        if (no === 1 || no === 4 || no === 7) {
          for (let link = 0; link < dom.popupLinks.length; link++) {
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
      await delay(450);
      assert(await evaluate('map.getBounds().contains(bounds)'), `${name}: orientationchange fit failed`);
      console.log(`[PASS] Responsive, DOM & link hrefs: ${name} (${width}x${height})`);
    }

    // Part 4: Candidate (pick) popup exhaustive checks (both candidates, drag, rapid tap, orientationchange, dblclick)
    for (const [width, height, name] of [[390, 844, 'mobile'], [320, 700, 'small'], [844, 390, 'landscape']]) {
      const ctx = `pick@${name}`;
      await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: true });
      await send('Page.navigate', { url: pathToFileURL(htmlPath).href });
      for (let i = 0; i < 80; i++) {
        await delay(200);
        if (await evaluate('typeof map !== "undefined" && typeof openPick === "function"')) break;
      }
      await delay(900);

      // 4a. Select BOTH candidate 3 and candidate 4
      for (const pickNo of [3, 4]) {
        const beforeC = await evaluate('(() => { const c = map.getCenter(); return [c.lat, c.lng]; })()');
        await evaluate('(() => { const d = DATA.find(x => x.no === 3); openPick([d.lat, d.lng], map.latLngToContainerPoint([d.lat, d.lng])); })()');
        await delay(300);
        const afterOpenC = await evaluate('(() => { const c = map.getCenter(); return [c.lat, c.lng]; })()');
        check(Math.abs(afterOpenC[0] - beforeC[0]) < 1e-9 && Math.abs(afterOpenC[1] - beforeC[1]) < 1e-9, `${ctx} pick ${pickNo} no pan`);
        check(await evaluate('!!openPickPopup && openPickPopup.options.autoPan === false'), `${ctx} pick ${pickNo} autoPan false`);

        const btns = await evaluate(`(() => {
          const m = document.getElementById('map').getBoundingClientRect();
          return [...document.querySelectorAll('#map .leaflet-popup.pick button[data-pick-no]')].map(b => {
            const r = b.getBoundingClientRect();
            return { no: +b.dataset.pickNo, w: r.width, h: r.height, inside: r.left >= m.left && r.right <= m.right && r.top >= m.top && r.bottom <= m.bottom };
          });
        })()`);
        check(btns.length === 2 && btns.every(b => b.inside && b.w >= 44 && b.h >= 44), `${ctx} pick ${pickNo} buttons 44px inside`);

        await evaluate(`document.querySelector('#map .leaflet-popup.pick button[data-pick-no="${pickNo}"]').click(); void 0;`);
        await delay(400);
        check(await evaluate(`openPickPopup === null && document.querySelector('.leaflet-popup:not(.pick)').textContent.includes('国内${pickNo}例目')`), `${ctx} candidate ${pickNo} opened`);
        const sc = await evaluate('({sx: scrollX, sy: scrollY})');
        check(sc.sx === 0 && sc.sy === 0, `${ctx} candidate ${pickNo} scroll=0`);
        await evaluate('map.closePopup(); fitNational(); void 0;');
        await delay(250);
      }

      // 4b. Map drag outside pick card closes pick and moves map
      await evaluate('(() => { const d = DATA.find(x => x.no === 3); openPick([d.lat, d.lng], map.latLngToContainerPoint([d.lat, d.lng])); })()');
      await delay(300);
      const dragStart = await evaluate(`(() => {
        const m = document.getElementById('map').getBoundingClientRect();
        const card = document.querySelector('#map .leaflet-popup.pick .leaflet-popup-content-wrapper').getBoundingClientRect();
        const c = map.getCenter();
        // Pick a visible point inside #map & viewport that is strictly outside the pick card
        let x = m.left + m.width / 2;
        let y = m.top + 12;
        if (card.top <= y + 4) {
          y = Math.min(m.bottom - 6, innerHeight - 6);
          if (card.bottom >= y - 2) {
            x = m.left + 4;
            y = Math.min(m.top + m.height / 2, innerHeight - 20);
          }
        }
        const el = document.elementFromPoint(x, y);
        return { x, y, lat: c.lat, lng: c.lng, target: el ? (el.id || el.className) : null, m: { l: m.left, t: m.top, r: m.right, b: m.bottom }, card: { l: card.left, t: card.top, r: card.right, b: card.bottom } };
      })()`);
      await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: dragStart.x, y: dragStart.y, button: 'left', buttons: 0, clickCount: 1 });
      await send('Input.dispatchMouseEvent', { type: 'mousePressed', x: dragStart.x, y: dragStart.y, button: 'left', buttons: 1, clickCount: 1 });
      await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: dragStart.x + 20, y: dragStart.y - 10, button: 'left', buttons: 1, clickCount: 1 });
      await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: dragStart.x + 60, y: dragStart.y - 40, button: 'left', buttons: 1, clickCount: 1 });
      await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: dragStart.x + 60, y: dragStart.y - 40, button: 'left', buttons: 0, clickCount: 1 });
      await delay(350);
      const dragEnd = await evaluate('(() => { const c = map.getCenter(); return { open: !!openPickPopup, lat: c.lat, lng: c.lng }; })()');
      check(!dragEnd.open, `${ctx} drag outside card closes pick (${JSON.stringify({ dragStart, dragEnd })})`);
      check(Math.abs(dragEnd.lat - dragStart.lat) > 1e-4 || Math.abs(dragEnd.lng - dragStart.lng) > 1e-4, `${ctx} drag outside card pans map (${JSON.stringify({ dragStart, dragEnd })})`);
      await evaluate('fitNational(); void 0;');
      await delay(250);

      // 4c. Orientation change while pick is open closes pick cleanly
      await evaluate('(() => { const d = DATA.find(x => x.no === 3); openPick([d.lat, d.lng], map.latLngToContainerPoint([d.lat, d.lng])); })()');
      await delay(250);
      await evaluate('window.dispatchEvent(new Event("orientationchange")); void 0;');
      await delay(450);
      check(await evaluate('!openPickPopup && !document.querySelector("#map .leaflet-popup.pick")'), `${ctx} orientationchange closes open pick`);

      // 4d. Rapid consecutive taps + doubleClickZoom state machine
      await delay(650);
      check(await evaluate('map.doubleClickZoom._enabled === true'), `${ctx} dblclick enabled idle`);
      await evaluate('(() => { const d = DATA.find(x => x.no === 3); openPick([d.lat, d.lng], map.latLngToContainerPoint([d.lat, d.lng])); })()');
      await delay(100);
      check(await evaluate('map.doubleClickZoom._enabled === false'), `${ctx} dblclick disabled while open`);
      await evaluate('document.querySelector("#map .leaflet-popup.pick .leaflet-popup-close-button").click();');
      await delay(100);
      // Rapid reopen within 600ms window
      await evaluate('(() => { const d = DATA.find(x => x.no === 3); openPick([d.lat, d.lng], map.latLngToContainerPoint([d.lat, d.lng])); })()');
      await delay(650);
      check(await evaluate('map.doubleClickZoom._enabled === false'), `${ctx} stale timer did not re-enable dblclick during reopened pick`);
      await evaluate('document.querySelector("#map .leaflet-popup.pick .leaflet-popup-close-button").click();');
      await delay(650);
      check(await evaluate('map.doubleClickZoom._enabled === true'), `${ctx} dblclick re-enabled after final close`);

      console.log(`[PASS] Candidate (pick) popup exhaustive checks: ${name} (${width}x${height})`);
    }

    assert.equal(runtimeErrors.length, 0, `JS runtime errors: ${JSON.stringify(runtimeErrors)}`);
    assert.equal(fail, 0, `${fail} pickcheck assertions failed`);
    console.log(`[PASS] Chrome verification completed (${pass} pick assertions, 0 failed, 0 runtime errors)`);
  } finally {
    try { await send('Browser.close'); } catch {}
    ws.close();
    chrome.kill();
    try { fs.rmSync(profileDir, { recursive: true, force: true }); } catch {}
  }

  // Part 5: WebKit real-tap test
  if (!skipWebkit) {
    const res = spawnSync(process.execPath, [path.join(__dirname, 'verify-webkit.mjs'), htmlPath], {
      stdio: 'inherit',
    });
    assert.equal(res.status, 0, `verify-webkit.mjs failed with exit code ${res.status}`);
  }
  console.log('[ALL PASS] verify-map.js completed');
})().catch(e => {
  console.error(e);
  chrome.kill();
  try { fs.rmSync(profileDir, { recursive: true, force: true }); } catch {}
  process.exitCode = 1;
});
