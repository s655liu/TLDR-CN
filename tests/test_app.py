"""Unit & integration tests for TL-DR CN."""

from unittest.mock import MagicMock, patch

import pytest

from app import create_app
from src.config import Config
from src.crypto_utils import sha256_fingerprint
from src.fetcher import classify_topics
from src.nlp import analyze_offline


@pytest.fixture()
def client(tmp_path):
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
    assert data["email"]["default_to"] == "s314liu@gmail.com"
    assert "ai" in data
    assert "rsa_key_fingerprint" in data
    assert len(data["sources"]) >= 8

    page = client.get("/")
    assert page.status_code == 200
    assert "TL-DR CN" in page.get_data(as_text=True)
    assert "s314liu@gmail.com" in page.get_data(as_text=True)


def test_topic_classification_chinese_ai_security_crypto():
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

    # Mark Carney classification (economy vs policy)
    topics_carney_econ = classify_topics("Mark Carney unveils new federal budget and tariff response plan", "")
    assert topics_carney_econ[0] == "carney_economy"

    topics_carney_pol = classify_topics("Mark Carney announces new Arctic defense and climate policy bill", "")
    assert topics_carney_pol[0] == "carney_policy"


def test_offline_nlp_chinese_summarization_and_sentiment():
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


def test_analyze_custom_text_caching_and_versioning(client):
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
    assert rb.get_json()["article"]["bookmarked"] is True

    # Filter by bookmarked
    rl = client.get("/api/articles?bookmarked=true")
    assert rl.get_json()["count"] == 1


def test_email_preview_and_send_mocked_smtp(client, monkeypatch):
    sample = "国内大模型与后量子加密技术迎来最新进展，开源社区推出全新安全推理框架。"
    client.post("/api/analyze", json={"input_data": sample, "use_llm": False})

    # Preview works without SMTP password
    prev = client.post("/api/email/preview", json={"topic": "all", "limit": 5})
    assert prev.status_code == 200
    pdata = prev.get_json()
    assert pdata["success"] is True
    assert pdata["subject"].startswith("[TL-DR CN · ")
    assert "TL-DR CN" in pdata["html_body"]
    assert "国内大模型" in pdata["plain_text"]

    # Send via mocked Gmail SMTP_SSL
    monkeypatch.setattr(Config, "SMTP_USER", "s314liu@gmail.com")
    monkeypatch.setattr(Config, "EMAIL_FROM", "s314liu@gmail.com")
    monkeypatch.setattr(Config, "SMTP_APP_PASSWORD", "test-app-password")
    monkeypatch.setattr(Config, "SMTP_USE_SSL", True)

    mock_smtp_instance = MagicMock()
    mock_smtp_cls = MagicMock()
    mock_smtp_cls.return_value.__enter__.return_value = mock_smtp_instance

    with patch("src.emailer.smtplib.SMTP_SSL", mock_smtp_cls):
        send_resp = client.post("/api/email/send", json={"topic": "all", "limit": 5})

    assert send_resp.status_code == 200
    sdata = send_resp.get_json()
    assert sdata["success"] is True
    assert sdata["sent"] is True
    assert sdata["to"] == "s314liu@gmail.com"
    assert sdata["count"] == 1
    mock_smtp_instance.login.assert_called_once_with("s314liu@gmail.com", "test-app-password")
    assert mock_smtp_instance.sendmail.called
    args = mock_smtp_instance.sendmail.call_args[0]
    assert args[0] == "s314liu@gmail.com"
    assert args[1] == ["s314liu@gmail.com"]


def test_send_daily_seven_editions_with_carney_isolation(client, monkeypatch):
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

    monkeypatch.setattr(Config, "SMTP_USER", "s314liu@gmail.com")
    monkeypatch.setattr(Config, "EMAIL_FROM", "s314liu@gmail.com")
    monkeypatch.setattr(Config, "SMTP_APP_PASSWORD", "test-app-password")
    monkeypatch.setattr(Config, "SMTP_USE_SSL", True)

    mock_smtp_instance = MagicMock()
    mock_smtp_cls = MagicMock()
    mock_smtp_cls.return_value.__enter__.return_value = mock_smtp_instance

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
    assert data["total_articles"] == 7
    assert mock_smtp_instance.sendmail.call_count == 7


def test_rsa_digest_signing_and_tamper_detection(client):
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
