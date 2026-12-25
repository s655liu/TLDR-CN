"""Zero-setup SQLite persistence layer with WAL concurrency and sent-tracking."""

import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from src.config import Config


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class NewsDB:
    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path or Config.DB_PATH
        self._mem_conn: Optional[sqlite3.Connection] = None
        self._mem_lock = threading.Lock()
        if self.db_path == ":memory:":
            self._mem_conn = sqlite3.connect(":memory:", check_same_thread=False)
            self._mem_conn.row_factory = sqlite3.Row
            self._mem_conn.execute("PRAGMA foreign_keys=ON;")
        else:
            parent = os.path.dirname(self.db_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
        self.init_schema()

    def close(self) -> None:
        if self._mem_conn is not None:
            with self._mem_lock:
                self._mem_conn.close()
                self._mem_conn = None

    @contextmanager
    def connect(self):
        if self._mem_conn is not None:
            with self._mem_lock:
                try:
                    yield self._mem_conn
                    self._mem_conn.commit()
                except Exception:
                    self._mem_conn.rollback()
                    raise
            return

        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
            if self.db_path != ":memory:":
                conn.execute("PRAGMA journal_mode=WAL;")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS articles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    content_hash TEXT NOT NULL UNIQUE,
                    url TEXT NOT NULL UNIQUE,
                    source_id TEXT NOT NULL,
                    source_name TEXT NOT NULL,
                    title_zh TEXT NOT NULL,
                    title_en TEXT DEFAULT '',
                    original_text TEXT NOT NULL,
                    summary_zh TEXT NOT NULL,
                    summary_en TEXT DEFAULT '',
                    key_points TEXT DEFAULT '[]',
                    topics TEXT DEFAULT '["tech"]',
                    sentiment TEXT NOT NULL DEFAULT 'neutral',
                    positive_val REAL NOT NULL DEFAULT 0.33,
                    neutral_val REAL NOT NULL DEFAULT 0.34,
                    negative_val REAL NOT NULL DEFAULT 0.33,
                    ai_provider TEXT NOT NULL DEFAULT 'offline',
                    published_at TEXT DEFAULT '',
                    fetched_at TEXT NOT NULL,
                    sent_at TEXT DEFAULT '',
                    bookmarked INTEGER NOT NULL DEFAULT 0,
                    version INTEGER NOT NULL DEFAULT 1,
                    is_custom INTEGER NOT NULL DEFAULT 0
                );

                CREATE INDEX IF NOT EXISTS idx_articles_fetched ON articles(fetched_at DESC);
                CREATE INDEX IF NOT EXISTS idx_articles_published ON articles(published_at DESC);
                CREATE INDEX IF NOT EXISTS idx_articles_sentiment ON articles(sentiment);
                CREATE INDEX IF NOT EXISTS idx_articles_bookmarked ON articles(bookmarked);

                CREATE TABLE IF NOT EXISTS fetch_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    started_at TEXT NOT NULL,
                    completed_at TEXT NOT NULL,
                    topic_filter TEXT DEFAULT 'all',
                    total_fetched INTEGER NOT NULL DEFAULT 0,
                    new_added INTEGER NOT NULL DEFAULT 0,
                    sources_ok INTEGER NOT NULL DEFAULT 0,
                    sources_failed INTEGER NOT NULL DEFAULT 0,
                    details TEXT DEFAULT '{}'
                );

                CREATE TABLE IF NOT EXISTS subscribers (
                    id TEXT PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL DEFAULT '',
                    editions TEXT NOT NULL DEFAULT '["ai","cybersecurity","crypto","chips","tech","carney_economy","carney_policy"]',
                    active INTEGER NOT NULL DEFAULT 1,
                    unsubscribe_token TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_subscribers_active ON subscribers(active);

                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            # Safe migration for existing databases created before sent_at existed
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(articles)").fetchall()}
            if "sent_at" not in cols:
                conn.execute("ALTER TABLE articles ADD COLUMN sent_at TEXT DEFAULT ''")

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        for json_col, default in (("key_points", []), ("topics", ["tech"])):
            try:
                d[json_col] = json.loads(d[json_col]) if d.get(json_col) else default
            except (ValueError, TypeError):
                d[json_col] = default
        d["bookmarked"] = bool(d.get("bookmarked", 0))
        d["is_custom"] = bool(d.get("is_custom", 0))
        d["sentiment_scores"] = {
            "positive": round(float(d.get("positive_val", 0.0)), 4),
            "neutral": round(float(d.get("neutral_val", 0.0)), 4),
            "negative": round(float(d.get("negative_val", 0.0)), 4),
        }
        return d

    def get_by_url(self, url: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM articles WHERE url = ?", (url,)).fetchone()
            return self._row_to_dict(row) if row else None

    def get_by_hash(self, content_hash: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM articles WHERE content_hash = ?", (content_hash,)
            ).fetchone()
            return self._row_to_dict(row) if row else None

    def get_by_id(self, article_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM articles WHERE id = ?", (article_id,)).fetchone()
            return self._row_to_dict(row) if row else None

    def upsert_article(self, article: Dict[str, Any], force_update: bool = False) -> Dict[str, Any]:
        """Atomically insert a new article or bump version if re-analyzed."""
        now = _utc_now()
        key_points_json = json.dumps(article.get("key_points", []), ensure_ascii=False)
        topics_json = json.dumps(article.get("topics", ["tech"]), ensure_ascii=False)
        scores = article.get("sentiment_scores", {})

        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing_row = conn.execute(
                "SELECT * FROM articles WHERE url = ? OR content_hash = ? LIMIT 1",
                (article["url"], article["content_hash"]),
            ).fetchone()

            if existing_row and not force_update:
                return {"article": self._row_to_dict(existing_row), "created": False}

            if existing_row and force_update:
                existing = self._row_to_dict(existing_row)
                new_version = int(existing.get("version", 1)) + 1
                new_hash = article.get("content_hash") or existing["content_hash"]
                if new_hash != existing["content_hash"]:
                    conflict = conn.execute(
                        "SELECT id FROM articles WHERE content_hash = ? AND id != ?",
                        (new_hash, existing["id"]),
                    ).fetchone()
                    if conflict:
                        new_hash = existing["content_hash"]

                conn.execute(
                    """
                    UPDATE articles SET
                        content_hash = ?,
                        title_zh = ?,
                        title_en = ?,
                        original_text = ?,
                        summary_zh = ?,
                        summary_en = ?,
                        key_points = ?,
                        topics = ?,
                        sentiment = ?,
                        positive_val = ?,
                        neutral_val = ?,
                        negative_val = ?,
                        ai_provider = ?,
                        fetched_at = ?,
                        version = ?
                    WHERE id = ?
                    """,
                    (
                        new_hash,
                        article["title_zh"],
                        article.get("title_en", ""),
                        article["original_text"],
                        article["summary_zh"],
                        article.get("summary_en", ""),
                        key_points_json,
                        topics_json,
                        article.get("sentiment", "neutral"),
                        float(scores.get("positive", 0.33)),
                        float(scores.get("neutral", 0.34)),
                        float(scores.get("negative", 0.33)),
                        article.get("ai_provider", "offline"),
                        now,
                        new_version,
                        existing["id"],
                    ),
                )
                updated_row = conn.execute(
                    "SELECT * FROM articles WHERE id = ?", (existing["id"],)
                ).fetchone()
                return {
                    "article": self._row_to_dict(updated_row),
                    "created": False,
                    "updated": True,
                }

            cur = conn.execute(
                """
                INSERT INTO articles (
                    content_hash, url, source_id, source_name, title_zh, title_en,
                    original_text, summary_zh, summary_en, key_points, topics,
                    sentiment, positive_val, neutral_val, negative_val,
                    ai_provider, published_at, fetched_at, sent_at, bookmarked, version, is_custom
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?)
                """,
                (
                    article["content_hash"],
                    article["url"],
                    article.get("source_id", "custom"),
                    article.get("source_name", "Custom TL;DR"),
                    article["title_zh"],
                    article.get("title_en", ""),
                    article["original_text"],
                    article["summary_zh"],
                    article.get("summary_en", ""),
                    key_points_json,
                    topics_json,
                    article.get("sentiment", "neutral"),
                    float(scores.get("positive", 0.33)),
                    float(scores.get("neutral", 0.34)),
                    float(scores.get("negative", 0.33)),
                    article.get("ai_provider", "offline"),
                    article.get("published_at", now),
                    now,
                    1 if article.get("bookmarked") else 0,
                    1,
                    1 if article.get("is_custom") else 0,
                ),
            )
            new_row = conn.execute(
                "SELECT * FROM articles WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
            return {"article": self._row_to_dict(new_row), "created": True}

    def mark_articles_sent(self, article_ids: List[int]) -> None:
        """Record UTC timestamp when articles were delivered in a daily email digest."""
        ids = [int(i) for i in article_ids if i is not None]
        if not ids:
            return
        now = _utc_now()
        placeholders = ",".join("?" for _ in ids)
        with self.connect() as conn:
            conn.execute(
                f"UPDATE articles SET sent_at = ? WHERE id IN ({placeholders})",
                [now, *ids],
            )

    def list_articles(
        self,
        topic: Optional[str] = None,
        sentiment: Optional[str] = None,
        source_id: Optional[str] = None,
        query: Optional[str] = None,
        bookmarked_only: bool = False,
        exclude_sent_within_hours: Optional[int] = None,
        order_by: str = "fetched",
        limit: int = 50,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        clauses = []
        params: List[Any] = []

        if topic and topic != "all":
            clauses.append(
                "EXISTS (SELECT 1 FROM json_each(articles.topics) WHERE json_each.value = ?)"
            )
            params.append(topic)
        if sentiment and sentiment != "all":
            clauses.append("sentiment = ?")
            params.append(sentiment)
        if source_id and source_id != "all":
            clauses.append("source_id = ?")
            params.append(source_id)
        if bookmarked_only:
            clauses.append("bookmarked = 1")
        if exclude_sent_within_hours is not None and exclude_sent_within_hours > 0:
            cutoff = (
                datetime.now(timezone.utc) - timedelta(hours=exclude_sent_within_hours)
            ).strftime("%Y-%m-%dT%H:%M:%SZ")
            clauses.append("(sent_at IS NULL OR sent_at = '' OR sent_at < ?)")
            params.append(cutoff)
        if query:
            like = f"%{_escape_like(query.strip())}%"
            clauses.append(
                "(title_zh LIKE ? ESCAPE '\\' OR title_en LIKE ? ESCAPE '\\' "
                "OR summary_zh LIKE ? ESCAPE '\\' OR summary_en LIKE ? ESCAPE '\\' "
                "OR original_text LIKE ? ESCAPE '\\')"
            )
            params.extend([like, like, like, like, like])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        order_sql = (
            "ORDER BY published_at DESC, fetched_at DESC, id DESC"
            if order_by == "published"
            else "ORDER BY fetched_at DESC, id DESC"
        )
        sql = f"""
            SELECT * FROM articles
            {where_sql}
            {order_sql}
            LIMIT ? OFFSET ?
        """
        params.extend([limit, offset])

        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [self._row_to_dict(r) for r in rows]

    def toggle_bookmark(self, article_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT bookmarked FROM articles WHERE id = ?", (article_id,)).fetchone()
            if not row:
                return None
            new_val = 0 if row["bookmarked"] else 1
            conn.execute("UPDATE articles SET bookmarked = ? WHERE id = ?", (new_val, article_id))
            updated = conn.execute("SELECT * FROM articles WHERE id = ?", (article_id,)).fetchone()
            return self._row_to_dict(updated) if updated else None

    def delete_article(self, article_id: int) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM articles WHERE id = ?", (article_id,))
            return cur.rowcount > 0

    def get_setting(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with self.connect() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row else default

    def set_setting(self, key: str, value: str) -> None:
        now = _utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO app_settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, value, now),
            )

    def delete_setting(self, key: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM app_settings WHERE key = ?", (key,))

    def record_fetch_run(
        self,
        started_at: str,
        topic_filter: str,
        total_fetched: int,
        new_added: int,
        sources_ok: int,
        sources_failed: int,
        details: Dict[str, Any],
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO fetch_runs (
                    started_at, completed_at, topic_filter,
                    total_fetched, new_added, sources_ok, sources_failed, details
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    started_at,
                    _utc_now(),
                    topic_filter,
                    total_fetched,
                    new_added,
                    sources_ok,
                    sources_failed,
                    json.dumps(details, ensure_ascii=False),
                ),
            )

    def get_stats(self) -> Dict[str, Any]:
        with self.connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
            bookmarked = conn.execute("SELECT COUNT(*) FROM articles WHERE bookmarked = 1").fetchone()[0]
            sentiments = {
                row["sentiment"]: row["cnt"]
                for row in conn.execute(
                    "SELECT sentiment, COUNT(*) AS cnt FROM articles GROUP BY sentiment"
                ).fetchall()
            }
            sources = [
                {"source_id": r["source_id"], "source_name": r["source_name"], "count": r["cnt"]}
                for r in conn.execute(
                    "SELECT source_id, source_name, COUNT(*) AS cnt FROM articles GROUP BY source_id, source_name ORDER BY cnt DESC"
                ).fetchall()
            ]
            last_run = conn.execute(
                "SELECT * FROM fetch_runs ORDER BY id DESC LIMIT 1"
            ).fetchone()

            topic_counts: Dict[str, int] = {}
            for row in conn.execute("SELECT topics FROM articles").fetchall():
                try:
                    for t in json.loads(row["topics"]):
                        topic_counts[t] = topic_counts.get(t, 0) + 1
                except (ValueError, TypeError):
                    pass

        return {
            "total_articles": total,
            "bookmarked": bookmarked,
            "sentiments": {
                "positive": sentiments.get("positive", 0),
                "neutral": sentiments.get("neutral", 0),
                "negative": sentiments.get("negative", 0),
            },
            "topics": topic_counts,
            "sources": sources,
            "last_fetch": dict(last_run) if last_run else None,
        }
