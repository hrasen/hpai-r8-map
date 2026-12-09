# 高病原性鳥インフルエンザ 国内発生マップ（家きん・GitHub版）統合・更新レポート

作成日: 2026-12-09  
対象リポジトリ: `hrasen/hpai-r8-map`（https://hrasen.github.io/hpai-r8-map/ ）  
データ時点: 農林水産省 2026年12月8日 15:00時点（`r8_hpai_kokunai-47.pdf`）＋ 2026年12月7日〜9日の農水省個別発表  
最終確認日時: `hpai_r8_data.json` の `meta.checked_at` および `index.html` 埋め込み `META.checked_at` を正とする

---

## 1. 変更の概要（chibi 版への統合）

オーナー決定（2026-12-09）に基づき、家きんの鳥インフル地図を GitHub 版（`hrasen/hpai-r8-map`）へ一本化し、画面・データ項目・表示品質を chibi 版（`bird-flu-2026`）に揃えたうえで、毎時の自動取得を壊さずに最新化しました。

### 主な変更点
1. **画面テンプレートを chibi 版ベースへ刷新（`map_template.html` → `index.html`）**
   - Leaflet 1.9.4 ＋ 国土地理院 淡色地図タイル（`https://cyberjapandata.gsi.go.jp/xyz/pale/{z}/{x}/{y}.png`）および VMAP0 クレジット帯・フッター表記を引き継ぎ。
   - 埋め込み形式を `/* DATA_START */ ... /* DATA_END */` と `/* META_START */ ... /* META_END */` に統一し、`hpai_r8_data.json`（`cases` / `meta`）と完全一致。
   - iPhone（320px / 390px 縦横）・iPad（縦横）・デスクトップ対応、44px タップ領域、safe-area、ポップアップ動的 `maxHeight` を継承。
   - 同一市内の重なり地点（豊橋市 3・4例目）の座標オフセット（旧版の `+0.015` 度ずらし）を廃止し、chibi 版と同じ候補ポップアップ（pick-list）＋ WebKit フォーカススクロール抑止・`doubleClickZoom` 状態制御を引き継ぎ。
   - 5例目の関連施設（新潟県新発田市・約2万羽）を独立レコード（旧版の `5-関連`・計8件）から `related_facility` フィールドへ統合し、事例数を農水省全国集計どおり **7事例（殺処分対象 計464,700羽）** に一致させたうえで、地図上に白枠オレンジ円＋引出線＋`5関連 2万羽` ラベルで区別表示。

2. **データ項目の厳格な分離（`hpai_r8_data.json` / `manual_overrides.json` / `hpai_monitor.py`）**
   - **殺処分対象（農水省概数）** `culled` と **殺処分実績（府県公表）** `culled_actual`（＋ `culled_actual_status`: 確定値／速報値／区分記載なし／未公表／未確認、`culled_actual_note`、`culled_actual_source`）を分離。
   - **防疫措置（農水省全国集計）** `epidemic_control_start` / `epidemic_control_end` / `epidemic_control_status` と **殺処分（府県公表）** `culling_start` / `culling_end` を別項目として分離（旧版で農水省の防疫措置開始・完了を `culling_start/end` としていた誤りを修正）。
   - **制限区域**を `restriction_zone_status`（`方針` / `設定` / `解除` / `未確認`）・`restriction_zone_note`・`restriction_zone_source` で保持し、農水省初報の「方針」と県告示による「設定」・解除を区別。
   - **自動取得と人の確認値の分離**: 府県公表から人が確認して入れる値（殺処分実績・速報値/確定値・殺処分日時・制限区域告示・亜型・詳細座標・注記）を `manual_overrides.json` に分離。`hpai_monitor.py` は読み取り専用でマージし、上書きも削除もしない。`manual_overrides.json` に未登録の新規事例が自動取得された場合は、府県公表項目を「未確認」と表示する。

