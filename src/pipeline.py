"""Shared fetch + summarize + store pipeline used by both the Flask API and CLI."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from src.crypto_utils import sha256_fingerprint
from src.db import NewsDB
from src.fetcher import fetch_chinese_tech_news
from src.nlp import analyze_article, get_active_provider


def run_fetch_pipeline(
    db: NewsDB,
    topic: str = "all",
    source_ids: Optional[List[str]] = None,
    custom_keyword: Optional[str] = None,
    limit_per_feed: int = 6,
    max_total: int = 20,
    use_llm: bool = True,
) -> Dict[str, Any]:
    """Fetch RSS news, deduplicate against SQLite before capping, analyze, and persist."""
    started_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    # Fetch an over-provisioned pool so already-cached items do not crowd out new articles
    fetch_cap = max(max_total * 2, max_total + 15)
    fetched = fetch_chinese_tech_news(
        topic=topic,
        source_ids=source_ids,
        custom_keyword=custom_keyword,
        limit_per_feed=limit_per_feed,
        max_total=fetch_cap,
    )

    pending: List[Dict[str, Any]] = []
    seen_hashes = set()
    for item in fetched["items"]:
        content_hash = sha256_fingerprint(f"{item['title_zh']}\n{item['original_text']}")
        if content_hash in seen_hashes:
            continue
        if db.get_by_url(item["url"]) or db.get_by_hash(content_hash):
            continue
        seen_hashes.add(content_hash)
        item["content_hash"] = content_hash
        pending.append(item)
        if len(pending) >= max_total:
            break

    def _process(item: Dict[str, Any]) -> Dict[str, Any]:
        nlp_res = analyze_article(
            title=item["title_zh"],
            text=item["original_text"],
            seed_topics=item.get("topics"),
            use_llm=use_llm,
        )
        return {**item, **nlp_res, "is_custom": False}

    workers = 3 if (use_llm and get_active_provider()["provider"] != "offline") else 6
    new_articles: List[Dict[str, Any]] = []
    if pending:
        with ThreadPoolExecutor(max_workers=min(workers, len(pending))) as pool:
            analyzed_items = list(pool.map(_process, pending))
        for art in analyzed_items:
            saved = db.upsert_article(art, force_update=False)
            if saved.get("created"):
                new_articles.append(saved["article"])

    db.record_fetch_run(
        started_at=started_at,
        topic_filter=custom_keyword or topic,
        total_fetched=len(fetched["items"]),
        new_added=len(new_articles),
        sources_ok=fetched["sources_ok"],
        sources_failed=fetched["sources_failed"],
        details={"sources": fetched["sources_report"]},
    )

    return {
        "total_fetched": len(fetched["items"]),
        "new_added": len(new_articles),
        "sources_ok": fetched["sources_ok"],
        "sources_failed": fetched["sources_failed"],
        "sources_report": fetched["sources_report"],
        "new_articles": new_articles,
    }
