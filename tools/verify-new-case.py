"""未マージのPDF・個別発表入力から通常の hpai_monitor.main() を通して以下を検証する:
1. manual_overrides.json の SHA-256 が不変であること。
2. 既存1〜7例目の全手動確認項目（全フィールド）が漏れなく生成JSONに反映されること。
3. 自動追加された8例目が実DOM（一覧・ポップアップ・詳細欄）で「未確認」と表示されること。
4. 2回目の通常実行（変動なし）で全手動値・8例目が保持され、checked_at が更新されること。
5. 報道発表一覧の取得タイムアウト時に8例目が消えず保持され、復旧後に正常継続すること。
6. 次版PDF（12/11 15:00・8事例・3例目の移動制限解除）で古い注記が残らず解除状態へ自動遷移すること。
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from unittest import mock

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import hpai_monitor as hm  # noqa: E402


def sha256_file(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def make_unmerged_pdf_cases_7() -> list[dict]:
    """農水省 -47.pdf（12/8 15:00）から抽出した未マージの7事例（自動取得直後の形）"""
    return [
        {
            "no": 1, "confirmed_date": "2026-11-12", "prefecture": "京都府", "municipality": "亀岡市",
            "address": "京都府亀岡市", "farm_type": "養鶏場（採卵鶏・ケージ飼い）", "culled": 200000,
            "epidemic_control_start": "11月12日 8時30分", "epidemic_control_end": "11月17日 7時45分",
            "epidemic_control_status": "防疫措置完了",
            "export_restriction_lifted": "11月28日 9時00分", "movement_restriction_lifted": None,
            "source_origin": "progress_pdf", "source_url": hm.KNOWN_MAFF_PRESS_URLS["1"],
            "lat": None, "lng": None, "coord_basis": "亀岡市役所所在地",
        },
        {
            "no": 2, "confirmed_date": "2026-11-13", "prefecture": "千葉県", "municipality": "旭市",
            "address": "千葉県旭市", "farm_type": "養鶏場（採卵鶏・ケージ飼い）", "culled": 40000,
            "epidemic_control_start": "11月13日 8時00分", "epidemic_control_end": "11月17日 10時00分",
            "epidemic_control_status": "防疫措置完了",
            "export_restriction_lifted": "11月28日 12時00分", "movement_restriction_lifted": None,
            "source_origin": "progress_pdf", "source_url": hm.KNOWN_MAFF_PRESS_URLS["2"],
            "lat": None, "lng": None, "coord_basis": "旭市役所所在地",
        },
        {
            "no": 3, "confirmed_date": "2026-11-23", "prefecture": "愛知県", "municipality": "豊橋市",
            "address": "愛知県豊橋市", "farm_type": "養鶏場（採卵鶏・ケージ飼い）", "culled": 80000,
            "epidemic_control_start": "11月23日 8時00分", "epidemic_control_end": "11月27日 21時30分",
            "epidemic_control_status": "防疫措置完了",
            "export_restriction_lifted": None, "movement_restriction_lifted": None,
            "source_origin": "progress_pdf", "source_url": hm.KNOWN_MAFF_PRESS_URLS["3"],
            "lat": None, "lng": None, "coord_basis": "豊橋市役所所在地",
        },
        {
            "no": 4, "confirmed_date": "2026-11-30", "prefecture": "愛知県", "municipality": "豊橋市",
            "address": "愛知県豊橋市", "farm_type": "あひる（あいがも）・平飼い", "culled": 3700,
            "epidemic_control_start": "11月30日 8時00分", "epidemic_control_end": "12月1日 18時30分",
            "epidemic_control_status": "防疫措置完了",
            "export_restriction_lifted": None, "movement_restriction_lifted": None,
            "source_origin": "progress_pdf", "source_url": hm.KNOWN_MAFF_PRESS_URLS["4"],
            "lat": None, "lng": None, "coord_basis": "豊橋市役所所在地",
        },
        {
            "no": 5, "confirmed_date": "2026-12-01", "prefecture": "新潟県", "municipality": "阿賀町",
            "address": "新潟県阿賀町", "farm_type": "養鶏場（肉用鶏・平飼い）", "culled": 70000,
            "culled_breakdown": "阿賀町の農場 約5万羽、新発田市の関連施設 約2万羽",
            "epidemic_control_start": "12月1日 8時00分", "epidemic_control_end": "12月5日 16時00分",
            "epidemic_control_status": "防疫措置完了",
            "export_restriction_lifted": None, "movement_restriction_lifted": None,
            "source_origin": "progress_pdf", "source_url": hm.KNOWN_MAFF_PRESS_URLS["5"],
            "lat": None, "lng": None, "coord_basis": "阿賀町役場所在地",
            "related_facility": {
                "prefecture": "新潟県", "municipality": "新発田市",
                "address": "新潟県新発田市（1施設）", "flock": 20000,
                "lat": None, "lng": None, "coord_basis": "新発田市役所所在地",
                "epidemic_control_start": "12月1日 8時00分", "epidemic_control_end": "12月5日 16時00分",
                "note": "新発田市の関連施設（約2万羽）。",
            },
        },
        {
            "no": 6, "confirmed_date": "2026-12-01", "prefecture": "埼玉県", "municipality": "杉戸町",
            "address": "埼玉県杉戸町", "farm_type": "養鶏場（採卵鶏・ケージ飼い）", "culled": 18000,
            "epidemic_control_start": "12月1日 8時30分", "epidemic_control_end": "12月3日 18時30分",
            "epidemic_control_status": "防疫措置完了",
            "export_restriction_lifted": None, "movement_restriction_lifted": None,
            "source_origin": "progress_pdf", "source_url": hm.KNOWN_MAFF_PRESS_URLS["6"],
            "lat": None, "lng": None, "coord_basis": "杉戸町役場所在地",
        },
        {
            "no": 7, "confirmed_date": "2026-12-05", "prefecture": "宮崎県", "municipality": "都城市",
            "address": "宮崎県都城市", "farm_type": "養鶏場（肉用鶏・平飼い）", "culled": 53000,
            "epidemic_control_start": "12月5日 7時00分", "epidemic_control_end": "12月6日 7時00分",
            "epidemic_control_status": "防疫措置完了",
            "export_restriction_lifted": None, "movement_restriction_lifted": None,
            "source_origin": "progress_pdf", "source_url": hm.KNOWN_MAFF_PRESS_URLS["7"],
            "lat": None, "lng": None, "coord_basis": "都城市役所所在地",
        },
    ]


PRESS_INDEX_HTML_WITH_8 = """
<html><body>
<a href="./syouan/douei/261210.html">岩手県における高病原性鳥インフルエンザの疑似患畜の確認（国内8例目）について</a>
</body></html>
"""

PRESS_INDEX_HTML_DROP_8_ADD_9 = """
<html><body>
<a href="./syouan/douei/261211.html">青森県における高病原性鳥インフルエンザの疑似患畜の確認（国内9例目）について</a>
</body></html>
"""

CASE8_PRESS_HTML = """
<html><body><div id="main_content">
令和8年12月10日 農林水産省
1.農場の概要
所在地: 岩手県盛岡市
飼養状況: 約3万羽 (採卵鶏・ケージ飼い)
2.経緯
12月10日 8時00分 遺伝子検査で高病原性鳥インフルエンザの疑似患畜であることを確認しました。
</div></body></html>
"""

CASE9_PRESS_HTML = """
<html><body><div id="main_content">
令和8年12月11日 農林水産省
1.農場の概要
所在地: 青森県青森市
飼養状況: 約2万羽 (採卵鶏・ケージ飼い)
2.経緯
12月11日 8時00分 遺伝子検査で高病原性鳥インフルエンザの疑似患畜であることを確認しました。
</div></body></html>
"""


class FakeResp:
    def __init__(self, url: str, content: bytes = b"", text: str = ""):
        self.url = url
        self.content = content
        self.text = text
        self.apparent_encoding = "utf-8"
        self.encoding = "utf-8"

    def raise_for_status(self) -> None:
        return None


def assert_all_manual_fields(merged_cases: list[dict], manual_data: dict) -> None:
    """manual_overrides.json の全事例・全確認フィールドがマージ結果に正確に反映されていることを検証"""
    case_map = {str(c["no"]): c for c in merged_cases}
    direct_fields = (
        "lat", "lng", "coord_basis", "farm_type", "culled_breakdown",
        "subtype", "subtype_source", "subtype_source_label",
        "culled_actual", "culled_actual_status", "culled_actual_note",
        "culled_actual_breakdown", "culled_actual_source",
        "culling_start", "culling_end", "culling_schedule_source", "culling_schedule_source_label",
        "pref_portal_url", "source_url", "note",
    )
    for k, ov in manual_data["cases"].items():
        assert k in case_map, f"Manual case {k} missing from merged output!"
        actual = case_map[k]
        assert actual["verification_status"] == "確認済み", f"Case {k} verification_status != 確認済み"
        for f in direct_fields:
            if f in ov:
                assert actual.get(f) == ov[f], f"Case {k}.{f} mismatch: {actual.get(f)!r} != {ov[f]!r}"
        if "related_facility" in ov:
            for rk, rv in ov["related_facility"].items():
                assert actual["related_facility"].get(rk) == rv, f"Case {k}.related_facility.{rk} mismatch"


def verify_case8_in_real_dom(html_path: str) -> None:
    """ヘッドレス Chrome で実DOM（一覧・ポップアップ・詳細欄）に8例目の「未確認」表示を確認"""
    script = r"""
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const assert = require('node:assert/strict');
const htmlPath = process.argv[1];
const prof = fs.mkdtempSync(path.join(os.tmpdir(), 'hpai-c8-'));
const ch = spawn('C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
  ['--headless=new', '--no-first-run', '--no-default-browser-check', '--remote-debugging-port=9345', `--user-data-dir=${prof}`, 'about:blank'],
  { stdio: 'ignore' });
