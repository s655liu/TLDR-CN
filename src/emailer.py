"""Chinese HTML + plain-text email digest builder & Gmail SMTP sender for TL-DR CN."""

from datetime import datetime
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
import html
import re
import smtplib
import ssl
import time
from typing import Any, Dict, List, Optional

from src.config import Config, DAILY_EDITIONS, TOPIC_DEFINITIONS

SENTIMENT_ZH = {
    "positive": ("积极", "#16a34a", "#dcfce7"),
    "neutral": ("中性", "#b45309", "#fef3c7"),
    "negative": ("警示", "#dc2626", "#fee2e2"),
}

EDITION_MAP = {ed["topic"]: ed for ed in DAILY_EDITIONS}


def get_email_status() -> Dict[str, Any]:
    """Return current SMTP readiness (without exposing credentials)."""
    configured = bool(Config.SMTP_HOST and Config.SMTP_USER and Config.SMTP_APP_PASSWORD)
    return {
        "configured": configured,
        "smtp_host": Config.SMTP_HOST,
        "smtp_port": Config.SMTP_PORT,
        "smtp_user": Config.SMTP_USER,
        "default_to": Config.EMAIL_TO,
    }


def _topic_label_zh(topic_key: str) -> str:
    if topic_key == "all":
        return "全部科技"
    ed = EDITION_MAP.get(topic_key)
    if ed:
        return ed["name_zh"]
    meta = TOPIC_DEFINITIONS.get(topic_key)
    return meta["label_zh"] if meta else topic_key


def build_digest_email(
    articles: List[Dict[str, Any]],
    topic: str = "all",
    key_fingerprint: Optional[str] = None,
    payload_sha256: Optional[str] = None,
    edition_index: Optional[int] = None,
    edition_total: Optional[int] = None,
) -> Dict[str, str]:
    """Render TLDR-newsletter-style Chinese subject, plain-text, and HTML email."""
    date_str = datetime.now().strftime("%Y-%m-%d")
    edition = EDITION_MAP.get(topic)
    topic_zh = edition["name_zh"] if edition else _topic_label_zh(topic)
    subtitle = edition["subtitle"] if edition else "人工智能 · 网络安全 · 密码学 · 区块链 · 芯片半导体"
    accent = edition["accent"] if edition else "#0ea5e9"
    gradient = edition["gradient"] if edition else "linear-gradient(135deg,#0f172a,#1e3a5f)"

    ed_badge = f" ({edition_index}/{edition_total})" if (edition_index and edition_total) else ""
    subject = f"[TL-DR CN · {topic_zh}] {date_str} 每日简报{ed_badge} · {len(articles)}篇"

    # Plain-text version
    text_lines = [
        f"TL-DR CN · {topic_zh} ({date_str}){ed_badge}",
        f"{subtitle} | 共 {len(articles)} 篇精选",
        "=" * 54,
        "",
    ]
    for idx, a in enumerate(articles, 1):
        sent_label = SENTIMENT_ZH.get(a.get("sentiment", "neutral"), SENTIMENT_ZH["neutral"])[0]
        topics_str = " / ".join(_topic_label_zh(t) for t in a.get("topics", []))
        text_lines.append(f"{idx}. {a['title_zh']}")
        text_lines.append(f"   来源：{a.get('source_name', '')} | 分类：{topics_str} | 情绪：{sent_label}")
        text_lines.append(f"   摘要：{a.get('summary_zh', '')}")
        for kp in (a.get("key_points") or [])[:2]:
            if kp and kp not in (a.get("summary_zh") or ""):
                text_lines.append(f"   • {kp}")
        if str(a.get("url", "")).startswith(("http://", "https://")):
            text_lines.append(f"   原文：{a['url']}")
        text_lines.append("")

    if payload_sha256:
        text_lines.append("-" * 54)
        text_lines.append(f"RSA-2048 指纹: {key_fingerprint or 'N/A'} | SHA-256: {payload_sha256[:24]}...")

    plain_text = "\n".join(text_lines)

    # HTML version (TLDR newsletter style)
    cards_html: List[str] = []
    for idx, a in enumerate(articles, 1):
        title = html.escape(a.get("title_zh", ""))
        source = html.escape(a.get("source_name", ""))
        summary = html.escape(a.get("summary_zh", ""))
        url = a.get("url", "")
        is_link = str(url).startswith(("http://", "https://"))
        title_block = (
            f'<a href="{html.escape(url)}" style="color:#0f172a;text-decoration:none;font-weight:700;">{idx}. {title}</a>'
            if is_link
            else f'<span style="color:#0f172a;font-weight:700;">{idx}. {title}</span>'
        )

        sent_label, sent_fg, sent_bg = SENTIMENT_ZH.get(
            a.get("sentiment", "neutral"), SENTIMENT_ZH["neutral"]
        )
        topic_badges = "".join(
            f'<span style="display:inline-block;background:#eef2ff;color:#4338ca;font-size:11px;'
            f'padding:2px 7px;border-radius:4px;margin-right:5px;">{html.escape(_topic_label_zh(t))}</span>'
            for t in (a.get("topics") or [])
        )

        points = [
            p for p in (a.get("key_points") or [])[:2]
            if p and p not in (a.get("summary_zh") or "")
        ]
        points_html = ""
        if points:
            li_items = "".join(f'<li style="margin:3px 0;">{html.escape(p)}</li>' for p in points)
            points_html = f'<ul style="margin:8px 0 4px 18px;padding:0;color:#475569;font-size:13px;">{li_items}</ul>'

        link_html = (
            f'<div style="margin-top:8px;"><a href="{html.escape(url)}" '
            f'style="color:{accent};font-size:12px;font-weight:600;text-decoration:none;">阅读原文 ↗</a></div>'
            if is_link
            else ""
        )

        cards_html.append(
            f"""
            <div style="background:#ffffff;border:1px solid #e2e8f0;border-radius:10px;padding:16px;margin-bottom:14px;">
              <div style="font-size:12px;color:#64748b;margin-bottom:6px;">
                <strong style="color:#334155;">{source}</strong>
                &nbsp;·&nbsp;
                <span style="display:inline-block;background:{sent_bg};color:{sent_fg};font-size:11px;font-weight:700;padding:1px 7px;border-radius:999px;">{sent_label}</span>
              </div>
              <div style="font-size:16px;line-height:1.45;margin-bottom:8px;">{title_block}</div>
              <div style="background:#f8fafc;border-left:3px solid {accent};padding:10px 12px;border-radius:4px;font-size:14px;color:#1e293b;line-height:1.6;">
                <strong style="color:{accent};font-size:11px;letter-spacing:0.05em;">TL;DR</strong><br/>
                {summary}
              </div>
              {points_html}
              <div style="margin-top:10px;">{topic_badges}</div>
              {link_html}
            </div>
            """
        )

    footer_crypto = ""
    if payload_sha256:
        footer_crypto = (
            f'<div style="margin-top:6px;font-family:monospace;font-size:11px;color:#94a3b8;">'
            f'RSA-2048 指纹: {html.escape(key_fingerprint or "N/A")} · '
            f'SHA-256: {html.escape(payload_sha256[:24])}...</div>'
        )

    est_mins = max(1, round(len(articles) * 0.6))
    html_body = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head><meta charset="UTF-8" /></head>
