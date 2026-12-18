"""Concurrent Chinese tech news RSS fetcher with topic & keyword filtering."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote_plus

import feedparser
import requests

from src.config import CHINESE_TECH_FEEDS, Config, TOPIC_DEFINITIONS
from src.scraper import DEFAULT_HEADERS, clean_html_text


def _keyword_matches(keyword: str, text_lower: str) -> bool:
    """Use word-boundary matching for ASCII keywords and substring matching for CJK."""
    kw = keyword.lower()
    if kw.isascii():
        return re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", text_lower) is not None
    return kw in text_lower


def _parse_published(entry: Any) -> str:
    """Normalize RSS entry publish timestamp to ISO-8601 UTC."""
    for field in ("published", "updated"):
        raw = entry.get(field)
        if raw:
            try:
                dt = parsedate_to_datetime(raw)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            except Exception:
                pass
    for struct_field in ("published_parsed", "updated_parsed"):
        parsed = entry.get(struct_field)
        if parsed:
            try:
                dt = datetime(*parsed[:6], tzinfo=timezone.utc)
                return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            except Exception:
                pass
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def classify_topics(title: str, content: str, feed_focus: Optional[List[str]] = None) -> List[str]:
    """Classify a Chinese/English tech article into one or more topic buckets."""
    title_lower = title.lower()
    haystack = f"{title}\n{content}".lower()
    scores: Dict[str, int] = {}

    for topic_key, meta in TOPIC_DEFINITIONS.items():
        hits = 0
        for kw in meta["keywords"]:
            if _keyword_matches(kw, haystack):
                # Title match carries extra weight
                hits += 2 if _keyword_matches(kw, title_lower) else 1
        if hits > 0:
            scores[topic_key] = hits

    if scores:
        # Sort by match strength, return top 3 relevant topics
        ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
        return [k for k, _ in ranked[:3]]

    if feed_focus:
        return [feed_focus[0]]
    return ["tech"]


def _fetch_single_feed(feed_cfg: Dict[str, Any], limit_per_feed: int = 8) -> Dict[str, Any]:
    """Fetch and parse a single RSS feed with timeout and graceful error handling."""
    result: Dict[str, Any] = {
        "source_id": feed_cfg["id"],
        "source_name": feed_cfg["name"],
        "ok": False,
        "items": [],
        "error": None,
    }
    try:
        resp = requests.get(
            feed_cfg["url"],
            headers=DEFAULT_HEADERS,
            timeout=Config.REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        parsed = feedparser.parse(resp.content)
        entries = parsed.entries[:limit_per_feed]

        for entry in entries:
            title = clean_html_text(entry.get("title", "")).strip()
            link = (entry.get("link") or "").strip()
            if not title or not link:
                continue

            # Extract richest available body from RSS entry
            raw_body = ""
            if entry.get("content"):
                raw_body = entry["content"][0].get("value", "")
            if not raw_body:
                raw_body = entry.get("summary") or entry.get("description") or ""

            body = clean_html_text(raw_body)
            if len(body) < 20:
                body = title

            topics = classify_topics(title, body, feed_cfg.get("focus"))
            result["items"].append(
                {
                    "url": link,
                    "source_id": feed_cfg["id"],
                    "source_name": feed_cfg["name"],
                    "title_zh": title,
                    "original_text": body[:8000],
                    "topics": topics,
                    "published_at": _parse_published(entry),
                }
            )
        result["ok"] = True
    except Exception as exc:
        result["error"] = str(exc)
    return result


def build_custom_search_feed(keyword: str) -> Dict[str, Any]:
    """Build a dynamic Google News Simplified Chinese RSS feed for a custom query."""
    encoded = quote_plus(keyword.strip())
    return {
        "id": "gnews_custom",
        "name": f"Google News 中文 · {keyword.strip()}",
        "url": f"https://news.google.com/rss/search?q={encoded}&hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
        "focus": ["tech"],
        "description": f"Custom Chinese news search for '{keyword.strip()}'",
    }


def fetch_chinese_tech_news(
    topic: str = "all",
    source_ids: Optional[List[str]] = None,
    custom_keyword: Optional[str] = None,
    limit_per_feed: int = 8,
    max_total: int = 30,
) -> Dict[str, Any]:
    """Concurrently fetch Chinese tech news across configured RSS sources."""
    feeds = list(CHINESE_TECH_FEEDS)

    if source_ids:
        selected = set(source_ids)
        feeds = [f for f in feeds if f["id"] in selected]
    elif topic and topic != "all":
        feeds = [f for f in feeds if topic in f.get("focus", [])]

    if custom_keyword and custom_keyword.strip():
        feeds = [build_custom_search_feed(custom_keyword)]

    items: List[Dict[str, Any]] = []
    seen_urls = set()
    seen_titles = set()
    sources_report = []
    sources_ok = 0
    sources_failed = 0

    with ThreadPoolExecutor(max_workers=min(6, max(1, len(feeds)))) as pool:
        futures = {pool.submit(_fetch_single_feed, f, limit_per_feed): f for f in feeds}
        for fut in as_completed(futures):
            res = fut.result()
            sources_report.append(
                {
                    "source_id": res["source_id"],
                    "source_name": res["source_name"],
                    "ok": res["ok"],
                    "fetched": len(res["items"]),
                    "error": res["error"],
                }
            )
            if res["ok"]:
                sources_ok += 1
            else:
                sources_failed += 1

            for item in res["items"]:
                if topic and topic != "all" and not custom_keyword:
                    if topic not in item["topics"]:
                        continue
                norm_title = item["title_zh"].strip().lower()
                if item["url"] in seen_urls or norm_title in seen_titles:
                    continue
                seen_urls.add(item["url"])
                seen_titles.add(norm_title)
                items.append(item)

    # Sort newest first and cap total
    items.sort(key=lambda x: x.get("published_at", ""), reverse=True)
    items = items[:max_total]

    return {
        "items": items,
        "sources_ok": sources_ok,
        "sources_failed": sources_failed,
        "sources_report": sources_report,
    }
