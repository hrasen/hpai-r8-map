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
from datetime import datetime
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
BASE_URL = "https://www.maff.go.jp/j/syouan/douei/tori/r8_hpai_kokunai.html"
MAFF_PRESS_INDEX_URL = "https://www.maff.go.jp/j/press/index.html"
STATE_FILE = "hpai_state.json"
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
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; HPAI-Monitor/2.0)"}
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
    "5-関連": "https://www.maff.go.jp/j/press/syouan/douei/261201_1.html",
    "6": "https://www.maff.go.jp/j/press/syouan/douei/261201.html",
    "7": "https://www.maff.go.jp/j/press/syouan/douei/261205.html",
}

# 都道府県公式の令和8年度 鳥インフルエンザ情報ページURL（殺処分実績・進捗状況の取得元）
PREF_STATUS_URLS: dict[str, str] = {
    "京都府": "https://www.pref.kyoto.jp/birdflu/r8birdflu.html",
    "千葉県": "https://www.pref.chiba.lg.jp/chikusan/toriinfluenza/r8hassei/reiwa8nendotorifulu.html",
    "愛知県": "https://www.pref.aichi.jp/soshiki/chikusan/chikusan2026-hpai.html",
    "新潟県": "https://www.pref.niigata.lg.jp/sec/0/2026toriinflu.html",
    "埼玉県": "https://www.pref.saitama.lg.jp/a0908/2026hpaikennaihassei.html",
    "宮崎県": "https://www.pref.miyazaki.lg.jp/shigoto/chikusangyo/densenbyo/influenza/r8/20261204203454.html",
    # 例: "岩手県": "https://www.pref.iwate.jp/sangyoukoyou/nourinsuisan/chikusan/...",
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
# テキスト正規化・数値抽出ユーティリティ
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
        "culling_start": 6,
        "culling_end": 7,
    }

    for idx, h_text in enumerate(merged_headers):
        if any(k in h_text for k in ["発生日", "確認日", "疑似患畜"]):
            col_map["confirm_date"] = idx
        elif any(k in h_text for k in ["飼養羽数", "殺処分対象", "羽数"]):
            col_map["birds"] = idx
        elif "開始" in h_text:
            col_map["culling_start"] = idx
        elif "完了" in h_text or "終了" in h_text:
            col_map["culling_end"] = idx

    if debug:
        logger.info("=== [DEBUG] 検出したヘッダー列 ===")
        for i, h in enumerate(merged_headers):
            logger.info(f"  Col[{i}]: {h}")
        logger.info(f"=== [DEBUG] 列マッピング結果: {col_map} ===")

    return col_map


def parse_progress_pdf(pdf_bytes: bytes, debug: bool = False) -> list[dict]:
    """進捗PDFの表を動的マッピングで解析する"""
    cases = []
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
                    start_idx = active_col_map["culling_start"]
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
                    confirm_date = safe_get("confirm_date")
                    birds_info = safe_get("birds")
                    start_str = safe_get("culling_start")
                    end_str = safe_get("culling_end")

                    is_related = "関連施設" in location_raw
                    if is_related:
                        if not confirm_date:
                            confirm_date = last_confirm_date
                        if not start_str:
                            start_str = last_start_str
                    else:
                        if confirm_date:
                            last_confirm_date = confirm_date
                        if start_str:
                            last_start_str = start_str

                    pref, city = parse_location(location_raw)
                    if not pref and not confirm_date:
                        continue

                    if not is_related:
                        case_counter += 1
                        case_no: int | str = case_counter
                    else:
                        case_no = f"{case_counter}-関連"

                    target_birds_num = parse_bird_count(birds_info)
                    is_completed = ("完了" in end_str) or bool(
                        re.search(r"\d+月\d+日", end_str)
                    )

                    cases.append(
                        {
                            "case_no": case_no,
                            "prefecture": pref,
                            "municipality": city,
                            "location_raw": location_raw,
                            "confirm_date": confirm_date,
                            "target_birds_info": birds_info,
                            "target_birds_num": target_birds_num,
                            "culled_birds_num": target_birds_num if is_completed else None,
                            "progress_rate": 100.0 if is_completed else None,
                            "status": "殺処分完了" if is_completed else "殺処分中",
                            "culling_start": start_str,
                            "culling_end": end_str,
                            "progress_note": "進捗PDFより確定" if is_completed else "詳細確認中",
                        }
                    )
    return cases


# ==========================================
# 農水省報道発表リンク・都道府県公表（殺処分実績）の取得
# ==========================================
def fetch_maff_press_urls() -> dict[str, str]:
    """農林水産省の報道発表一覧から国内各事例の報道発表URLを取得する"""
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
                urls[f"{case_key}-関連"] = full_url
    except Exception as e:
        logger.warning(f"農水省報道発表一覧の取得に失敗: {e}")
    return urls