<body style="margin:0;padding:0;background:#f1f5f9;font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;">
  <div style="max-width:680px;margin:24px auto;padding:0 12px;">
    <div style="background:{gradient};color:#ffffff;padding:22px 24px;border-radius:12px 12px 0 0;">
      <div style="font-size:11px;letter-spacing:0.08em;text-transform:uppercase;color:#cbd5e1;margin-bottom:4px;">
        TL-DR CN 每日专刊{html.escape(ed_badge)} · 约 {est_mins} 分钟阅读
      </div>
      <div style="font-size:21px;font-weight:800;letter-spacing:0.01em;">{html.escape(topic_zh)}</div>
      <div style="font-size:13px;color:#e2e8f0;margin-top:4px;">
        {html.escape(date_str)} · {html.escape(subtitle)} · 共 {len(articles)} 篇
      </div>
    </div>
    <div style="background:#f8fafc;padding:18px;border:1px solid #e2e8f0;border-top:none;border-radius:0 0 12px 12px;">
      {''.join(cards_html) if cards_html else '<p style="color:#64748b;text-align:center;">本期暂无新收录文章。</p>'}
      <div style="text-align:center;color:#94a3b8;font-size:12px;margin-top:16px;padding-top:12px;border-top:1px solid #e2e8f0;">
        由 <strong>TL-DR CN</strong> 自动抓取并生成中文摘要 · 每日 9:00 AM PDT 前送达
        {footer_crypto}
      </div>
    </div>
  </div>
