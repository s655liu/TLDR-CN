"""Concurrent Chinese tech news RSS fetcher with topic & keyword filtering."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import re
import threading
from typing import Any, Dict, List, Optional
from urllib.parse import quote_plus

import feedparser
import requests

from src.config import CHINESE_TECH_FEEDS, Config, TOPIC_DEFINITIONS
from src.scraper import DEFAULT_HEADERS, clean_html_text, safe_http_get


def keyword_matches(keyword: str, text_lower: str) -> bool:
    """Use word-boundary matching for ASCII keywords and substring matching for CJK."""
    kw = keyword.lower()
    if kw.isascii():
        return re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", text_lower) is not None
    return kw in text_lower


# Backward-compatible alias
_keyword_matches = keyword_matches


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


CARNEY_TOPICS = {"carney_economy", "carney_policy"}
_CARNEY_CONTEXT_KEYWORDS = (
    "canada", "canadian", "ottawa", "prime minister", "liberal", "parliament",
    "tariff", "tariffs", "budget", "bank of canada", "cabinet", "arctic",
    "加拿大", "总理", "渥太华", "自由党", "关税", "预算", "新政", "议会",
)


def is_carney_article(
    title_lower: str,
    haystack_lower: str,
    feed_focus: Optional[List[str]] = None,
) -> bool:
    """Detect Mark Carney articles while avoiding false positives on unrelated names."""
    if feed_focus and any(t in CARNEY_TOPICS for t in feed_focus):
        return True
    if (
        keyword_matches("mark carney", haystack_lower)
        or "马克·卡尼" in haystack_lower
        or "马克卡尼" in haystack_lower
    ):
        return True
    has_surname = keyword_matches("carney", haystack_lower) or ("卡尼" in haystack_lower)
    if not has_surname:
        return False
    return any(keyword_matches(ctx, haystack_lower) for ctx in _CARNEY_CONTEXT_KEYWORDS)


# Backward-compatible alias
_is_carney_article = is_carney_article


def classify_topics(title: str, content: str, feed_focus: Optional[List[str]] = None) -> List[str]:
    """Classify a Chinese/English tech or Mark Carney article into topic buckets."""
    title_lower = title.lower()
    haystack = f"{title}\n{content}".lower()
    is_carney = is_carney_article(title_lower, haystack, feed_focus)
    scores: Dict[str, int] = {}

    if is_carney:
        # Score strictly between the two Mark Carney editions (excluding generic name tokens)
        generic_name_kws = {"mark carney", "carney", "马克·卡尼", "马克卡尼", "卡尼"}
        for topic_key in ("carney_economy", "carney_policy"):
            hits = 0
            for kw in TOPIC_DEFINITIONS[topic_key]["keywords"]:
                if kw.lower() in generic_name_kws:
                    continue
                if keyword_matches(kw, haystack):
                    hits += 2 if keyword_matches(kw, title_lower) else 1
            if hits > 0:
                scores[topic_key] = hits
        if scores:
            ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
            return [k for k, _ in ranked]
        if feed_focus:
            carney_focus = [t for t in feed_focus if t in CARNEY_TOPICS]
            if carney_focus:
                return carney_focus
        return ["carney_policy"]

    for topic_key, meta in TOPIC_DEFINITIONS.items():
        if topic_key in CARNEY_TOPICS:
            continue
        hits = 0
        for kw in meta["keywords"]:
            if keyword_matches(kw, haystack):
                # Title match carries extra weight
                hits += 2 if keyword_matches(kw, title_lower) else 1
        if hits > 0:
            scores[topic_key] = hits

    if scores:
        # Sort by match strength, return top 3 relevant topics
        ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
        return [k for k, _ in ranked[:3]]

    if feed_focus:
        return [feed_focus[0]]
    return ["tech"]


def _fetch_single_feed(
    feed_cfg: Dict[str, Any],
    limit_per_feed: int = 8,
    session: Optional[requests.Session] = None,
) -> Dict[str, Any]:
    """Fetch and parse a single RSS feed with timeout, size cap, and graceful error handling."""
    result: Dict[str, Any] = {
        "source_id": feed_cfg["id"],
        "source_name": feed_cfg["name"],
        "ok": False,
        "items": [],
        "error": None,
    }
    try:
        _, raw_bytes, _ = safe_http_get(
            feed_cfg["url"],
            timeout=Config.REQUEST_TIMEOUT,
            max_bytes=Config.MAX_RESPONSE_BYTES,
            headers=DEFAULT_HEADERS,
            session=session,
        )
        parsed = feedparser.parse(raw_bytes)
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
    per_source_buckets: List[List[Dict[str, Any]]] = []
    seen_urls = set()
    seen_titles = set()
    sources_report = []
    sources_ok = 0
    sources_failed = 0

    if not feeds:
        return {
            "items": [],
            "sources_ok": 0,
            "sources_failed": 0,
            "sources_report": [],
        }

    ordered_results: Dict[int, Dict[str, Any]] = {}
    thread_local = threading.local()
    created_sessions: List[requests.Session] = []
    sessions_lock = threading.Lock()

    def _run_feed(feed_cfg: Dict[str, Any]) -> Dict[str, Any]:
        sess = getattr(thread_local, "session", None)
        if sess is None:
            sess = requests.Session()
            sess.headers.update(DEFAULT_HEADERS)
            thread_local.session = sess
            with sessions_lock:
                created_sessions.append(sess)
        return _fetch_single_feed(feed_cfg, limit_per_feed, sess)

    try:
        with ThreadPoolExecutor(max_workers=min(8, max(1, len(feeds)))) as pool:
            futures = {pool.submit(_run_feed, f): idx for idx, f in enumerate(feeds)}
            for fut in as_completed(futures):
                ordered_results[futures[fut]] = fut.result()
    finally:
        for sess in created_sessions:
            try:
                sess.close()
            except Exception:
                pass

    # Process results in deterministic feed order
    for idx in range(len(feeds)):
        res = ordered_results[idx]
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

        bucket: List[Dict[str, Any]] = []
        for item in res["items"]:
            if topic and topic != "all" and not custom_keyword:
                if topic not in item["topics"]:
                    continue
            norm_title = item["title_zh"].strip().lower()
            if item["url"] in seen_urls or norm_title in seen_titles:
                continue
            seen_urls.add(item["url"])
            seen_titles.add(norm_title)
            bucket.append(item)
        if bucket:
            bucket.sort(key=lambda x: x.get("published_at", ""), reverse=True)
            per_source_buckets.append(bucket)

    # Round-robin across sources so no single high-frequency feed crowds out other topics/editions
    round_idx = 0
    while len(items) < max_total:
        added_this_round = False
        for bucket in per_source_buckets:
            if round_idx < len(bucket):
                items.append(bucket[round_idx])
                added_this_round = True
                if len(items) >= max_total:
                    break
        if not added_this_round:
            break
        round_idx += 1

    items.sort(key=lambda x: x.get("published_at", ""), reverse=True)

    return {
        "items": items,
        "sources_ok": sources_ok,
        "sources_failed": sources_failed,
        "sources_report": sources_report,
    }
