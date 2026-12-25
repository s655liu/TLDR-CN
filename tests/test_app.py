"""Unit & integration tests for TL-DR CN."""

from unittest.mock import MagicMock, patch
import smtplib

import pytest
import requests

import send_digest
from app import create_app
from src.config import Config
from src.crypto_utils import DigestSigner, sha256_fingerprint
from src.db import NewsDB
from src.emailer import build_digest_email, select_daily_edition_articles, send_daily_editions, send_digest_email
from src.fetcher import classify_topics, fetch_chinese_tech_news
from src.nlp import (
    _extract_json_object,
    _offline_sentiment,
    analyze_article,
    analyze_offline,
    clear_runtime_ai_override,
    get_active_provider,
    reset_llm_circuit_breaker,
)
from src.scraper import _decode_bytes, _is_safe_public_host, is_valid_url, safe_http_get
from src.subscribers import SubscriberStore


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "EMAIL_TO", "reader@example.com")
    monkeypatch.setattr(Config, "SMTP_USER", "sender@example.com")
    monkeypatch.setattr(Config, "EMAIL_FROM", "")
    monkeypatch.setattr(Config, "DATABASE_URL", "")
    monkeypatch.setattr(Config, "DATABASE_URL_UNPOOLED", "")
    monkeypatch.setattr(Config, "SUPABASE_URL", "")
    monkeypatch.setattr(Config, "SUPABASE_SERVICE_KEY", "")
    monkeypatch.setattr(Config, "APP_PUBLIC_URL", "")
    app = create_app(
        db_path=str(tmp_path / "test.db"),
        keys_dir=str(tmp_path / "keys"),
    )
    app.config["TESTING"] = True
    return app.test_client()


def test_health_and_branding(client):
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["up"] is True
    assert data["app_name"] == "TL-DR CN"
    assert data["email"]["default_to"] == "reader@example.com"
    assert "ai" in data
    assert "rsa_key_fingerprint" in data
    assert len(data["sources"]) >= 8

    page = client.get("/")
    assert page.status_code == 200
    html_text = page.get_data(as_text=True)
    assert "TL-DR CN" in html_text
    assert "reader@example.com" in html_text
    assert 'sandbox="allow-popups"' in html_text


def test_topic_classification_chinese_ai_security_crypto_and_carney():
    topics_ai = classify_topics("DeepSeek 发布新一代开源大模型，算力效率大幅提升", "")
    assert "ai" in topics_ai

    topics_sec = classify_topics("研究发现 RSA-2048 实现漏洞，抗量子加密迁移加速", "")
    assert "cybersecurity" in topics_sec

    topics_btc = classify_topics("比特币区块链零知识证明方案在中国开发者社区引发热议", "")
    assert "crypto" in topics_btc

    # Ensure ASCII substrings like 'eth' in 'whether'/'method' or 'ai' in 'email' do not false-trigger
    topics_plain = classify_topics("北京现代沧州工厂折价挂牌", "whether method email main success")
    assert "crypto" not in topics_plain
    assert "ai" not in topics_plain
    assert "cybersecurity" not in topics_plain
    assert "carney_economy" not in topics_plain
    assert "carney_policy" not in topics_plain

    # Unrelated surname 'Carney' without Mark/Canada context should not hijack tech news
    topics_non_carney = classify_topics("Researcher John Carney publishes new AI chip benchmark", "")
    assert "carney_economy" not in topics_non_carney
    assert "carney_policy" not in topics_non_carney
    assert "ai" in topics_non_carney or "chips" in topics_non_carney

    # Mark Carney classification (economy vs policy)
    topics_carney_econ = classify_topics("Mark Carney unveils new federal budget and tariff response plan", "")
    assert topics_carney_econ[0] == "carney_economy"

    topics_carney_pol = classify_topics("Mark Carney announces new Arctic defense and climate policy bill", "")
    assert topics_carney_pol[0] == "carney_policy"


def test_offline_nlp_chinese_summarization_and_word_boundary_sentiment():
    title = "中国团队发布开源抗量子加密库并修复高危RSA漏洞"
    text = (
        "今日，国内网络安全研究团队正式发布新一代开源后量子密码算法库，旨在应对量子计算对传统RSA非对称加密的威胁。"
        "该方案在性能测试中实现显著突破，并同步修复了此前公开的多项高危安全漏洞。"
        "业内专家表示，这将加速金融与云计算基础设施的安全升级。"
    )
    res = analyze_offline(title, text)
    assert res["ai_provider"] == "offline"
    assert res["summary_zh"]
    assert res["summary_en"] == ""
    assert res["sentiment"] in ("positive", "neutral", "negative")
    scores = res["sentiment_scores"]
    assert abs(sum(scores.values()) - 1.0) < 0.01
    assert "cybersecurity" in res["topics"]

    # ASCII word-boundary check: "Bank of Canada" and "defined" must not trigger "ban"/"fine"
    neutral_sent = _offline_sentiment("Bank of Canada defined a clear backdrop for hackathon bandwidth.")
    assert neutral_sent["sentiment"] == "neutral"


