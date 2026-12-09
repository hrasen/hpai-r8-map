import argparse
import base64
import csv
import hashlib
import io
import json
import logging
import os
import re
import shutil
import smtplib
import subprocess
import unicodedata
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from logging.handlers import TimedRotatingFileHandler
from urllib.parse import urljoin

import pdfplumber
import requests
from bs4 import BeautifulSoup

try:
    from winotify import Notification, audio

    HAS_WINOTIFY = True
except ImportError:
    HAS_WINOTIFY = False

# ==========================================
# 基本設定
# ==========================================
JST = timezone(timedelta(hours=9))
BASE_URL = "https://www.maff.go.jp/j/syouan/douei/tori/r8_hpai_kokunai.html"
MAFF_PRESS_INDEX_URL = "https://www.maff.go.jp/j/press/index.html"
STATE_FILE = "hpai_state.json"
MANUAL_OVERRIDES_FILE = "manual_overrides.json"
OUTPUT_JSON = "hpai_r8_data.json"
COORDS_CSV = "municipalities_coords.csv"
TEMPLATE_HTML = "map_template.html"
OUTPUT_HTML = "index.html"

# Google Drive同期フォルダ内の出力先（Windows環境のみ有効。不要なら空文字）
GDRIVE_HTML_PATH = (
    os.getenv("HPAI_GDRIVE_HTML_PATH", r"G:\マイドライブ\HPAI_Map\index.html")
    if os.name == "nt"
    else ""
)
# GitHub Pages自動同期先リポジトリ（ローカル実行時のみ gh CLI 経由で即反映。GitHub Actions上では自動スキップ）
GITHUB_PAGES_REPO = (
    ""
    if os.getenv("GITHUB_ACTIONS") == "true"
    else os.getenv("HPAI_GITHUB_REPO", "hrasen/hpai-r8-map")
)
LOG_FILE = "hpai_monitor.log"
LOG_BACKUP_DAYS = 30
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; HPAI-Monitor/3.1)"}
DASH_CHARS = {"ー", "―", "—", "−", "-", "─", "ｰ"}

# 優先アラート対象（東北6県）
PRIORITY_PREFS = {"岩手県", "青森県", "秋田県", "宮城県", "山形県", "福島県"}

# 農林水産省 報道発表URL（既知事例の直リンク・新規事例は press/index.html から自動取得）
KNOWN_MAFF_PRESS_URLS: dict[str, str] = {
    "1": "https://www.maff.go.jp/j/press/syouan/douei/261111.html",
    "2": "https://www.maff.go.jp/j/press/syouan/douei/261113.html",
    "3": "https://www.maff.go.jp/j/press/syouan/douei/261123.html",
    "4": "https://www.maff.go.jp/j/press/syouan/douei/261130.html",
    "5": "https://www.maff.go.jp/j/press/syouan/douei/261201_1.html",
    "6": "https://www.maff.go.jp/j/press/syouan/douei/261201.html",
    "7": "https://www.maff.go.jp/j/press/syouan/douei/261205.html",
}

# 通知設定（Gmail認証情報は環境変数またはバッチファイルで設定）
ENABLE_DESKTOP_NOTIFY = True
ENABLE_GMAIL_NOTIFY = True
GMAIL_USER = os.getenv("HPAI_GMAIL_USER", "")
GMAIL_APP_PASS = os.getenv("HPAI_GMAIL_APP_PASS", "")
GMAIL_TO = os.getenv("HPAI_GMAIL_TO", GMAIL_USER)


# ==========================================
# ロガー初期化（日付自動ローテーション）
# ==========================================
def setup_logger() -> logging.Logger:
    logger = logging.getLogger("hpai_monitor")
    logger.setLevel(logging.INFO)
    if logger.handlers:
        return logger

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = TimedRotatingFileHandler(
        filename=LOG_FILE,
        when="midnight",
        interval=1,
        backupCount=LOG_BACKUP_DAYS,
        encoding="utf-8",
    )
    file_handler.suffix = "%Y-%m-%d"
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

    return logger


logger = setup_logger()


# ==========================================
# テキスト正規化・数値・日付抽出ユーティリティ
# ==========================================
def normalize_text(text: str | None) -> str:
    """全角英数・スペース・改行を正規化して整形する"""
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", text)
    return re.sub(r"\s+", " ", text).strip()


def is_empty_or_dash(value: str) -> bool:
    return not value or value in DASH_CHARS


def parse_bird_count(text: str) -> int | None:
    """『約20万羽』『約1.5万羽』『3,500羽』などを整数に変換する"""
    if not text:
        return None
    text = normalize_text(text).replace(",", "")
    m_man = re.search(r"(\d+(?:\.\d+)?)\s*万\s*羽", text)
    if m_man:
        return int(round(float(m_man.group(1)) * 10000))
    m_num = re.search(r"(\d+)\s*羽", text)
    if m_num:
        return int(m_num.group(1))
    return None


def parse_location(raw_location: str) -> tuple[str, str]:
    """『京都府1 養鶏場 (京都府亀岡市)』などから都道府県・市町村を抽出する"""
    match = re.search(
        r"\((東京都|北海道|(?:京都|大阪)府|.+?県)(.+?[市区町村])\)", raw_location
    )
    if match:
        return match.group(1), match.group(2)
    return "", raw_location


def reiwa_to_iso_date(date_str: str) -> str:
    """『令和8年 11月12日』を '2026-11-12' に変換する"""
    s = normalize_text(date_str)
    m = re.search(r"令和\s*(\d+)\s*年\s*(\d+)\s*月\s*(\d+)\s*日", s)
    if m:
        year = 2018 + int(m.group(1))
        month = int(m.group(2))
        day = int(m.group(3))
        return f"{year:04d}-{month:02d}-{day:02d}"
    m2 = re.search(r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})", s)
    if m2:
        return f"{int(m2.group(1)):04d}-{int(m2.group(2)):02d}-{int(m2.group(3)):02d}"
    return s


def parse_farm_type(birds_info: str, location_raw: str) -> str:
    """『約20万羽 (採卵鶏・ケージ飼い)』等から飼養状況ラベルを生成する"""
    s = normalize_text(birds_info)
    m = re.search(r"\((.+)\)", s)
    detail = m.group(1).strip() if m else ""
    if detail:
        if any(k in detail for k in ("あひる", "うずら", "きじ", "だちょう", "エミュー")):
            return detail.replace("(", "（").replace(")", "）")
        return f"養鶏場（{detail.replace('(', '（').replace(')', '）')}）"
    if "養鶏場" in location_raw:
        return "養鶏場"
    return "家きん農場"


