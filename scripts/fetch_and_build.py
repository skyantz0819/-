"""
每日設計靈感誌 — 自動抓取 RSS、擷取不重複真實圖片並產出靜態 JSON 資料。
執行後輸出：
  - site/data/latest.json
  - site/data/archive/YYYY-MM-DD.json
  - site/data/index.json
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

import feedparser
import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "sources.json"
DATA_DIR = ROOT / "site" / "data"
ARCHIVE_DIR = DATA_DIR / "archive"
USED_URLS_PATH = DATA_DIR / "seen_urls.json"

TAIPEI_TZ = dt.timezone(dt.timedelta(hours=8))
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36 DesignDailyBot/1.0"
    ),
    "Accept-Language": "en-US,en;q=0.9,zh-TW;q=0.8",
}

BAD_IMAGE_PATTERNS = re.compile(
    r"(logo|icon|avatar|sprite|badge|button|pixel|tracker|ads?|banner-ad|"
    r"placeholder|default-thumb|blank\.|spacer\.|1x1|gravatar|newsletter|subscribe|"
    r"wp-content/plugins|emoji|svg(\?|$)|\.gif(\?|$))",
    re.IGNORECASE,
)


def normalize_img_url(raw: str, base_url: str) -> str | None:
    if not raw:
        return None
    raw = raw.strip()
    if raw.startswith("data:"):
        return None
    if raw.startswith("//"):
        raw = "https:" + raw
    full = urljoin(base_url, raw)
    parsed = urlparse(full)
    if parsed.scheme not in ("http", "https"):
        return None
    if BAD_IMAGE_PATTERNS.search(full):
        return None
    return full


def strip_size_suffix(url: str) -> str:
    """用於避免把同一張圖的不同縮圖尺寸當作兩張不同的圖。"""
    p = urlparse(url)
    path = re.sub(r"-\d{2,4}x\d{2,4}(?=\.(?:jpe?g|png|webp)$)", "", p.path, flags=re.I)
    return f"{p.netloc}{path}".lower()


def pick_best_from_srcset(srcset: str, base_url: str) -> str | None:
    candidates = []
    for part in srcset.split(","):
        tokens = part.strip().split()
        if not tokens:
            continue
        url = normalize_img_url(tokens[0], base_url)
        if not url:
            continue
        width = 0
        if len(tokens) > 1 and tokens[1].endswith("w"):
            try:
                width = int(tokens[1][:-1])
            except ValueError:
                width = 0
        candidates.append((width, url))
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1]


def extract_real_images(entry: dict, article_url: str, max_images: int = 2) -> list[str]:
    """
    優先順序：
    1. 原始文章 HTML 中的 og:image / twitter:image / 正文內大圖（<article> / <main>）
    2. RSS entry 自帶的 media:content / enclosure / content:encoded 圖片
    嚴格去重（同一張圖的不同縮圖尺寸只留一張）。
    """
    found: list[str] = []
    seen_keys: set[str] = set()

    def add_candidate(raw_url: str | None):
        if not raw_url or len(found) >= max_images:
            return
        url = normalize_img_url(raw_url, article_url)
        if not url:
            return
        key = strip_size_suffix(url)
        if key in seen_keys:
            return
        seen_keys.add(key)
        found.append(url)

    # 1. 嘗試讀取原始文章 HTML 撈取高品質主圖與內文實拍圖
    try:
        resp = requests.get(article_url, headers=HEADERS, timeout=12)
        if resp.ok and "text/html" in resp.headers.get("Content-Type", ""):
            soup = BeautifulSoup(resp.text, "html.parser")

            # og:image / twitter:image
            for selector, attr in [
                ('meta[property="og:image:secure_url"]', "content"),
                ('meta[property="og:image"]', "content"),
                ('meta[name="twitter:image"]', "content"),
            ]:
                for tag in soup.select(selector):
                    add_candidate(tag.get(attr))

            # 正文內大圖
            container = soup.select_one("article") or soup.select_one("main") or soup.body
            if container:
                for img in container.select("img"):
                    if len(found) >= max_images:
                        break
                    # 跳過明確標示過小的縮圖
                    try:
                        w = int(str(img.get("width", "")).replace("px", ""))
                        h = int(str(img.get("height", "")).replace("px", ""))
                        if (0 < w < 380) or (0 < h < 240):
                            continue
                    except ValueError:
                        pass

                    best = None
                    if img.get("srcset"):
                        best = pick_best_from_srcset(img["srcset"], article_url)
                    if not best:
                        best = (
                            img.get("data-src")
                            or img.get("data-lazy-src")
                            or img.get("data-original")
                            or img.get("src")
                        )
                    add_candidate(best)
    except Exception:
        pass

    # 2. 若文章頁面防爬或圖數不足，從 RSS 欄位補抓
    if len(found) < max_images:
        for media in entry.get("media_content", []) or []:
            add_candidate(media.get("url"))
        for enc in entry.get("enclosures", []) or []:
            if "image" in (enc.get("type") or ""):
                add_candidate(enc.get("href") or enc.get("url"))

        html_blobs = []
        if entry.get("content"):
            html_blobs.extend(c.get("value", "") for c in entry["content"])
        if entry.get("summary"):
            html_blobs.append(entry["summary"])
        for blob in html_blobs:
            if len(found) >= max_images:
                break
            soup = BeautifulSoup(blob, "html.parser")
            for img in soup.select("img"):
                if len(found) >= max_images:
                    break
                best = None
                if img.get("srcset"):
                    best = pick_best_from_srcset(img["srcset"], article_url)
                add_candidate(best or img.get("src"))

    return found[:max_images]


def clean_text(raw_html: str) -> str:
    if not raw_html:
        return ""
    soup = BeautifulSoup(raw_html, "html.parser")
    text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
    return text.strip()


def make_gemini_description(
    client,
    category_name: str,
    title: str,
    source_name: str,
    excerpt: str,
) -> str:
    """用 Gemini API 產生 3–4 句繁體中文視覺美學賞析；若未設定 Key 則回傳整理後的摘要。"""
    if not client:
        return excerpt[:220] + ("…" if len(excerpt) > 220 else "")

    prompt = (
        f"你是一位簡潔務實的設計雜誌編輯。請根據以下作品資訊，用繁體中文（台灣用語）寫一段 "
        f"3 到 4 句（約 70–110 字）的視覺與概念說明。\n"
        f"重點放在：構圖/輪廓、光影/色彩、材質/字體與值得作為美學參考的地方。"
        f"避免行銷浮誇字眼、避免技術或財經分析，不要加標題或條列，直接輸出一段完整敘述。\n\n"
        f"分類：{category_name}\n"
        f"標題：{title}\n"
        f"來源：{source_name}\n"
        f"原文摘要：{excerpt[:600]}"
    )
    try:
        resp = client.models.generate_content(
            model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
            contents=prompt,
        )
        out = (resp.text or "").strip().replace("\n", "")
        if out:
            return out
    except Exception as exc:
        print(f"  [warn] Gemini 摘要失敗 ({title}): {exc}")
    return excerpt[:220] + ("…" if len(excerpt) > 220 else "")


def load_seen_urls() -> list[str]:
    if USED_URLS_PATH.exists():
        try:
            data = json.loads(USED_URLS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except Exception:
            pass
    return []


def build():
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    now = dt.datetime.now(TAIPEI_TZ)
    today_str = now.strftime("%Y-%m-%d")
    updated_label = now.strftime("%Y.%m.%d %H:%M CST")

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    gemini_client = None
    if api_key:
        try:
            from google import genai
            gemini_client = genai.Client(api_key=api_key)
            print("[info] 已啟用 Gemini API 產生繁中視覺賞析。")
        except Exception as exc:
            print(f"[warn] 初始化 Gemini API 失敗，改用原文摘要：{exc}")
    else:
        print("[info] 未設定 GEMINI_API_KEY，將直接使用清理後的原文摘要。")

    seen_list = load_seen_urls()
    seen_set = set(seen_list)
    new_seen: list[str] = []

    all_items: list[dict] = []
    categories_out: list[dict] = []
    item_seq = 1

    for cat in config["categories"]:
        cat_id = cat["id"]
        cat_name = cat["name"]
        limit = int(cat.get("limit", 5))
        excludes = [k.lower() for k in cat.get("exclude_keywords", [])]
        print(f"\n=== 處理分類：{cat_name} (目標 {limit} 則) ===")

        categories_out.append({
            "id": cat_id,
            "name": cat_name,
            "en": cat["en"],
            "subtitle": cat["subtitle"],
        })

        collected = []
        cat_seen_links: set[str] = set()

        for feed_cfg in cat["feeds"]:
            if len(collected) >= limit:
                break
            feed_name = feed_cfg["name"]
            feed_url = feed_cfg["url"]
            try:
                resp = requests.get(feed_url, headers=HEADERS, timeout=15)
                if not resp.ok:
                    print(f"  [skip] {feed_name} HTTP {resp.status_code}")
                    continue
                parsed = feedparser.parse(resp.content)
            except Exception as exc:
                print(f"  [skip] {feed_name} 讀取失敗：{exc}")
                continue

            for entry in parsed.entries[:25]:
                if len(collected) >= limit:
                    break
                link = (entry.get("link") or "").strip()
                title = clean_text(entry.get("title") or "")
                if not link or not title:
                    continue
                if link in cat_seen_links or link in seen_set:
                    continue

                excerpt = clean_text(entry.get("summary") or "")
                if entry.get("content"):
                    excerpt = clean_text(entry["content"][0].get("value", "")) or excerpt

                # 排除新聞、年終回顧、研究報告等不符合美學參考的條目
                hay = f"{title} {excerpt[:200]}".lower()
                if any(kw in hay for kw in excludes):
                    continue

                images = extract_real_images(entry, link, max_images=2)
                if not images:
                    # 沒有真實圖片就跳過，絕不放重複假圖
                    continue

                desc = make_gemini_description(
                    gemini_client, cat_name, title, feed_name, excerpt
                )
                uid = hashlib.md5(link.encode("utf-8")).hexdigest()[:10]
                collected.append({
                    "id": uid,
                    "index": item_seq,
                    "cat": cat_id,
                    "title": title,
                    "source": feed_name,
                    "url": link,
                    "images": images,
                    "desc": desc,
                    "published": entry.get("published", "")[:25],
                })
                cat_seen_links.add(link)
                new_seen.append(link)
                item_seq += 1
                print(f"  [+] ({len(images)} 圖) {title[:55]}")
                time.sleep(0.35)

        all_items.extend(collected)

    payload = {
        "date": today_str,
        "updatedAt": updated_label,
        "categories": categories_out,
        "items": all_items,
    }

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)

    (DATA_DIR / "latest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (ARCHIVE_DIR / f"{today_str}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # 更新存檔日期清單（新到舊，保留最近 90 天）
    dates = sorted(
        (p.stem for p in ARCHIVE_DIR.glob("*.json") if re.match(r"^\d{4}-\d{2}-\d{2}$", p.stem)),
        reverse=True,
    )[:90]
    (DATA_DIR / "index.json").write_text(
        json.dumps({"dates": dates, "latest": today_str}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # 記錄已收錄網址（保留最近 1200 筆避免重複推送）
    merged_seen = (new_seen + [u for u in seen_list if u not in set(new_seen)])[:1200]
    USED_URLS_PATH.write_text(
        json.dumps(merged_seen, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(f"\n完成：共收錄 {len(all_items)} 則真實圖片作品，已輸出至 site/data/latest.json")


if __name__ == "__main__":
    build()