def test_analyze_custom_text_caching_versioning_reanalyze_and_delete(client):
    sample = (
        "华为海思与国产AI大模型生态达成深度合作，昇腾芯片推理性能实现新突破。"
        "多款开源智能体框架已原生适配国产算力底座，推动中国人工智能基础设施升级。"
    )
    r1 = client.post("/api/analyze", json={"input_data": sample, "use_llm": False})
    assert r1.status_code == 200
    d1 = r1.get_json()
    assert d1["success"] is True
    assert d1["cached"] is False
    art_id = d1["article"]["id"]
    assert d1["article"]["version"] == 1
    assert "ai" in d1["article"]["topics"] or "chips" in d1["article"]["topics"]

    # Second call without force returns cached version
    r2 = client.post("/api/analyze", json={"input_data": sample, "use_llm": False})
    d2 = r2.get_json()
    assert d2["cached"] is True
    assert d2["article"]["id"] == art_id

    # Force re-analyze increments version
    r3 = client.post("/api/analyze", json={"input_data": sample, "force": True, "use_llm": False})
    d3 = r3.get_json()
    assert d3["cached"] is False
    assert d3["article"]["version"] == 2

    # Bookmark toggle
    rb = client.post(f"/api/articles/{art_id}/bookmark")
    assert rb.status_code == 200
    assert rb.get_json()["article"]["bookmarked"] is True

    # Filter by bookmarked
    rl = client.get("/api/articles?bookmarked=true")
    assert rl.get_json()["count"] == 1

    # Delete article
    rd = client.delete(f"/api/articles/{art_id}")
    assert rd.status_code == 200
    assert rd.get_json()["success"] is True
    assert client.delete(f"/api/articles/{art_id}").status_code == 404


def test_api_input_validation_and_csrf_guard(client):
    # Invalid query integer -> 400 JSON (not 500)
    r_bad_limit = client.get("/api/articles?limit=abc")
    assert r_bad_limit.status_code == 400
    assert r_bad_limit.get_json()["success"] is False

    # Invalid topic -> 400 JSON (blocks LIKE wildcard abuse)
    r_bad_topic = client.get("/api/articles?topic=%")
    assert r_bad_topic.status_code == 400

    # Non-object JSON body -> 400 JSON
    r_list = client.post("/api/fetch", json=["not", "a", "dict"])
    assert r_list.status_code == 400

    # sources must be a list of strings
    r_bad_sources = client.post("/api/fetch", json={"sources": "qbitai"})
    assert r_bad_sources.status_code == 400

    # Cross-site Sec-Fetch-Site -> 403
    r_csrf = client.post(
        "/api/articles/1/bookmark",
        headers={"Sec-Fetch-Site": "cross-site"},
    )
    assert r_csrf.status_code == 403

    # Cross-origin Origin header -> 403
    r_origin = client.post(
        "/api/fetch",
        json={"topic": "all"},
        headers={"Origin": "https://evil.example"},
    )
    assert r_origin.status_code == 403

    # text/plain body on POST -> 415
    r_plain = client.post(
        "/api/analyze",
        data='{"input_data":"hi"}',
        content_type="text/plain",
    )
    assert r_plain.status_code == 415

    # Oversized JSON payload (>2MB) -> 413 JSON
    r_big = client.post(
        "/api/analyze",
        json={"input_data": "a" * (2 * 1024 * 1024 + 100)},
    )
    assert r_big.status_code == 413
    assert r_big.get_json()["success"] is False


def test_scraper_ssrf_redirects_size_cap_and_gb18030():
    assert is_valid_url("https://example.com/news") is True
    assert is_valid_url("http://example.com/a\nb") is False
    assert _is_safe_public_host("http://127.0.0.1:8000/api/health") is False
    assert _is_safe_public_host("http://localhost/admin") is False
    assert _is_safe_public_host("http://169.254.169.254/latest/meta-data/") is False
    assert _is_safe_public_host("http://10.0.0.1/internal") is False

    # DNS failure must fail closed (False)
    with patch("src.scraper.socket.getaddrinfo", side_effect=OSError("DNS failed")):
        assert _is_safe_public_host("https://nonexistent.invalid/") is False

    # Redirect from public host to 127.0.0.1 must be blocked
    redirect_resp = MagicMock()
    redirect_resp.status_code = 302
    redirect_resp.headers = {"Location": "http://127.0.0.1:8000/secret"}
    redirect_resp.__enter__.return_value = redirect_resp
    redirect_resp.__exit__.return_value = False

    with patch("src.scraper._is_safe_public_host", side_effect=[True, False]), patch(
        "src.scraper.requests.get", return_value=redirect_resp
    ):
        with pytest.raises(ValueError, match="Refusing to fetch"):
            safe_http_get("https://public.example/redirect")

    # Oversized response must be rejected
    big_resp = MagicMock()
    big_resp.status_code = 200
    big_resp.headers = {"Content-Length": "999999"}
    big_resp.raise_for_status = MagicMock()
    big_resp.__enter__.return_value = big_resp
    big_resp.__exit__.return_value = False

    with patch("src.scraper._is_safe_public_host", return_value=True), patch(
        "src.scraper.requests.get", return_value=big_resp
    ):
        with pytest.raises(ValueError, match="maximum allowed size"):
            safe_http_get("https://public.example/huge", max_bytes=1024)

    # GB18030 decoding
    raw_gb = "中文科技新闻测试".encode("gb18030")
    assert _decode_bytes(raw_gb, "text/html; charset=gb2312") == "中文科技新闻测试"
    assert _decode_bytes(raw_gb, "") == "中文科技新闻测试"


