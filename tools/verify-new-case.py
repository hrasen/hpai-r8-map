"""新規事例（manual_overrides.json に未登録）が自動取得された際の挙動を一時コピーで検証する。

確認項目:
1. manual_overrides.json が一切書き換わらない（SHA-256 不変）。
2. 既存1〜7例目の人の確認値（殺処分実績・速報値・告示・亜型・注記）が保持される。
3. 自動追加された仮想8例目の府県公表値（殺処分実績・殺処分日時・制限区域・亜型）が「未確認」となる。
4. 生成HTMLに仮想8例目が埋め込まれ、画面表示ロジックでも「未確認」と表示される。
"""
import hashlib
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import hpai_monitor as hm  # noqa: E402


def sha256_file(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def main() -> None:
    orig_manual = os.path.join(ROOT, hm.MANUAL_OVERRIDES_FILE)
    orig_manual_hash = sha256_file(orig_manual)

    with tempfile.TemporaryDirectory(prefix="hpai_sim_case8_") as tmp:
        # 必要ファイルを一時コピー
        for fname in (hm.MANUAL_OVERRIDES_FILE, hm.TEMPLATE_HTML, hm.COORDS_CSV, hm.OUTPUT_JSON):
            shutil.copy2(os.path.join(ROOT, fname), os.path.join(tmp, fname))

        tmp_manual = os.path.join(tmp, hm.MANUAL_OVERRIDES_FILE)
        tmp_template = os.path.join(tmp, hm.TEMPLATE_HTML)
        tmp_coords = os.path.join(tmp, hm.COORDS_CSV)
        tmp_html = os.path.join(tmp, "index.html")

        with open(os.path.join(tmp, hm.OUTPUT_JSON), "r", encoding="utf-8") as f:
            current = json.load(f)

        # 既存7事例 + 仮想の自動取得8例目（岩手県盛岡市・防疫措置中）を模擬
        auto_cases = list(current["cases"])
        auto_cases.append(
            {
                "no": 8,
                "confirmed_date": "2026-12-10",
                "prefecture": "岩手県",
                "municipality": "盛岡市",
                "address": "岩手県盛岡市",
                "farm_type": "養鶏場（採卵鶏・ケージ飼い）",
                "culled": 30000,
                "epidemic_control_start": "12月10日 8時00分",
                "epidemic_control_end": None,
                "epidemic_control_status": "防疫措置中",
                "export_restriction_lifted": None,
                "movement_restriction_lifted": None,
                "source_origin": "press_release",
                "source_url": "https://www.maff.go.jp/j/press/syouan/douei/261210.html",
                "lat": None,
                "lng": None,
                "coord_basis": "盛岡市役所所在地",
            }
        )

        coords_map = hm.load_municipality_coords(tmp_coords)
        hm.attach_coordinates(auto_cases, coords_map)
        manual_data, _ = hm.load_manual_overrides(tmp_manual)
        merged = hm.apply_manual_overrides(auto_cases, manual_data)

        # 1. manual_overrides.json が書き換わっていないこと
        assert sha256_file(tmp_manual) == orig_manual_hash, "tmp manual_overrides.json was modified!"
        assert sha256_file(orig_manual) == orig_manual_hash, "original manual_overrides.json was modified!"

        # 2. 既存1〜7例目の人の確認値が保持されていること
        assert len(merged) == 8
        c2 = next(c for c in merged if c["no"] == 2)
        c5 = next(c for c in merged if c["no"] == 5)
        c7 = next(c for c in merged if c["no"] == 7)
        assert c2["culled_actual"] == 41520 and c2["culled_actual_note"] == "速報値"
        assert c5["culled_actual"] == 62976 and c5["related_facility"]["flock"] == 20000
        assert c7["culled_actual"] is None and "未公表" in (c7["culled_actual_note"] or "")

        # 3. 仮想8例目が「未確認」として扱われること
        c8 = next(c for c in merged if c["no"] == 8)
        assert c8["verification_status"] == "未確認"
        assert c8["culled_actual"] is None
        assert c8["culled_actual_status"] == "未確認"
        assert c8["culled_actual_note"] == "未確認"
        assert c8["culled_actual_source"] is None
        assert c8["culling_start"] is None and c8["culling_end"] is None
        assert c8["subtype"] == "未確認"
        assert c8["restriction_zone_status"] == "未確認"
        assert "未確認" in c8["restriction_zone_note"]
        assert c8["lat"] is not None and c8["lng"] is not None

        # 4. 差分サマリーに東北優先アラートが出ること
        changes, has_priority = hm.summarize_changes(current["cases"], merged)
        assert has_priority is True
        assert any("国内8例目" in ch and "未確認" in ch for ch in changes)

        # 5. HTML生成で仮想8例目の「未確認」と個別発表反映注記が埋め込まれること
        meta = hm.build_meta(
            as_of=current["meta"]["as_of"],
            as_of_label=current["meta"]["as_of_label"],
            checked_at="2026-12-10T09:00+09:00",
            pdf_cases=current["cases"],
            all_cases=merged,
            pdf_url=current["source_pdf"],
            manual_data=manual_data,
        )
        assert "個別発表（12/10・国内8例目）まで反映" in meta["coverage_note"]
        hm.build_standalone_html(
            {"meta": meta, "cases": merged},
            template_path=tmp_template,
            output_path=tmp_html,
            sync_gdrive=False,
        )
        with open(tmp_html, "r", encoding="utf-8") as f:
            rendered = f.read()
        assert '"verification_status": "未確認"' in rendered
        assert '"culled_actual_note": "未確認"' in rendered
        assert "岩手県盛岡市" in rendered

    print("[ALL PASS] verify-new-case.py: auto-ingested Case 8 renders as '未確認', manual_overrides.json untouched, priority alert triggered")


if __name__ == "__main__":
    main()
