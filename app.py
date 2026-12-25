"""TL-DR CN — 中国科技新闻抓取、AI 摘要与邮件简报平台 (Flask App)."""

from datetime import datetime, timezone
import html
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

from flask import Flask, jsonify, render_template, request

from src.config import CHINESE_TECH_FEEDS, Config, DAILY_EDITIONS, TOPIC_DEFINITIONS
from src.crypto_utils import DigestSigner, sha256_fingerprint
from src.db import NewsDB
from src.emailer import build_digest_email, get_email_status, send_daily_editions, send_digest_email
from src.nlp import (
    analyze_article,
    clear_runtime_ai_override,
    get_active_provider,
    get_ai_config_details,
    set_runtime_ai_override,
)
from src.pipeline import run_fetch_pipeline
from src.scraper import is_valid_url, scrape_url
from src.subscribers import SubscriberStore

_VALID_TOPICS = {"all", *TOPIC_DEFINITIONS.keys()}
_VALID_SENTIMENTS = {"all", "positive", "neutral", "negative"}


def _get_json_body() -> Tuple[Optional[Dict[str, Any]], Optional[Tuple[Any, int]]]:
    """Safely parse request JSON body as a dict; reject non-object payloads with 400."""
    raw_len = request.content_length or 0
    if raw_len == 0 and not request.data:
        return {}, None
    parsed = request.get_json(silent=True)
    if parsed is None:
        return None, (jsonify({"success": False, "error": "请求体必须为合法的 JSON 对象。"}), 400)
    if not isinstance(parsed, dict):
        return None, (jsonify({"success": False, "error": "请求体必须为 JSON 对象（非数组或纯值）。"}), 400)
    return parsed, None


def _parse_int_param(
    raw: Any,
    *,
    default: int,
    min_val: int,
    max_val: int,
    name: str,
) -> Tuple[Optional[int], Optional[Tuple[Any, int]]]:
    if raw is None or raw == "":
        return default, None
    if isinstance(raw, bool):
        return None, (jsonify({"success": False, "error": f"参数 {name} 必须为整数。"}), 400)
    try:
        value = int(raw)
    except (ValueError, TypeError):
        return None, (jsonify({"success": False, "error": f"参数 {name} 必须为整数。"}), 400)
    return min(max(value, min_val), max_val), None


