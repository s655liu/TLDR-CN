"""Chinese HTML + plain-text email digest builder & Gmail SMTP sender for TL-DR CN."""

from contextlib import contextmanager
from datetime import datetime, timezone
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
import html
import re
import smtplib
import ssl
import time
from typing import Any, Dict, Iterator, List, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from src.config import ALL_EDITION_TOPICS, Config, DAILY_EDITIONS, TOPIC_DEFINITIONS
from src.subscribers import validate_email_address

SENTIMENT_ZH = {
    "positive": ("积极", "#16a34a", "#dcfce7"),
    "neutral": ("中性", "#b45309", "#fef3c7"),
    "negative": ("警示", "#dc2626", "#fee2e2"),
}

EDITION_MAP = {ed["topic"]: ed for ed in DAILY_EDITIONS}


def _digest_date_str() -> str:
    """Return YYYY-MM-DD in the configured digest timezone (default America/Vancouver)."""
    try:
        tz = ZoneInfo(Config.DIGEST_TIMEZONE)
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        tz = timezone.utc
    return datetime.now(tz).strftime("%Y-%m-%d")


def _validate_email(addr: str) -> str:
    """Validate an email address and reject CR/LF header injection."""
    return validate_email_address(addr)


def _parse_email_list(raw: str) -> List[str]:
    """Parse one or more comma/semicolon-separated email addresses."""
    parts = [p.strip() for p in re.split(r"[,;]", raw or "") if p.strip()]
    seen = set()
    out: List[str] = []
    for p in parts:
        cleaned = _validate_email(p)
        if cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)
    return out


def _get_smtp_password() -> str:
    password = re.sub(r"\s+", "", Config.SMTP_APP_PASSWORD or "")
    if not Config.SMTP_USER or not password:
        raise RuntimeError(
            "尚未配置邮箱发送凭据：请在 .env（或 GitHub Secrets）中设置 SMTP_USER 与 SMTP_APP_PASSWORD（Gmail 16位应用专用密码）。"
        )
    if not password.isascii():
        raise RuntimeError(
            "SMTP_APP_PASSWORD 包含非 ASCII 字符，请重新从 Google 应用专用密码页面复制 16 位纯英文字母密码。"
        )
    return password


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
    unsubscribe_token: Optional[str] = None,
) -> Dict[str, str]:
    """Render TLDR-newsletter-style Chinese subject, plain-text, and HTML email."""
    date_str = _digest_date_str()
    edition = EDITION_MAP.get(topic)
    topic_zh = edition["name_zh"] if edition else _topic_label_zh(topic)
    subtitle = edition["subtitle"] if edition else "人工智能 · 网络安全 · 密码学 · 区块链 · 芯片半导体"
    accent = edition["accent"] if edition else "#0ea5e9"
    gradient = edition["gradient"] if edition else "linear-gradient(135deg,#0f172a,#1e3a5f)"

    unsubscribe_url = ""
    if unsubscribe_token and Config.APP_PUBLIC_URL:
        unsubscribe_url = f"{Config.APP_PUBLIC_URL.rstrip('/')}/unsubscribe/{unsubscribe_token}"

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
    if unsubscribe_url:
        text_lines.append(f"退订此邮件简报：{unsubscribe_url}")
    elif unsubscribe_token:
        text_lines.append("如需退订或调整订阅专刊，请直接回复此邮件告知发件人。")

    plain_text = "\n".join(text_lines)

    # HTML version (TLDR newsletter style, with solid background-color fallback for Outlook)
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

    footer_unsub = ""
    if unsubscribe_url:
        footer_unsub = (
            f'<div style="margin-top:8px;font-size:11px;color:#64748b;">'
            f'<a href="{html.escape(unsubscribe_url)}" style="color:#64748b;text-decoration:underline;">'
            f'退订此邮件简报</a></div>'
        )
    elif unsubscribe_token:
        footer_unsub = (
            '<div style="margin-top:8px;font-size:11px;color:#94a3b8;">'
            '如需退订或调整订阅专刊，请直接回复此邮件告知发件人。</div>'
        )

    est_mins = max(1, round(len(articles) * 0.6))
    html_body = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head><meta charset="UTF-8" /></head>
<body style="margin:0;padding:0;background:#f1f5f9;font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;">
  <div style="max-width:680px;margin:24px auto;padding:0 12px;">
    <div style="background-color:{accent};background:{gradient};color:#ffffff;padding:22px 24px;border-radius:12px 12px 0 0;">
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
        由 <strong>TL-DR CN</strong> 自动抓取并生成中文摘要 · 每日温哥华时间 9:00 AM 前送达
        {footer_crypto}
        {footer_unsub}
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
        "unsubscribe_url": unsubscribe_url,
    }