</body>
</html>
"""

    return {
        "subject": subject,
        "plain_text": plain_text,
        "html_body": html_body,
    }


def _build_mime_message(recipient: str, subject: str, plain_text: str, html_body: str) -> MIMEMultipart:
    msg = MIMEMultipart("alternative")
    msg["Subject"] = Header(subject, "utf-8")
    msg["From"] = formataddr((str(Header("TL-DR CN", "utf-8")), Config.EMAIL_FROM))
    msg["To"] = recipient
    msg.attach(MIMEText(plain_text, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))
    return msg


def _deliver_once(host: str, port: int, use_ssl: bool, user: str, password: str, recipient: str, raw_msg: str) -> None:
    ctx = ssl.create_default_context()
    if use_ssl:
        with smtplib.SMTP_SSL(host, port, timeout=25, context=ctx) as server:
            server.ehlo()
            server.login(user, password)
            server.sendmail(Config.EMAIL_FROM, [recipient], raw_msg)
    else:
        with smtplib.SMTP(host, port, timeout=25) as server:
            server.ehlo()
            server.starttls(context=ctx)
            server.ehlo()
            server.login(user, password)
            server.sendmail(Config.EMAIL_FROM, [recipient], raw_msg)


def _send_via_smtp(recipient: str, subject: str, plain_text: str, html_body: str) -> None:
    password = re.sub(r"\s+", "", Config.SMTP_APP_PASSWORD or "")
    if not password.isascii():
        raise RuntimeError(
            "SMTP_APP_PASSWORD 包含非 ASCII 字符，请重新从 Google 应用专用密码页面复制 16 位纯英文字母密码。"
        )

    msg = _build_mime_message(recipient, subject, plain_text, html_body)
    raw_msg = msg.as_string()

    # Try configured transport first, then automatically fall back between STARTTLS:587 and SSL:465 for Gmail
    attempts = [(Config.SMTP_HOST, Config.SMTP_PORT, Config.SMTP_USE_SSL)]
    if Config.SMTP_HOST == "smtp.gmail.com":
        alt = (Config.SMTP_HOST, 465, True) if not Config.SMTP_USE_SSL else (Config.SMTP_HOST, 587, False)
        if alt not in attempts:
            attempts.append(alt)

    last_err: Optional[Exception] = None
    for idx, (host, port, use_ssl) in enumerate(attempts):
        try:
            _deliver_once(host, port, use_ssl, Config.SMTP_USER, password, recipient, raw_msg)
            return
        except smtplib.SMTPAuthenticationError as exc:
            raise RuntimeError(
                f"Gmail 登录被拒绝 ({exc.smtp_code})：请确认 GitHub Secret SMTP_APP_PASSWORD 是 "
                f"{Config.SMTP_USER} 账号生成的 16 位 Google 应用专用密码（不是 Gmail 登录密码）。"
            ) from exc
        except (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError, OSError) as exc:
            last_err = exc
            if idx < len(attempts) - 1:
                time.sleep(1.0)
                continue
            hint = ""
            if Config.SMTP_HOST == "smtp.gmail.com" and len(password) != 16:
                hint = "（提示：Google 应用专用密码应为 16 位英文字母，请检查 GitHub Secret SMTP_APP_PASSWORD 是否填写正确。）"
            raise RuntimeError(f"SMTP 连接中断 ({host}:{port}): {exc}{hint}") from exc

    if last_err:
        raise last_err


def send_digest_email(
    articles: List[Dict[str, Any]],
    to_email: Optional[str] = None,
    topic: str = "all",
    key_fingerprint: Optional[str] = None,
    payload_sha256: Optional[str] = None,
    edition_index: Optional[int] = None,
    edition_total: Optional[int] = None,
) -> Dict[str, Any]:
    """Send a single rendered TL-DR CN Chinese digest via Gmail SMTP."""
    recipient = (to_email or Config.EMAIL_TO or "").strip()
    if not recipient or "@" not in recipient:
        raise ValueError("请提供有效的收件邮箱地址。")
    if not articles:
        raise ValueError("当前没有可发送的新闻，请先抓取新闻。")
    if not Config.SMTP_USER or not Config.SMTP_APP_PASSWORD:
        raise RuntimeError(
            "尚未配置邮箱发送凭据：请在 .env 中设置 SMTP_USER 与 SMTP_APP_PASSWORD（Gmail 16位应用专用密码）。"
        )

    rendered = build_digest_email(
        articles=articles,
        topic=topic,
        key_fingerprint=key_fingerprint,
        payload_sha256=payload_sha256,
        edition_index=edition_index,
        edition_total=edition_total,
    )
    _send_via_smtp(recipient, rendered["subject"], rendered["plain_text"], rendered["html_body"])

    return {
        "sent": True,
        "to": recipient,
        "topic": topic,
        "subject": rendered["subject"],
        "count": len(articles),
    }


def select_daily_edition_articles(
    db: Any,
    per_edition: int = 5,
) -> List[Dict[str, Any]]:
    """Build deduplicated themed editions with strict group isolation (CN Tech vs Mark Carney)."""
    used_urls = set()
    editions_out: List[Dict[str, Any]] = []
    carney_topics = {"carney_economy", "carney_policy"}

    def _matches_group(art: Dict[str, Any], group: str) -> bool:
        art_topics = set(art.get("topics") or [])
        is_carney = bool(art_topics & carney_topics)
        return is_carney if group == "carney" else (not is_carney)

    for idx, ed in enumerate(DAILY_EDITIONS, 1):
        topic = ed["topic"]
        group = ed.get("group", "tech")
        candidates = db.list_articles(topic=topic, limit=per_edition * 4)
        picked: List[Dict[str, Any]] = []
        for art in candidates:
            if art["url"] in used_urls or not _matches_group(art, group):
                continue
            used_urls.add(art["url"])
            picked.append(art)
            if len(picked) >= per_edition:
                break

        # Backfill strictly within the same group (tech stays tech, Mark Carney stays Mark Carney)
        if len(picked) < per_edition:
            if group == "carney":
                other_topic = "carney_policy" if topic == "carney_economy" else "carney_economy"
                fallback_pool = db.list_articles(topic=other_topic, limit=40)
            else:
                fallback_pool = db.list_articles(topic="all", limit=80)
            for art in fallback_pool:
                if art["url"] in used_urls or not _matches_group(art, group):
                    continue
                used_urls.add(art["url"])
                picked.append(art)
                if len(picked) >= per_edition:
                    break

        editions_out.append(
            {
                "edition_index": idx,
                "edition_total": len(DAILY_EDITIONS),
                "topic": topic,
                "group": group,
                "name_zh": ed["name_zh"],
                "articles": picked,
            }
        )

    return editions_out


def send_daily_editions(
    db: Any,
    signer: Any,
    to_email: Optional[str] = None,
    per_edition: int = 5,
    pause_seconds: float = 1.5,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Build and send all 5 themed TL-DR CN daily emails (each containing several articles)."""
    recipient = (to_email or Config.EMAIL_TO or "").strip()
    if not dry_run:
        if not recipient or "@" not in recipient:
            raise ValueError("请提供有效的收件邮箱地址。")
        if not Config.SMTP_USER or not Config.SMTP_APP_PASSWORD:
            raise RuntimeError(
                "尚未配置邮箱发送凭据：请在 .env（或 GitHub Secrets）中设置 SMTP_USER 与 SMTP_APP_PASSWORD。"
            )

    editions = select_daily_edition_articles(db, per_edition=per_edition)
    results: List[Dict[str, Any]] = []

    for i, ed in enumerate(editions):
        articles = ed["articles"]
        if not articles:
            results.append(
                {
                    "edition_index": ed["edition_index"],
                    "topic": ed["topic"],
                    "name_zh": ed["name_zh"],
                    "count": 0,
                    "sent": False,
                    "skipped": True,
                }
            )
            continue

        signed = signer.sign_digest(articles, topic=ed["topic"])
        if dry_run:
            rendered = build_digest_email(
                articles=articles,
                topic=ed["topic"],
                key_fingerprint=signed["key_fingerprint"],
                payload_sha256=signed["payload_sha256"],
                edition_index=ed["edition_index"],
                edition_total=ed["edition_total"],
            )
            results.append(
                {
                    "edition_index": ed["edition_index"],
                    "topic": ed["topic"],
                    "name_zh": ed["name_zh"],
                    "count": len(articles),
                    "sent": False,
                    "dry_run": True,
                    "subject": rendered["subject"],
                    "plain_text": rendered["plain_text"],
                }
            )
        else:
            res = send_digest_email(
                articles=articles,
                to_email=recipient,
                topic=ed["topic"],
                key_fingerprint=signed["key_fingerprint"],
                payload_sha256=signed["payload_sha256"],
                edition_index=ed["edition_index"],
                edition_total=ed["edition_total"],
            )
            results.append(
                {
                    "edition_index": ed["edition_index"],
                    "topic": ed["topic"],
                    "name_zh": ed["name_zh"],
                    "count": res["count"],
                    "sent": True,
                    "subject": res["subject"],
                }
            )
            if pause_seconds > 0 and i < len(editions) - 1:
                time.sleep(pause_seconds)

    return {
        "to": recipient,
        "editions_sent": sum(1 for r in results if r.get("sent")),
        "total_editions": len(editions),
        "total_articles": sum(r.get("count", 0) for r in results),
        "results": results,
    }
