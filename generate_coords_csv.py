import csv
import io
import requests

# Code for FUKUI 公開の全国自治体オープンデータ（UTF-8 CSV）
SOURCE_URL = "https://code4fukui.github.io/localgovjp/localgovjp-utf8.csv"
OUTPUT_CSV = "municipalities_coords.csv"


def main() -> None:
    print(f"オープンデータを取得中: {SOURCE_URL}")
    resp = requests.get(SOURCE_URL, timeout=30)
    resp.raise_for_status()
    resp.encoding = "utf-8-sig"

    reader = csv.DictReader(io.StringIO(resp.text))
    rows = []

    for row in reader:
        pref = (row.get("pref") or "").strip()
        city = (row.get("city") or "").strip()
        lat = (row.get("lat") or "").strip()
        lng = (row.get("lng") or "").strip()

        if pref and city and lat and lng:
            rows.append(
                {
                    "都道府県名": pref,
                    "市区町村名": city,
                    "緯度": lat,
                    "経度": lng,
                }
            )

    with open(OUTPUT_CSV, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["都道府県名", "市区町村名", "緯度", "経度"])
        writer.writeheader()
        writer.writerows(rows)

    print(f"生成完了: {OUTPUT_CSV}（{len(rows)}自治体）")


if __name__ == "__main__":
    main()