def _split_pref_city(addr: str) -> tuple[str, str]:
    """『宮崎県都城市』などの住所文字列から (都道府県, 市区町村) を抽出する"""
    m = re.search(r"(東京都|北海道|(?:京都|大阪)府|[^\s:：()（）]+?県)([^\s:：()（）]+?[市区町村])", addr)
    if m:
        return m.group(1), m.group(2)
    return "", addr.strip()


def parse_maff_press_release(
    case_num: int, url: str, existing_cases: list[dict]
) -> list[dict]:
    """農林水産省の個別報道発表HTMLを解析し、進捗PDF未反映の新規事例レコードを生成する"""
    _, soup = fetch_html_soup(url)
    main_el = soup.find(id="main_content") or soup.find("main") or soup.body
    raw_lines = [
        normalize_text(line)
        for line in (main_el.get_text("\n") if main_el else "").splitlines()
        if normalize_text(line)
    ]
    full_text = " ".join(raw_lines)

    # 所在地・飼養状況・関連施設を「1.農場の概要」から抽出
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
        # タイトル・本文からフォールバック抽出
        m_loc = re.search(r"本日、\s*([^\s、の]+?[都道府県][^\s、の]+?[市区町村])", full_text)
        if m_loc:
            pref, city = _split_pref_city(m_loc.group(1))
    if not pref:
        logger.warning(f"農水省個別発表から所在地を抽出できませんでした: {url}")
        return []

    # 発表日・疑似患畜確認日
    m_date = re.search(r"(令和\d+年)\s*(\d+月\d+日)", full_text)
    confirm_date = f"{m_date.group(1)} {m_date.group(2)}" if m_date else ""

    # 疑似患畜確認時刻（防疫措置開始の目安）
    m_time = re.search(
        r"(\d+月\d+日)(?:\([^)]+\))?\s*(\d+時\d+分)[^。]{0,60}疑似患畜であることを確認",
        full_text,
    )
    confirm_time = f"{m_time.group(1)} {m_time.group(2)}" if m_time else ""

    # 同一都道府県内の連番を算出
    pref_count = sum(
        1
        for c in existing_cases
        if c.get("prefecture") == pref and "関連施設" not in str(c.get("location_raw", ""))
    )
    local_no = pref_count + 1
    location_raw = f"{pref}{local_no} 養鶏場 ({pref}{city})"
    target_birds_num = parse_bird_count(birds_info)

    parsed_cases: list[dict] = [
        {
            "case_no": case_num,
            "prefecture": pref,
            "municipality": city,
            "location_raw": location_raw,
            "confirm_date": confirm_date,
            "target_birds_info": birds_info,
            "target_birds_num": target_birds_num,
            "culled_birds_num": None,
            "progress_rate": None,
            "status": "殺処分中",
            "culling_start": confirm_time,
            "culling_end": "",
            "progress_note": "農水省個別発表より先行反映",
            "maff_press_url": url,
        }
    ]

    # 関連施設が記載されている場合も自動抽出
    if related_raw:
        r_pref, r_city = _split_pref_city(related_raw)
        if r_pref and r_city:
            m_rbirds = re.search(r"(約?[\d,.]+万?羽)", related_raw)
            r_birds_info = m_rbirds.group(1) if m_rbirds else related_raw
            parsed_cases.append(
                {
                    "case_no": f"{case_num}-関連",
                    "prefecture": r_pref,
                    "municipality": r_city,
                    "location_raw": f"{pref}{local_no} 関連施設 ({r_pref}{r_city})",
                    "confirm_date": confirm_date,
                    "target_birds_info": r_birds_info,
                    "target_birds_num": parse_bird_count(r_birds_info),
                    "culled_birds_num": None,
                    "progress_rate": None,
                    "status": "殺処分中",
                    "culling_start": confirm_time,
                    "culling_end": "",
                    "progress_note": "農水省個別発表より先行反映",
                    "maff_press_url": url,
                }
            )

    return parsed_cases


def merge_maff_press_cases(
    pdf_cases: list[dict], maff_press_urls: dict[str, str]
) -> list[dict]:
    """進捗PDFにまだ反映されていない農水省個別発表の事例を取り込んで統合する"""
    merged = list(pdf_cases)
    existing_keys = {str(c.get("case_no")) for c in merged}

    numeric_keys = sorted(
        (int(k) for k in maff_press_urls if k.isdigit()),
    )
    for case_num in numeric_keys:
        key = str(case_num)
        if key in existing_keys:
            continue
        url = maff_press_urls[key]
        try:
            logger.info(f"進捗PDF未反映の農水省個別発表を解析します（国内{case_num}例目）: {url}")
            new_records = parse_maff_press_release(case_num, url, merged)
            for rec in new_records:
                rec_key = str(rec["case_no"])
                if rec_key not in existing_keys:
                    merged.append(rec)
                    existing_keys.add(rec_key)
        except Exception as e:
            logger.warning(f"農水省個別発表の解析に失敗（国内{case_num}例目 / {url}）: {e}")

    return merged