def test_db_memory_bare_path_json_each_and_sent_tracking(tmp_path):
    # :memory: DB must preserve schema and data across calls
    mem_db = NewsDB(db_path=":memory:")
    mem_db.upsert_article(
        {
            "content_hash": sha256_fingerprint("mem1"),
            "url": "https://example.com/mem1",
            "source_id": "qbitai",
            "source_name": "量子位",
            "title_zh": "内存测试文章",
            "original_text": "正文",
            "summary_zh": "摘要",
            "topics": ["ai"],
            "sentiment": "neutral",
            "sentiment_scores": {"positive": 0.2, "neutral": 0.6, "negative": 0.2},
        }
    )
    assert len(mem_db.list_articles(topic="ai")) == 1
    mem_db.close()

    db = NewsDB(db_path=str(tmp_path / "sent.db"))
    base_art = {
        "content_hash": sha256_fingerprint("art1"),
        "url": "https://example.com/1",
        "source_id": "qbitai",
        "source_name": "量子位",
        "title_zh": "旧AI新闻",
        "original_text": "正文1",
        "summary_zh": "摘要1",
        "topics": ["ai"],
        "sentiment": "positive",
        "sentiment_scores": {"positive": 0.8, "neutral": 0.1, "negative": 0.1},
        "published_at": "2026-12-20T00:00:00Z",
    }
    newer_art = {
        **base_art,
        "content_hash": sha256_fingerprint("art2"),
        "url": "https://example.com/2",
        "title_zh": "新AI新闻",
        "published_at": "2026-12-24T12:00:00Z",
    }
    a1 = db.upsert_article(base_art)["article"]
    a2 = db.upsert_article(newer_art)["article"]

    # Exact topic matching via json_each rejects wildcards
    assert db.list_articles(topic="%") == []
    assert len(db.list_articles(topic="ai")) == 2

    # Published order puts newer article first
    ordered = db.list_articles(topic="ai", order_by="published")
    assert ordered[0]["id"] == a2["id"]

    # Marking a2 as sent makes daily selection prefer unsent a1 first
    db.mark_articles_sent([a2["id"]])
    editions = select_daily_edition_articles(db, per_edition=1)
    ai_ed = next(e for e in editions if e["topic"] == "ai")
    assert ai_ed["articles"][0]["id"] == a1["id"]