3. **最新化（12/8 15:00 `-47.pdf` ＋ 12/7〜12/9 個別発表）**
   - 5例目（新潟県阿賀町）と関連施設（新発田市）の防疫措置完了 `12月5日 16時00分` を反映。
   - 7例目（宮崎県都城市）の防疫措置完了 `12月6日 7時00分`（宮崎県第4報・農水省全国集計）、殺処分完了 `12月5日 23時00分`（宮崎県第3報・第4報。飼養約5.3万羽の殺処分完了を記載）を反映。正確な殺処分実績羽数は宮崎県公表で確認できないため、旧版の誤った `53,000` を削除して `null`（`正確な実績羽数は未公表`）に修正。
   - 12/7〜12/9 の農水省個別発表を一次出典で確認のうえ反映:
     - 4例目（愛知県豊橋市）: 12/7 患畜確定・**H5N9** 確定
     - 5例目（新潟県阿賀町）: 12/7 患畜確定・**H5N9** 確定
     - 6例目（埼玉県杉戸町）: 12/8 患畜確定・**H5N1** 確定
     - 1例目（京都府亀岡市）・2例目（千葉県旭市）: 12/9 0:00 移動制限区域解除

### chibi 版から変えた点・できなかった点
- **変えた点**:
  - ヘッダーの3つ目のバッジ（反映範囲注記）を固定文言から `META.coverage_note` による動的表示に変更（進捗PDF未反映の新規個別発表が入った場合も自動切替）。
  - 詳細欄（`#detail`）に `防疫措置`（農水省全国集計）、`殺処分`（府県公表）、`制限区域`（方針／設定／解除）を独立した `<dt>/<dd>` 項目として明示。ポップアップにも `防疫措置（農水省）` と `殺処分（府県公表）` を簡潔に表示。
  - `hpai_monitor.py` に `--no-sync` オプションを追加し、ローカル検証時に Google Drive（`G:\`）や GitHub への自動同期を抑止できるようにした（通常の定期実行挙動・Gmail 通知・デスクトップ通知は維持）。
- **できなかった点・対象外**:
  - iPhone / iPad 実機の Safari での表示検証は未実施（ヘッドレス Chrome の 320×700〜1280×800 で検証）。
  - claude.ai 用のオフライン単体版（`artifact.html`・GeoJSON 埋め込み版）の生成は GitHub Pages 公開対象外のため移植していない。
  - `.github/workflows/update-hpai.yml` の Pages 公開方式は指示に従い変更せず、下記の提案として記載。

---

## 2. 収録データ一覧（7事例・殺処分対象 計464,700羽）

| # | 確認日 | 所在地 | 飼養状況 | 殺処分対象（農水省概数） | 殺処分実績（府県公表） | 防疫措置（農水省） | 殺処分（府県公表） | 制限区域 | 亜型 |
|---|--------|--------|----------|--------------------------|------------------------|--------------------|--------------------|----------|------|
| 1 | 2026-11-12 | 京都府亀岡市 | 養鶏場（採卵鶏・ケージ飼い） | 約20万羽（200,000） | 184,528羽（確定値） | 11/12 8:30〜11/17 7:45完了 | 終了 11/16 13:00（開始未公表） | 【解除】搬出 11/28 9:00、移動 12/9 0:00 | H5N9 |
| 2 | 2026-11-13 | 千葉県旭市 | 養鶏場（採卵鶏・ケージ飼い） | 約4万羽（40,000） | 41,520羽（速報値） | 11/13 8:00〜11/17 10:00完了 | 終了 11/14 20:00（開始未公表） | 【解除】搬出 11/28 12:00、移動 12/9 0:00 | H5N9 |
| 3 | 2026-11-23 | 愛知県豊橋市 | 養鶏場（採卵鶏・ケージ飼い） | 約8万羽（80,000） | 82,266羽（殺処分終了時の公表値・区分記載なし） | 11/23 8:00〜11/27 21:30完了 | 11/23 8:00〜11/26 4:00 | 【設定】移動・搬出制限設定（未解除） | H5N9 |
| 4 | 2026-11-30 | 愛知県豊橋市 | あひる（あいがも）・平飼い | 約3,700羽（3,700） | 3,605羽（確定値） | 11/30 8:00〜12/1 18:30完了 | 11/30 8:00〜11/30 19:30（殺処分終了資料） | 【設定】移動・搬出制限設定（未解除） | H5N9 |
| 5 | 2026-12-01 | 新潟県阿賀町（関連: 新発田市） | 養鶏場（肉用鶏・平飼い） | 計約7万羽（70,000＝農場約5万＋関連施設約2万） | 62,976羽（速報値＝農場44,274＋関連18,702） | 12/1 8:00〜12/5 16:00完了（関連施設も同日時完了） | 終了 12/2 23:10（関連施設 12/1 19:30、開始未公表） | 【設定】新潟県告示第918号で12/1設定（初報では方針） | H5N9 |
| 6 | 2026-12-01 | 埼玉県杉戸町 | 養鶏場（採卵鶏・ケージ飼い） | 約1.8万羽（18,000） | 17,504羽（速報・確定区分記載なし） | 12/1 8:30〜12/3 18:30完了 | 12/1 10:00〜12/2 10:00 | 【設定】埼玉県告示第799号で12/1設定（初報では方針） | H5N1 |
| 7 | 2026-12-05 | 宮崎県都城市 | 養鶏場（肉用鶏・平飼い） | 約5.3万羽（53,000） | **正確な実績羽数は未公表** | 12/5 7:00〜12/6 7:00完了 | 終了 12/5 23:00（宮崎県第3報・第4報、開始未公表） | 【設定】12/5農水省初報で方針、県防疫対策本部資料により12/5 7:00設定（告示） | **H5（NA亜型は確認できず）** |

### 確かめられなかった値（推測せず未公表・未確認とした項目）
- **7例目（宮崎県都城市）の正確な殺処分実績羽数**: 宮崎県第3報・第4報には「飼養羽数 約5.3万羽」の殺処分完了のみ記載され、正確な実績羽数の公表がないため `null`（表示: `正確な実績羽数は未公表`）。
- **7例目のNA亜型**: 宮崎県第2報・県防疫対策本部資料で H5 亜型を確認済みだが、NA 亜型は確認できず `H5（NA亜型は確認できず）`。
- **3例目（愛知県豊橋市）の82,266羽の区分**: 愛知県殺処分終了資料（`638362.pdf`）に「確定値」の記載がないため `殺処分終了時の公表値（区分記載なし）` として保持。
- **1・2・5・7例目の殺処分開始時刻**: 農水省の「防疫措置開始」とは区別し、府県公表で殺処分開始時刻が明記されていないものは `culling_start: null`（詳細欄には終了時刻と裏付け資料リンクを記載）。
- **2例目（千葉県）・5例目（新潟県）の確定実績**: 確定値の公表が確認できていないため `速報値` バッジを維持。
- **6例目（埼玉県）の速報・確定区分**: 埼玉県公表ページに区分記載がないため `区分記載なし` として保持。

---

## 3. 出典

### 農林水産省
- 国内発生状況ポータル: https://www.maff.go.jp/j/syouan/douei/tori/r8_hpai_kokunai.html
- 全国集計・防疫措置進捗PDF（令和8年12月8日15時現在）: https://www.maff.go.jp/j/syouan/douei/tori/attach/pdf/r8_hpai_kokunai-47.pdf
- 個別初報（疑似患畜確認）:
  - 1例目（京都府）: https://www.maff.go.jp/j/press/syouan/douei/261111.html
  - 2例目（千葉県）: https://www.maff.go.jp/j/press/syouan/douei/261113.html
  - 3例目（愛知県）: https://www.maff.go.jp/j/press/syouan/douei/261123.html
  - 4例目（愛知県）: https://www.maff.go.jp/j/press/syouan/douei/261130.html
  - 5例目（新潟県）: https://www.maff.go.jp/j/press/syouan/douei/261201_1.html
  - 6例目（埼玉県）: https://www.maff.go.jp/j/press/syouan/douei/261201.html
  - 7例目（宮崎県）: https://www.maff.go.jp/j/press/syouan/douei/261205.html
- 遺伝子解析・患畜及びNA亜型確定:
  - 1例目（H5N9）: https://www.maff.go.jp/j/press/syouan/douei/261118.html
  - 2例目（H5N9）: https://www.maff.go.jp/j/press/syouan/douei/261118_1.html
  - 3例目（H5N9）: https://www.maff.go.jp/j/press/syouan/douei/261127.html
  - 4例目（H5N9、12/7）: https://www.maff.go.jp/j/press/syouan/douei/261207_1.html
  - 5例目（H5N9、12/7）: https://www.maff.go.jp/j/press/syouan/douei/261207.html
  - 6例目（H5N1、12/8）: https://www.maff.go.jp/j/press/syouan/douei/261208.html
- 移動制限区域解除（12/9）:
  - 1例目（京都府亀岡市）: https://www.maff.go.jp/j/press/syouan/douei/261209_1.html
  - 2例目（千葉県旭市）: https://www.maff.go.jp/j/press/syouan/douei/261209.html

### 府県公表・告示
- 京都府（1例目 殺処分終了 184,528羽）: https://www.pref.kyoto.jp/press/documents/2026111607.pdf
- 千葉県（2例目 殺処分終了 41,520羽・速報値）: https://www.pref.chiba.lg.jp/chikusan/toriinfluenza/r8hassei/261114-2.html
- 愛知県（3例目 殺処分終了 82,266羽）: https://www.pref.aichi.jp/uploaded/attachment/638362.pdf
- 愛知県（3例目 防疫措置完了）: https://www.pref.aichi.jp/uploaded/attachment/638363.pdf
- 愛知県（4例目 殺処分終了資料 11/30 8:00〜19:30）: https://www.pref.aichi.jp/uploaded/attachment/638473.pdf
- 愛知県（4例目 防疫措置完了・確定値 3,605羽）: https://www.pref.aichi.jp/uploaded/attachment/638635.pdf
- 新潟県（5例目 第3報・殺処分終了 62,976羽・速報値）: https://www.pref.niigata.lg.jp/site/chikusan/20261202-1hpai-count.html
- 新潟県（5例目 第4報・防疫措置完了 12/5 16:00）: https://www.pref.niigata.lg.jp/site/chikusan/261205-hpai.html
- 新潟県告示第918号（5例目 制限区域設定）: https://kenpo.pref.niigata.lg.jp/bn/R08_12/1201_g1/g1_20261201i34985.pdf
- 埼玉県（6例目 殺処分完了 17,504羽）: https://www.pref.saitama.lg.jp/a0908/news/page/news2026120201.html
- 埼玉県告示第799号（6例目 制限区域設定）: https://www.pref.saitama.lg.jp/kenpou/bn/R08_12/1201_g44/item/28581/g44_20261201i28581.pdf
- 宮崎県（7例目 第2報・H5亜型）: https://www.pref.miyazaki.lg.jp/documents/114747/114747_20261204232215-1.pdf
- 宮崎県（7例目 防疫対策本部資料・H5亜型・12/5 7:00 移動・搬出制限区域設定告示）: https://www.pref.miyazaki.lg.jp/documents/114747/114747_20261205205621-1.pdf#page=2
- 宮崎県（7例目 第3報・12/5 23:00 殺処分完了）: https://www.pref.miyazaki.lg.jp/documents/114747/114747_20261205230933-1.pdf
- 宮崎県（7例目 第4報・防疫措置完了 12/6 7:00・正確な実績羽数は未公表）: https://www.pref.miyazaki.lg.jp/shigoto/chikusangyo/densenbyo/influenza/r8/20261204203454.html

---

## 4. 自動更新と GitHub Pages 公開方式の調査結果・改善提案

### 調査結果
1. `gh api repos/hrasen/hpai-r8-map/pages` の確認結果:
   - `build_type: "legacy"`, `source: { "branch": "main", "path": "/" }`（branch 公開）。
2. `git log` のコミット元分析:
   - **`Auto-update HPAI R8 data (YYYY-MM-DD HH:MM:SS JST)`（author: `hrasen`）**: ローカル Windows 環境（タスクスケジューラ等）で実行された `hpai_monitor.py` 内の `publish_to_github_pages()` が、`gh api`（個人トークン）で `main` ブランチへ直接コミットを作成している。個人トークンによる push のため、legacy branch 公開でも GitHub Pages の再ビルドが走る。直近の 12/6〜12/8 の更新はすべてこちら。
   - **`Update HPAI R8 data (YYYY-MM-DD HH:MM JST)`（author: `github-actions[bot]`）**: `.github/workflows/update-hpai.yml`（毎時15分）が `GITHUB_TOKEN` で push している（直近は `5799a0b` 2026-12-05 02:54 JST）。**GitHub Pages が legacy branch 公開のままでは、`GITHUB_TOKEN` による push で Pages の再ビルドが自動起動しない**仕様のため、ローカル PC が停止していると Actions が `main` を更新しても公開ページが古いままになる恐れがある。

### 提案（今回は未変更）
野鳥版（`hpai-r8-wildbird-map/.github/workflows/update-hpai.yml`）と同様に、GitHub Pages の Build and deployment 設定を **GitHub Actions** に切り替え、`.github/workflows/update-hpai.yml` へ以下を追加することを推奨します:
- `permissions` に `pages: write` と `id-token: write` を追加
- `concurrency: { group: "pages", cancel-in-progress: false }` を追加
- `actions/configure-pages@v5` → `_site/` に `index.html`・`hpai_r8_data.json`・`.nojekyll` を配置 → `actions/upload-pages-artifact@v3` → `deploy` ジョブで `actions/deploy-pages@v4` を実行

これにより、ローカル PC 稼働の有無にかかわらず、毎時の GitHub Actions 実行だけで確実に GitHub Pages が最新化されます。

---

## 5. 検証コマンドと結果

1. **`hpai_monitor.py` 2回連続実行（冪等性・最終確認時刻更新・人の確認値保護の確認）**
   - コマンド: `HPAI_GDRIVE_HTML_PATH="" HPAI_GITHUB_REPO="" .\.venv\Scripts\python.exe hpai_monitor.py --no-sync` を2回実行
   - 結果:
     - 1回目: `manual_overrides.json` を読み取り専用でマージし、`hpai_r8_data.json`（7件）・`index.html`・`hpai_state.json` を正常出力。
     - 2回目: `進捗PDF・個別発表・手動確認データに変動はありません。最終確認日時のみ更新しました。` で終了。`manual_overrides.json` の変更・消失なし。

2. **未マージ入力からの E2E 新規事例・再実行・取得障害・次版PDF検証**
   - コマンド: `.\.venv\Scripts\python.exe tools\verify-new-case.py`
   - 結果: `[ALL PASS]`
     - Step 1: 未マージ7件PDF＋仮想8例目（岩手県盛岡市）個別発表から通常の `hpai_monitor.main()` を実行し、全7事例の全手動確認項目の一致、`manual_overrides.json` SHA-256 不変、およびヘッドレス Chrome 実 DOM（一覧・ポップアップ・詳細欄）での8例目「未確認」表示を確認。
     - Step 2: 2回目 `main()` で全8事例・全手動値保持と `checked_at` 更新を確認。
     - Step 3: 報道発表一覧タイムアウト注入時に8例目が消えず JSON/HTML が不変のまま保持され、復旧後に正常継続することを確認。
     - Step 3b: 件数が同じで番号だけ入れ替わる障害（HTTP 200で8例目欠落＋9例目追加）でも、事例番号集合の比較により8例目が消えず JSON/HTML が保持されることを確認（件数比較のみへ戻すと exit 1 で失敗することも一時コピーで確認）。
     - Step 4: 次版PDF（12/11 15:00・8事例・3例目移動制限解除）で古い `12/8` / `12/9` 注記が残らず、3例目が `restriction_zone_status: "解除"` へ自動遷移することを確認。

3. **表示・一次資料期待値・埋め込み一致・レスポンシブ・候補ポップアップ・WebKit実タップ検証**
   - コマンド: `node tools\verify-map.js`（内部で `tools\verify-webkit.mjs` も実行）
   - 結果: `[ALL PASS]`
     - Part 1（次版共通の回帰検査）: `index.html` 埋め込み `DATA` / `META` と `hpai_r8_data.json` の完全一致、構造整合（`movement_restriction_lifted` と `restriction_zone_status: "解除"` の一致等）。
     - Part 2（12/8版 一次資料スナップショット `tools/expected-2026-12-08.json`）: 全7事例の数・時刻・区分・亜型・全出典URLの完全一致。
     - Part 3–4（Chrome 6ビューポート `320×700`〜`1280×800`）: 全国範囲収容、横はみ出しなし、地理院タイル読込、44px操作領域、全7事例ポップアップ・詳細欄のテキストおよび全リンク `href` 一致、`META.checked_at` フォーマット済み表示、候補ポップアップ51項目（3・4例目両候補選択、カード外ドラッグ、表示中 `orientationchange`、連続タップ、`doubleClickZoom` 状態制御）、JS例外0件。
     - Part 5（WebKit 実タップ `tools/verify-webkit.mjs`）: 5画面（`320×700`, `390×844`, `844×390`, `820×1180`, `1180×820`）で豊橋の実タップ→3・4両候補選択→`scrollX/Y=0` 維持、5 PASS / 0 FAIL。

4. **誤値注入（ネガティブテスト）と復元合格の確認（一時コピー）**
   - 4例目を `H5N1`・`999,999羽`・遺伝子解析リンクを農水省トップへ改変 → `verify-map.js` が終了コード `1` で失敗、復元後に終了コード `0` で合格。
   - 1例目の `culled_actual` を欠落させる変異 → `verify-new-case.py` が終了コード `1`（`AssertionError: Case 1.culled_actual mismatch: None != 184528`）で失敗、復元後に終了コード `0` で合格。
   - 報道発表一覧タイムアウト注入 → `verify-new-case.py` Step 3 で8例目保持・復旧を確認済み。