def _build_mime_message(
    recipient: str,
    subject: str,
    plain_text: str,
    html_body: str,
    unsubscribe_url: str = "",
) -> MIMEMultipart:
    sender = Config.effective_email_from()
    msg = MIMEMultipart("alternative")
    msg["Subject"] = Header(subject, "utf-8")
    msg["From"] = formataddr((str(Header("TL-DR CN", "utf-8")), sender))
    msg["To"] = recipient
    if unsubscribe_url:
        msg["List-Unsubscribe"] = f"<{unsubscribe_url}>"
    msg.attach(MIMEText(plain_text, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))
    return msg


def _smtp_attempts():
    attempts = [(Config.SMTP_HOST, Config.SMTP_PORT, Config.SMTP_USE_SSL)]
    if Config.SMTP_HOST == "smtp.gmail.com":
        alt = (Config.SMTP_HOST, 465, True) if not Config.SMTP_USE_SSL else (Config.SMTP_HOST, 587, False)
        if alt not in attempts:
            attempts.append(alt)
    return attempts


def _close_smtp(server: Any) -> None:
    if server is None:
        return
    try:
        server.quit()
    except Exception:
        try:
            server.close()
        except Exception:
            pass


def _connect_smtp(password: str) -> Any:
    """Open and authenticate an SMTP connection with STARTTLS:587 <-> SSL:465 fallback."""
    ctx = ssl.create_default_context()
    attempts = _smtp_attempts()
    last_err: Optional[Exception] = None

    for idx, (host, port, use_ssl) in enumerate(attempts):
        server = None
        try:
            if use_ssl:
                server = smtplib.SMTP_SSL(host, port, timeout=25, context=ctx)
                server.ehlo()
            else:
                server = smtplib.SMTP(host, port, timeout=25)
                server.ehlo()
                server.starttls(context=ctx)
                server.ehlo()
            server.login(Config.SMTP_USER, password)
            return server
        except smtplib.SMTPAuthenticationError as exc:
            _close_smtp(server)
            raise RuntimeError(
                f"Gmail 登录被拒绝 ({exc.smtp_code})：请确认 SMTP_APP_PASSWORD 是 "
                f"{Config.SMTP_USER} 账号生成的 16 位 Google 应用专用密码（不是 Gmail 登录密码）。"
            ) from exc
        except (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError, OSError) as exc:
            _close_smtp(server)
            last_err = exc
            if idx < len(attempts) - 1:
                time.sleep(1.0)
                continue
            hint = ""
            if Config.SMTP_HOST == "smtp.gmail.com" and len(password) != 16:
                hint = "（提示：Google 应用专用密码应为 16 位英文字母，请检查 SMTP_APP_PASSWORD 是否填写正确。）"
            raise RuntimeError(f"SMTP 连接中断 ({host}:{port}): {exc}{hint}") from exc

    if last_err:
        raise last_err
    raise RuntimeError("无法建立 SMTP 连接。")


@contextmanager
def _open_smtp_session(password: str) -> Iterator[Any]:
    """Context manager wrapper around _connect_smtp/_close_smtp."""
    server = _connect_smtp(password)
    try:
        yield server
    finally:
        _close_smtp(server)


def _send_via_smtp(
    recipient: str,
    subject: str,
    plain_text: str,
    html_body: str,
    unsubscribe_url: str = "",
) -> None:
    password = _get_smtp_password()
    msg = _build_mime_message(
        recipient, subject, plain_text, html_body, unsubscribe_url=unsubscribe_url
    )
    raw_msg = msg.as_string()
    sender = Config.effective_email_from()
    with _open_smtp_session(password) as server:
        server.sendmail(sender, [recipient], raw_msg)