def test_llm_gemini_header_and_openai_circuit_breaker(monkeypatch):
    clear_runtime_ai_override()
    reset_llm_circuit_breaker()

    # Gemini must pass API key in x-goog-api-key header, NOT in the URL
    monkeypatch.setattr(Config, "AI_PROVIDER", "gemini")
    monkeypatch.setattr(Config, "GEMINI_API_KEY", "secret-gemini-key")
    monkeypatch.setattr(Config, "GEMINI_MODEL", "gemini-2.5-flash")

    mock_resp = MagicMock()
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json.return_value = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": '{"summary_zh":"测试摘要","key_points":["要点1"],"topics":["ai"],"sentiment":"positive","sentiment_scores":{"positive":0.8,"neutral":0.1,"negative":0.1}}'
                        }
                    ]
                }
            }
        ]
    }
    mock_session = MagicMock()
    mock_session.post.return_value = mock_resp
    with patch("src.nlp._get_http_session", return_value=mock_session):
        res = analyze_article("DeepSeek 发布模型", "正文内容", use_llm=True)
    assert res["ai_provider"] == "gemini:gemini-2.5-flash"
    called_url = mock_session.post.call_args[0][0]
    called_headers = mock_session.post.call_args[1]["headers"]
    assert "secret-gemini-key" not in called_url
    assert called_headers["x-goog-api-key"] == "secret-gemini-key"

    # OpenAI multi-model display + circuit breaker skips 404 model on subsequent calls
    reset_llm_circuit_breaker()
    monkeypatch.setattr(Config, "AI_PROVIDER", "openai")
    monkeypatch.setattr(Config, "OPENAI_API_KEY", "secret-openai-key")
    monkeypatch.setattr(Config, "OPENAI_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setattr(Config, "OPENAI_MODEL", "bad-model,good-model")

    provider_info = get_active_provider()
    assert provider_info["model"] == "bad-model"
    assert provider_info["fallback_models"] == ["good-model"]

    err_404 = requests.HTTPError("404 Not Found")
    err_404.response = MagicMock(status_code=404)

    ok_resp = MagicMock()
    ok_resp.raise_for_status = MagicMock()
    ok_resp.json.return_value = {
        "choices": [
            {
                "message": {
                    "content": '{"summary_zh":"成功摘要","key_points":[],"topics":["ai"],"sentiment":"neutral","sentiment_scores":{"positive":0.2,"neutral":0.6,"negative":0.2}}'
                }
            }
        ]
    }

    calls = []

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append(json["model"])
        if json["model"] == "bad-model":
            raise err_404
        return ok_resp

    mock_openai_session = MagicMock()
    mock_openai_session.post.side_effect = fake_post
    with patch("src.nlp._get_http_session", return_value=mock_openai_session):
        r1 = analyze_article("DeepSeek 新模型", "内容1", use_llm=True)
        r2 = analyze_article("DeepSeek 新模型2", "内容2", use_llm=True)

    assert r1["ai_provider"] == "openai:good-model"
    assert r2["ai_provider"] == "openai:good-model"
    # Second article skipped bad-model immediately via circuit breaker
    assert calls == ["bad-model", "good-model", "good-model"]
    reset_llm_circuit_breaker()

    assert _extract_json_object('```json\n{"a": 1}\n```') == {"a": 1}


def test_email_preview_validation_and_send_mocked_smtp(client, monkeypatch):
    sample = "国内大模型与后量子加密技术迎来最新进展，开源社区推出全新安全推理框架。"
    client.post("/api/analyze", json={"input_data": sample, "use_llm": False})

    # Preview works without SMTP password and includes Outlook solid fallback color
    prev = client.post("/api/email/preview", json={"topic": "all", "limit": 5})
    assert prev.status_code == 200
    pdata = prev.get_json()
    assert pdata["success"] is True
    assert pdata["subject"].startswith("[TL-DR CN · ")
    assert "background-color:" in pdata["html_body"]
    assert "国内大模型" in pdata["plain_text"]

    # Reject email header injection
    bad_send = client.post(
        "/api/email/send",
        json={"to_email": "victim@example.com\r\nBcc: evil@example.com", "topic": "all"},
    )
    assert bad_send.status_code == 400

    # Send via mocked Gmail SMTP_SSL
    monkeypatch.setattr(Config, "SMTP_USER", "sender@example.com")
    monkeypatch.setattr(Config, "EMAIL_FROM", "")
    monkeypatch.setattr(Config, "SMTP_APP_PASSWORD", "testapppassword1")
    monkeypatch.setattr(Config, "SMTP_USE_SSL", True)

    mock_smtp_instance = MagicMock()
    with patch("src.emailer.smtplib.SMTP_SSL", return_value=mock_smtp_instance):
        send_resp = client.post("/api/email/send", json={"topic": "all", "limit": 5})

    assert send_resp.status_code == 200
    sdata = send_resp.get_json()
    assert sdata["success"] is True
    assert sdata["sent"] is True
    assert sdata["to"] == "reader@example.com"
    assert sdata["count"] == 1
    mock_smtp_instance.login.assert_called_once_with("sender@example.com", "testapppassword1")
    args = mock_smtp_instance.sendmail.call_args[0]
    assert args[0] == "sender@example.com"
    assert args[1] == ["reader@example.com"]


def test_send_daily_seven_editions_reuses_smtp_session_and_isolates_carney(client, monkeypatch):
    samples = [
        "DeepSeek 发布新一代开源大模型，中国人工智能推理性能再创新高。",
        "研究发现某 RSA-2048 加密库存在侧信道漏洞，后量子密码迁移加速。",
        "比特币与区块链零知识证明方案在中国开源社区发布重大升级。",
        "国产高端 GPU 与芯片半导体光刻机产业链迎来新突破。",
        "中国云计算与鸿蒙操作系统生态开发者大会今日开幕。",
        "Mark Carney outlines new economic budget, housing tax cuts and US tariff response plan.",
        "Mark Carney introduces new Arctic defense, climate energy and foreign policy agenda in Ottawa.",
    ]
    for s in samples:
        client.post("/api/analyze", json={"input_data": s, "use_llm": False})

    monkeypatch.setattr(Config, "SMTP_USER", "sender@example.com")
    monkeypatch.setattr(Config, "EMAIL_FROM", "")
    monkeypatch.setattr(Config, "SMTP_APP_PASSWORD", "testapppassword1")
    monkeypatch.setattr(Config, "SMTP_USE_SSL", True)

    mock_smtp_instance = MagicMock()
    mock_smtp_cls = MagicMock(return_value=mock_smtp_instance)

    with patch("src.emailer.smtplib.SMTP_SSL", mock_smtp_cls), patch("src.emailer.time.sleep"):
        resp = client.post(
            "/api/email/send-daily",
            json={"per_edition": 1, "fetch_first": False},
        )

    assert resp.status_code == 200
    data = resp.get_json()
    assert data["success"] is True
    assert data["total_editions"] == 7
    assert data["editions_sent"] == 7
    assert data["editions_failed"] == 0
    assert data["total_articles"] == 7
    # Single SMTP connection reused for all 7 editions
    assert mock_smtp_cls.call_count == 1
    assert mock_smtp_instance.login.call_count == 1
    assert mock_smtp_instance.sendmail.call_count == 7


def test_rsa_digest_signing_tamper_detection_and_key_trust(client, tmp_path):
    sample = "比特币与区块链底层密码学升级：零知识证明与RSA数字签名在安全审计中的应用创新。"
    client.post("/api/analyze", json={"input_data": sample, "use_llm": False})

    sign_resp = client.post("/api/digest/sign", json={"topic": "all", "limit": 5})
    assert sign_resp.status_code == 200
    signed = sign_resp.get_json()
    assert signed["algorithm"] == "RSA-2048-PSS-SHA256"
    assert signed["digest"]["count"] == 1

    verify_ok = client.post(
        "/api/digest/verify",
        json={
            "digest": signed["digest"],
            "signature_b64": signed["signature_b64"],
            "public_key_pem": signed["public_key_pem"],
        },
    ).get_json()
    assert verify_ok["valid"] is True
    assert verify_ok["trusted_server_key"] is True

    # External keypair should verify mathematically but report trusted_server_key=False
    other_signer = DigestSigner(keys_dir=str(tmp_path / "other_keys"))
    other_signed = other_signer.sign_digest([], topic="all")
    verify_ext = client.post(
        "/api/digest/verify",
        json={
            "digest": other_signed["digest"],
            "signature_b64": other_signed["signature_b64"],
            "public_key_pem": other_signed["public_key_pem"],
        },
    ).get_json()
    assert verify_ext["valid"] is True
    assert verify_ext["trusted_server_key"] is False

    tampered = dict(signed["digest"])
    tampered["count"] = 999
    verify_bad = client.post(
        "/api/digest/verify",
        json={
            "digest": tampered,
            "signature_b64": signed["signature_b64"],
            "public_key_pem": signed["public_key_pem"],
        },
    ).get_json()
    assert verify_bad["valid"] is False


def test_sha256_fingerprint_deterministic():
    h1 = sha256_fingerprint("中国科技新闻")
    h2 = sha256_fingerprint("中国科技新闻")
    assert h1 == h2
    assert len(h1) == 64


def test_send_daily_empty_db_skips_smtp_and_midbatch_reconnect_persists(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "SMTP_USER", "sender@example.com")
    monkeypatch.setattr(Config, "EMAIL_FROM", "")
    monkeypatch.setattr(Config, "EMAIL_TO", "reader@example.com")
    monkeypatch.setattr(Config, "SMTP_APP_PASSWORD", "testapppassword1")
    monkeypatch.setattr(Config, "SMTP_USE_SSL", True)

    empty_db = NewsDB(db_path=str(tmp_path / "empty.db"))
    signer = DigestSigner(keys_dir=str(tmp_path / "keys"))

    # Empty DB must not open an SMTP session at all
    with patch("src.emailer.smtplib.SMTP_SSL") as mock_ssl:
        res_empty = send_daily_editions(db=empty_db, signer=signer, per_edition=1)
    assert res_empty["editions_sent"] == 0
    assert mock_ssl.call_count == 0

    # Populate two editions and simulate disconnect on first sendmail -> reconnect persists for edition 2
    for idx, (title, topic) in enumerate([("DeepSeek 新模型", "ai"), ("RSA 漏洞修复", "cybersecurity")], 1):
        empty_db.upsert_article(
            {
                "content_hash": sha256_fingerprint(f"t{idx}"),
                "url": f"https://example.com/{idx}",
                "source_id": "qbitai",
                "source_name": "量子位",
                "title_zh": title,
                "original_text": title,
                "summary_zh": title,
                "topics": [topic],
                "sentiment": "neutral",
                "sentiment_scores": {"positive": 0.2, "neutral": 0.6, "negative": 0.2},
            }
        )

    conn1 = MagicMock()
    conn1.sendmail.side_effect = smtplib.SMTPServerDisconnected("dropped")
    conn2 = MagicMock()

    with patch("src.emailer.smtplib.SMTP_SSL", side_effect=[conn1, conn2]) as mock_ssl, patch(
        "src.emailer.time.sleep"
    ):
        res = send_daily_editions(db=empty_db, signer=signer, per_edition=1)

    assert res["editions_sent"] == 2
    assert res["editions_failed"] == 0
    # Exactly 2 connections: initial + 1 reconnect reused for the second edition
    assert mock_ssl.call_count == 2
    assert conn2.sendmail.call_count == 2


def test_send_digest_cli_dry_run(tmp_path, monkeypatch, capsys):
    db_file = str(tmp_path / "cli.db")
    keys_dir = str(tmp_path / "cli_keys")
    monkeypatch.setattr(Config, "DB_PATH", db_file)
    monkeypatch.setattr(Config, "KEYS_DIR", keys_dir)
    monkeypatch.setattr(Config, "EMAIL_TO", "reader@example.com")
    monkeypatch.setattr(Config, "DATABASE_URL", "")
    monkeypatch.setattr(Config, "DATABASE_URL_UNPOOLED", "")
    monkeypatch.setattr(Config, "SUPABASE_URL", "")
    monkeypatch.setattr(Config, "SUPABASE_SERVICE_KEY", "")

    db = NewsDB(db_path=db_file)
    db.upsert_article(
        {
            "content_hash": sha256_fingerprint("cli-art"),
            "url": "https://example.com/cli",
            "source_id": "qbitai",
            "source_name": "量子位",
            "title_zh": "CLI 预演测试人工智能新闻",
            "original_text": "正文内容",
            "summary_zh": "这是 CLI 预演测试摘要",
            "topics": ["ai"],
            "sentiment": "positive",
            "sentiment_scores": {"positive": 0.8, "neutral": 0.1, "negative": 0.1},
        }
    )

    rc_batch = send_digest.main(["--no-fetch", "--dry-run", "--per-edition", "1"])
    out_batch = capsys.readouterr().out
    assert rc_batch == 0
    assert "预演完成" in out_batch
    assert "CLI 预演测试人工智能新闻" in out_batch

    rc_single = send_digest.main(["--single", "--topic", "ai", "--no-fetch", "--dry-run"])
    out_single = capsys.readouterr().out
    assert rc_single == 0
    assert "TL-DR CN · 人工智能" in out_single


def test_subscribers_sqlite_crud_validation_and_unsubscribe(client, monkeypatch):
    # Create subscriber with selected editions
    r_add = client.post(
        "/api/subscribers",
        json={"email": "Alice@Example.com", "name": "Alice", "editions": ["ai", "carney_economy"]},
    )
    assert r_add.status_code == 201
    d_add = r_add.get_json()
    assert d_add["backend"] == "sqlite"
    assert d_add["created"] is True
    sub = d_add["subscriber"]
    assert sub["email"] == "alice@example.com"
    assert sub["editions"] == ["ai", "carney_economy"]
    assert sub["active"] is True
    token = sub["unsubscribe_token"]
    assert len(token) >= 16

    # Upsert same email updates editions without duplicating
    r_upd = client.post(
        "/api/subscribers",
        json={"email": "alice@example.com", "name": "Alice W", "editions": ["ai"]},
    )
    assert r_upd.status_code == 200
    assert r_upd.get_json()["created"] is False
    assert r_upd.get_json()["subscriber"]["editions"] == ["ai"]

    # Validation rejects empty editions or invalid edition keys
    assert client.post("/api/subscribers", json={"email": "b@example.com", "editions": []}).status_code == 400
    assert (
        client.post("/api/subscribers", json={"email": "b@example.com", "editions": ["invalid_ed"]}).status_code
        == 400
    )

    # PATCH toggles active state
    r_patch = client.patch(f"/api/subscribers/{sub['id']}", json={"active": False})
    assert r_patch.status_code == 200
    assert r_patch.get_json()["subscriber"]["active"] is False
    client.patch(f"/api/subscribers/{sub['id']}", json={"active": True})

    # GET /unsubscribe/<token> must NOT mutate state (safe against link scanners)
    r_unsub_get = client.get(f"/unsubscribe/{token}")
    assert r_unsub_get.status_code == 200
    assert "确认退订" in r_unsub_get.get_data(as_text=True)
    subs_before = client.get("/api/subscribers").get_json()["subscribers"]
    assert subs_before[0]["active"] is True

    # POST /unsubscribe/<token> deactivates the subscriber
    r_unsub_post = client.post(f"/unsubscribe/{token}")
    assert r_unsub_post.status_code == 200
    assert "已退订" in r_unsub_post.get_data(as_text=True)
    subs_after = client.get("/api/subscribers").get_json()["subscribers"]
    assert subs_after[0]["active"] is False

    # DELETE removes subscriber
    assert client.delete(f"/api/subscribers/{sub['id']}").status_code == 200
    assert client.get("/api/subscribers").get_json()["total_count"] == 0

    # Email footer renders clickable unsubscribe link only when APP_PUBLIC_URL is set
    sample_art = [{"title_zh": "测试", "source_name": "量子位", "summary_zh": "摘要", "topics": ["ai"], "url": "https://example.com/x"}]
    rendered_local = build_digest_email(sample_art, topic="ai", unsubscribe_token="tok123")
    assert rendered_local["unsubscribe_url"] == ""
    assert "回复此邮件" in rendered_local["html_body"]

    monkeypatch.setattr(Config, "APP_PUBLIC_URL", "https://tldr.example.com")
    rendered_pub = build_digest_email(sample_art, topic="ai", unsubscribe_token="tok123")
    assert rendered_pub["unsubscribe_url"] == "https://tldr.example.com/unsubscribe/tok123"
    assert "https://tldr.example.com/unsubscribe/tok123" in rendered_pub["html_body"]


def test_supabase_backend_headers_and_rest_calls(tmp_path, monkeypatch):
    db = NewsDB(db_path=str(tmp_path / "sb.db"))
    store = SubscriberStore(db=db)

    # New sb_secret_... key: apikey header ONLY (no Authorization: Bearer)
    monkeypatch.setattr(Config, "DATABASE_URL", "")
    monkeypatch.setattr(Config, "DATABASE_URL_UNPOOLED", "")
    monkeypatch.setattr(Config, "SUPABASE_URL", "https://demo.supabase.co")
    monkeypatch.setattr(Config, "SUPABASE_SERVICE_KEY", "sb_secret_test123")
    assert store.backend == "supabase"

    mock_resp = MagicMock(status_code=200, text='[{"id":"u1","email":"a@example.com","name":"A","editions":["ai"],"active":true,"unsubscribe_token":"tok1"}]')
    mock_resp.json.return_value = [
        {
            "id": "u1",
            "email": "a@example.com",
            "name": "A",
            "editions": ["ai"],
            "active": True,
            "unsubscribe_token": "tok1",
        }
    ]
    with patch("src.subscribers.requests.request", return_value=mock_resp) as mock_req:
        subs = store.list_subscribers(active_only=True)

    assert len(subs) == 1
    assert subs[0]["email"] == "a@example.com"
    sent_headers = mock_req.call_args[1]["headers"]
    assert sent_headers["apikey"] == "sb_secret_test123"
    assert "Authorization" not in sent_headers
    assert mock_req.call_args[1]["params"]["active"] == "eq.true"

    # Legacy 3-part JWT service_role key includes Authorization: Bearer
    monkeypatch.setattr(Config, "SUPABASE_SERVICE_KEY", "aaa.bbb.ccc")
    with patch("src.subscribers.requests.request", return_value=mock_resp) as mock_req2:
        store.list_subscribers(active_only=False)
    sent_headers2 = mock_req2.call_args[1]["headers"]
    assert sent_headers2["apikey"] == "aaa.bbb.ccc"
    assert sent_headers2["Authorization"] == "Bearer aaa.bbb.ccc"


def test_multi_subscriber_per_edition_filtering_and_privacy(client, monkeypatch):
    # Seed 2 distinct editions: ai + carney_economy
    client.post(
        "/api/analyze",
        json={"input_data": "DeepSeek 发布新一代开源人工智能大模型，推理成本大幅下降。", "use_llm": False},
    )
    client.post(
        "/api/analyze",
        json={
            "input_data": "Mark Carney announces federal budget, trade tariffs and Canadian housing tax plan.",
            "use_llm": False,
        },
    )

    # Add 3 subscribers: Alice (ai only), Bob (ai + carney_economy), Carol (paused)
    client.post("/api/subscribers", json={"email": "alice@example.com", "editions": ["ai"]})
    client.post(
        "/api/subscribers",
        json={"email": "bob@example.com", "editions": ["ai", "carney_economy"]},
    )
    r_carol = client.post(
        "/api/subscribers",
        json={"email": "carol@example.com", "editions": ["ai", "carney_economy"], "active": False},
    )
    assert r_carol.status_code == 201

    monkeypatch.setattr(Config, "SMTP_USER", "sender@example.com")
    monkeypatch.setattr(Config, "SMTP_APP_PASSWORD", "testapppassword1")
    monkeypatch.setattr(Config, "SMTP_USE_SSL", True)
    monkeypatch.setattr(Config, "APP_PUBLIC_URL", "https://tldr.example.com")

    mock_smtp = MagicMock()
    mock_smtp_cls = MagicMock(return_value=mock_smtp)

    with patch("src.emailer.smtplib.SMTP_SSL", mock_smtp_cls), patch("src.emailer.time.sleep"):
        resp = client.post("/api/email/send-daily", json={"per_edition": 1, "fetch_first": False})

    assert resp.status_code == 200
    data = resp.get_json()
    assert data["recipients_count"] == 2
    assert set(data["recipients"]) == {"alice@example.com", "bob@example.com"}
    # Alice gets 1 (ai), Bob gets 2 (ai + carney_economy), Carol gets 0 (paused) -> 3 total deliveries
    assert data["deliveries_sent"] == 3
    assert data["deliveries_failed"] == 0
    assert mock_smtp_cls.call_count == 1
    assert mock_smtp.sendmail.call_count == 3

    # Verify every single SMTP sendmail call targets exactly 1 recipient (zero email leakage)
    rcpt_lists = [call[0][1] for call in mock_smtp.sendmail.call_args_list]
    assert all(len(r) == 1 for r in rcpt_lists)
    flat_rcpts = [r[0] for r in rcpt_lists]
    assert flat_rcpts.count("alice@example.com") == 1
    assert flat_rcpts.count("bob@example.com") == 2
    assert "carol@example.com" not in flat_rcpts

    # Verify List-Unsubscribe header is included
    raw_msgs = [call[0][2] for call in mock_smtp.sendmail.call_args_list]
    assert all("List-Unsubscribe: <https://tldr.example.com/unsubscribe/" in m for m in raw_msgs)


def test_neon_postgres_backend_pooled_vs_direct_and_sanitization(tmp_path, monkeypatch):
    db = NewsDB(db_path=str(tmp_path / "neon.db"))
    store = SubscriberStore(db=db)

    pooled_url = "postgresql://user:supersecret@ep-demo-pooler.us-east-2.aws.neon.tech/neondb?sslmode=require"
    direct_url = "postgresql://user:supersecret@ep-demo.us-east-2.aws.neon.tech/neondb?sslmode=require"
    monkeypatch.setattr(Config, "DATABASE_URL", pooled_url)
    monkeypatch.setattr(Config, "DATABASE_URL_UNPOOLED", direct_url)
    assert store.backend == "neon"

    connect_calls = []

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, query, params=None):
            pass

        def fetchall(self):
            return [
                {
                    "id": "11111111-1111-1111-1111-111111111111",
                    "email": "neon@example.com",
                    "name": "Neon User",
                    "editions": ["ai", "carney_economy"],
                    "active": True,
                    "unsubscribe_token": "tok_neon_123",
                    "created_at": "2026-12-24T00:00:00Z",
                    "updated_at": "2026-12-24T00:00:00Z",
                }
            ]

    class FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return FakeCursor()

        def close(self):
            pass

    def fake_connect(dsn, **kwargs):
        connect_calls.append((dsn, kwargs))
        return FakeConn()

    with patch("src.subscribers.psycopg.connect", side_effect=fake_connect):
        subs = store.list_subscribers(active_only=True)

    assert len(subs) == 1
    assert subs[0]["email"] == "neon@example.com"
    assert subs[0]["editions"] == ["ai", "carney_economy"]
    # First connection (DDL) must use direct URL; second (query) must use pooled URL with prepare_threshold=None
    assert connect_calls[0][0] == direct_url
    assert "prepare_threshold" not in connect_calls[0][1]
    assert connect_calls[1][0] == pooled_url
    assert connect_calls[1][1]["prepare_threshold"] is None

    # Connection errors must never leak credentials
    with patch("src.subscribers.psycopg.connect", side_effect=OSError(f"failed {pooled_url}")):
        st = store.status()
    assert st["error"] is not None
    assert "supersecret" not in st["error"]