def fetch_html_soup(url: str) -> tuple[str, BeautifulSoup]:
    """URLからHTMLを取得して (最終URL, BeautifulSoup) を返す"""
    r = requests.get(url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    r.encoding = r.apparent_encoding
    return r.url, BeautifulSoup(r.text, "html.parser")


def fetch_pdf_text(url: str) -> str:
    """PDFをダウンロードして全ページの正規化済みテキストを返す"""
    r = requests.get(url, headers=HEADERS, timeout=25)
    r.raise_for_status()
    with pdfplumber.open(io.BytesIO(r.content)) as pdf:
        raw = "\n".join(p.extract_text() or "" for p in pdf.pages)
    return normalize_text(raw)


def extract_culling_progress_from_text(
    text: str, target_birds: int | None
) -> tuple[int | None, float | None]:
    """テキスト中から『殺処分羽数』や『進捗率(%)』を正規表現で抽出する"""
    text = normalize_text(text).replace(",", "")
    culled = None
    rate = None

    m_culled = re.search(
        r"(?:殺処分(?:羽数|数|済)?|累計)[^\d]{0,15}(\d+(?:\.\d+)?)\s*(万)?\s*羽", text
    )
    if m_culled:
        val = float(m_culled.group(1))
        culled = int(round(val * 10000)) if m_culled.group(2) else int(val)

    m_rate = re.search(r"(?:進捗率?|殺処分率)?[^\d]{0,10}(\d{1,3}(?:\.\d+)?)\s*%", text)
    if m_rate:
        rate = float(m_rate.group(1))

    if culled is not None and rate is None and target_birds and target_birds > 0:
        rate = round(min(100.0, (culled / target_birds) * 100), 1)

    return culled, rate


def _extract_local_case_num(location_raw: str) -> int:
    m = re.search(r"[都道府県](\d+)", location_raw or "")
    return int(m.group(1)) if m else 1


def _parse_kyoto_pref(portal_url: str, case: dict) -> dict | None:
    final_url, soup = fetch_html_soup(portal_url)
    report_url = None
    report_title = ""
    for a in soup.find_all("a", href=True):
        t = normalize_text(a.get_text())
        if "防疫措置状況について" in t and a["href"].lower().endswith(".pdf"):
            report_url = urljoin(final_url, a["href"])
            report_title = t
            break

    if not report_url:
        return {"pref_press_url": portal_url}

    text = fetch_pdf_text(report_url)
    m_total = re.search(r"計\s*([\d,]+)\s*羽", text)
    culled = int(m_total.group(1).replace(",", "")) if m_total else None
    m_asof = re.search(r"(\d+\s*月\s*\d+\s*日\s*\d+\s*時(?:\s*\d+\s*分)?\s*現在)", text)
    asof = re.sub(r"\s+", "", m_asof.group(1)) if m_asof else ""
    is_done = ("殺処分は" in text and "終了" in text) or "100%" in text

    rate = 100.0 if is_done else None
    if culled is not None and rate is None and case.get("target_birds_num"):
        rate = round(min(100.0, (culled / case["target_birds_num"]) * 100), 1)

    note = f"京都府公表（{asof}）" if asof else f"京都府公表（{report_title[:24]}）"
    return {
        "pref_press_url": report_url,
        "culled_birds_num": culled,
        "progress_rate": rate,
        "status": "殺処分完了" if is_done else "殺処分中",
        "progress_note": note,
    }


def _parse_chiba_pref(portal_url: str, case: dict) -> dict | None:
    final_url, soup = fetch_html_soup(portal_url)
    report_url = None
    for keyword in ["殺処分終了", "防疫措置状況"]:
        for a in soup.find_all("a", href=True):
            t = normalize_text(a.get_text())
            if keyword in t and "埼玉県" not in t:
                report_url = urljoin(final_url, a["href"])
                break
        if report_url:
            break

    if not report_url:
        return {"pref_press_url": portal_url}

    _, rep_soup = fetch_html_soup(report_url)
    body = rep_soup.find("main") or rep_soup.find(id="tmp_contents") or rep_soup.body
    text = normalize_text(body.get_text(" ") if body else "")

    m_culled = re.search(r"殺処分羽数\s*([\d,]+)\s*羽", text)
    culled = int(m_culled.group(1).replace(",", "")) if m_culled else None
    is_done = "殺処分が終了" in text or "殺処分終了" in text
    m_end = re.search(r"殺処分終了日時\s*(?:令和\d+年)?\s*(\d+月\d+日\s*\d+時\d+分)", text)
    end_str = m_end.group(1) if m_end else ""

    rate = 100.0 if is_done else None
    if culled is not None and rate is None and case.get("target_birds_num"):
        rate = round(min(100.0, (culled / case["target_birds_num"]) * 100), 1)

    note = f"千葉県公表（{end_str} 殺処分終了）" if end_str else "千葉県公表"
    result = {
        "pref_press_url": report_url,
        "culled_birds_num": culled,
        "progress_rate": rate,
        "status": "殺処分完了" if is_done else "殺処分中",
        "progress_note": note,
    }
    if end_str and not case.get("culling_end"):
        result["culling_end"] = end_str
    return result


def _parse_aichi_pref(portal_url: str, case: dict) -> dict | None:
    final_url, soup = fetch_html_soup(portal_url)
    local_num = _extract_local_case_num(case.get("location_raw", ""))
    tag = f"【{local_num}例目】"

    done_pdf = None
    cull_done_pdf = None
    status_pdf = None
    status_title = ""

    for a in soup.find_all("a", href=True):
        t = normalize_text(a.get_text())
        href = a["href"]
        if not href.lower().endswith(".pdf"):
            continue
        full = urljoin(final_url, href)
        if tag in t and "防疫措置完了" in t:
            done_pdf = full
        elif tag in t and "殺処分終了" in t:
            cull_done_pdf = full
        elif "防疫措置状況について" in t and status_pdf is None:
            status_pdf = full
            status_title = t

    # 1. 防疫措置完了PDFに殺処分羽数（確定値）があれば最優先
    for candidate_url, kind in [(done_pdf, "防疫措置完了"), (cull_done_pdf, "殺処分終了")]:
        if not candidate_url:
            continue
        text = fetch_pdf_text(candidate_url)
        m_culled = re.search(r"殺処分羽数(?:\s*\([^)]+\))?\s*([\d,]+)\s*羽", text)
        if m_culled:
            culled = int(m_culled.group(1).replace(",", ""))
            m_dt = re.search(
                r"(?:防疫措置完了日時|殺処分の終了)\s*(\d+月\d+日(?:\([^)]+\))?\s*(?:午前|午後)?\d+時(?:\d+分)?)",
                text,
            )
            dt_str = m_dt.group(1) if m_dt else ""
            qual = "確定値" if "確定値" in text else ("速報値" if "速報値" in text else "")
            note_parts = [p for p in [qual, dt_str, kind] if p]
            result = {
                "pref_press_url": candidate_url,
                "culled_birds_num": culled,
                "progress_rate": 100.0,
                "status": "殺処分完了",
                "progress_note": f"愛知県公表（{' / '.join(note_parts)}）",
            }
            if dt_str and not case.get("culling_end"):
                result["culling_end"] = dt_str
            return result

    # 2. 進捗報PDF（第N報）から抽出
    if status_pdf:
        text = fetch_pdf_text(status_pdf)
        m_asof = re.search(r"(\d+月\d+日(?:\([^)]+\))?\s*(?:正午|\d+時(?:\d+分)?)現在)", text)
        asof = m_asof.group(1) if m_asof else status_title
        # 例数付近から羽数を取得
        m_sec = re.search(rf"{local_num}例目.{{0,120}}?([\d,]+)\s*羽", text)
        culled = int(m_sec.group(1).replace(",", "")) if m_sec else None
        is_done = bool(done_pdf or cull_done_pdf)
        rate = 100.0 if is_done else None
        if culled is not None and rate is None and case.get("target_birds_num"):
            rate = round(min(100.0, (culled / case["target_birds_num"]) * 100), 1)
        return {
            "pref_press_url": status_pdf,
            "culled_birds_num": culled,
            "progress_rate": rate,
            "status": "殺処分完了" if is_done else "殺処分中",
            "progress_note": f"愛知県公表（{asof}）",
        }

    return {"pref_press_url": portal_url}


def _parse_niigata_pref(portal_url: str, case: dict) -> dict | None:
    final_url, soup = fetch_html_soup(portal_url)
    report_url = None
    report_title = ""

    for a in soup.find_all("a", href=True):
        t = normalize_text(a.get_text())
        if any(k in t for k in ["防疫措置完了", "殺処分終了", "防疫措置状況について"]):
            report_url = urljoin(final_url, a["href"])
            report_title = t
            break

    if not report_url:
        return {"pref_press_url": portal_url}

    _, rep_soup = fetch_html_soup(report_url)
    body = rep_soup.find("main") or rep_soup.find(id="main") or rep_soup.body
    text = normalize_text(body.get_text(" ") if body else "")

    is_related = "関連施設" in case.get("location_raw", "")
    is_done = "殺処分終了" in report_title or "防疫措置完了" in report_title or "殺処分が終了" in text

    if is_related:
        m_row = re.search(r"関連施設[^\d]{0,10}([\d,]+)\s*羽", text)
        m_tgt = re.search(r"関連施設.{0,40}?対象\s*[:：]\s*(約?[\d,.]+万?羽)", text)
    else:
        m_row = re.search(r"発生農場[^\d]{0,10}([\d,]+)\s*羽", text)
        m_tgt = re.search(r"発生農場.{0,40}?対象\s*[:：]\s*(約?[\d,.]+万?羽)", text)

    culled = int(m_row.group(1).replace(",", "")) if m_row else None
    target_num = (
        parse_bird_count(m_tgt.group(1)) if m_tgt else case.get("target_birds_num")
    )

    m_asof = re.search(r"(\d+月\d+日(?:\([^)]+\))?\s*\d+時(?:\d+分)?現在)", text)
    asof = m_asof.group(1) if m_asof else ""
    m_rep = re.search(r"(第\d+報)", report_title)
    rep_no = m_rep.group(1) if m_rep else ""

    rate = 100.0 if is_done else None
    if culled is not None and rate is None and target_num and target_num > 0:
        rate = round(min(100.0, (culled / target_num) * 100), 1)

    note_parts = [p for p in [rep_no, asof] if p]
    result = {
        "pref_press_url": report_url,
        "culled_birds_num": culled,
        "progress_rate": rate,
        "status": "殺処分完了" if is_done else "殺処分中",
        "progress_note": f"新潟県公表（{'・'.join(note_parts)}）" if note_parts else "新潟県公表",
    }
    if target_num:
        result["target_birds_num"] = target_num
    return result


def _parse_saitama_pref(portal_url: str, case: dict) -> dict | None:
    final_url, soup = fetch_html_soup(portal_url)
    report_url = None
    report_title = ""

    # 過去の令和4/5年度リンク（サイドバー等）を避け、令和8年/2026年の完了・進捗リンクを優先
    # ※埼玉県ページで「防疫処置」と表記ゆれするケースにも対応
    priority_keywords = [
        "防疫措置の完了",
        "防疫処置の完了",
        "殺処分の完了",
        "殺処分終了",
        "進捗状況",
    ]
    main_el = soup.find(id="tmp_contents") or soup.find("main") or soup
    candidates = main_el.find_all("a", href=True)
    for kw in priority_keywords:
        for a in candidates:
            t = normalize_text(a.get_text())
            href = a["href"]
            if not ("2026" in href or "令和8年" in t):
                continue
            if kw in t:
                report_url = urljoin(final_url, href)
                report_title = t
                break
        if report_url:
            break

    if not report_url:
        return {"pref_press_url": portal_url}

    _, rep_soup = fetch_html_soup(report_url)
    body = rep_soup.find("main") or rep_soup.find(id="tmp_contents") or rep_soup.body
    text = normalize_text(body.get_text(" ") if body else "")

    is_done = any(
        k in report_title or k in text
        for k in ["防疫措置の完了", "防疫処置の完了", "殺処分の完了", "殺処分の終了", "殺処分終了", "殺処分が完了", "防疫措置が完了"]
    )
    culled = None
    rate = None
    target_num = case.get("target_birds_num")

    # 完了ページ（殺処分羽数 17,504羽）または進捗テーブルを解析
    m_done_culled = re.search(r"殺処分羽数\s*([\d,]+)\s*羽", text)
    m_tbl = re.search(
        r"\d+月\d+日(?:\([^)]+\))?\s+約?([\d,]+)\s+([\d,]+)\s+(\d{1,3}(?:\.\d+)?)\s*%",
        text,
    )
    if m_done_culled:
        culled = int(m_done_culled.group(1).replace(",", ""))
    elif m_tbl:
        target_num = int(m_tbl.group(1).replace(",", ""))
        culled = int(m_tbl.group(2).replace(",", ""))
        rate = float(m_tbl.group(3))
    else:
        culled, rate = extract_culling_progress_from_text(text, target_num)

    if is_done:
        rate = 100.0

    m_comp_dt = re.search(
        r"(?:防疫措置完了日時|殺処分完了日時|完了日時)\s*(\d+月\d+日(?:\([^)]+\))?\s*\d+時\d+分)",
        text,
    )
    comp_dt = m_comp_dt.group(1) if m_comp_dt else ""
    m_date = re.search(r"(\d+月\d+日)(?:\([^)]+\))?\s+約?[\d,]+", text)
    m_time = re.search(r"(\d+時\d+分現在)", text)
    asof = " ".join(p for p in [m_date.group(1) if m_date else "", m_time.group(1) if m_time else ""] if p)

    if is_done and comp_dt:
        done_label = "防疫措置完了" if ("防疫措置" in report_title or "防疫処置" in report_title) else "殺処分完了"
        note = f"埼玉県公表（{comp_dt} {done_label}）"
    elif asof:
        note = f"埼玉県公表（{asof}）"
    else:
        note = "埼玉県公表"

    result = {
        "pref_press_url": report_url,
        "culled_birds_num": culled,
        "progress_rate": rate,
        "status": "殺処分完了" if is_done else "殺処分中",
        "progress_note": note,
    }
    if comp_dt and not case.get("culling_end"):
        result["culling_end"] = comp_dt
    if target_num:
        result["target_birds_num"] = target_num
    return result


def _parse_miyazaki_pref(portal_url: str, case: dict) -> dict | None:
    final_url, soup = fetch_html_soup(portal_url)
    body = soup.find(id="tmp_contents") or soup.find("main") or soup.body
    raw_text = body.get_text(" ") if body else ""
    # 宮崎県ページは改行で単語が分断されることがあるため空白除去版も併用
    compact = re.sub(r"\s+", "", normalize_text(raw_text))

    # 最新プレスリリースPDFがあれば直リンクとして取得
    report_url = final_url
    rep_no = ""
    for a in (body.find_all("a", href=True) if body else []):
        t = normalize_text(a.get_text())
        if "プレスリリース" in t and a["href"].lower().endswith(".pdf"):
            report_url = urljoin(final_url, a["href"])
            m_rep = re.search(r"(第\d+報)", t)
            rep_no = m_rep.group(1) if m_rep else ""
            break

    is_done = ("防疫措置完了" in compact) or ("殺処分完了" in compact) or ("防疫措置が" in compact and "完了しました" in compact)

    m_birds = re.search(r"飼養羽数(約?[\d,.]+万?羽)", compact)
    target_num = parse_bird_count(m_birds.group(1)) if m_birds else case.get("target_birds_num")
    culled = target_num if is_done else None

    m_start = re.search(r"(\d+月\d+日(?:午前|午後)?\d+時(?:\d+分)?)防疫措置開始", compact)
    m_cull_end = re.search(r"(\d+月\d+日(?:午前|午後)?\d+時(?:\d+分)?)殺処分完了", compact)
    m_all_end = re.search(r"(\d+月\d+日(?:午前|午後)?\d+時(?:\d+分)?)防疫措置完了", compact)

    end_dt = (m_all_end.group(1) if m_all_end else (m_cull_end.group(1) if m_cull_end else ""))
    done_label = "防疫措置完了" if m_all_end else ("殺処分完了" if m_cull_end else "")
    note_parts = [p for p in [rep_no, f"{end_dt} {done_label}".strip()] if p]

    result = {
        "pref_press_url": report_url,
        "culled_birds_num": culled,
        "progress_rate": 100.0 if is_done else None,
        "status": "殺処分完了" if is_done else "殺処分中",
        "progress_note": f"宮崎県公表（{'・'.join(note_parts)}）" if note_parts else "宮崎県公表",
    }
    if m_start and not case.get("culling_start"):
        result["culling_start"] = m_start.group(1)
    if end_dt and not case.get("culling_end"):
        result["culling_end"] = end_dt
    if target_num:
        result["target_birds_num"] = target_num
    return result


PREF_PARSERS = {
    "京都府": _parse_kyoto_pref,
    "千葉県": _parse_chiba_pref,
    "愛知県": _parse_aichi_pref,
    "新潟県": _parse_niigata_pref,
    "埼玉県": _parse_saitama_pref,
    "宮崎県": _parse_miyazaki_pref,
}


def enrich_with_progress_details(
    cases: list[dict], press_links: list[dict], maff_press_urls: dict[str, str]
) -> None:
    """全事例に農水省報道発表リンクと都道府県公表（殺処分実績）リンク・進捗を反映する"""
    for case in cases:
        case_key = str(case.get("case_no"))
        pref = case.get("prefecture", "")
        city = case.get("municipality", "")
        target_birds = case.get("target_birds_num")

        # 農林水産省 報道発表リンク
        case["maff_press_url"] = maff_press_urls.get(case_key) or BASE_URL

        # 都道府県ポータルURL
        portal_url = PREF_STATUS_URLS.get(pref, "")
        case["pref_portal_url"] = portal_url
        case["pref_press_url"] = portal_url

        # 1. 都道府県公表データ（殺処分実績・進捗）を取得して反映
        if portal_url:
            try:
                parser_fn = PREF_PARSERS.get(pref)
                if parser_fn:
                    info = parser_fn(portal_url, case)
                else:
                    _, soup = fetch_html_soup(portal_url)
                    page_text = soup.get_text(" ")
                    culled, rate = extract_culling_progress_from_text(page_text, target_birds)
                    info = {
                        "pref_press_url": portal_url,
                        "culled_birds_num": culled,
                        "progress_rate": rate,
                        "progress_note": f"{pref}公式ページより取得" if (culled is not None or rate is not None) else case.get("progress_note"),
                    }

                if info:
                    was_done = case.get("status") == "殺処分完了"
                    if info.get("pref_press_url"):
                        case["pref_press_url"] = info["pref_press_url"]
                    if info.get("target_birds_num"):
                        case["target_birds_num"] = info["target_birds_num"]
                    if info.get("culling_start") and not case.get("culling_start"):
                        case["culling_start"] = info["culling_start"]
                    if info.get("culling_end"):
                        case["culling_end"] = info["culling_end"]
                    # すでに完了済みの事例を古い途中報で「殺処分中」へ巻き戻さない
                    if was_done and info.get("status") == "殺処分中":
                        if info.get("progress_note") and not case.get("progress_note"):
                            case["progress_note"] = info["progress_note"]
                    else:
                        if info.get("culled_birds_num") is not None:
                            case["culled_birds_num"] = info["culled_birds_num"]
                        if info.get("progress_rate") is not None:
                            case["progress_rate"] = info["progress_rate"]
                        if info.get("status"):
                            case["status"] = info["status"]
                        if info.get("progress_note"):
                            case["progress_note"] = info["progress_note"]
                    continue
            except Exception as e:
                logger.warning(f"{pref}公表データの取得に失敗: {e}")

        # 2. 未完了かつ県公表データが取得できなかった場合は農水省個別PDFを確認
        if case["status"] != "殺処分完了":
            for link in press_links:
                if pref and pref in link["text"] and (not city or city in link["text"]):
                    try:
                        full_text = fetch_pdf_text(link["url"])
                        culled, rate = extract_culling_progress_from_text(full_text, target_birds)
                        if culled is not None or rate is not None:
                            case["culled_birds_num"] = culled
                            case["progress_rate"] = rate
                            case["progress_note"] = f"農水省個別PDFより補完 ({link['url']})"
                            break
                    except Exception as e:
                        logger.warning(f"個別PDFの解析に失敗 ({link['url']}): {e}")


# ==========================================
# 市町村座標CSV読み込み・座標付与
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


def attach_coordinates(
    cases: list[dict], coords_map: dict[tuple[str, str], tuple[float, float]]
) -> None:
    """各事例に正確な緯度・経度（lat, lng）を付与する（同一市町村の重複時は微小オフセット）"""
    used_count: dict[tuple[str, str], int] = {}

    for case in cases:
        pref = normalize_text(case.get("prefecture"))
        city = normalize_text(case.get("municipality"))
        city_no_gun = re.sub(r"^.+?郡", "", city)

        coord = coords_map.get((pref, city)) or coords_map.get((pref, city_no_gun))

        if not coord and "市" in city:
            city_only = city.split("市")[0] + "市"
            coord = coords_map.get((pref, city_only))

        if coord:
            key = (pref, city)
            count = used_count.get(key, 0)
            used_count[key] = count + 1

            offset = count * 0.015
            case["lat"] = round(coord[0] + offset, 6)
            case["lng"] = round(coord[1] + offset, 6)
        else:
            case["lat"] = None
            case["lng"] = None
            if pref or city:
                logger.warning(f"座標未一致: {pref} {city}")


# ==========================================
# 単一HTML生成
# ==========================================
def build_standalone_html(
    output_data: dict,
    template_path: str = TEMPLATE_HTML,
    output_path: str = OUTPUT_HTML,
) -> None:
    """テンプレートHTMLにJSONデータを直接埋め込み、単一HTMLを出力する"""
    if not os.path.exists(template_path):
        logger.warning(f"HTMLテンプレートが見つかりません: {template_path}")
        return

    with open(template_path, "r", encoding="utf-8") as f:
        html_content = f.read()

    placeholder = "/*__HPAI_DATA__*/ null"
    if placeholder not in html_content:
        logger.warning(f"テンプレート内にプレースホルダ '{placeholder}' が見つかりません。")
        return

    json_str = json.dumps(output_data, ensure_ascii=False).replace("</", "<\\/")
    final_html = html_content.replace(placeholder, json_str, 1)

    parent_dir = os.path.dirname(output_path)
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(final_html)

    logger.info(f"単一HTML出力完了: {output_path}")

    if GDRIVE_HTML_PATH:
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
        msg_ts = updated_at.replace("T", " ") if updated_at else datetime.now().strftime("%Y-%m-%d %H:%M:%S")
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
def load_previous_cases(json_path: str = OUTPUT_JSON) -> list[dict]:
    """前回のJSONから事例リストを読み込む"""
    if not os.path.exists(json_path):
        return []
    try:
        with open(json_path, "r", encoding="utf-8") as f:
            return json.load(f).get("cases", [])
    except Exception:
        return []


def summarize_changes(old_cases: list[dict], new_cases: list[dict]) -> tuple[list[str], bool]:
    """前回データと比較し、(変更サマリーリスト, 東北での新規発生フラグ) を返す"""
    old_map = {str(c.get("case_no")): c for c in old_cases}
    changes = []
    has_priority_new = False

    for c in new_cases:
        key = str(c.get("case_no"))
        pref = c.get("prefecture", "")
        city = c.get("municipality", "")
        loc = f"{pref}{city}"

        if key not in old_map:
            if pref in PRIORITY_PREFS:
                has_priority_new = True
                prefix = "★【重要・近隣／新規発生】"
            else:
                prefix = "【新規発生】"
            changes.append(
                f"{prefix}第{key}例目 {loc}（{c.get('target_birds_info', '羽数確認中')}）"
            )
        else:
            prev = old_map[key]
            if (
                prev.get("status") != c.get("status")
                or prev.get("progress_rate") != c.get("progress_rate")
                or prev.get("culled_birds_num") != c.get("culled_birds_num")
            ):
                rate_str = (
                    f"{c['progress_rate']:.1f}%"
                    if isinstance(c.get("progress_rate"), (int, float))
                    else "確認中"
                )
                changes.append(
                    f"【進捗更新】第{key}例目 {loc}：{c.get('status')}（{rate_str}）"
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
    args = parser.parse_args()

    logger.info("監視チェック開始")
    pdf_url, press_links = fetch_page_links()
    if not pdf_url:
        logger.warning("進捗状況PDFのリンクが見つかりませんでした。")
        return

    pdf_resp = requests.get(pdf_url, headers=HEADERS, timeout=30)
    pdf_resp.raise_for_status()
    pdf_bytes = pdf_resp.content
    pdf_hash = hashlib.sha256(pdf_bytes).hexdigest()

    prev_state = load_previous_state()
    prev_cases = load_previous_cases(OUTPUT_JSON)
    prev_case_keys = {str(c.get("case_no")) for c in prev_cases}

    # 農水省の個別報道発表一覧も毎回チェック（進捗PDF未更新の新規事例を即時検知）
    maff_press_urls = fetch_maff_press_urls()
    press_sig = hashlib.sha256(
        json.dumps(sorted(maff_press_urls.items()), ensure_ascii=False).encode("utf-8")
    ).hexdigest()

    pdf_changed = prev_state.get("pdf_hash") != pdf_hash
    press_changed = prev_state.get("press_sig") != press_sig
    has_missing_press = any(
        k.isdigit() and k not in prev_case_keys for k in maff_press_urls
    )
    has_active_cases = any(c.get("status") != "殺処分完了" for c in prev_cases)

    if (
        not args.force
        and not pdf_changed
        and not press_changed
        and not has_missing_press
        and not has_active_cases
    ):
        logger.info("進捗PDF・個別発表・県公表進捗に変動はありません。処理を終了します。")
        return

    if pdf_changed or args.force:
        logger.info(f"PDFを解析します: {pdf_url}")
    elif press_changed or has_missing_press:
        logger.info("農水省の個別報道発表に更新を検知しました。")
    else:
        logger.info("殺処分中事例の都道府県公表進捗を確認します。")

    cases = parse_progress_pdf(pdf_bytes, debug=args.debug)

    # 進捗PDFに未反映の農水省個別発表事例をマージ
    cases = merge_maff_press_cases(cases, maff_press_urls)

    # 農水省報道発表リンク＆都道府県公表データ（殺処分実績・進捗）を反映
    enrich_with_progress_details(cases, press_links, maff_press_urls)

    # ローカルの市町村座標CSVから緯度・経度を付与
    coords_map = load_municipality_coords(COORDS_CSV)
    attach_coordinates(cases, coords_map)

    # PDF・個別発表・事例内容すべて変化がなければ出力・通知をスキップ
    if not args.force and not pdf_changed and not press_changed and cases == prev_cases:
        logger.info("進捗PDF・個別発表・県公表進捗に変動はありません。処理を終了します。")
        return

    output_data = {
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "source_page": BASE_URL,
        "source_pdf": pdf_url,
        "total_records": len(cases),
        "cases": cases,
    }

    with open(OUTPUT_JSON, "w", encoding="utf-8") as f:
        json.dump(output_data, f, ensure_ascii=False, indent=2)

    # 最新データを埋め込んだ単一HTML（index.html）を生成
    build_standalone_html(output_data)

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
            f"更新日時: {output_data['updated_at']}\n"
            f"出典PDF: {pdf_url}\n"
        )
        send_desktop_notification(notify_title, summary_text, is_priority=has_priority_new)
        send_gmail_alert(mail_subject, body, is_priority=has_priority_new)

    save_state(
        {
            "pdf_url": pdf_url,
            "pdf_hash": pdf_hash,
            "press_sig": press_sig,
            "last_updated": output_data["updated_at"],
        }
    )

    # ローカルPCからの実行時に GitHub Pages へも即反映
    publish_to_github_pages(
        [OUTPUT_HTML, OUTPUT_JSON, STATE_FILE],
        updated_at=output_data["updated_at"],
    )
    logger.info(f"JSON出力完了: {OUTPUT_JSON}（抽出件数: {len(cases)}件）")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        logger.exception("監視処理中に予期せぬエラーが発生しました。")
