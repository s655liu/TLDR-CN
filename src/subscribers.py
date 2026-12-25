"""Subscriber storage supporting Neon Postgres (primary), Supabase, and local SQLite fallback."""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import re
import secrets
import threading
from typing import Any, Dict, Iterator, List, Optional
import uuid

import requests

from src.config import ALL_EDITION_TOPICS, Config

try:
    import psycopg
    from psycopg import sql as pg_sql
    from psycopg.rows import dict_row
    from psycopg.types.json import Jsonb
except ImportError:  # pragma: no cover - optional when running SQLite-only without psycopg
    psycopg = None  # type: ignore[assignment]
    pg_sql = None  # type: ignore[assignment]
    dict_row = None  # type: ignore[assignment]
    Jsonb = None  # type: ignore[assignment]

_EMAIL_RE = re.compile(r"^[^@\s<>\"',;:()\[\]\\]+@[^@\s<>\"',;:()\[\]\\]+\.[^@\s<>\"',;:()\[\]\\]{2,}$")
_TABLE_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_VALID_EDITIONS = set(ALL_EDITION_TOPICS)
_ALLOWED_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_CREDENTIAL_URI_RE = re.compile(r"://([^:@/\s]+):([^@/\s]+)@")

_SELECT_COLUMNS = "id, email, name, editions, active, unsubscribe_token, created_at, updated_at"


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def validate_email_address(addr: str) -> str:
    """Validate and normalize an email address, rejecting CR/LF header injection."""
    raw = addr or ""
    if any(ch in raw for ch in ("\r", "\n", "\x00")):
        raise ValueError("收件邮箱包含非法控制字符。")
    cleaned = raw.strip().lower()
    if not cleaned or len(cleaned) > 254 or not _EMAIL_RE.match(cleaned):
        raise ValueError("请提供有效的收件邮箱地址。")
    return cleaned


def normalize_editions(editions: Optional[List[str]]) -> List[str]:
    """Validate and deduplicate selected edition topic keys while preserving canonical order."""
    if editions is None:
        return list(ALL_EDITION_TOPICS)
    if not isinstance(editions, list):
        raise ValueError("editions 必须为专刊主题列表。")
    selected = []
    for item in editions:
        if not isinstance(item, str):
            raise ValueError("editions 列表中的每个元素必须为字符串。")
        key = item.strip()
        if key not in _VALID_EDITIONS:
            raise ValueError(f"无效的订阅专刊：{key}")
        if key not in selected:
            selected.append(key)
    if not selected:
        raise ValueError("请至少选择 1 个订阅专刊。")
    return [t for t in ALL_EDITION_TOPICS if t in selected]


def _format_ts(val: Any) -> str:
    if isinstance(val, datetime):
        if val.tzinfo is None:
            return val.strftime("%Y-%m-%dT%H:%M:%SZ")
        return val.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return str(val or "")


def _normalize_row(row: Dict[str, Any]) -> Dict[str, Any]:
    raw_editions = row.get("editions")
    if isinstance(raw_editions, str):
        try:
            raw_editions = json.loads(raw_editions)
        except (ValueError, TypeError):
            raw_editions = list(ALL_EDITION_TOPICS)
    if not isinstance(raw_editions, list):
        raw_editions = list(ALL_EDITION_TOPICS)
    editions = [t for t in ALL_EDITION_TOPICS if t in raw_editions] or list(ALL_EDITION_TOPICS)

    return {
        "id": str(row.get("id", "")),
        "email": str(row.get("email", "")).strip().lower(),
        "name": str(row.get("name") or "").strip(),
        "editions": editions,
        "active": bool(row.get("active", True)),
        "unsubscribe_token": str(row.get("unsubscribe_token") or ""),
        "created_at": _format_ts(row.get("created_at")),
        "updated_at": _format_ts(row.get("updated_at")),
    }


def _sanitize_error(exc: Exception) -> str:
    msg = _CREDENTIAL_URI_RE.sub(r"://\1:***@", str(exc))
    for secret in (
        Config.DATABASE_URL,
        Config.DATABASE_URL_UNPOOLED,
        Config.SUPABASE_SERVICE_KEY,
    ):
        if secret:
            msg = msg.replace(secret, "***")
    return msg


