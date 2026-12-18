"""Zero-setup SQLite persistence layer (inspired by TL-DR's versioned cache)."""

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from src.config import Config


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class NewsDB:
    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path or Config.DB_PATH
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self.init_schema()

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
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
                    bookmarked INTEGER NOT NULL DEFAULT 0,
                    version INTEGER NOT NULL DEFAULT 1,
                    is_custom INTEGER NOT NULL DEFAULT 0
                );

                CREATE INDEX IF NOT EXISTS idx_articles_fetched ON articles(fetched_at DESC);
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
                """
            )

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
        """Insert a new article or optionally bump version if re-analyzed."""
        existing = self.get_by_url(article["url"]) or self.get_by_hash(article["content_hash"])
        now = _utc_now()

        if existing and not force_update:
            return {"article": existing, "created": False}

        key_points_json = json.dumps(article.get("key_points", []), ensure_ascii=False)
        topics_json = json.dumps(article.get("topics", ["tech"]), ensure_ascii=False)
        scores = article.get("sentiment_scores", {})

        if existing and force_update:
            new_version = int(existing.get("version", 1)) + 1
            with self.connect() as conn:
                conn.execute(
                    """
                    UPDATE articles SET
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
            return {"article": self.get_by_id(existing["id"]), "created": False, "updated": True}

        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO articles (
                    content_hash, url, source_id, source_name, title_zh, title_en,
                    original_text, summary_zh, summary_en, key_points, topics,
                    sentiment, positive_val, neutral_val, negative_val,
                    ai_provider, published_at, fetched_at, bookmarked, version, is_custom
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
            new_id = cur.lastrowid
        return {"article": self.get_by_id(new_id), "created": True}

    def list_articles(
        self,
        topic: Optional[str] = None,
        sentiment: Optional[str] = None,
        source_id: Optional[str] = None,
        query: Optional[str] = None,
        bookmarked_only: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        clauses = []
        params: List[Any] = []

        if topic and topic != "all":
            clauses.append("topics LIKE ?")
            params.append(f'%"{topic}"%')
        if sentiment and sentiment != "all":
            clauses.append("sentiment = ?")
            params.append(sentiment)
        if source_id and source_id != "all":
            clauses.append("source_id = ?")
            params.append(source_id)
        if bookmarked_only:
            clauses.append("bookmarked = 1")
        if query:
            like = f"%{query.strip()}%"
            clauses.append(
                "(title_zh LIKE ? OR title_en LIKE ? OR summary_zh LIKE ? OR summary_en LIKE ? OR original_text LIKE ?)"
            )
            params.extend([like, like, like, like, like])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT * FROM articles
            {where_sql}
            ORDER BY fetched_at DESC, id DESC
            LIMIT ? OFFSET ?
        """
        params.extend([limit, offset])

        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [self._row_to_dict(r) for r in rows]

    def toggle_bookmark(self, article_id: int) -> Optional[Dict[str, Any]]:
        existing = self.get_by_id(article_id)
        if not existing:
            return None
        new_val = 0 if existing["bookmarked"] else 1
        with self.connect() as conn:
            conn.execute("UPDATE articles SET bookmarked = ? WHERE id = ?", (new_val, article_id))
        return self.get_by_id(article_id)

    def delete_article(self, article_id: int) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM articles WHERE id = ?", (article_id,))
            return cur.rowcount > 0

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