def test_cli_list_subscribers(tmp_path, monkeypatch, capsys):
    db_file = str(tmp_path / "cli_subs.db")
    monkeypatch.setattr(Config, "DB_PATH", db_file)
    monkeypatch.setattr(Config, "DATABASE_URL", "")
    monkeypatch.setattr(Config, "DATABASE_URL_UNPOOLED", "")
    monkeypatch.setattr(Config, "SUPABASE_URL", "")
    monkeypatch.setattr(Config, "SUPABASE_SERVICE_KEY", "")

    db = NewsDB(db_path=db_file)
    SubscriberStore(db).upsert_subscriber("team@example.com", editions=["ai", "chips"], name="Team")

    rc = send_digest.main(["--list-subscribers"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "team@example.com" in out
    assert "ai,chips" in out


def test_ai_model_switcher_api_persistence_and_validation(tmp_path, monkeypatch):
    db_file = str(tmp_path / "ai_cfg.db")
    keys_dir = str(tmp_path / "ai_keys")
    monkeypatch.setattr(Config, "AI_PROVIDER", "auto")
    monkeypatch.setattr(Config, "GEMINI_API_KEY", "fake-gemini-key")
    monkeypatch.setattr(Config, "GEMINI_MODEL", "gemini-2.5-flash")
    monkeypatch.setattr(Config, "OPENAI_API_KEY", "")
    monkeypatch.setattr(Config, "OLLAMA_BASE_URL", "")
    monkeypatch.setattr(Config, "DATABASE_URL", "")
    monkeypatch.setattr(Config, "SUPABASE_URL", "")

    app = create_app(db_path=db_file, keys_dir=keys_dir)
    app.config["TESTING"] = True
    c = app.test_client()

    # Default resolves to Gemini from env
    r_get = c.get("/api/ai/config")
    assert r_get.status_code == 200
    d_get = r_get.get_json()
    assert d_get["active"]["provider"] == "gemini"
    assert d_get["active"]["model"] == "gemini-2.5-flash"

    # Switch to a different Gemini model
    r_upd = c.post("/api/ai/config", json={"provider": "gemini", "model": "gemini-2.5-pro"})
    assert r_upd.status_code == 200
    assert r_upd.get_json()["active"] == {"provider": "gemini", "model": "gemini-2.5-pro"}

    # Switching to unconfigured provider fails with 400
    assert c.post("/api/ai/config", json={"provider": "openai", "model": "gpt-4o"}).status_code == 400
    # Invalid Gemini model path characters fail with 400
    assert c.post("/api/ai/config", json={"provider": "gemini", "model": "../evil"}).status_code == 400

    # Persists across app restart
    app2 = create_app(db_path=db_file, keys_dir=keys_dir)
    app2.config["TESTING"] = True
    c2 = app2.test_client()
    assert c2.get("/api/ai/config").get_json()["active"] == {
        "provider": "gemini",
        "model": "gemini-2.5-pro",
    }

    # Switch to offline mode and then reset back to .env defaults
    r_off = c2.post("/api/ai/config", json={"provider": "offline", "model": ""})
    assert r_off.status_code == 200
    assert r_off.get_json()["active"]["provider"] == "offline"

    r_reset = c2.post("/api/ai/config", json={"reset": True})
    assert r_reset.status_code == 200
    assert r_reset.get_json()["active"] == {"provider": "gemini", "model": "gemini-2.5-flash"}
    clear_runtime_ai_override()


def test_gui_display_capped_at_60_while_db_retains_all_and_bookmarks(tmp_path, monkeypatch):
    db_file = str(tmp_path / "cap60.db")
    keys_dir = str(tmp_path / "cap60_keys")
    monkeypatch.setattr(Config, "MAX_ARTICLES", 60)
    monkeypatch.setattr(Config, "DATABASE_URL", "")
    monkeypatch.setattr(Config, "SUPABASE_URL", "")

    # Pre-seed 65 articles directly in DB, with the oldest one (#1) bookmarked
    db = NewsDB(db_path=db_file)
    for i in range(1, 66):
        db.upsert_article(
            {
                "content_hash": sha256_fingerprint(f"article-{i}"),
                "url": f"https://example.com/art/{i}",
                "source_id": "qbitai",
                "source_name": "量子位",
                "title_zh": f"测试科技新闻 #{i}",
                "original_text": f"正文内容 {i}",
                "summary_zh": f"摘要 {i}",
                "topics": ["ai"],
                "sentiment": "neutral",
                "sentiment_scores": {"positive": 0.2, "neutral": 0.6, "negative": 0.2},
                "bookmarked": i == 1,
            }
        )
    assert db.get_stats()["total_articles"] == 65

    app = create_app(db_path=db_file, keys_dir=keys_dir)
    app.config["TESTING"] = True
    c = app.test_client()

    # GUI display is capped at 60 newest (#6..#65), while DB retains all 65
    resp = c.get("/api/articles?limit=100")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["count"] == 60
    assert data["stats"]["total_articles"] == 65
    urls = {a["url"] for a in data["articles"]}
    assert "https://example.com/art/65" in urls
    assert "https://example.com/art/1" not in urls

    # Older bookmarked article (#1) is still safely preserved and accessible via My Bookmarks
    bm_resp = c.get("/api/articles?bookmarked=true")
    assert bm_resp.status_code == 200
    bm_data = bm_resp.get_json()
    assert bm_data["count"] == 1
    assert bm_data["articles"][0]["url"] == "https://example.com/art/1"