def create_app(db_path: str = None, keys_dir: str = None) -> Flask:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024  # 2 MB max request body
    db = NewsDB(db_path=db_path)
    signer = DigestSigner(keys_dir=keys_dir)
    subscriber_store = SubscriberStore(db=db)

    # Restore saved AI provider/model override from SQLite (isolated per app instance)
    clear_runtime_ai_override()
    saved_ai_provider = db.get_setting("ai_provider")
    saved_ai_model = db.get_setting("ai_model")
    if saved_ai_provider or saved_ai_model:
        try:
            set_runtime_ai_override(provider=saved_ai_provider, model=saved_ai_model)
        except ValueError:
            clear_runtime_ai_override()

    @app.before_request
    def _csrf_and_content_type_guard():
        if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
            return None
        if not request.path.startswith("/api/"):
            return None

        # Reject cross-site browser requests (mitigates local-server CSRF)
        sec_fetch_site = (request.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sec_fetch_site and sec_fetch_site not in ("same-origin", "none"):
            return jsonify({"success": False, "error": "已拒绝跨站请求（CSRF 防护）。"}), 403

        origin = (request.headers.get("Origin") or "").strip()
        if origin:
            origin_host = urlparse(origin).netloc.lower()
            if origin_host and origin_host != request.host.lower():
                return jsonify({"success": False, "error": "已拒绝跨来源请求（Origin 不匹配）。"}), 403

        # Reject non-JSON request bodies (e.g., CORS-safelisted text/plain or form-urlencoded)
        if request.data and not request.is_json:
            return jsonify({"success": False, "error": "Content-Type 必须为 application/json。"}), 415
        return None

    @app.errorhandler(404)
    def _handle_404(err):
        if request.path.startswith("/api/"):
            return jsonify({"success": False, "error": "接口不存在。"}), 404
        return err

    @app.errorhandler(405)
    def _handle_405(err):
        if request.path.startswith("/api/"):
            return jsonify({"success": False, "error": "不支持的 HTTP 方法。"}), 405
        return err

    @app.errorhandler(413)
    def _handle_413(err):
        if request.path.startswith("/api/"):
            return jsonify({"success": False, "error": "请求内容过大（上限 2MB）。"}), 413
        return err

    @app.errorhandler(500)
    def _handle_500(err):
        if request.path.startswith("/api/"):
            return jsonify({"success": False, "error": "服务器内部错误。"}), 500
        return err

    @app.route("/")
    def index():
        return render_template(
            "index.html",
            app_name=Config.APP_NAME,
            topics=TOPIC_DEFINITIONS,
            editions=DAILY_EDITIONS,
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
                "ai_config": get_ai_config_details(),
                "max_articles": Config.MAX_ARTICLES,
                "email": get_email_status(),
                "subscribers": subscriber_store.status(),
                "editions": DAILY_EDITIONS,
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

        if topic not in _VALID_TOPICS:
            return jsonify({"success": False, "error": f"无效的主题筛选：{topic}"}), 400
        if sentiment not in _VALID_SENTIMENTS:
            return jsonify({"success": False, "error": f"无效的情绪筛选：{sentiment}"}), 400

        limit, err = _parse_int_param(
            request.args.get("limit", str(Config.MAX_ARTICLES)),
            default=Config.MAX_ARTICLES,
            min_val=1,
            max_val=Config.MAX_ARTICLES,
            name="limit",
        )
        if err:
            return err
        offset, err = _parse_int_param(
            request.args.get("offset", "0"), default=0, min_val=0, max_val=100000, name="offset"
        )
        if err:
            return err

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
                "max_articles": Config.MAX_ARTICLES,
                "stats": db.get_stats(),
                "ai": get_active_provider(),
            }
        )

    @app.route("/api/ai/config", methods=["GET"])
    def get_ai_config():
        return jsonify({"success": True, **get_ai_config_details()})

    @app.route("/api/ai/config", methods=["POST"])
    def update_ai_config():
        body, err = _get_json_body()
        if err:
            return err
        if body.get("reset"):
            db.delete_setting("ai_provider")
            db.delete_setting("ai_model")
            clear_runtime_ai_override()
            return jsonify({"success": True, **get_ai_config_details()})

        provider = body.get("provider")
        model = body.get("model")
        if provider is not None and not isinstance(provider, str):
            return jsonify({"success": False, "error": "provider 参数必须为字符串。"}), 400
        if model is not None and not isinstance(model, str):
            return jsonify({"success": False, "error": "model 参数必须为字符串。"}), 400

        try:
            set_runtime_ai_override(provider=provider, model=model)
        except ValueError as exc:
            return jsonify({"success": False, "error": str(exc)}), 400

        cleaned_provider = (provider or "").strip().lower()
        cleaned_model = (model or "").strip()
        if cleaned_provider:
            db.set_setting("ai_provider", cleaned_provider)
        else:
            db.delete_setting("ai_provider")
        if cleaned_model and cleaned_provider != "offline":
            db.set_setting("ai_model", cleaned_model)
        else:
            db.delete_setting("ai_model")

        return jsonify({"success": True, **get_ai_config_details()})

    @app.route("/api/fetch", methods=["POST"])
    def fetch_news():
        body, err = _get_json_body()
        if err:
            return err

        topic = str(body.get("topic", "all")).strip()
        if topic not in _VALID_TOPICS:
            return jsonify({"success": False, "error": f"无效的主题：{topic}"}), 400

        raw_sources = body.get("sources")
        if raw_sources is not None:
            if not isinstance(raw_sources, list) or not all(isinstance(s, str) for s in raw_sources):
                return jsonify({"success": False, "error": "sources 参数必须为字符串数组。"}), 400
            source_ids = [s.strip() for s in raw_sources if s.strip()] or None
        else:
            source_ids = None

        custom_keyword = str(body.get("keyword") or "").strip() or None
        limit_per_feed, err = _parse_int_param(
            body.get("limit_per_feed", 6), default=6, min_val=1, max_val=20, name="limit_per_feed"
        )
        if err:
            return err
        max_total, err = _parse_int_param(
            body.get("max_total", 20), default=20, min_val=1, max_val=60, name="max_total"
        )
        if err:
            return err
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
        body, err = _get_json_body()
        if err:
            return err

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
        was_cached = (not saved.get("created")) and (not saved.get("updated"))
        return jsonify(
            {
                "success": True,
                "cached": was_cached,
                "article": saved["article"],
                "stats": db.get_stats(),
            }
        )

    @app.route("/api/articles/<int:article_id>/reanalyze", methods=["POST"])
    def reanalyze_article(article_id: int):
        existing = db.get_by_id(article_id)
        if not existing:
            return jsonify({"success": False, "error": "未找到该文章"}), 404

        body, err = _get_json_body()
        if err:
            return err

        use_llm = bool(body.get("use_llm", True))
        scrape_full = bool(body.get("scrape_full", False))

        raw_text = existing["original_text"]
        title = existing["title_zh"]
        content_hash = existing["content_hash"]
        if scrape_full and is_valid_url(existing["url"]):
            try:
                scraped = scrape_url(existing["url"])
                if len(scraped["content"]) > len(raw_text):
                    raw_text = scraped["content"]
                    content_hash = sha256_fingerprint(f"{title}\n{raw_text}")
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
            "content_hash": content_hash,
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
        body, err = _get_json_body()
        if err:
            return err
        topic = str(body.get("topic", "all")).strip()
        if topic not in _VALID_TOPICS:
            return jsonify({"success": False, "error": f"无效的主题：{topic}"}), 400
        bookmarked_only = bool(body.get("bookmarked_only", False))
        limit, err = _parse_int_param(
            body.get("limit", 10), default=10, min_val=1, max_val=30, name="limit"
        )
        if err:
            return err

        articles = db.list_articles(
            topic=topic,
            bookmarked_only=bookmarked_only,
            limit=limit,
        )
        signed = signer.sign_digest(articles, topic=topic)
        return jsonify({"success": True, **signed})

    @app.route("/api/digest/verify", methods=["POST"])
    def verify_digest():
        body, err = _get_json_body()
        if err:
            return err
        digest_payload = body.get("digest")
        signature_b64 = body.get("signature_b64", "")
        public_key_pem = body.get("public_key_pem") or None

        if not isinstance(digest_payload, dict) or not isinstance(signature_b64, str) or not signature_b64:
            return (
                jsonify({"success": False, "error": "缺少 digest 或 signature_b64 参数。"}),
                400,
            )
        result = signer.verify_digest(digest_payload, signature_b64, public_key_pem)
        return jsonify({"success": True, **result})

    @app.route("/api/email/preview", methods=["POST"])
    def preview_email():
        body, err = _get_json_body()
        if err:
            return err
        topic = str(body.get("topic", "all")).strip()
        if topic not in _VALID_TOPICS:
            return jsonify({"success": False, "error": f"无效的主题：{topic}"}), 400
        bookmarked_only = bool(body.get("bookmarked_only", False))
        limit, err = _parse_int_param(
            body.get("limit", 12), default=12, min_val=1, max_val=30, name="limit"
        )
        if err:
            return err

        articles = db.list_articles(
            topic=topic,
            bookmarked_only=bookmarked_only,
            limit=limit,
        )
        rendered = build_digest_email(
            articles=articles,
            topic=topic,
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
        body, err = _get_json_body()
        if err:
            return err
        topic = str(body.get("topic", "all")).strip()
        if topic not in _VALID_TOPICS:
            return jsonify({"success": False, "error": f"无效的主题：{topic}"}), 400
        bookmarked_only = bool(body.get("bookmarked_only", False))
        limit, err = _parse_int_param(
            body.get("limit", 12), default=12, min_val=1, max_val=30, name="limit"
        )
        if err:
            return err
        to_email = str(body.get("to_email") or "").strip()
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

        active_subs = None
        if not to_email:
            try:
                active_subs = subscriber_store.list_subscribers(active_only=True)
            except Exception as exc:
                return jsonify({"success": False, "error": f"读取订阅列表失败：{exc}"}), 502

        try:
            result = send_digest_email(
                articles=articles,
                to_email=to_email or None,
                subscribers=active_subs,
                topic=topic,
            )
            db.mark_articles_sent([a["id"] for a in articles if a.get("id") is not None])
            return jsonify({"success": True, **result})
        except (ValueError, RuntimeError) as exc:
            return jsonify({"success": False, "error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"success": False, "error": f"邮件发送失败：{exc}"}), 502

    @app.route("/api/email/send-daily", methods=["POST"])
    def send_daily_batch():
        """Fetch fresh news and send all 7 themed TL-DR CN daily editions (5 CN Tech + 2 Mark Carney)."""
        body, err = _get_json_body()
        if err:
            return err
        to_email = str(body.get("to_email") or "").strip()
        per_edition, err = _parse_int_param(
            body.get("per_edition", 5), default=5, min_val=1, max_val=10, name="per_edition"
        )
        if err:
            return err
        fetch_first = bool(body.get("fetch_first", True))
        dry_run = bool(body.get("dry_run", False))

        active_subs = None
        if not to_email:
            try:
                active_subs = subscriber_store.list_subscribers(active_only=True)
            except Exception as exc:
                return jsonify({"success": False, "error": f"读取订阅列表失败：{exc}"}), 502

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
                to_email=to_email or None,
                subscribers=active_subs,
                per_edition=per_edition,
                dry_run=dry_run,
            )
            return jsonify({"success": True, **batch, "editions_meta": DAILY_EDITIONS})
        except (ValueError, RuntimeError) as exc:
            return jsonify({"success": False, "error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"success": False, "error": f"批量发送失败：{exc}"}), 502

    @app.route("/api/subscribers", methods=["GET"])
    def list_subscribers():
        try:
            subs = subscriber_store.list_subscribers(active_only=False)
            return jsonify(
                {
                    "success": True,
                    "backend": subscriber_store.backend,
                    "remote_configured": Config.postgres_enabled() or Config.supabase_enabled(),
                    "neon_configured": Config.postgres_enabled(),
                    "supabase_configured": Config.supabase_enabled(),
                    "subscribers": subs,
                    "active_count": sum(1 for s in subs if s.get("active")),
                    "total_count": len(subs),
                    "editions_meta": DAILY_EDITIONS,
                }
            )
        except Exception as exc:
            return jsonify({"success": False, "error": str(exc)}), 502

    @app.route("/api/subscribers", methods=["POST"])
    def upsert_subscriber():
        body, err = _get_json_body()
        if err:
            return err
        email = str(body.get("email") or "").strip()
        name = str(body.get("name") or "").strip()
        editions = body.get("editions")
        active = bool(body.get("active", True))
        try:
            res = subscriber_store.upsert_subscriber(
                email=email,
                editions=editions,
                name=name,
                active=active,
            )
            return (
                jsonify(
                    {
                        "success": True,
                        "backend": subscriber_store.backend,
                        **res,
                        "status": subscriber_store.status(),
                    }
                ),
                201 if res["created"] else 200,
            )
        except ValueError as exc:
            return jsonify({"success": False, "error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"success": False, "error": str(exc)}), 502

    @app.route("/api/subscribers/<subscriber_id>", methods=["PATCH"])
    def update_subscriber(subscriber_id: str):
        body, err = _get_json_body()
        if err:
            return err
        editions = body.get("editions") if "editions" in body else None
        active = bool(body["active"]) if "active" in body else None
        name = str(body["name"]) if "name" in body else None
        try:
            updated = subscriber_store.update_subscriber(
                subscriber_id,
                editions=editions,
                active=active,
                name=name,
            )
            if not updated:
                return jsonify({"success": False, "error": "未找到该订阅者。"}), 404
            return jsonify(
                {
                    "success": True,
                    "subscriber": updated,
                    "status": subscriber_store.status(),
                }
            )
        except ValueError as exc:
            return jsonify({"success": False, "error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"success": False, "error": str(exc)}), 502

    @app.route("/api/subscribers/<subscriber_id>", methods=["DELETE"])
    def delete_subscriber(subscriber_id: str):
        try:
            deleted = subscriber_store.delete_subscriber(subscriber_id)
            if not deleted:
                return jsonify({"success": False, "error": "未找到该订阅者。"}), 404
            return jsonify({"success": True, "status": subscriber_store.status()})
        except ValueError as exc:
            return jsonify({"success": False, "error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"success": False, "error": str(exc)}), 502

    def _render_unsubscribe_page(title: str, body_html: str, status_code: int = 200):
        page = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{html.escape(title)} · TL-DR CN</title>
  <style>
    body {{ margin:0; font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif; background:#f6f7f9; color:#0f172a; display:grid; place-items:center; min-height:100vh; padding:16px; }}
    .card {{ width:min(440px,100%); background:#ffffff; border:1px solid #dfe5ee; border-radius:10px; padding:24px; box-shadow:0 4px 14px rgba(15,23,42,0.06); }}
    h1 {{ margin:0 0 12px; font-size:20px; color:#0f172a; }}
    p {{ margin:0 0 16px; color:#526075; font-size:14px; line-height:1.6; }}
    button {{ background:#dc2626; color:#ffffff; border:none; border-radius:8px; padding:10px 16px; font-size:14px; font-weight:600; cursor:pointer; }}
    a {{ color:#0369a1; text-decoration:none; font-size:14px; }}
  </style>
</head>
<body>
  <div class="card">
    <h1>{html.escape(title)}</h1>
    {body_html}
  </div>
</body>
</html>"""
        return page, status_code, {"Content-Type": "text/html; charset=utf-8"}

    @app.route("/unsubscribe/<token>", methods=["GET", "POST"])
    def unsubscribe_by_token(token: str):
        if request.method == "POST":
            try:
                sub = subscriber_store.unsubscribe_by_token(token)
            except Exception as exc:
                return _render_unsubscribe_page("退订失败", f"<p>{html.escape(str(exc))}</p>", 502)
            if not sub:
                return _render_unsubscribe_page("退订链接无效", "<p>未找到对应的订阅记录，可能已被移除。</p>", 404)
            return _render_unsubscribe_page(
                "已退订邮件简报",
                f"<p>邮箱 <strong>{html.escape(sub['email'])}</strong> 已暂停接收 TL-DR CN 每日简报。</p>",
            )

        # GET never mutates state (prevents email security link scanners from auto-unsubscribing)
        try:
            sub = subscriber_store.get_by_token(token)
        except Exception as exc:
            return _render_unsubscribe_page("无法读取订阅信息", f"<p>{html.escape(str(exc))}</p>", 502)
        if not sub:
            return _render_unsubscribe_page("退订链接无效", "<p>未找到对应的订阅记录，可能已被移除。</p>", 404)
        if not sub["active"]:
            return _render_unsubscribe_page(
                "已完成退订",
                f"<p>邮箱 <strong>{html.escape(sub['email'])}</strong> 当前已处于暂停状态。</p>",
            )
        return _render_unsubscribe_page(
            "确认退订 TL-DR CN",
            f"<p>是否暂停向 <strong>{html.escape(sub['email'])}</strong> 发送每日中文简报？</p>"
            f'<form method="POST"><button type="submit">确认退订</button></form>',
        )

    return app


if __name__ == "__main__":
    create_app().run(host=Config.HOST, port=Config.PORT, debug=Config.DEBUG)