class SubscriberStore:
    """Manages email subscribers in Neon Postgres, Supabase, or local SQLite."""

    def __init__(self, db: Any):
        self.db = db
        self._pg_schema_ready = False
        self._pg_schema_lock = threading.Lock()

    @property
    def backend(self) -> str:
        if Config.postgres_enabled():
            return "neon"
        if Config.supabase_enabled():
            return "supabase"
        return "sqlite"

    def _validated_table_name(self) -> str:
        table = Config.SUBSCRIBERS_TABLE or "subscribers"
        if not _TABLE_NAME_RE.match(table):
            raise RuntimeError("SUBSCRIBERS_TABLE 配置了非法表名。")
        return table

    # ---- Neon Postgres helpers ----

    def _require_psycopg(self) -> None:
        if psycopg is None or pg_sql is None:
            raise RuntimeError(
                "已配置 DATABASE_URL（Neon Postgres），但尚未安装 psycopg：请运行 pip install -r requirements.txt。"
            )

    @contextmanager
    def _pg_connect(self, *, direct: bool = False) -> Iterator[Any]:
        """Connect to Neon Postgres.

        Uses pooled DATABASE_URL (with prepare_threshold=None for PgBouncer transaction mode)
        for normal queries, and direct DATABASE_URL_UNPOOLED for DDL/migrations.
        """
        self._require_psycopg()
        dsn = Config.effective_direct_database_url() if direct else Config.DATABASE_URL
        if not dsn:
            raise RuntimeError("未配置 DATABASE_URL。")
        kwargs: Dict[str, Any] = {
            "row_factory": dict_row,
            "connect_timeout": 10,
        }
        if not direct:
            kwargs["prepare_threshold"] = None
        try:
            conn = psycopg.connect(dsn, **kwargs)
        except Exception as exc:
            raise RuntimeError(f"连接 Neon Postgres 失败: {_sanitize_error(exc)}") from exc

        try:
            with conn:
                yield conn
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(f"Neon Postgres 查询失败: {_sanitize_error(exc)}") from exc
        finally:
            conn.close()

    def ensure_postgres_schema(self) -> None:
        """Idempotently create the subscribers table on Neon using the direct (unpooled) URL."""
        if self._pg_schema_ready:
            return
        with self._pg_schema_lock:
            if self._pg_schema_ready:
                return
            table_name = self._validated_table_name()
            tbl = pg_sql.Identifier(table_name)
            idx_active = pg_sql.Identifier(f"idx_{table_name}_active")
            idx_email = pg_sql.Identifier(f"idx_{table_name}_email")
            default_editions_json = json.dumps(ALL_EDITION_TOPICS)

            with self._pg_connect(direct=True) as conn:
                with conn.cursor() as cur:
                    cur.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto;")
                    cur.execute(
                        pg_sql.SQL(
                            """
                            CREATE TABLE IF NOT EXISTS {} (
                                id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
                                email text NOT NULL UNIQUE,
                                name text NOT NULL DEFAULT '',
                                editions jsonb NOT NULL DEFAULT {}::jsonb,
                                active boolean NOT NULL DEFAULT true,
                                unsubscribe_token text NOT NULL UNIQUE DEFAULT encode(gen_random_bytes(24), 'hex'),
                                created_at timestamptz NOT NULL DEFAULT now(),
                                updated_at timestamptz NOT NULL DEFAULT now()
                            );
                            """
                        ).format(tbl, pg_sql.Literal(default_editions_json))
                    )
                    cur.execute(
                        pg_sql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} (active);").format(
                            idx_active, tbl
                        )
                    )
                    cur.execute(
                        pg_sql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} (lower(email));").format(
                            idx_email, tbl
                        )
                    )
            self._pg_schema_ready = True

    # ---- Optional Supabase PostgREST helpers ----

    def _sb_table_url(self) -> str:
        table = self._validated_table_name()
        base = Config.SUPABASE_URL.rstrip("/")
        if not base.startswith(("https://", "http://")):
            raise RuntimeError("SUPABASE_URL 必须以 https:// 开头。")
        return f"{base}/rest/v1/{table}"

    def _sb_headers(self, prefer: Optional[str] = None) -> Dict[str, str]:
        key = Config.SUPABASE_SERVICE_KEY
        headers = {
            "apikey": key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if not key.startswith("sb_secret_") and key.count(".") == 2:
            headers["Authorization"] = f"Bearer {key}"
        if prefer:
            headers["Prefer"] = prefer
        return headers

    def _sb_request(
        self,
        method: str,
        *,
        params: Optional[Dict[str, str]] = None,
        json_body: Optional[Dict[str, Any]] = None,
        prefer: Optional[str] = None,
    ) -> Any:
        try:
            resp = requests.request(
                method,
                self._sb_table_url(),
                headers=self._sb_headers(prefer=prefer),
                params=params,
                json=json_body,
                timeout=15,
            )
            if resp.status_code >= 400:
                detail = ""
                try:
                    err_json = resp.json()
                    detail = err_json.get("message") or err_json.get("hint") or err_json.get("error") or ""
                except Exception:
                    detail = (resp.text or "")[:200]
                raise RuntimeError(f"Supabase 请求失败 ({resp.status_code}): {detail}".strip())
            if resp.status_code == 204 or not resp.text.strip():
                return []
            return resp.json()
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(f"连接 Supabase 失败: {_sanitize_error(exc)}") from exc

    # ---- Public API ----

    def list_subscribers(self, active_only: bool = False) -> List[Dict[str, Any]]:
        if self.backend == "neon":
            self.ensure_postgres_schema()
            tbl = pg_sql.Identifier(self._validated_table_name())
            query = (
                pg_sql.SQL(f"SELECT {_SELECT_COLUMNS} FROM {{}} WHERE active = true ORDER BY created_at DESC").format(tbl)
                if active_only
                else pg_sql.SQL(f"SELECT {_SELECT_COLUMNS} FROM {{}} ORDER BY created_at DESC").format(tbl)
            )
            with self._pg_connect(direct=False) as conn:
                with conn.cursor() as cur:
                    cur.execute(query)
                    return [_normalize_row(dict(r)) for r in cur.fetchall()]

        if self.backend == "supabase":
            params = {
                "select": "id,email,name,editions,active,unsubscribe_token,created_at,updated_at",
                "order": "created_at.desc",
            }
            if active_only:
                params["active"] = "eq.true"
            rows = self._sb_request("GET", params=params)
            return [_normalize_row(r) for r in rows] if isinstance(rows, list) else []

        sql = f"SELECT {_SELECT_COLUMNS} FROM subscribers"
        if active_only:
            sql += " WHERE active = 1"
        sql += " ORDER BY created_at DESC"
        with self.db.connect() as conn:
            rows = conn.execute(sql).fetchall()
            return [_normalize_row(dict(r)) for r in rows]

    def get_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        cleaned = validate_email_address(email)
        if self.backend == "neon":
            self.ensure_postgres_schema()
            tbl = pg_sql.Identifier(self._validated_table_name())
            with self._pg_connect(direct=False) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        pg_sql.SQL(f"SELECT {_SELECT_COLUMNS} FROM {{}} WHERE email = %s LIMIT 1").format(tbl),
                        (cleaned,),
                    )
                    row = cur.fetchone()
                    return _normalize_row(dict(row)) if row else None

        if self.backend == "supabase":
            rows = self._sb_request(
                "GET",
                params={
                    "select": "id,email,name,editions,active,unsubscribe_token,created_at,updated_at",
                    "email": f"eq.{cleaned}",
                    "limit": "1",
                },
            )
            return _normalize_row(rows[0]) if rows else None

        with self.db.connect() as conn:
            row = conn.execute(
                f"SELECT {_SELECT_COLUMNS} FROM subscribers WHERE email = ?", (cleaned,)
            ).fetchone()
            return _normalize_row(dict(row)) if row else None

    def get_by_token(self, token: str) -> Optional[Dict[str, Any]]:
        cleaned = (token or "").strip()
        if not cleaned or not _ALLOWED_ID_RE.match(cleaned):
            return None
        if self.backend == "neon":
            self.ensure_postgres_schema()
            tbl = pg_sql.Identifier(self._validated_table_name())
            with self._pg_connect(direct=False) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        pg_sql.SQL(
                            f"SELECT {_SELECT_COLUMNS} FROM {{}} WHERE unsubscribe_token = %s LIMIT 1"
                        ).format(tbl),
                        (cleaned,),
                    )
                    row = cur.fetchone()
                    return _normalize_row(dict(row)) if row else None

        if self.backend == "supabase":
            rows = self._sb_request(
                "GET",
                params={
                    "select": "id,email,name,editions,active,unsubscribe_token,created_at,updated_at",
                    "unsubscribe_token": f"eq.{cleaned}",
                    "limit": "1",
                },
            )
            return _normalize_row(rows[0]) if rows else None

        with self.db.connect() as conn:
            row = conn.execute(
                f"SELECT {_SELECT_COLUMNS} FROM subscribers WHERE unsubscribe_token = ?", (cleaned,)
            ).fetchone()
            return _normalize_row(dict(row)) if row else None

    def upsert_subscriber(
        self,
        email: str,
        editions: Optional[List[str]] = None,
        name: str = "",
        active: bool = True,
    ) -> Dict[str, Any]:
        cleaned_email = validate_email_address(email)
        cleaned_editions = normalize_editions(editions)
        cleaned_name = str(name or "").strip()[:80]
        now = _utc_now()

        if self.backend == "neon":
            self.ensure_postgres_schema()
            tbl = pg_sql.Identifier(self._validated_table_name())
            token = secrets.token_urlsafe(24)
            with self._pg_connect(direct=False) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        pg_sql.SQL(
                            f"""
                            INSERT INTO {{}} (email, name, editions, active, unsubscribe_token, updated_at)
                            VALUES (%s, %s, %s, %s, %s, now())
                            ON CONFLICT (email) DO UPDATE SET
                                name = EXCLUDED.name,
                                editions = EXCLUDED.editions,
                                active = EXCLUDED.active,
                                updated_at = now()
                            RETURNING {_SELECT_COLUMNS}, (xmax = 0) AS inserted
                            """
                        ).format(tbl),
                        (cleaned_email, cleaned_name, Jsonb(cleaned_editions), bool(active), token),
                    )
                    row = cur.fetchone()
                    if not row:
                        raise RuntimeError("Neon Postgres 未返回写入的订阅记录。")
                    row_dict = dict(row)
                    created = bool(row_dict.pop("inserted", False))
                    return {"subscriber": _normalize_row(row_dict), "created": created}

        if self.backend == "supabase":
            existing = self.get_by_email(cleaned_email)
            if existing:
                rows = self._sb_request(
                    "PATCH",
                    params={"id": f"eq.{existing['id']}"},
                    json_body={
                        "name": cleaned_name,
                        "editions": cleaned_editions,
                        "active": bool(active),
                        "updated_at": now,
                    },
                    prefer="return=representation",
                )
                sub = _normalize_row(rows[0]) if rows else {
                    **existing,
                    "name": cleaned_name,
                    "editions": cleaned_editions,
                    "active": bool(active),
                    "updated_at": now,
                }
                return {"subscriber": sub, "created": False}

            token = secrets.token_urlsafe(24)
            rows = self._sb_request(
                "POST",
                json_body={
                    "email": cleaned_email,
                    "name": cleaned_name,
                    "editions": cleaned_editions,
                    "active": bool(active),
                    "unsubscribe_token": token,
                    "updated_at": now,
                },
                prefer="return=representation",
            )
            if not rows:
                raise RuntimeError("Supabase 未返回新建的订阅记录。")
            return {"subscriber": _normalize_row(rows[0]), "created": True}

        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing_row = conn.execute(
                "SELECT id FROM subscribers WHERE email = ?", (cleaned_email,)
            ).fetchone()
            editions_json = json.dumps(cleaned_editions, ensure_ascii=False)
            if existing_row:
                conn.execute(
                    """
                    UPDATE subscribers
                    SET name = ?, editions = ?, active = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (cleaned_name, editions_json, 1 if active else 0, now, existing_row["id"]),
                )
                updated = conn.execute(
                    f"SELECT {_SELECT_COLUMNS} FROM subscribers WHERE id = ?", (existing_row["id"],)
                ).fetchone()
                return {"subscriber": _normalize_row(dict(updated)), "created": False}

            sub_id = str(uuid.uuid4())
            token = secrets.token_urlsafe(24)
            conn.execute(
                """
                INSERT INTO subscribers (id, email, name, editions, active, unsubscribe_token, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (sub_id, cleaned_email, cleaned_name, editions_json, 1 if active else 0, token, now, now),
            )
            created_row = conn.execute(
                f"SELECT {_SELECT_COLUMNS} FROM subscribers WHERE id = ?", (sub_id,)
            ).fetchone()
            return {"subscriber": _normalize_row(dict(created_row)), "created": True}

    def update_subscriber(
        self,
        subscriber_id: str,
        *,
        editions: Optional[List[str]] = None,
        active: Optional[bool] = None,
        name: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        sub_id = (subscriber_id or "").strip()
        if not sub_id or not _ALLOWED_ID_RE.match(sub_id):
            raise ValueError("无效的订阅者 ID。")

        patch_fields: Dict[str, Any] = {}
        if editions is not None:
            patch_fields["editions"] = normalize_editions(editions)
        if active is not None:
            patch_fields["active"] = bool(active)
        if name is not None:
            patch_fields["name"] = str(name).strip()[:80]
        if not patch_fields:
            raise ValueError("请提供需要更新的字段（editions / active / name）。")

        now = _utc_now()

        if self.backend == "neon":
            self.ensure_postgres_schema()
            tbl = pg_sql.Identifier(self._validated_table_name())
            assignments = []
            values: List[Any] = []
            for col, val in patch_fields.items():
                assignments.append(pg_sql.SQL("{} = %s").format(pg_sql.Identifier(col)))
                values.append(Jsonb(val) if col == "editions" else val)
            assignments.append(pg_sql.SQL("updated_at = now()"))
            values.append(sub_id)
            query = pg_sql.SQL(
                f"UPDATE {{}} SET {{}} WHERE id::text = %s RETURNING {_SELECT_COLUMNS}"
            ).format(tbl, pg_sql.SQL(", ").join(assignments))
            with self._pg_connect(direct=False) as conn:
                with conn.cursor() as cur:
                    cur.execute(query, values)
                    row = cur.fetchone()
                    return _normalize_row(dict(row)) if row else None

        patch_fields["updated_at"] = now

        if self.backend == "supabase":
            rows = self._sb_request(
                "PATCH",
                params={"id": f"eq.{sub_id}"},
                json_body=patch_fields,
                prefer="return=representation",
            )
            return _normalize_row(rows[0]) if rows else None

        set_clauses = []
        values = []
        for col, val in patch_fields.items():
            set_clauses.append(f"{col} = ?")
            if col == "editions":
                values.append(json.dumps(val, ensure_ascii=False))
            elif col == "active":
                values.append(1 if val else 0)
            else:
                values.append(val)
        values.append(sub_id)

        with self.db.connect() as conn:
            cur = conn.execute(
                f"UPDATE subscribers SET {', '.join(set_clauses)} WHERE id = ?",
                values,
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                f"SELECT {_SELECT_COLUMNS} FROM subscribers WHERE id = ?", (sub_id,)
            ).fetchone()
            return _normalize_row(dict(row)) if row else None

    def delete_subscriber(self, subscriber_id: str) -> bool:
        sub_id = (subscriber_id or "").strip()
        if not sub_id or not _ALLOWED_ID_RE.match(sub_id):
            raise ValueError("无效的订阅者 ID。")

        if self.backend == "neon":
            self.ensure_postgres_schema()
            tbl = pg_sql.Identifier(self._validated_table_name())
            with self._pg_connect(direct=False) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        pg_sql.SQL("DELETE FROM {} WHERE id::text = %s RETURNING id").format(tbl),
                        (sub_id,),
                    )
                    return cur.fetchone() is not None

        if self.backend == "supabase":
            rows = self._sb_request(
                "DELETE",
                params={"id": f"eq.{sub_id}"},
                prefer="return=representation",
            )
            return bool(rows)

        with self.db.connect() as conn:
            cur = conn.execute("DELETE FROM subscribers WHERE id = ?", (sub_id,))
            return cur.rowcount > 0

    def unsubscribe_by_token(self, token: str) -> Optional[Dict[str, Any]]:
        cleaned = (token or "").strip()
        if not cleaned or not _ALLOWED_ID_RE.match(cleaned):
            return None
        now = _utc_now()

        if self.backend == "neon":
            self.ensure_postgres_schema()
            tbl = pg_sql.Identifier(self._validated_table_name())
            with self._pg_connect(direct=False) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        pg_sql.SQL(
                            f"UPDATE {{}} SET active = false, updated_at = now() "
                            f"WHERE unsubscribe_token = %s RETURNING {_SELECT_COLUMNS}"
                        ).format(tbl),
                        (cleaned,),
                    )
                    row = cur.fetchone()
                    return _normalize_row(dict(row)) if row else None

        if self.backend == "supabase":
            rows = self._sb_request(
                "PATCH",
                params={"unsubscribe_token": f"eq.{cleaned}"},
                json_body={"active": False, "updated_at": now},
                prefer="return=representation",
            )
            return _normalize_row(rows[0]) if rows else None

        with self.db.connect() as conn:
            cur = conn.execute(
                "UPDATE subscribers SET active = 0, updated_at = ? WHERE unsubscribe_token = ?",
                (now, cleaned),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                f"SELECT {_SELECT_COLUMNS} FROM subscribers WHERE unsubscribe_token = ?", (cleaned,)
            ).fetchone()
            return _normalize_row(dict(row)) if row else None

    def status(self) -> Dict[str, Any]:
        """Return subscriber backend health & counts without crashing callers on network error."""
        info: Dict[str, Any] = {
            "backend": self.backend,
            "remote_configured": Config.postgres_enabled() or Config.supabase_enabled(),
            "neon_configured": Config.postgres_enabled(),
            "supabase_configured": Config.supabase_enabled(),
            "active_count": 0,
            "total_count": 0,
            "error": None,
        }
        try:
            subs = self.list_subscribers(active_only=False)
            info["total_count"] = len(subs)
            info["active_count"] = sum(1 for s in subs if s.get("active"))
        except Exception as exc:
            info["error"] = _sanitize_error(exc)
        return info