def format_wan_short(n: int | None) -> str:
    """50000 -> '約5万羽', 3700 -> '約3,700羽', 53000 -> '約5.3万羽'"""
    if n is None:
        return "羽数未公表"
    if n >= 10000:
        wan = n / 10000
        if wan.is_integer():
            return f"約{int(wan)}万羽"
        return f"約{wan:g}万羽"
    return f"約{n:,}羽"


def extract_pdf_as_of(pdf_bytes: bytes) -> tuple[str | None, str | None]:
    """進捗PDF本文から基準時（例: 令和8年12月8日15時現在）を抽出する"""
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        full_text = "\n".join(normalize_text(p.extract_text()) for p in pdf.pages)
    m = re.search(
        r"令和\s*(\d+)\s*年\s*(\d+)\s*月\s*(\d+)\s*日\s*(\d+)\s*時(?:\s*(\d+)\s*分)?\s*現在",
        full_text,
    )
    if not m:
        return None, None
    year = 2018 + int(m.group(1))
    month = int(m.group(2))
    day = int(m.group(3))
    hour = int(m.group(4))
    minute = int(m.group(5)) if m.group(5) else 0
    as_of = f"{year:04d}-{month:02d}-{day:02d}T{hour:02d}:{minute:02d}+09:00"
    as_of_label = f"農林水産省 {year}年{month}月{day}日 {hour}:{minute:02d}時点"
    return as_of, as_of_label