def _normalize_target_subscribers(
    to_email: Optional[str],
    subscribers: Optional[List[Dict[str, Any]]],
    *,
    dry_run: bool = False,
) -> List[Dict[str, Any]]:
    """Resolve recipient list from explicit to_email, subscriber DB list, or Config.EMAIL_TO."""
    explicit_to = (to_email or "").strip()
    if explicit_to:
        emails = _parse_email_list(explicit_to)
        return [
            {
                "email": addr,
                "editions": list(ALL_EDITION_TOPICS),
                "active": True,
                "unsubscribe_token": "",
            }
            for addr in emails
        ]

    if subscribers is not None:
        normalized: List[Dict[str, Any]] = []
        seen = set()
        for sub in subscribers:
            if not sub.get("active", True):
                continue
            addr = _validate_email(str(sub.get("email", "")))
            if addr in seen:
                continue
            seen.add(addr)
            eds = sub.get("editions") or list(ALL_EDITION_TOPICS)
            normalized.append(
                {
                    "email": addr,
                    "editions": list(eds),
                    "active": True,
                    "unsubscribe_token": str(sub.get("unsubscribe_token") or ""),
                }
            )
        if normalized:
            return normalized
        # Fall back to Config.EMAIL_TO when subscriber DB has no active entries
        if Config.EMAIL_TO:
            return _normalize_target_subscribers(Config.EMAIL_TO, None, dry_run=dry_run)
        if dry_run:
            return []
        raise ValueError("当前没有活跃的订阅用户，请先在订阅管理中添加邮箱，或在 .env 中配置 EMAIL_TO。")

    fallback_to = (Config.EMAIL_TO or "").strip()
    if fallback_to:
        return _normalize_target_subscribers(fallback_to, None, dry_run=dry_run)
    if dry_run:
        return []
    raise ValueError("请提供有效的收件邮箱地址。")


def send_digest_email(
    articles: List[Dict[str, Any]],
    to_email: Optional[str] = None,
    subscribers: Optional[List[Dict[str, Any]]] = None,
    topic: str = "all",
    key_fingerprint: Optional[str] = None,
    payload_sha256: Optional[str] = None,
    edition_index: Optional[int] = None,
    edition_total: Optional[int] = None,
    pause_seconds: float = 0.5,
) -> Dict[str, Any]:
    """Send a single rendered TL-DR CN Chinese digest to one email or all matching subscribers."""
    if not articles:
        raise ValueError("当前没有可发送的新闻，请先抓取新闻。")

    targets = _normalize_target_subscribers(to_email, subscribers, dry_run=False)
    if subscribers is not None and not (to_email or "").strip() and topic != "all":
        targets = [s for s in targets if topic in (s.get("editions") or [])]
        if not targets:
            raise ValueError(f"当前没有订阅“{_topic_label_zh(topic)}”专刊的活跃用户。")

    password = _get_smtp_password()
    sender = Config.effective_email_from()

    delivered: List[str] = []
    failed: List[Dict[str, str]] = []
    subject = ""

    active_server = _connect_smtp(password)
    try:
        for idx, sub in enumerate(targets):
            rendered = build_digest_email(
                articles=articles,
                topic=topic,
                key_fingerprint=key_fingerprint,
                payload_sha256=payload_sha256,
                edition_index=edition_index,
                edition_total=edition_total,
                unsubscribe_token=sub.get("unsubscribe_token") or None,
            )
            subject = rendered["subject"]
            raw_msg = _build_mime_message(
                sub["email"],
                rendered["subject"],
                rendered["plain_text"],
                rendered["html_body"],
                unsubscribe_url=rendered["unsubscribe_url"],
            ).as_string()
            try:
                active_server.sendmail(sender, [sub["email"]], raw_msg)
                delivered.append(sub["email"])
            except (smtplib.SMTPServerDisconnected, OSError):
                _close_smtp(active_server)
                active_server = None
                try:
                    active_server = _connect_smtp(password)
                    active_server.sendmail(sender, [sub["email"]], raw_msg)
                    delivered.append(sub["email"])
                except Exception as retry_exc:
                    failed.append({"email": sub["email"], "error": str(retry_exc)})
            except Exception as send_exc:
                failed.append({"email": sub["email"], "error": str(send_exc)})

            if pause_seconds > 0 and idx < len(targets) - 1:
                time.sleep(pause_seconds)
    finally:
        _close_smtp(active_server)

    if not delivered and failed:
        raise RuntimeError(f"邮件发送失败：{failed[0]['error']}")

    return {
        "sent": bool(delivered),
        "to": ", ".join(delivered),
        "recipients": delivered,
        "recipients_count": len(delivered),
        "failed": failed,
        "topic": topic,
        "subject": subject,
        "count": len(articles),
    }