const delay = ms => new Promise(r => setTimeout(r, ms));
(async () => {
  let tabs;
  for (let i = 0; i < 60; i++) {
    try { tabs = await (await fetch('http://localhost:9345/json')).json(); break; } catch { await delay(200); }
  }
  const ws = new WebSocket(tabs.find(t => t.type === 'page').webSocketDebuggerUrl);
  await new Promise(r => ws.addEventListener('open', r, { once: true }));
  let id = 0; const pend = new Map();
  ws.addEventListener('message', e => { const m = JSON.parse(e.data); if (m.id) { const p = pend.get(m.id); pend.delete(m.id); m.error ? p.reject(m.error) : p.resolve(m.result); } });
  const send = (method, params = {}) => new Promise((res, rej) => { pend.set(++id, { resolve: res, reject: rej }); ws.send(JSON.stringify({ id, method, params })); });
  const ev = async expr => { const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true }); if (r.exceptionDetails) throw Error(JSON.stringify(r.exceptionDetails)); return r.result.value; };
  try {
    await send('Page.enable');
    await send('Emulation.setDeviceMetricsOverride', { width: 1280, height: 800, deviceScaleFactor: 1, mobile: false });
    await send('Page.navigate', { url: pathToFileURL(htmlPath).href });
    for (let i = 0; i < 60; i++) { await delay(200); if (await ev('typeof openCase === "function" && document.querySelectorAll("#table tbody tr").length === 8')) break; }
    await delay(500);
    const row8 = await ev('document.querySelector("tr[data-no=\'8\']").textContent');
    assert(row8.includes('岩手県盛岡市') && row8.includes('未確認'), 'Row 8 missing 岩手県盛岡市 or 未確認: ' + row8);
    await ev('openCase(8); void 0;');
    await delay(400);
    const dom = await ev('({ popup: document.querySelector(".leaflet-popup").textContent, detail: document.getElementById("detail").textContent })');
    assert(dom.popup.includes('国内8例目') && dom.popup.includes('殺処分実績（府県公表）: 未確認') && dom.popup.includes('亜型: 未確認'), 'Popup 8 missing 未確認: ' + dom.popup);
    assert(dom.detail.includes('府県公表未確認') && dom.detail.includes('殺処分実績未確認') && dom.detail.includes('制限区域【未確認】'), 'Detail 8 missing 未確認: ' + dom.detail);
  } finally {
    try { await send('Browser.close'); } catch {}
    ws.close(); ch.kill();
    try { fs.rmSync(prof, { recursive: true, force: true }); } catch {}
  }
})().catch(e => { console.error(e); ch.kill(); try { fs.rmSync(prof, { recursive: true, force: true }); } catch {} process.exit(1); });
"""
    res = subprocess.run(["node", "-e", script, html_path], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, f"Case 8 real DOM check failed:\n{res.stdout}\n{res.stderr}"


def main() -> None:
    orig_manual = os.path.join(ROOT, hm.MANUAL_OVERRIDES_FILE)
    orig_manual_hash = sha256_file(orig_manual)

    with tempfile.TemporaryDirectory(prefix="hpai_e2e_sim_") as tmp:
        for fname in (hm.MANUAL_OVERRIDES_FILE, hm.TEMPLATE_HTML, hm.COORDS_CSV):
            shutil.copy2(os.path.join(ROOT, fname), os.path.join(tmp, fname))

        orig_cwd = os.getcwd()
        os.chdir(tmp)
        try:
            manual_data, _ = hm.load_manual_overrides(hm.MANUAL_OVERRIDES_FILE)
            pdf_v1_bytes = b"%PDF-1.4 mock-v1-2026-12-08"
            pdf_v2_bytes = b"%PDF-1.4 mock-v2-2026-12-11"
            state = {"mode": "v1_with_case8"}

            def fake_fetch_page_links():
                if state["mode"] == "v2_next_pdf":
                    return "https://www.maff.go.jp/j/syouan/douei/tori/attach/pdf/r8_hpai_kokunai-50.pdf", []
                return "https://www.maff.go.jp/j/syouan/douei/tori/attach/pdf/r8_hpai_kokunai-47.pdf", []

            def fake_requests_get(url, *args, **kwargs):
                if url == hm.MAFF_PRESS_INDEX_URL:
                    if state["mode"] == "timeout_press_index":
                        raise requests.Timeout("simulated press index timeout")
                    if state["mode"] == "drop_8_add_9":
                        return FakeResp(url, text=PRESS_INDEX_HTML_DROP_8_ADD_9)
                    return FakeResp(url, text=PRESS_INDEX_HTML_WITH_8)
                if url.endswith("261210.html"):
                    return FakeResp(url, text=CASE8_PRESS_HTML)
                if url.endswith("261211.html"):
                    return FakeResp(url, text=CASE9_PRESS_HTML)
                if url.endswith("r8_hpai_kokunai-50.pdf"):
                    return FakeResp(url, content=pdf_v2_bytes)
                if url.endswith("r8_hpai_kokunai-47.pdf"):
                    return FakeResp(url, content=pdf_v1_bytes)
                raise AssertionError(f"Unexpected URL fetched in test: {url}")

            def fake_extract_as_of(pdf_bytes):
                if pdf_bytes == pdf_v2_bytes:
                    return "2026-12-11T15:00+09:00", "農林水産省 2026年12月11日 15:00時点"
                return "2026-12-08T15:00+09:00", "農林水産省 2026年12月8日 15:00時点"

            def fake_parse_pdf(pdf_bytes, debug=False):
                cases = make_unmerged_pdf_cases_7()
                if pdf_bytes == pdf_v2_bytes:
                    # 次版PDF: 3例目の移動制限区域解除 + 8例目がPDFに収録
                    cases[2]["movement_restriction_lifted"] = "12月19日 0時00分"
                    cases.append({
                        "no": 8, "confirmed_date": "2026-12-10", "prefecture": "岩手県", "municipality": "盛岡市",
                        "address": "岩手県盛岡市", "farm_type": "養鶏場（採卵鶏・ケージ飼い）", "culled": 30000,
                        "epidemic_control_start": "12月10日 8時00分", "epidemic_control_end": None,
                        "epidemic_control_status": "防疫措置中",
                        "export_restriction_lifted": None, "movement_restriction_lifted": None,
                        "source_origin": "progress_pdf", "source_url": "https://www.maff.go.jp/j/press/syouan/douei/261210.html",
                        "lat": None, "lng": None, "coord_basis": "盛岡市役所所在地",
                    })
                return cases

            with (
                mock.patch.object(hm, "fetch_page_links", side_effect=fake_fetch_page_links),
                mock.patch.object(hm.requests, "get", side_effect=fake_requests_get),
                mock.patch.object(hm, "extract_pdf_as_of", side_effect=fake_extract_as_of),
                mock.patch.object(hm, "parse_progress_pdf", side_effect=fake_parse_pdf),
                mock.patch.object(sys, "argv", ["hpai_monitor.py", "--no-sync"]),
            ):
                # 1. 初回 main() 実行（未マージ7件PDF + 個別発表8例目）
                hm.main()
                assert sha256_file(hm.MANUAL_OVERRIDES_FILE) == orig_manual_hash
                with open(hm.OUTPUT_JSON, "r", encoding="utf-8") as f:
                    out1 = json.load(f)
                assert len(out1["cases"]) == 8
                assert_all_manual_fields(out1["cases"], manual_data)
                c8 = next(c for c in out1["cases"] if c["no"] == 8)
                assert c8["verification_status"] == "未確認"
                assert c8["culled_actual"] is None and c8["culled_actual_note"] == "未確認"
                assert c8["subtype"] == "未確認" and c8["restriction_zone_status"] == "未確認"
                assert "個別発表（12/10・国内8例目）まで反映" in out1["meta"]["coverage_note"]
                verify_case8_in_real_dom(os.path.join(tmp, hm.OUTPUT_HTML))
                print("[PASS] Step 1: main() with unmerged PDF + Case 8 press release (all 7 manual cases + Case 8 real DOM '未確認')")

                # 2. 2回目 main() 実行（変動なし＋時刻を進めた状態 -> 全3ファイルの checked_at が同じ新時刻に更新されること）
                t_future = datetime(2026, 12, 10, 9, 5, 0, tzinfo=hm.JST)

                class _FutureDateTime(datetime):
                    @classmethod
                    def now(cls, tz=None):
                        return t_future if tz is not None else t_future.replace(tzinfo=None)

                with mock.patch.object(hm, "datetime", _FutureDateTime):
                    hm.main()
                assert sha256_file(hm.MANUAL_OVERRIDES_FILE) == orig_manual_hash
                with open(hm.OUTPUT_JSON, "r", encoding="utf-8") as f:
                    out2 = json.load(f)
                with open(hm.STATE_FILE, "r", encoding="utf-8") as f:
                    st2 = json.load(f)
                with open(hm.OUTPUT_HTML, "r", encoding="utf-8") as f:
                    html2 = f.read()
                m_meta = re.search(r"/\*\s*META_START\s*\*/\s*const META = (\{[\s\S]*?\});\s*/\*\s*META_END\s*\*/", html2)
                assert m_meta, "META block missing in index.html after 2nd run"
                html_meta2 = json.loads(m_meta.group(1))
                expected_checked = "2026-12-10T09:05+09:00"
                assert out2["meta"]["checked_at"] == expected_checked, f"JSON checked_at not updated: {out2['meta']['checked_at']}"
                assert st2["last_checked"] == expected_checked, f"state last_checked not updated: {st2['last_checked']}"
                assert html_meta2["checked_at"] == expected_checked, f"index.html META.checked_at not updated: {html_meta2['checked_at']}"
                assert len(out2["cases"]) == 8
                assert_all_manual_fields(out2["cases"], manual_data)
                print("[PASS] Step 2: 2nd main() run (no-change) updates checked_at identically in JSON, state & index.html META")

                # 3. 報道発表一覧タイムアウト障害注入 -> 8例目が消えず保持されること
                before_timeout_json = sha256_file(hm.OUTPUT_JSON)
                before_timeout_html = sha256_file(hm.OUTPUT_HTML)
                state["mode"] = "timeout_press_index"
                hm.main()
                assert sha256_file(hm.OUTPUT_JSON) == before_timeout_json, "JSON altered during press index timeout!"
                assert sha256_file(hm.OUTPUT_HTML) == before_timeout_html, "HTML altered during press index timeout!"
                with open(hm.OUTPUT_JSON, "r", encoding="utf-8") as f:
                    out_timeout = json.load(f)
                assert len(out_timeout["cases"]) == 8, "Case 8 disappeared during timeout!"

                # 障害復旧後に再実行して正常動作すること
                state["mode"] = "v1_with_case8"
                hm.main()
                with open(hm.OUTPUT_JSON, "r", encoding="utf-8") as f:
                    out_recover = json.load(f)
                assert len(out_recover["cases"]) == 8
                assert_all_manual_fields(out_recover["cases"], manual_data)
                print("[PASS] Step 3: press index timeout preserves Case 8 and recovers cleanly")

                # 3b. 件数が同じで番号だけ入れ替わる障害（HTTP 200で8例目欠落＋9例目追加）-> 8例目が消えず保持されること
                before_swap_json = sha256_file(hm.OUTPUT_JSON)
                before_swap_html = sha256_file(hm.OUTPUT_HTML)
                state["mode"] = "drop_8_add_9"
                hm.main()
                with open(hm.OUTPUT_JSON, "r", encoding="utf-8") as f:
                    out_swap = json.load(f)
                swap_nos = {c["no"] for c in out_swap["cases"]}
                assert 8 in swap_nos, f"Case 8 disappeared when press index swapped 8->9! got nos={sorted(swap_nos)}"
                assert sha256_file(hm.OUTPUT_JSON) == before_swap_json, "JSON altered when Case 8 was dropped!"
                assert sha256_file(hm.OUTPUT_HTML) == before_swap_html, "HTML altered when Case 8 was dropped!"
                state["mode"] = "v1_with_case8"
                print("[PASS] Step 3b: same-count case-ID swap (drop 8, add 9) preserves Case 8")

                # 4. 次版PDF（12/11 15:00・8事例・3例目の移動制限解除）-> 古い注記が残らず3例目が解除へ遷移
                state["mode"] = "v2_next_pdf"
                hm.main()
                with open(hm.OUTPUT_JSON, "r", encoding="utf-8") as f:
                    out_v2 = json.load(f)
                assert out_v2["meta"]["as_of_label"] == "農林水産省 2026年12月11日 15:00時点"
                assert "12/8" not in out_v2["meta"]["coverage_note"] and "12/9" not in out_v2["meta"]["coverage_note"]
                assert "12/11 15:00・全8事例" in out_v2["meta"]["coverage_note"]
                c3_v2 = next(c for c in out_v2["cases"] if c["no"] == 3)
                assert c3_v2["movement_restriction_lifted"] == "12月19日 0時00分"
                assert c3_v2["restriction_zone_status"] == "解除"
                assert "12月19日 0時00分解除" in c3_v2["restriction_zone_note"]
                assert_all_manual_fields(out_v2["cases"], manual_data)
                print("[PASS] Step 4: next-PDF (12/11) updates coverage_note dynamically & lifts Case 3 restriction zone")

                # 5. 全事例完了時（has_active_cases=False）の早期リターン経路でも3ファイルの checked_at が同一更新されること
                with tempfile.TemporaryDirectory(prefix="hpai_early_refresh_") as tmp2:
                    for fname in (hm.MANUAL_OVERRIDES_FILE, hm.TEMPLATE_HTML, hm.COORDS_CSV):
                        shutil.copy2(os.path.join(ROOT, fname), os.path.join(tmp2, fname))
                    os.chdir(tmp2)
                    try:
                        def _fetch_7_only(url, *a, **kw):
                            if url == hm.MAFF_PRESS_INDEX_URL:
                                return FakeResp(url, text="<html><body></body></html>")
                            if url.endswith("r8_hpai_kokunai-47.pdf"):
                                return FakeResp(url, content=pdf_v1_bytes)
                            raise AssertionError(f"Unexpected URL: {url}")

                        t_early = datetime(2026, 12, 10, 10, 15, 0, tzinfo=hm.JST)

                        class _EarlyDT(datetime):
                            @classmethod
                            def now(cls, tz=None):
                                return t_early if tz is not None else t_early.replace(tzinfo=None)

                        with (
                            mock.patch.object(hm, "fetch_page_links", return_value=("https://www.maff.go.jp/j/syouan/douei/tori/attach/pdf/r8_hpai_kokunai-47.pdf", [])),
                            mock.patch.object(hm.requests, "get", side_effect=_fetch_7_only),
                        ):
                            hm.main()
                            with mock.patch.object(hm, "datetime", _EarlyDT):
                                hm.main()
                        with open(hm.OUTPUT_JSON, "r", encoding="utf-8") as f:
                            out_e = json.load(f)
                        with open(hm.STATE_FILE, "r", encoding="utf-8") as f:
                            st_e = json.load(f)
                        with open(hm.OUTPUT_HTML, "r", encoding="utf-8") as f:
                            html_e = f.read()
                        me = re.search(r"/\*\s*META_START\s*\*/\s*const META = (\{[\s\S]*?\});\s*/\*\s*META_END\s*\*/", html_e)
                        assert me, "META block missing in early-return index.html"
                        exp_e = "2026-12-10T10:15+09:00"
                        assert out_e["meta"]["checked_at"] == exp_e
                        assert st_e["last_checked"] == exp_e
                        assert json.loads(me.group(1))["checked_at"] == exp_e
                        print("[PASS] Step 5: early-return no-change run (all completed) updates checked_at identically in JSON, state & index.html META")
                    finally:
                        os.chdir(tmp)

        finally:
            os.chdir(orig_cwd)

    assert sha256_file(orig_manual) == orig_manual_hash
    print("[ALL PASS] verify-new-case.py completed")


if __name__ == "__main__":
    main()
