"""TL-DR CN — 中国科技新闻抓取、AI 摘要与邮件简报平台 (Flask App)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from flask import Flask, jsonify, render_template, request

from src.config import CHINESE_TECH_FEEDS, Config, DAILY_EDITIONS, TOPIC_DEFINITIONS
from src.crypto_utils import DigestSigner, sha256_fingerprint
from src.db import NewsDB
from src.emailer import build_digest_email, get_email_status, send_daily_editions, send_digest_email
from src.fetcher import fetch_chinese_tech_news
from src.nlp import analyze_article, get_active_provider
from src.scraper import is_valid_url, scrape_url


def run_fetch_pipeline(
    db: NewsDB,
    topic: str = "all",
    source_ids: Optional[List[str]] = None,
    custom_keyword: Optional[str] = None,
    limit_per_feed: int = 6,
    max_total: int = 20,
    use_llm: bool = True,
) -> Dict[str, Any]:
    """Shared fetch + summarize + store pipeline used by both web API and CLI."""
    started_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    fetched = fetch_chinese_tech_news(
        topic=topic,
        source_ids=source_ids,
        custom_keyword=custom_keyword,
        limit_per_feed=limit_per_feed,
        max_total=max_total,
    )

    pending: List[Dict[str, Any]] = []
    for item in fetched["items"]:
        content_hash = sha256_fingerprint(f"{item['title_zh']}\n{item['original_text']}")
        if db.get_by_url(item["url"]) or db.get_by_hash(content_hash):
            continue
        item["content_hash"] = content_hash
        pending.append(item)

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


def create_app(db_path: str = None, keys_dir: str = None) -> Flask:
    app = Flask(__name__)
    db = NewsDB(db_path=db_path)
    signer = DigestSigner(keys_dir=keys_dir)

    @app.route("/")
    def index():
        return render_template(
            "index.html",
            app_name=Config.APP_NAME,
            topics=TOPIC_DEFINITIONS,
            sources=CHINESE_TECH_FEEDS,
            default_email=Config.EMAIL_TO,
        )

    @app.route("/api/health", methods=["GET"])
    def health():
        return jsonify(
            {
                "up": True,
                "app_name": Config.APP_NAME,
                "ai": get_active_provider(),
                "email": get_email_status(),
                "rsa_key_fingerprint": signer.key_fingerprint(),
                "topics": TOPIC_DEFINITIONS,
                "sources": [
                    {
                        "id": s["id"],
                        "name": s["name"],
                        "focus": s["focus"],
                        "description": s["description"],
                    }
                    for s in CHINESE_TECH_FEEDS
                ],
                "stats": db.get_stats(),
            }
        )

    @app.route("/api/articles", methods=["GET"])
    def list_articles():
        topic = request.args.get("topic", "all").strip()
        sentiment = request.args.get("sentiment", "all").strip()
        source_id = request.args.get("source", "all").strip()
        query = request.args.get("q", "").strip()
        bookmarked_only = request.args.get("bookmarked", "false").lower() in ("1", "true", "yes")
        limit = min(max(int(request.args.get("limit", "40")), 1), 100)
        offset = max(int(request.args.get("offset", "0")), 0)

        articles = db.list_articles(
            topic=topic,
            sentiment=sentiment,
            source_id=source_id,
            query=query,
            bookmarked_only=bookmarked_only,
            limit=limit,
            offset=offset,
        )
        return jsonify(
            {
                "articles": articles,
                "count": len(articles),
                "stats": db.get_stats(),
                "ai": get_active_provider(),
            }
        )

    @app.route("/api/fetch", methods=["POST"])
    def fetch_news():
        body = request.get_json(silent=True) or {}
        topic = str(body.get("topic", "all")).strip()
        source_ids = body.get("sources") or None
        custom_keyword = (body.get("keyword") or "").strip() or None
        limit_per_feed = min(max(int(body.get("limit_per_feed", 6)), 1), 20)
        max_total = min(max(int(body.get("max_total", 20)), 1), 60)
        use_llm = bool(body.get("use_llm", True))

        res = run_fetch_pipeline(
            db=db,
            topic=topic,
            source_ids=source_ids,
            custom_keyword=custom_keyword,
            limit_per_feed=limit_per_feed,
            max_total=max_total,
            use_llm=use_llm,
        )
        return jsonify(
            {
                "success": True,
                **res,
                "ai": get_active_provider(),
                "stats": db.get_stats(),
            }
        )

    @app.route("/api/analyze", methods=["POST"])
    def analyze_custom():
        """Classic TL-DR endpoint: paste any URL or Chinese text for instant TL;DR."""
        body = request.get_json(silent=True) or {}
        input_data = str(body.get("input_data", "")).strip()
        force = bool(body.get("force", False))
        use_llm = bool(body.get("use_llm", True))

        if not input_data:
            return jsonify({"success": False, "error": "请输入新闻链接或正文内容。"}), 400

        url_used = is_valid_url(input_data)
        if url_used:
            existing = db.get_by_url(input_data)
            if existing and not force:
                return jsonify({"success": True, "cached": True, "article": existing})
            try:
                scraped = scrape_url(input_data)
            except Exception as exc:
                return jsonify({"success": False, "error": f"抓取网页失败：{exc}"}), 400
            title = scraped["title"]
            raw_text = scraped["content"]
            url = scraped["url"]
            source_name = "网页抓取 · TL-DR CN"
        else:
            lines = [ln.strip() for ln in input_data.splitlines() if ln.strip()]
            title = lines[0][:90] if lines else "自定义文章"
            raw_text = input_data
            content_hash_preview = sha256_fingerprint(raw_text)
            url = f"custom://tldr/{content_hash_preview[:16]}"
            source_name = "手动粘贴 · TL-DR CN"

        content_hash = sha256_fingerprint(f"{title}\n{raw_text}")
        if not force:
            cached = db.get_by_hash(content_hash)
            if cached:
                return jsonify({"success": True, "cached": True, "article": cached})

        nlp_res = analyze_article(title=title, text=raw_text, use_llm=use_llm)
        record = {
            "content_hash": content_hash,
            "url": url,
            "source_id": "custom",
            "source_name": source_name,
            "title_zh": title,
            "original_text": raw_text[:12000],
            "published_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "is_custom": True,
            **nlp_res,
        }
        saved = db.upsert_article(record, force_update=force)
        return jsonify(
            {
                "success": True,
                "cached": False,
                "article": saved["article"],
                "stats": db.get_stats(),
            }
        )

    @app.route("/api/articles/<int:article_id>/reanalyze", methods=["POST"])
    def reanalyze_article(article_id: int):
        existing = db.get_by_id(article_id)
        if not existing:
            return jsonify({"success": False, "error": "未找到该文章"}), 404

        body = request.get_json(silent=True) or {}
        use_llm = bool(body.get("use_llm", True))
        scrape_full = bool(body.get("scrape_full", False))

        raw_text = existing["original_text"]
        title = existing["title_zh"]
        if scrape_full and is_valid_url(existing["url"]):
            try:
                scraped = scrape_url(existing["url"])
                if len(scraped["content"]) > len(raw_text):
                    raw_text = scraped["content"]
            except Exception:
                pass

        nlp_res = analyze_article(
            title=title,
            text=raw_text,
            seed_topics=existing.get("topics"),
            use_llm=use_llm,
        )
        updated_payload = {
            **existing,
            "original_text": raw_text,
            **nlp_res,
        }
        saved = db.upsert_article(updated_payload, force_update=True)
        return jsonify({"success": True, "article": saved["article"]})

    @app.route("/api/articles/<int:article_id>/bookmark", methods=["POST"])
    def toggle_bookmark(article_id: int):
        updated = db.toggle_bookmark(article_id)
        if not updated:
            return jsonify({"success": False, "error": "未找到该文章"}), 404
        return jsonify({"success": True, "article": updated, "stats": db.get_stats()})

    @app.route("/api/articles/<int:article_id>", methods=["DELETE"])
    def delete_article(article_id: int):
        deleted = db.delete_article(article_id)
        if not deleted:
            return jsonify({"success": False, "error": "未找到该文章"}), 404
        return jsonify({"success": True, "stats": db.get_stats()})

    @app.route("/api/digest/sign", methods=["POST"])
    def sign_digest():
        body = request.get_json(silent=True) or {}
        topic = str(body.get("topic", "all")).strip()
        bookmarked_only = bool(body.get("bookmarked_only", False))
        limit = min(max(int(body.get("limit", 10)), 1), 30)

        articles = db.list_articles(
            topic=topic,
            bookmarked_only=bookmarked_only,
            limit=limit,
        )
        signed = signer.sign_digest(articles, topic=topic)
        return jsonify({"success": True, **signed})

    @app.route("/api/digest/verify", methods=["POST"])
    def verify_digest():
        body = request.get_json(silent=True) or {}
        digest_payload = body.get("digest")
        signature_b64 = body.get("signature_b64", "")
        public_key_pem = body.get("public_key_pem") or None

        if not isinstance(digest_payload, dict) or not signature_b64:
            return (
                jsonify({"success": False, "error": "缺少 digest 或 signature_b64 参数。"}),
                400,
            )
        result = signer.verify_digest(digest_payload, signature_b64, public_key_pem)
        return jsonify({"success": True, **result})

    @app.route("/api/email/preview", methods=["POST"])
    def preview_email():
        body = request.get_json(silent=True) or {}
        topic = str(body.get("topic", "all")).strip()
        bookmarked_only = bool(body.get("bookmarked_only", False))
        limit = min(max(int(body.get("limit", 12)), 1), 30)

        articles = db.list_articles(
            topic=topic,
            bookmarked_only=bookmarked_only,
            limit=limit,
        )
        signed = signer.sign_digest(articles, topic=topic)
        rendered = build_digest_email(
            articles=articles,
            topic=topic,
            key_fingerprint=signed["key_fingerprint"],
            payload_sha256=signed["payload_sha256"],
        )
        return jsonify(
            {
                "success": True,
                "count": len(articles),
                "email_status": get_email_status(),
                **rendered,
            }
        )

    @app.route("/api/email/send", methods=["POST"])
    def send_email():
        body = request.get_json(silent=True) or {}
        topic = str(body.get("topic", "all")).strip()
        bookmarked_only = bool(body.get("bookmarked_only", False))
        limit = min(max(int(body.get("limit", 12)), 1), 30)
        to_email = (body.get("to_email") or Config.EMAIL_TO).strip()
        fetch_first = bool(body.get("fetch_first", False))

        if fetch_first:
            run_fetch_pipeline(db=db, topic=topic, limit_per_feed=4, max_total=limit)

        articles = db.list_articles(
            topic=topic,
            bookmarked_only=bookmarked_only,
            limit=limit,
        )
        if not articles:
            return jsonify({"success": False, "error": "当前没有可发送的新闻，请先点击抓取新闻。"}), 400

        signed = signer.sign_digest(articles, topic=topic)
        try:
            result = send_digest_email(
                articles=articles,
                to_email=to_email,
                topic=topic,
                key_fingerprint=signed["key_fingerprint"],
                payload_sha256=signed["payload_sha256"],
            )
            return jsonify({"success": True, **result})
        except (ValueError, RuntimeError) as exc:
            return jsonify({"success": False, "error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"success": False, "error": f"邮件发送失败：{exc}"}), 502

    @app.route("/api/email/send-daily", methods=["POST"])
    def send_daily_batch():
        """Fetch fresh news and send all 7 themed TL-DR CN daily editions (5 CN Tech + 2 Mark Carney)."""
        body = request.get_json(silent=True) or {}
        to_email = (body.get("to_email") or Config.EMAIL_TO).strip()
        per_edition = min(max(int(body.get("per_edition", 5)), 1), 10)
        fetch_first = bool(body.get("fetch_first", True))
        dry_run = bool(body.get("dry_run", False))

        if fetch_first:
            run_fetch_pipeline(
                db=db,
                topic="all",
                limit_per_feed=7,
                max_total=max(per_edition * 14, 70),
            )

        try:
            batch = send_daily_editions(
                db=db,
                signer=signer,
                to_email=to_email,
                per_edition=per_edition,
                dry_run=dry_run,
            )
            return jsonify({"success": True, **batch, "editions_meta": DAILY_EDITIONS})
        except (ValueError, RuntimeError) as exc:
            return jsonify({"success": False, "error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"success": False, "error": f"批量发送失败：{exc}"}), 502

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host=Config.HOST, port=Config.PORT, debug=Config.DEBUG)