def select_daily_edition_articles(
    db: Any,
    per_edition: int = 5,
    exclude_sent_within_hours: int = 20,
) -> List[Dict[str, Any]]:
    """Build deduplicated themed editions with strict group isolation (CN Tech vs Mark Carney).

    Prioritizes freshly published, unsent articles before falling back to recently sent ones.
    """
    used_urls = set()
    editions_out: List[Dict[str, Any]] = []
    carney_topics = {"carney_economy", "carney_policy"}

    def _matches_group(art: Dict[str, Any], group: str) -> bool:
        art_topics = set(art.get("topics") or [])
        is_carney = bool(art_topics & carney_topics)
        return is_carney if group == "carney" else (not is_carney)

    def _pick_from(pool: List[Dict[str, Any]], group: str, picked: List[Dict[str, Any]]) -> None:
        for art in pool:
            if len(picked) >= per_edition:
                return
            if art["url"] in used_urls or not _matches_group(art, group):
                continue
            used_urls.add(art["url"])
            picked.append(art)

    for idx, ed in enumerate(DAILY_EDITIONS, 1):
        topic = ed["topic"]
        group = ed.get("group", "tech")
        picked: List[Dict[str, Any]] = []

        # 1. Fresh unsent articles matching this exact edition topic (newest published first)
        fresh_topic = db.list_articles(
            topic=topic,
            exclude_sent_within_hours=exclude_sent_within_hours,
            order_by="published",
            limit=per_edition * 4,
        )
        _pick_from(fresh_topic, group, picked)

        # 2. Fresh unsent articles from the same group (tech stays tech, Carney stays Carney)
        if len(picked) < per_edition:
            if group == "carney":
                other_topic = "carney_policy" if topic == "carney_economy" else "carney_economy"
                fresh_fallback = db.list_articles(
                    topic=other_topic,
                    exclude_sent_within_hours=exclude_sent_within_hours,
                    order_by="published",
                    limit=40,
                )
            else:
                fresh_fallback = db.list_articles(
                    topic="all",
                    exclude_sent_within_hours=exclude_sent_within_hours,
                    order_by="published",
                    limit=80,
                )
            _pick_from(fresh_fallback, group, picked)

        # 3. Last resort if DB has few brand-new items: include previously sent articles in same group
        if len(picked) < per_edition:
            older_topic = db.list_articles(
                topic=topic,
                order_by="published",
                limit=per_edition * 4,
            )
            _pick_from(older_topic, group, picked)

        if len(picked) < per_edition:
            if group == "carney":
                other_topic = "carney_policy" if topic == "carney_economy" else "carney_economy"
                older_fallback = db.list_articles(topic=other_topic, order_by="published", limit=40)
            else:
                older_fallback = db.list_articles(topic="all", order_by="published", limit=80)
            _pick_from(older_fallback, group, picked)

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
    subscribers: Optional[List[Dict[str, Any]]] = None,
    per_edition: int = 5,
    pause_seconds: float = 1.0,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Build and send all 7 themed TL-DR CN daily emails to one recipient or all active subscribers."""
    targets = _normalize_target_subscribers(to_email, subscribers, dry_run=dry_run)
    recipient_emails = [t["email"] for t in targets]
    to_display = ", ".join(recipient_emails)
    password = "" if dry_run else _get_smtp_password()

    editions = select_daily_edition_articles(db, per_edition=per_edition)
    results: List[Dict[str, Any]] = []

    if dry_run:
        for ed in editions:
            articles = ed["articles"]
            matching_subs = [t for t in targets if ed["topic"] in (t.get("editions") or [])]
            if not articles:
                results.append(
                    {
                        "edition_index": ed["edition_index"],
                        "topic": ed["topic"],
                        "name_zh": ed["name_zh"],
                        "count": 0,
                        "sent": False,
                        "skipped": True,
                        "recipients": [s["email"] for s in matching_subs],
                    }
                )
                continue
            signed = signer.sign_digest(articles, topic=ed["topic"])
            sample_token = matching_subs[0].get("unsubscribe_token") if matching_subs else None
            rendered = build_digest_email(
                articles=articles,
                topic=ed["topic"],
                key_fingerprint=signed["key_fingerprint"],
                payload_sha256=signed["payload_sha256"],
                edition_index=ed["edition_index"],
                edition_total=ed["edition_total"],
                unsubscribe_token=sample_token or None,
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
                    "recipients": [s["email"] for s in matching_subs],
                    "recipients_count": len(matching_subs),
                }
            )
        return {
            "to": to_display,
            "recipients": recipient_emails,
            "recipients_count": len(recipient_emails),
            "editions_sent": 0,
            "editions_failed": 0,
            "deliveries_sent": 0,
            "deliveries_failed": 0,
            "total_editions": len(editions),
            "total_articles": sum(r.get("count", 0) for r in results),
            "results": results,
        }

    # Build work items: (edition, matching_subscribers)
    work_plan = []
    for ed in editions:
        matching_subs = [t for t in targets if ed["topic"] in (t.get("editions") or [])]
        work_plan.append((ed, matching_subs))

    total_planned_deliveries = sum(
        len(subs) for ed, subs in work_plan if ed["articles"] and subs
    )

    # Skip opening an SMTP connection altogether if there is nothing to send
    if total_planned_deliveries == 0:
        results = [
            {
                "edition_index": ed["edition_index"],
                "topic": ed["topic"],
                "name_zh": ed["name_zh"],
                "count": len(ed["articles"]),
                "sent": False,
                "skipped": True,
                "recipients": [s["email"] for s in subs],
                "delivered": 0,
                "failed": 0,
            }
            for ed, subs in work_plan
        ]
        return {
            "to": to_display,
            "recipients": recipient_emails,
            "recipients_count": len(recipient_emails),
            "editions_sent": 0,
            "editions_failed": 0,
            "deliveries_sent": 0,
            "deliveries_failed": 0,
            "total_editions": len(editions),
            "total_articles": 0,
            "results": results,
        }

    # Deliver all (edition, subscriber) pairs over a single reused SMTP session
    sender = Config.effective_email_from()
    active_server = _connect_smtp(password)
    deliveries_sent = 0
    deliveries_failed = 0
    deliveries_attempted = 0
    try:
        for ed, matching_subs in work_plan:
            articles = ed["articles"]
            if not articles or not matching_subs:
                results.append(
                    {
                        "edition_index": ed["edition_index"],
                        "topic": ed["topic"],
                        "name_zh": ed["name_zh"],
                        "count": len(articles),
                        "sent": False,
                        "skipped": True,
                        "recipients": [s["email"] for s in matching_subs],
                        "delivered": 0,
                        "failed": 0,
                    }
                )
                continue

            signed = signer.sign_digest(articles, topic=ed["topic"])
            ed_delivered: List[str] = []
            ed_errors: List[str] = []
            ed_subject = ""

            for sub in matching_subs:
                rendered = build_digest_email(
                    articles=articles,
                    topic=ed["topic"],
                    key_fingerprint=signed["key_fingerprint"],
                    payload_sha256=signed["payload_sha256"],
                    edition_index=ed["edition_index"],
                    edition_total=ed["edition_total"],
                    unsubscribe_token=sub.get("unsubscribe_token") or None,
                )
                ed_subject = rendered["subject"]
                raw_msg = _build_mime_message(
                    sub["email"],
                    rendered["subject"],
                    rendered["plain_text"],
                    rendered["html_body"],
                    unsubscribe_url=rendered["unsubscribe_url"],
                ).as_string()

                deliveries_attempted += 1
                try:
                    active_server.sendmail(sender, [sub["email"]], raw_msg)
                    ed_delivered.append(sub["email"])
                    deliveries_sent += 1
                except (smtplib.SMTPServerDisconnected, OSError):
                    # Reconnect once and keep the new live session for remaining deliveries
                    _close_smtp(active_server)
                    active_server = None
                    try:
                        active_server = _connect_smtp(password)
                        active_server.sendmail(sender, [sub["email"]], raw_msg)
                        ed_delivered.append(sub["email"])
                        deliveries_sent += 1
                    except Exception as retry_exc:
                        deliveries_failed += 1
                        ed_errors.append(f"{sub['email']}: {retry_exc}")
                except Exception as send_exc:
                    deliveries_failed += 1
                    ed_errors.append(f"{sub['email']}: {send_exc}")

                if pause_seconds > 0 and deliveries_attempted < total_planned_deliveries:
                    time.sleep(pause_seconds)

            if ed_delivered and hasattr(db, "mark_articles_sent"):
                db.mark_articles_sent([a["id"] for a in articles if a.get("id") is not None])

            item_res: Dict[str, Any] = {
                "edition_index": ed["edition_index"],
                "topic": ed["topic"],
                "name_zh": ed["name_zh"],
                "count": len(articles),
                "sent": bool(ed_delivered),
                "subject": ed_subject,
                "recipients": ed_delivered,
                "delivered": len(ed_delivered),
                "failed": len(ed_errors),
            }
            if ed_errors:
                item_res["error"] = "; ".join(ed_errors)
            results.append(item_res)
    finally:
        _close_smtp(active_server)

    editions_sent = sum(1 for r in results if r.get("sent"))
    editions_failed = sum(1 for r in results if r.get("error"))
    return {
        "to": to_display,
        "recipients": recipient_emails,
        "recipients_count": len(recipient_emails),
        "editions_sent": editions_sent,
        "editions_failed": editions_failed,
        "deliveries_sent": deliveries_sent,
        "deliveries_failed": deliveries_failed,
        "total_editions": len(editions),
        "total_articles": sum(r.get("count", 0) for r in results if r.get("sent")),
        "results": results,
    }