# ==========================================
# 農水省ページ取得・PDF解析
# ==========================================
def fetch_page_links() -> tuple[str | None, list[dict]]:
    """農水省ページから進捗PDFのURLと、個別プレスリリースPDFの一覧を取得する"""
    resp = requests.get(BASE_URL, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    resp.encoding = resp.apparent_encoding
    soup = BeautifulSoup(resp.text, "html.parser")

    progress_pdf_url = None
    fallback_pdf_url = None
    press_links = []

    for a_tag in soup.find_all("a", href=True):
        link_text = normalize_text(a_tag.get_text())
        href = a_tag["href"]
        if not href.lower().endswith(".pdf"):
            continue
        full_url = urljoin(BASE_URL, href)

        if "防疫措置の進捗状況" in link_text:
            progress_pdf_url = full_url
        elif (
            fallback_pdf_url is None
            and "鳥インフルエンザの発生状況" in link_text
            and "野鳥" not in link_text
        ):
            fallback_pdf_url = full_url
        elif "野鳥" not in link_text and any(
            k in link_text for k in ["疑似患畜", "確認", "発生", "防疫措置"]
        ):
            press_links.append({"text": link_text, "url": full_url})

    return progress_pdf_url or fallback_pdf_url, press_links


def detect_column_map(
    table: list[list[str | None]], debug: bool = False
) -> dict[str, int] | None:
    """進捗表のヘッダーを走査し、キーワードから列インデックスを動的特定する"""
    header_rows = []
    for row in table[:4]:
        if not row or len(row) < 5:
            continue
        cleaned = [normalize_text(cell) for cell in row]
        if any(k in " ".join(cleaned) for k in ["養鶏場", "農場", "関連施設"]):
            break
        header_rows.append(cleaned)
    if not header_rows:
        return None

    col_count = max(len(row) for row in header_rows)
    merged_headers = [""] * col_count
    for row in header_rows:
        for idx, val in enumerate(row):
            if val:
                merged_headers[idx] = (merged_headers[idx] + " " + val).strip()

    joined_header = " ".join(merged_headers)
    if "発生場所" not in joined_header or "飼養羽数" not in joined_header:
        return None

    col_map = {
        "location_start": 1,
        "confirm_date": 3,
        "birds": 4,
        "epidemic_start": 6,
        "epidemic_end": 7,
        "export_lifted": 8,
        "movement_lifted": 9,
    }

    for idx, h_text in enumerate(merged_headers):
        if any(k in h_text for k in ["発生日", "確認日", "疑似患畜"]):
            col_map["confirm_date"] = idx
        elif any(k in h_text for k in ["飼養羽数", "殺処分対象", "羽数"]):
            col_map["birds"] = idx
        elif "開始" in h_text:
            col_map["epidemic_start"] = idx
        elif "完了" in h_text or "終了" in h_text:
            col_map["epidemic_end"] = idx
        elif "搬出制限" in h_text:
            col_map["export_lifted"] = idx
        elif "移動制限" in h_text:
            col_map["movement_lifted"] = idx

    if debug:
        logger.info("=== [DEBUG] 検出したヘッダー列 ===")
        for i, h in enumerate(merged_headers):
            logger.info(f"  Col[{i}]: {h}")
        logger.info(f"=== [DEBUG] 列マッピング結果: {col_map} ===")

    return col_map


def parse_progress_pdf(pdf_bytes: bytes, debug: bool = False) -> list[dict]:
    """進捗PDFの表を動的マッピングで解析し、chibi版互換の事例リストを返す（関連施設は親事例に統合）"""
    cases: list[dict] = []
    case_counter = 0
    active_col_map: dict[str, int] | None = None
    last_confirm_date = ""
    last_start_str = ""

    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for page_idx, page in enumerate(pdf.pages):
            tables = page.extract_tables()
            for table in tables:
                if not table:
                    continue
                detected = detect_column_map(table, debug=(debug and page_idx == 0))
                if detected is not None:
                    active_col_map = detected
                elif active_col_map is None:
                    continue

                for row in table:
                    cleaned = [normalize_text(cell) for cell in row]
                    if len(cleaned) < 5 or not any(cleaned):
                        continue

                    row_joined = " ".join(cleaned)
                    start_idx = active_col_map["epidemic_start"]
                    if (
                        "発生場所" in row_joined
                        or "※1" in row_joined
                        or (start_idx < len(cleaned) and cleaned[start_idx] == "開始")
                    ):
                        continue

                    if not any(k in row_joined for k in ["養鶏場", "農場", "関連施設"]):
                        continue

                    if debug:
                        logger.info(f"[DEBUG ROW] {cleaned}")

                    def safe_get(key: str) -> str:
                        idx = active_col_map.get(key, -1)
                        val = cleaned[idx] if 0 <= idx < len(cleaned) else ""
                        return "" if is_empty_or_dash(val) else val

                    loc_start = active_col_map["location_start"]
                    date_idx = active_col_map["confirm_date"]
                    location_raw = " ".join(
                        c for c in cleaned[loc_start:date_idx] if not is_empty_or_dash(c)
                    )
                    confirm_date_raw = safe_get("confirm_date")
                    birds_info = safe_get("birds")
                    ep_start = safe_get("epidemic_start")
                    ep_end = safe_get("epidemic_end")
                    export_lifted = safe_get("export_lifted") or None
                    movement_lifted = safe_get("movement_lifted") or None

                    is_related = "関連施設" in location_raw
                    if is_related:
                        if not confirm_date_raw:
                            confirm_date_raw = last_confirm_date
                        if not ep_start:
                            ep_start = last_start_str
                    else:
                        if confirm_date_raw:
                            last_confirm_date = confirm_date_raw
                        if ep_start:
                            last_start_str = ep_start

                    pref, city = parse_location(location_raw)
                    if not pref and not confirm_date_raw:
                        continue

                    target_birds_num = parse_bird_count(birds_info)
                    is_ep_completed = ("完了" in ep_end) or bool(
                        re.search(r"\d+月\d+日", ep_end)
                    )

                    if is_related:
                        if cases:
                            parent = cases[-1]
                            farm_birds = parent.get("culled") or 0
                            rel_birds = target_birds_num or 0
                            parent["culled"] = farm_birds + rel_birds
                            parent["culled_breakdown"] = (
                                f"{parent['municipality']}の農場 {format_wan_short(farm_birds)}、"
                                f"{city}の関連施設 {format_wan_short(rel_birds)}"
                            )
                            parent["related_facility"] = {
                                "prefecture": pref,
                                "municipality": city,
                                "address": f"{pref}{city}（1施設）",
                                "flock": rel_birds,
                                "lat": None,
                                "lng": None,
                                "coord_basis": f"{city}役所所在地",
                                "epidemic_control_start": ep_start or None,
                                "epidemic_control_end": ep_end or None,
                                "note": f"{city}の関連施設（{format_wan_short(rel_birds)}）。",
                            }
                        continue

                    case_counter += 1
                    cases.append(
                        {
                            "no": case_counter,
                            "confirmed_date": reiwa_to_iso_date(confirm_date_raw),
                            "prefecture": pref,
                            "municipality": city,
                            "address": f"{pref}{city}",
                            "farm_type": parse_farm_type(birds_info, location_raw),
                            "culled": target_birds_num,
                            "epidemic_control_start": ep_start or None,
                            "epidemic_control_end": ep_end or None,
                            "epidemic_control_status": "防疫措置完了" if is_ep_completed else "防疫措置中",
                            "export_restriction_lifted": export_lifted,
                            "movement_restriction_lifted": movement_lifted,
                            "source_origin": "progress_pdf",
                            "source_url": KNOWN_MAFF_PRESS_URLS.get(str(case_counter), BASE_URL),
                            "lat": None,
                            "lng": None,
                            "coord_basis": f"{city}役所所在地",
                        }
                    )
    return cases


# ==========================================
# 農水省報道発表リンク・進捗PDF未反映事例の取得
# ==========================================
def fetch_html_soup(url: str) -> tuple[str, BeautifulSoup]:
    """URLからHTMLを取得して (最終URL, BeautifulSoup) を返す"""
    r = requests.get(url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    r.encoding = r.apparent_encoding
    return r.url, BeautifulSoup(r.text, "html.parser")


def fetch_maff_press_urls() -> tuple[dict[str, str], bool]:
    """農林水産省の報道発表一覧から国内各事例の報道発表URLを取得する。
    戻り値: (URL辞書, 一覧取得に成功したか)
    """
    urls = dict(KNOWN_MAFF_PRESS_URLS)
    try:
        resp = requests.get(MAFF_PRESS_INDEX_URL, headers=HEADERS, timeout=20)
        resp.raise_for_status()
        resp.encoding = resp.apparent_encoding
        soup = BeautifulSoup(resp.text, "html.parser")
        for a_tag in soup.find_all("a", href=True):
            text = normalize_text(a_tag.get_text())
            if (
                "高病原性鳥インフルエンザ" not in text
                or "疑似患畜" not in text
                or "遺伝子解析" in text
            ):
                continue
            m = re.search(r"国内(\d+)例目", text)
            if m:
                case_key = m.group(1)
                full_url = urljoin(MAFF_PRESS_INDEX_URL, a_tag["href"])
                urls[case_key] = full_url
        return urls, True
    except Exception as e:
        logger.warning(f"農水省報道発表一覧の取得に失敗: {e}")
        return urls, False


def _split_pref_city(addr: str) -> tuple[str, str]:
    """『宮崎県都城市』などの住所文字列から (都道府県, 市区町村) を抽出する"""
    m = re.search(
        r"(東京都|北海道|(?:京都|大阪)府|[^\s:：()（）]+?県)([^\s:：()（）]+?[市区町村])",
        addr,
    )
    if m:
        return m.group(1), m.group(2)
    return "", addr.strip()


def parse_maff_press_release(case_num: int, url: str) -> dict | None:
    """農林水産省の個別報道発表HTMLを解析し、進捗PDF未反映の新規事例レコードを生成する"""
    _, soup = fetch_html_soup(url)
    main_el = soup.find(id="main_content") or soup.find("main") or soup.body
    raw_lines = [
        normalize_text(line)
        for line in (main_el.get_text("\n") if main_el else "").splitlines()
        if normalize_text(line)
    ]
    full_text = " ".join(raw_lines)

    pref = ""
    city = ""
    birds_info = ""
    related_raw = ""
    for line in raw_lines:
        if line.startswith("所在地:") or line.startswith("所在地 "):
            val = re.sub(r"^所在地[:\s]+", "", line).strip()
            pref, city = _split_pref_city(val)
        elif line.startswith("飼養状況:") or line.startswith("飼養状況 "):
            birds_info = re.sub(r"^飼養状況[:\s]+", "", line).strip()
        elif line.startswith("関連施設:") or line.startswith("関連施設 "):
            related_raw = re.sub(r"^関連施設[:\s]+", "", line).strip()

    if not pref:
        m_loc = re.search(r"本日、\s*([^\s、の]+?[都道府県][^\s、の]+?[市区町村])", full_text)
        if m_loc:
            pref, city = _split_pref_city(m_loc.group(1))
    if not pref:
        logger.warning(f"農水省個別発表から所在地を抽出できませんでした: {url}")
        return None

    m_date = re.search(r"(令和\d+年)\s*(\d+月\d+日)", full_text)
    confirm_date_raw = f"{m_date.group(1)} {m_date.group(2)}" if m_date else ""
    m_time = re.search(
        r"(\d+月\d+日)(?:\([^)]+\))?\s*(\d+時\d+分)[^。]{0,60}疑似患畜であることを確認",
        full_text,
    )
    ep_start = f"{m_time.group(1)} {m_time.group(2)}" if m_time else None

    target_birds_num = parse_bird_count(birds_info)
    rec: dict = {
        "no": case_num,
        "confirmed_date": reiwa_to_iso_date(confirm_date_raw),
        "prefecture": pref,
        "municipality": city,
        "address": f"{pref}{city}",
        "farm_type": parse_farm_type(birds_info, "養鶏場"),
        "culled": target_birds_num,
        "epidemic_control_start": ep_start,
        "epidemic_control_end": None,
        "epidemic_control_status": "防疫措置中",
        "export_restriction_lifted": None,
        "movement_restriction_lifted": None,
        "source_origin": "press_release",
        "source_url": url,
        "lat": None,
        "lng": None,
        "coord_basis": f"{city}役所所在地",
    }

    if related_raw:
        r_pref, r_city = _split_pref_city(related_raw)
        if r_pref and r_city:
            r_birds = parse_bird_count(related_raw) or 0
            farm_birds = target_birds_num or 0
            rec["culled"] = farm_birds + r_birds
            rec["culled_breakdown"] = (
                f"{city}の農場 {format_wan_short(farm_birds)}、"
                f"{r_city}の関連施設 {format_wan_short(r_birds)}"
            )
            rec["related_facility"] = {
                "prefecture": r_pref,
                "municipality": r_city,
                "address": f"{r_pref}{r_city}（1施設）",
                "flock": r_birds,
                "lat": None,
                "lng": None,
                "coord_basis": f"{r_city}役所所在地",
                "epidemic_control_start": ep_start,
                "epidemic_control_end": None,
                "note": f"{r_city}の関連施設（{format_wan_short(r_birds)}）。",
            }
    return rec


def merge_maff_press_cases(
    pdf_cases: list[dict],
    maff_press_urls: dict[str, str],
    prev_cases: list[dict] | None = None,
) -> tuple[list[dict], bool]:
    """進捗PDFにまだ反映されていない農水省個別発表の事例を取り込んで統合する。
    戻り値: (統合済みリスト, 個別発表の取得・解析に失敗があったか)
    """
    merged = list(pdf_cases)
    existing_nos = {int(c["no"]) for c in merged}
    prev_map = {int(c["no"]): c for c in (prev_cases or []) if str(c.get("no", "")).isdigit()}
    had_incomplete = False

    for c in merged:
        key = str(c["no"])
        if key in maff_press_urls:
            c["source_url"] = maff_press_urls[key]

    numeric_keys = sorted(int(k) for k in maff_press_urls if k.isdigit())
    for case_num in numeric_keys:
        if case_num in existing_nos:
            continue
        url = maff_press_urls[str(case_num)]
        try:
            logger.info(f"進捗PDF未反映の農水省個別発表を解析します（国内{case_num}例目）: {url}")
            rec = parse_maff_press_release(case_num, url)
            if rec is not None:
                merged.append(rec)
                existing_nos.add(case_num)
            else:
                had_incomplete = True
                if case_num in prev_map:
                    merged.append(dict(prev_map[case_num]))
                    existing_nos.add(case_num)
        except Exception as e:
            had_incomplete = True
            logger.warning(f"農水省個別発表の解析に失敗（国内{case_num}例目 / {url}）: {e}")
            if case_num in prev_map:
                merged.append(dict(prev_map[case_num]))
                existing_nos.add(case_num)

    merged.sort(key=lambda x: int(x["no"]))
    return merged, had_incomplete


# ==========================================
# 市町村座標CSV読み込み・座標付与（オフセットなし）
# ==========================================
def load_municipality_coords(csv_path: str) -> dict[tuple[str, str], tuple[float, float]]:
    """ローカルの市町村座標CSVを読み込み、(都道府県, 市町村) -> (lat, lng) の辞書を返す"""
    coords: dict[tuple[str, str], tuple[float, float]] = {}
    if not os.path.exists(csv_path):
        logger.warning(f"座標CSVが見つかりません: {csv_path}（座標付与をスキップします）")
        return coords

    with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            pref = normalize_text(row.get("prefecture") or row.get("都道府県名") or row.get("都道府県"))
            city = normalize_text(
                row.get("municipality")
                or row.get("市区町村名")
                or row.get("市区町村")
                or row.get("市町村")
            )
            lat_str = normalize_text(row.get("lat") or row.get("latitude") or row.get("緯度"))
            lng_str = normalize_text(
                row.get("lng") or row.get("lon") or row.get("longitude") or row.get("経度")
            )
            if not (pref and city and lat_str and lng_str):
                continue
            try:
                lat, lng = float(lat_str), float(lng_str)
            except ValueError:
                continue

            coords[(pref, city)] = (lat, lng)
            city_no_gun = re.sub(r"^.+?郡", "", city)
            if city_no_gun != city:
                coords.setdefault((pref, city_no_gun), (lat, lng))

    return coords


def _lookup_coord(
    coords_map: dict[tuple[str, str], tuple[float, float]], pref: str, city: str
) -> tuple[float, float] | None:
    pref = normalize_text(pref)
    city = normalize_text(city)
    city_no_gun = re.sub(r"^.+?郡", "", city)
    coord = coords_map.get((pref, city)) or coords_map.get((pref, city_no_gun))
    if not coord and "市" in city:
        city_only = city.split("市")[0] + "市"
        coord = coords_map.get((pref, city_only))
    return coord


def attach_coordinates(
    cases: list[dict], coords_map: dict[tuple[str, str], tuple[float, float]]
) -> None:
    """各事例と関連施設に市町村役場の緯度・経度を付与する（同一市町村でもオフセットせず候補ポップアップで選択）"""
    for case in cases:
        coord = _lookup_coord(coords_map, case.get("prefecture", ""), case.get("municipality", ""))
        if coord:
            case["lat"] = round(coord[0], 6)
            case["lng"] = round(coord[1], 6)
        else:
            case["lat"] = None
            case["lng"] = None
            if case.get("prefecture") or case.get("municipality"):
                logger.warning(f"座標未一致: {case.get('prefecture')} {case.get('municipality')}")

        rel = case.get("related_facility")
        if isinstance(rel, dict):
            r_coord = _lookup_coord(
                coords_map,
                rel.get("prefecture") or case.get("prefecture", ""),
                rel.get("municipality", ""),
            )
            if r_coord:
                rel["lat"] = round(r_coord[0], 6)
                rel["lng"] = round(r_coord[1], 6)


# ==========================================
# 人の確認値（manual_overrides.json）読み込み・マージ
# ==========================================
def load_manual_overrides(path: str = MANUAL_OVERRIDES_FILE) -> tuple[dict, str]:
    """manual_overrides.json を読み取り専用で読み込み、(データ辞書, SHA256ハッシュ) を返す"""
    if not os.path.exists(path):
        return {"manual_press_updates": [], "cases": {}}, ""
    with open(path, "rb") as f:
        raw = f.read()
    digest = hashlib.sha256(raw).hexdigest()
    data = json.loads(raw.decode("utf-8"))
    return data, digest


def _resolve_restriction_zone(c: dict, ov: dict | None) -> None:
    """PDF の解除日時と人の確認済み解除（個別発表）・告示情報を構造化して統合する"""
    pdf_exp = c.get("export_restriction_lifted")
    pdf_mov = c.get("movement_restriction_lifted")
    man_exp = ov.get("export_restriction_lifted_manual") if ov else None
    man_mov = ov.get("movement_restriction_lifted_manual") if ov else None

    eff_exp = pdf_exp or man_exp
    eff_mov = pdf_mov or man_mov
    c["export_restriction_lifted"] = eff_exp
    c["movement_restriction_lifted"] = eff_mov

    if eff_mov:
        c["restriction_zone_status"] = "解除"
        exp_basis = "農水省全国集計" if pdf_exp else ((ov or {}).get("export_restriction_lifted_basis") or "農水省個別発表")
        mov_basis = "農水省全国集計" if pdf_mov else ((ov or {}).get("movement_restriction_lifted_basis") or "農水省個別発表")
        parts = []
        if eff_exp:
            parts.append(f"搬出制限区域は{eff_exp}解除（{exp_basis}）")
        parts.append(f"移動制限区域は{eff_mov}解除（{mov_basis}）")
        c["restriction_zone_note"] = "、".join(parts)
        c["restriction_zone_source"] = (
            None
            if pdf_mov and not (ov and ov.get("movement_restriction_lifted_source"))
            else ((ov or {}).get("movement_restriction_lifted_source") or (ov or {}).get("restriction_zone_source"))
        )
    elif eff_exp:
        c["restriction_zone_status"] = "一部解除"
        exp_basis = "農水省全国集計" if pdf_exp else ((ov or {}).get("export_restriction_lifted_basis") or "農水省個別発表")
        base_note = (ov or {}).get("restriction_zone_base_note") or ""
        exp_text = f"搬出制限区域は{eff_exp}解除（{exp_basis}）、移動制限区域は未解除"
        c["restriction_zone_note"] = f"{base_note}（{exp_text}）" if base_note else exp_text
        c["restriction_zone_source"] = (ov or {}).get("restriction_zone_source")
    elif ov:
        base_status = ov.get("restriction_zone_base_status") or ov.get("restriction_zone_status") or "未確認"
        base_note = ov.get("restriction_zone_base_note") or ov.get("restriction_zone_note") or "未確認"
        c["restriction_zone_status"] = base_status
        c["restriction_zone_note"] = f"{base_note}（全国集計では未解除）"
        c["restriction_zone_source"] = ov.get("restriction_zone_source")
    else:
        c["restriction_zone_status"] = "未確認"
        c["restriction_zone_note"] = "未確認（農水省初報・県告示の人の確認待ち）"
        c["restriction_zone_source"] = None


def apply_manual_overrides(cases: list[dict], manual_data: dict) -> list[dict]:
    """自動取得データに人の確認値（府県公表実績・告示・亜型・注記等）をマージする。
    manual_overrides.json にない新規事例は府県公表値を「未確認」とする。
    """
    manual_cases = manual_data.get("cases", {})
    merged_list: list[dict] = []

    for case in cases:
        key = str(case["no"])
        ov = manual_cases.get(key)
        c = dict(case)

        if ov:
            c["verification_status"] = "確認済み"
            for field in (
                "lat",
                "lng",
                "coord_basis",
                "farm_type",
                "culled_breakdown",
                "subtype",
                "subtype_source",
                "subtype_source_label",
                "culled_actual",
                "culled_actual_status",
                "culled_actual_note",
                "culled_actual_breakdown",
                "culled_actual_source",
                "culling_start",
                "culling_end",
                "culling_schedule_source",
                "culling_schedule_source_label",
                "pref_portal_url",
                "source_url",
                "note",
            ):
                if field in ov:
                    c[field] = ov[field]

            if isinstance(ov.get("related_facility"), dict):
                base_rel = dict(c.get("related_facility") or {})
                base_rel.update(ov["related_facility"])
                c["related_facility"] = base_rel
        else:
            c["verification_status"] = "未確認"
            c["subtype"] = "未確認"
            c["subtype_source"] = None
            c["subtype_source_label"] = None
            c["culled_actual"] = None
            c["culled_actual_status"] = "未確認"
            c["culled_actual_note"] = "未確認"
            c["culled_actual_source"] = None
            c["culling_start"] = None
            c["culling_end"] = None
            c["culling_schedule_source"] = None
            c["culling_schedule_source_label"] = None
            c["pref_portal_url"] = None
            c["note"] = (
                f"令和8年シーズン国内{c['no']}例目（自動取得）。"
                f"府県公表の殺処分実績・殺処分日時・制限区域告示・亜型は未確認。"
            )

        _resolve_restriction_zone(c, ov)

        c.pop("source_origin", None)
        if isinstance(c.get("related_facility"), dict):
            c["related_facility"].pop("prefecture", None)
            c["related_facility"].pop("municipality", None)

        merged_list.append(c)

    return merged_list


def _short_md(iso_date: str) -> str:
    """'2026-12-09' -> '12/9'"""
    m = re.match(r"\d{4}-(\d{2})-(\d{2})", iso_date or "")
    if not m:
        return iso_date or ""
    return f"{int(m.group(1))}/{int(m.group(2))}"


def build_meta(
    as_of: str | None,
    as_of_label: str | None,
    checked_at: str,
    pdf_cases: list[dict],
    all_cases: list[dict],
    pdf_url: str,
    manual_data: dict,
) -> dict:
    """画面ヘッダー・埋め込み用の META オブジェクトを毎回取得結果から動的に構築する"""
    pdf_max_no = max((int(c["no"]) for c in pdf_cases), default=0)
    all_max_no = max((int(c["no"]) for c in all_cases), default=0)

    short_as_of = ""
    as_of_date = ""
    if as_of:
        m = re.match(r"(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2})", as_of)
        if m:
            as_of_date = m.group(1)
            short_as_of = f"{_short_md(as_of_date)} {int(m.group(2))}:{m.group(3)}"

    # PDF基準日より後に確認された手動個別発表のみを補足として反映（次版PDFで自動消滅）
    manual_updates = [
        u
        for u in manual_data.get("manual_press_updates", [])
        if u.get("date") and (not as_of_date or u["date"] > as_of_date)
    ]
    latest_manual_date = max((u["date"] for u in manual_updates), default="")

    if all_max_no > pdf_max_no:
        latest_press = next((c for c in reversed(all_cases) if int(c["no"]) == all_max_no), None)
        press_md = _short_md(latest_press.get("confirmed_date", "")) if latest_press else ""
        coverage_note = (
            f"全国集計（{short_as_of or '最新'}）に{pdf_max_no}例目まで反映、"
            f"個別発表（{press_md}・国内{all_max_no}例目）まで反映"
        )
    elif latest_manual_date:
        coverage_note = (
            f"全国集計（{short_as_of or '最新'}・全{len(all_cases)}事例）"
            f"＋{_short_md(latest_manual_date)}個別発表まで反映"
        )
    else:
        coverage_note = f"全国集計（{short_as_of or '最新'}・全{len(all_cases)}事例）"

    return {
        "as_of": as_of or checked_at,
        "as_of_label": as_of_label or "農林水産省 最新公表",
        "checked_at": checked_at,
        "coverage_note": coverage_note,
        "source_page": BASE_URL,
        "source_pdf": pdf_url,
    }


# ==========================================
# 単一HTML生成（chibi版と同じ DATA_START / META_START 埋め込み）
# ==========================================
def build_standalone_html(
    output_data: dict,
    template_path: str = TEMPLATE_HTML,
    output_path: str = OUTPUT_HTML,
    sync_gdrive: bool = True,
) -> None:
    """テンプレートHTMLの /* DATA_START */../* DATA_END */ と /* META_START */../* META_END */ に埋め込む"""
    if not os.path.exists(template_path):
        logger.warning(f"HTMLテンプレートが見つかりません: {template_path}")
        return

    with open(template_path, "r", encoding="utf-8") as f:
        html_content = f.read()

    data_json = json.dumps(output_data["cases"], ensure_ascii=False, indent=2).replace("</", "<\\/")
    meta_json = json.dumps(output_data["meta"], ensure_ascii=False, indent=2).replace("</", "<\\/")

    data_pattern = re.compile(r"/\*\s*DATA_START\s*\*/[\s\S]*?/\*\s*DATA_END\s*\*/")
    meta_pattern = re.compile(r"/\*\s*META_START\s*\*/[\s\S]*?/\*\s*META_END\s*\*/")

    if not data_pattern.search(html_content) or not meta_pattern.search(html_content):
        logger.warning("テンプレート内に /* DATA_START */../* DATA_END */ または /* META_START */../* META_END */ が見つかりません。")
        return

    final_html = data_pattern.sub(
        lambda _: f"/* DATA_START */\nconst DATA = {data_json};\n/* DATA_END */",
        html_content,
        count=1,
    )
    final_html = meta_pattern.sub(
        lambda _: f"/* META_START */\nconst META = {meta_json};\n/* META_END */",
        final_html,
        count=1,
    )

    parent_dir = os.path.dirname(output_path)
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(final_html)

    logger.info(f"単一HTML出力完了: {output_path}")

    if sync_gdrive and GDRIVE_HTML_PATH:
        try:
            os.makedirs(os.path.dirname(GDRIVE_HTML_PATH), exist_ok=True)
            shutil.copy2(output_path, GDRIVE_HTML_PATH)
            logger.info("Google Driveへ同期出力完了: %s", GDRIVE_HTML_PATH)
        except Exception as e:
            logger.warning("Google Driveへのコピーに失敗: %s", e)


def _find_gh_executable() -> str | None:
    """タスクスケジューラ等の限定PATH環境でも gh.exe を見つけ出す"""
    found = shutil.which("gh")
    if found:
        return found
    candidates = [
        r"C:\Program Files\GitHub CLI\gh.exe",
        r"C:\Program Files (x86)\GitHub CLI\gh.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\GitHub CLI\gh.exe"),
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    return None


def _gh_api_json(
    gh_bin: str,
    endpoint: str,
    method: str = "GET",
    payload: dict | None = None,
) -> dict:
    """gh api を実行してJSONレスポンスを返す"""
    cmd = [gh_bin, "api", "--method", method, endpoint]
    stdin_bytes = None
    if payload is not None:
        cmd.extend(["--input", "-"])
        stdin_bytes = json.dumps(payload).encode("utf-8")
    proc = subprocess.run(cmd, input=stdin_bytes, capture_output=True, timeout=30)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"gh api {method} {endpoint} failed: {err}")
    return json.loads(proc.stdout.decode("utf-8"))


def publish_to_github_pages(
    file_paths: list[str],
    updated_at: str = "",
    repo: str = GITHUB_PAGES_REPO,
) -> None:
    """更新ファイルを1コミットで GitHub リポジトリ（main）へ反映し、GitHub Pages を即時更新する"""
    if not repo:
        return
    gh_bin = _find_gh_executable()
    if not gh_bin:
        logger.warning("gh CLIが見つからないため GitHub Pages 自動同期をスキップしました。")
        return

    existing_files = [p for p in file_paths if os.path.exists(p)]
    if not existing_files:
        return

    try:
        ref = _gh_api_json(gh_bin, f"repos/{repo}/git/ref/heads/main")
        base_commit_sha = ref["object"]["sha"]
        base_commit = _gh_api_json(gh_bin, f"repos/{repo}/git/commits/{base_commit_sha}")
        base_tree_sha = base_commit["tree"]["sha"]

        tree_entries = []
        for path in existing_files:
            with open(path, "rb") as f:
                b64 = base64.b64encode(f.read()).decode("ascii")
            blob = _gh_api_json(
                gh_bin,
                f"repos/{repo}/git/blobs",
                method="POST",
                payload={"content": b64, "encoding": "base64"},
            )
            rel_name = os.path.basename(path)
            tree_entries.append(
                {
                    "path": rel_name,
                    "mode": "100644",
                    "type": "blob",
                    "sha": blob["sha"],
                }
            )

        new_tree = _gh_api_json(
            gh_bin,
            f"repos/{repo}/git/trees",
            method="POST",
            payload={"base_tree": base_tree_sha, "tree": tree_entries},
        )
        msg_ts = updated_at.replace("T", " ") if updated_at else datetime.now(JST).strftime("%Y-%m-%d %H:%M:%S")
        new_commit = _gh_api_json(
            gh_bin,
            f"repos/{repo}/git/commits",
            method="POST",
            payload={
                "message": f"Auto-update HPAI R8 data ({msg_ts} JST)",
                "tree": new_tree["sha"],
                "parents": [base_commit_sha],
            },
        )
        _gh_api_json(
            gh_bin,
            f"repos/{repo}/git/refs/heads/main",
            method="PATCH",
            payload={"sha": new_commit["sha"]},
        )
        logger.info("GitHub Pagesへ自動同期完了: https://github.com/%s (commit %s)", repo, new_commit["sha"][:7])
    except Exception as e:
        logger.warning("GitHub Pagesへの自動同期に失敗: %s", e)


# ==========================================
# 差分検知・通知送信
# ==========================================
def load_previous_output(json_path: str = OUTPUT_JSON) -> dict:
    """前回の出力JSON全体を読み込む"""
    if not os.path.exists(json_path):
        return {}
    try:
        with open(json_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def load_previous_cases(json_path: str = OUTPUT_JSON) -> list[dict]:
    """前回のJSONから事例リストを読み込む"""
    return load_previous_output(json_path).get("cases", [])


def summarize_changes(old_cases: list[dict], new_cases: list[dict]) -> tuple[list[str], bool]:
    """前回データと比較し、(変更サマリーリスト, 東北での新規発生フラグ) を返す"""
    old_map = {str(c.get("no", c.get("case_no"))): c for c in old_cases}
    changes = []
    has_priority_new = False

    for c in new_cases:
        key = str(c["no"])
        pref = c.get("prefecture", "")
        loc = c.get("address") or f"{pref}{c.get('municipality', '')}"

        if key not in old_map:
            if pref in PRIORITY_PREFS:
                has_priority_new = True
                prefix = "★【重要・近隣／新規発生】"
            else:
                prefix = "【新規発生】"
            changes.append(
                f"{prefix}国内{key}例目 {loc}（対象 {format_wan_short(c.get('culled'))}・府県公表未確認）"
            )
        else:
            prev = old_map[key]
            if (
                prev.get("epidemic_control_status") != c.get("epidemic_control_status")
                or prev.get("epidemic_control_end") != c.get("epidemic_control_end")
            ):
                changes.append(
                    f"【防疫措置更新】国内{key}例目 {loc}：{c.get('epidemic_control_status')}"
                    + (f"（{c['epidemic_control_end']}）" if c.get("epidemic_control_end") else "")
                )
            elif prev.get("culled_actual") != c.get("culled_actual"):
                changes.append(
                    f"【殺処分実績更新】国内{key}例目 {loc}：{c.get('culled_actual')}羽"
                )
            elif prev.get("subtype") != c.get("subtype"):
                changes.append(
                    f"【亜型更新】国内{key}例目 {loc}：{c.get('subtype')}"
                )
            elif prev.get("movement_restriction_lifted") != c.get("movement_restriction_lifted"):
                changes.append(
                    f"【制限区域解除】国内{key}例目 {loc}：{c.get('movement_restriction_lifted')}"
                )
    return changes, has_priority_new


def send_desktop_notification(
    title: str,
    message: str,
    html_path: str = OUTPUT_HTML,
    is_priority: bool = False,
) -> None:
    """Windowsデスクトップ通知を表示する"""
    if not ENABLE_DESKTOP_NOTIFY or not HAS_WINOTIFY:
        return
    try:
        toast = Notification(
            app_id="HPAI 国内監視システム",
            title=title,
            msg=message[:220],
            duration="long",
        )
        toast.set_audio(audio.Reminder if is_priority else audio.Default, loop=False)
        if os.path.exists(html_path):
            abs_uri = "file:///" + os.path.abspath(html_path).replace("\\", "/")
            toast.add_actions(label="マップを開く", launch=abs_uri)
        toast.show()
    except Exception as e:
        logger.warning(f"デスクトップ通知に失敗: {e}")


def send_gmail_alert(subject: str, body: str, is_priority: bool = False) -> None:
    """Gmail（SMTP）でアラートメールを送信する"""
    if not ENABLE_GMAIL_NOTIFY:
        return
    if not (GMAIL_USER and GMAIL_APP_PASS and GMAIL_TO):
        logger.warning("Gmail通知の環境変数が未設定のため送信をスキップしました。")
        return

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = GMAIL_USER
    msg["To"] = GMAIL_TO
    if is_priority:
        msg["X-Priority"] = "1"
        msg["Importance"] = "High"
    msg.set_content(body)

    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as smtp:
            smtp.login(GMAIL_USER, GMAIL_APP_PASS)
            smtp.send_message(msg)
        logger.info(f"Gmail通知送信完了: {GMAIL_TO} (優先={is_priority})")
    except Exception as e:
        logger.warning(f"Gmail通知の送信に失敗: {e}")


# ==========================================
# 状態管理・メイン処理
# ==========================================
def load_previous_state() -> dict:
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_state(state: dict) -> None:
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def _refresh_checked_at(
    prev_output: dict,
    prev_state: dict,
    checked_at: str,
    updated_at: str,
    sync_gdrive: bool,
) -> None:
    """データ変動がない成功取得時に「最終確認」時刻のみを更新する"""
    refreshed = dict(prev_output)
    meta = dict(refreshed.get("meta") or {})
    meta["checked_at"] = checked_at
    refreshed["meta"] = meta
    refreshed["updated_at"] = updated_at

    with open(OUTPUT_JSON, "w", encoding="utf-8") as f:
        json.dump(refreshed, f, ensure_ascii=False, indent=2)

    build_standalone_html(refreshed, sync_gdrive=sync_gdrive)

    state = dict(prev_state)
    state["last_checked"] = checked_at
    save_state(state)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="令和8年度 高病原性鳥インフルエンザ監視スクリプト"
    )
    parser.add_argument(
        "--debug", action="store_true", help="PDFの列構成と抽出行をログに表示する"
    )
    parser.add_argument(
        "--force", action="store_true", help="前回と変更がなくても強制的に再解析する"
    )
    parser.add_argument(
        "--no-sync",
        action="store_true",
        help="Google Drive同期とGitHub Pages自動pushをスキップする（ローカル検証用）",
    )
    args = parser.parse_args()

    logger.info("監視チェック開始")
    pdf_url, _ = fetch_page_links()
    if not pdf_url:
        logger.warning("進捗状況PDFのリンクが見つかりませんでした。")
        return

    pdf_resp = requests.get(pdf_url, headers=HEADERS, timeout=30)
    pdf_resp.raise_for_status()
    pdf_bytes = pdf_resp.content
    pdf_hash = hashlib.sha256(pdf_bytes).hexdigest()

    prev_state = load_previous_state()
    prev_output = load_previous_output(OUTPUT_JSON)
    prev_cases = prev_output.get("cases", [])
    prev_case_keys = {str(c.get("no", c.get("case_no"))) for c in prev_cases}

    # 人の確認データ（読み取り専用）とハッシュを読み込む
    manual_data, manual_hash = load_manual_overrides(MANUAL_OVERRIDES_FILE)

    # 農水省の個別報道発表一覧も毎回チェック（取得障害時は公開データを保持して中断）
    maff_press_urls, press_fetch_ok = fetch_maff_press_urls()
    if not press_fetch_ok:
        logger.warning(
            "農水省報道発表一覧の取得が不完全なため、既存の公開データ（%d件）を保持して更新を中断します。次回実行時に再試行します。",
            len(prev_cases),
        )
        return

    press_sig = hashlib.sha256(
        json.dumps(sorted(maff_press_urls.items()), ensure_ascii=False).encode("utf-8")
    ).hexdigest()

    pdf_changed = prev_state.get("pdf_hash") != pdf_hash
    press_changed = prev_state.get("press_sig") != press_sig
    manual_changed = prev_state.get("manual_hash") != manual_hash
    has_missing_press = any(
        k.isdigit() and k not in prev_case_keys for k in maff_press_urls
    )
    has_active_cases = any(
        c.get("epidemic_control_status") != "防疫措置完了" for c in prev_cases
    )

    now_jst = datetime.now(JST)
    checked_at = now_jst.strftime("%Y-%m-%dT%H:%M+09:00")
    updated_at = now_jst.isoformat(timespec="seconds")

    if (
        not args.force
        and not pdf_changed
        and not press_changed
        and not manual_changed
        and not has_missing_press
        and not has_active_cases
        and prev_output.get("meta")
        and prev_cases
    ):
        _refresh_checked_at(
            prev_output=prev_output,
            prev_state=prev_state,
            checked_at=checked_at,
            updated_at=updated_at,
            sync_gdrive=not args.no_sync,
        )
        if not args.no_sync:
            publish_to_github_pages(
                [OUTPUT_HTML, OUTPUT_JSON, STATE_FILE],
                updated_at=updated_at,
            )
        logger.info("進捗PDF・個別発表・手動確認データに変動はありません。最終確認日時のみ更新しました。")
        return

    if pdf_changed or args.force:
        logger.info(f"PDFを解析します: {pdf_url}")
    elif manual_changed:
        logger.info("手動確認データ（manual_overrides.json）の更新を検知しました。")
    elif press_changed or has_missing_press:
        logger.info("農水省の個別報道発表に更新を検知しました。")
    else:
        logger.info("防疫措置中の事例について最新状況を確認します。")

    as_of, as_of_label = extract_pdf_as_of(pdf_bytes)
    pdf_cases = parse_progress_pdf(pdf_bytes, debug=args.debug)

    # 進捗PDFに未反映の農水省個別発表事例をマージ（取得・解析失敗時は公開を中断）
    auto_cases, press_parse_incomplete = merge_maff_press_cases(
        pdf_cases, maff_press_urls, prev_cases=prev_cases
    )
    if press_parse_incomplete:
        logger.warning(
            "農水省個別発表の解析が不完全なため、既存の公開データ（%d件）を保持して更新を中断します。次回実行時に再試行します。",
            len(prev_cases),
        )
        return

    # ローカルの市町村座標CSVから緯度・経度を付与（同一市町村もオフセットなし）
    coords_map = load_municipality_coords(COORDS_CSV)
    attach_coordinates(auto_cases, coords_map)

    # 人の確認データ（manual_overrides.json）をマージ（未登録の新規事例は「未確認」）
    cases = apply_manual_overrides(auto_cases, manual_data)

    # 登録済み事例番号の欠落を防止（件数が同じで番号だけ入れ替わるケースも含む）
    prev_nos = {int(c["no"]) for c in prev_cases if str(c.get("no", "")).isdigit()}
    new_nos = {int(c["no"]) for c in cases if str(c.get("no", "")).isdigit()}
    missing_nos = sorted(prev_nos - new_nos)
    if not args.force and missing_nos:
        logger.warning(
            "既出の事例番号 %s が今回の取得結果から欠落したため（前回 %d件 / 今回 %d件）、既存データを保持して更新を中断します。",
            missing_nos,
            len(prev_cases),
            len(cases),
        )
        return

    # PDF・個別発表・手動データ・事例内容すべて変化がなければ最終確認日時のみ更新
    if (
        not args.force
        and not pdf_changed
        and not press_changed
        and not manual_changed
        and cases == prev_cases
        and prev_output.get("meta")
    ):
        _refresh_checked_at(
            prev_output=prev_output,
            prev_state=prev_state,
            checked_at=checked_at,
            updated_at=updated_at,
            sync_gdrive=not args.no_sync,
        )
        if not args.no_sync:
            publish_to_github_pages(
                [OUTPUT_HTML, OUTPUT_JSON, STATE_FILE],
                updated_at=updated_at,
            )
        logger.info("進捗PDF・個別発表・手動確認データに変動はありません。最終確認日時のみ更新しました。")
        return

    meta = build_meta(
        as_of=as_of,
        as_of_label=as_of_label,
        checked_at=checked_at,
        pdf_cases=pdf_cases,
        all_cases=cases,
        pdf_url=pdf_url,
        manual_data=manual_data,
    )

    output_data = {
        "meta": meta,
        "updated_at": updated_at,
        "source_page": BASE_URL,
        "source_pdf": pdf_url,
        "total_records": len(cases),
        "cases": cases,
    }

    with open(OUTPUT_JSON, "w", encoding="utf-8") as f:
        json.dump(output_data, f, ensure_ascii=False, indent=2)

    # 最新データを埋め込んだ単一HTML（index.html）を生成
    build_standalone_html(output_data, sync_gdrive=not args.no_sync)

    # 差分を抽出してデスクトップ通知・Gmail送信
    changes, has_priority_new = summarize_changes(prev_cases, cases)
    if changes:
        summary_text = "\n".join(changes)
        base_title = f"鳥インフルエンザ更新検知（{len(changes)}件の変動）"

        if has_priority_new:
            notify_title = f"【重要・近隣】{base_title}"
            mail_subject = f"【重要・近隣】【HPAI監視】{base_title}"
        else:
            notify_title = base_title
            mail_subject = f"【HPAI監視】{base_title}"

        body = (
            f"農林水産省の令和8年度 高病原性鳥インフルエンザ情報に更新がありました。\n\n"
            f"{summary_text}\n\n"
            f"データ時点: {meta['as_of_label']}\n"
            f"最終確認: {checked_at}\n"
            f"出典PDF: {pdf_url}\n"
        )
        if not args.no_sync:
            send_desktop_notification(notify_title, summary_text, is_priority=has_priority_new)
            send_gmail_alert(mail_subject, body, is_priority=has_priority_new)

    save_state(
        {
            "pdf_url": pdf_url,
            "pdf_hash": pdf_hash,
            "press_sig": press_sig,
            "manual_hash": manual_hash,
            "last_updated": updated_at,
            "last_checked": checked_at,
        }
    )

    # ローカルPCからの実行時に GitHub Pages へも即反映（--no-sync 時はスキップ）
    if not args.no_sync:
        publish_to_github_pages(
            [OUTPUT_HTML, OUTPUT_JSON, STATE_FILE],
            updated_at=updated_at,
        )
    logger.info(f"JSON出力完了: {OUTPUT_JSON}（抽出件数: {len(cases)}件）")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        logger.exception("監視処理中に予期せぬエラーが発生しました。")
