"""TL-DR CN CLI: 一键抓取新闻并发送每日 7 封主题中文简报（5 封中国科技 + 2 封马克·卡尼新政）。

用法示例:
    python send_digest.py                           # 默认模式：抓取并发送给 Neon Postgres/SQLite 中的活跃订阅者（回退 EMAIL_TO）
    python send_digest.py --dry-run                 # 抓取并在控制台预览全部 7 封简报，不发邮件
    python send_digest.py --per-edition 6           # 每封简报包含 6 篇文章（1-10）
    python send_digest.py --to someone@example.com  # 仅发送给指定测试邮箱
    python send_digest.py --single --topic ai       # 仅发送单封 AI 主题简报
    python send_digest.py --list-subscribers        # 查看当前 Neon Postgres / SQLite 订阅者列表
"""

import argparse
import sys
from typing import Optional, Sequence

from src.config import TOPIC_DEFINITIONS
from src.crypto_utils import DigestSigner
from src.db import NewsDB
from src.emailer import build_digest_email, send_daily_editions, send_digest_email
from src.pipeline import run_fetch_pipeline
from src.subscribers import SubscriberStore

_TOPIC_CHOICES = ["all", *TOPIC_DEFINITIONS.keys()]


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="TL-DR CN 中文科技与马克·卡尼新政抓取及每日 7 封邮件简报发送器"
    )
    parser.add_argument(
        "--single",
        action="store_true",
        help="单封模式（默认发送全部 7 封主题专刊：5 封中国科技 + 2 封马克·卡尼新政）",
    )
    parser.add_argument(
        "--topic",
        default="all",
        choices=_TOPIC_CHOICES,
        help="单封模式下的主题筛选: " + " | ".join(_TOPIC_CHOICES),
    )
    parser.add_argument("--keyword", default="", help="自定义中文搜索关键词（仅单封模式）")
    parser.add_argument("--per-edition", type=int, default=5, help="每封主题简报包含的文章篇数（1-10，默认 5）")
    parser.add_argument("--limit", type=int, default=12, help="单封模式包含的新闻篇数（1-30，默认 12）")
    parser.add_argument(
        "--to",
        default="",
        help="指定测试收件邮箱（留空则自动读取 Neon Postgres/SQLite 活跃订阅者，若为空则回退 EMAIL_TO）",
    )
    parser.add_argument("--no-fetch", action="store_true", help="跳过抓取，直接发送数据库中已有最新新闻")
    parser.add_argument("--dry-run", action="store_true", help="仅预览简报内容，不发送邮件")
    parser.add_argument("--list-subscribers", action="store_true", help="列出当前数据库中的订阅者并退出")
    args = parser.parse_args(argv)

    per_edition = min(max(args.per_edition, 1), 10)
    limit = min(max(args.limit, 1), 30)

    db = NewsDB()
    signer = DigestSigner()
    sub_store = SubscriberStore(db=db)

    if args.list_subscribers:
        subs = sub_store.list_subscribers(active_only=False)
        print(f"[TL-DR CN] 订阅存储后端：{sub_store.backend} | 共 {len(subs)} 位订阅者")
        for s in subs:
            status = "活跃" if s["active"] else "已暂停"
            ed_str = ",".join(s["editions"])
            name_part = f" ({s['name']})" if s["name"] else ""
            print(f"  - [{status}] {s['email']}{name_part} -> {ed_str}")
        return 0

    explicit_to = (args.to or "").strip()
    active_subscribers = None
    if not explicit_to:
        active_subscribers = sub_store.list_subscribers(active_only=True)
        print(
            f"[TL-DR CN] 订阅存储后端：{sub_store.backend}，"
            f"活跃订阅者 {len(active_subscribers)} 位"
            + ("（将回退使用 EMAIL_TO）" if not active_subscribers else "")
        )

    if not args.no_fetch:
        fetch_topic = args.topic if args.single else "all"
        fetch_max = max(limit, 15) if args.single else max(per_edition * 14, 70)
        limit_per_feed = 5 if args.single else 7
        print(f"[TL-DR CN] 正在抓取新闻 (topic={fetch_topic}, max_total={fetch_max})...")
        fetch_res = run_fetch_pipeline(
            db=db,
            topic=fetch_topic,
            custom_keyword=(args.keyword or None) if args.single else None,
            limit_per_feed=limit_per_feed,
            max_total=fetch_max,
        )
        print(
            f"[TL-DR CN] 抓取完成：共 {fetch_res['total_fetched']} 条，"
            f"新增 {fetch_res['new_added']} 条（成功 {fetch_res['sources_ok']} 源，"
            f"失败 {fetch_res['sources_failed']} 源）。"
        )

    if args.single:
        articles = db.list_articles(topic=args.topic, order_by="published", limit=limit)
        if not articles:
            print("[TL-DR CN] 未找到可发送的新闻。")
            return 0
        signed = signer.sign_digest(articles, topic=args.topic)
        if args.dry_run:
            preview = build_digest_email(
                articles=articles,
                topic=args.topic,
                key_fingerprint=signed["key_fingerprint"],
                payload_sha256=signed["payload_sha256"],
            )
            print("\n" + preview["subject"])
            print(preview["plain_text"])
            return 0

        res = send_digest_email(
            articles=articles,
            to_email=explicit_to or None,
            subscribers=active_subscribers,
            topic=args.topic,
            key_fingerprint=signed["key_fingerprint"],
            payload_sha256=signed["payload_sha256"],
        )
        db.mark_articles_sent([a["id"] for a in articles if a.get("id") is not None])
        print(
            f"[TL-DR CN] 单封邮件发送成功 -> {res['recipients_count']} 位收件人 "
            f"({res['to']}) | {res['subject']}"
        )
        return 1 if res.get("failed") else 0

    # Default: send all 7 themed daily editions (5 CN Tech + 2 Mark Carney)
    batch = send_daily_editions(
        db=db,
        signer=signer,
        to_email=explicit_to or None,
        subscribers=active_subscribers,
        per_edition=per_edition,
        dry_run=args.dry_run,
    )
    total_ed = batch["total_editions"]
    if args.dry_run:
        print(
            f"\n[TL-DR CN] 预演完成：共生成 {total_ed} 封主题简报，"
            f"总计 {batch['total_articles']} 篇不重复文章"
            f"（目标收件人：{batch['recipients_count']} 位 · {batch['to'] or '未设置'}）\n"
        )
        for item in batch["results"]:
            if item.get("skipped"):
                print(f"  - [{item['edition_index']}/{total_ed}] {item['name_zh']}: 无文章，跳过")
            else:
                recips = ", ".join(item.get("recipients") or []) or "无匹配订阅者"
                print(
                    f"=== 邮件 {item['edition_index']}/{total_ed}: {item['subject']} "
                    f"(收件人: {recips}) ==="
                )
                print(item["plain_text"])
        return 0

    print(
        f"[TL-DR CN] 每日 {total_ed} 封简报发送完成：覆盖 {batch['editions_sent']}/{total_ed} 个专刊，"
        f"共投递 {batch.get('deliveries_sent', 0)} 封邮件"
        f"（失败 {batch.get('deliveries_failed', 0)} 封，收件人 {batch.get('recipients_count', 0)} 位）"
    )
    for item in batch["results"]:
        if item.get("sent") and not item.get("error"):
            status = f"已发送 ({item.get('delivered', 0)} 人)"
        elif item.get("error"):
            status = f"部分/全部失败 (成功 {item.get('delivered', 0)}, 失败 {item.get('failed', 0)}): {item['error']}"
        else:
            status = "已跳过"
        print(f"  - [{item['edition_index']}/{total_ed}] {item['name_zh']} ({item['count']}篇): {status}")

    return 1 if (batch.get("editions_failed", 0) > 0 or batch.get("deliveries_failed", 0) > 0) else 0


if __name__ == "__main__":
    sys.exit(main())
