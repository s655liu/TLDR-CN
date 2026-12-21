"""TL-DR CN CLI: 一键抓取中国科技新闻并发送 5 封主题中文简报至 s314liu@gmail.com。

用法示例:
    python send_digest.py                           # 默认模式：抓取并发送全部 5 封主题简报（每封 5 篇）
    python send_digest.py --dry-run                 # 抓取并在控制台预览全部 5 封简报，不发邮件
    python send_digest.py --per-edition 6           # 每封简报包含 6 篇文章
    python send_digest.py --single --topic ai       # 仅发送单封 AI 主题简报
"""

import argparse

from app import run_fetch_pipeline
from src.config import Config
from src.crypto_utils import DigestSigner
from src.db import NewsDB
from src.emailer import build_digest_email, send_daily_editions, send_digest_email


def main() -> None:
    parser = argparse.ArgumentParser(description="TL-DR CN 中文科技新闻抓取与每日 5 封邮件简报发送器")
    parser.add_argument(
        "--single",
        action="store_true",
        help="单封模式（默认发送全部 5 封主题专刊：AI / 网络安全 / 区块链 / 芯片 / 中国科技）",
    )
    parser.add_argument("--topic", default="all", help="单封模式下的主题筛选: all | ai | cybersecurity | crypto | chips | tech")
    parser.add_argument("--keyword", default="", help="自定义中文搜索关键词（仅单封模式）")
    parser.add_argument("--per-edition", type=int, default=5, help="每封主题简报包含的文章篇数（默认 5）")
    parser.add_argument("--limit", type=int, default=12, help="单封模式包含的新闻篇数（默认 12）")
    parser.add_argument("--to", default=Config.EMAIL_TO, help=f"收件邮箱（默认 {Config.EMAIL_TO}）")
    parser.add_argument("--no-fetch", action="store_true", help="跳过抓取，直接发送数据库中已有最新新闻")
    parser.add_argument("--dry-run", action="store_true", help="仅预览简报内容，不发送邮件")
    args = parser.parse_args()

    db = NewsDB()
    signer = DigestSigner()

    if not args.no_fetch:
        fetch_topic = args.topic if args.single else "all"
        fetch_max = max(args.limit, 15) if args.single else max(args.per_edition * 14, 70)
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
        articles = db.list_articles(topic=args.topic, limit=args.limit)
        if not articles:
            print("[TL-DR CN] 未找到可发送的新闻。")
            return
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
            return

        res = send_digest_email(
            articles=articles,
            to_email=args.to,
            topic=args.topic,
            key_fingerprint=signed["key_fingerprint"],
            payload_sha256=signed["payload_sha256"],
        )
        print(f"[TL-DR CN] 单封邮件发送成功 -> {res['to']} | {res['subject']}")
        return

    # Default: send all 7 themed daily editions (5 CN Tech + 2 Mark Carney)
    batch = send_daily_editions(
        db=db,
        signer=signer,
        to_email=args.to,
        per_edition=args.per_edition,
        dry_run=args.dry_run,
    )
    total_ed = batch["total_editions"]
    if args.dry_run:
        print(
            f"\n[TL-DR CN] 预演完成：共生成 {total_ed} 封主题简报，"
            f"总计 {batch['total_articles']} 篇不重复文章（目标邮箱：{batch['to']}）\n"
        )
        for item in batch["results"]:
            if item.get("skipped"):
                print(f"  - [{item['edition_index']}/{total_ed}] {item['name_zh']}: 无文章，跳过")
            else:
                print(f"=== 邮件 {item['edition_index']}/{total_ed}: {item['subject']} ===")
                print(item["plain_text"])
    else:
        print(
            f"[TL-DR CN] 每日 {total_ed} 封简报发送完成：已发送 {batch['editions_sent']}/{total_ed} 封"
            f"（共 {batch['total_articles']} 篇）-> {batch['to']}"
        )
        for item in batch["results"]:
            status = "已发送" if item.get("sent") else "已跳过"
            print(f"  - [{item['edition_index']}/{total_ed}] {item['name_zh']} ({item['count']}篇): {status}")


if __name__ == "__main__":
    main()
