# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
"""Conversation persistence boundary for CastleArq Desktop.

Implemented with the standard library ``sqlite3`` module. The database file is
created lazily on the first successful save; constructing a store or loading a
missing conversation never creates it.
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any, Optional

__all__ = ["ConversationStore", "ConversationStoreError"]


class ConversationStoreError(Exception):
    """Raised when a storage operation cannot be completed safely."""


class ConversationStore:
    @classmethod
    def for_desktop(cls) -> ConversationStore:
        data_home = Path(os.environ.get("XDG_DATA_HOME") or ".")
        if not data_home.is_absolute():
            data_home = Path.home() / ".local" / "share"
        return cls(str(data_home / "castlearq-desktop" / "conversations.sqlite3"))

    def __init__(self, database_path: Optional[str] = None) -> None:
        self._database_path = database_path

    @property
    def database_path(self) -> Optional[str]:
        return self._database_path

    def _connect(self, *, read_only: bool = False) -> sqlite3.Connection:
        if not self._database_path:
            raise ConversationStoreError("database path is not configured")
        if read_only:
            uri = Path(self._database_path).resolve().as_uri()
            return sqlite3.connect(f"{uri}?mode=ro", uri=True)
        parent = os.path.dirname(os.path.abspath(self._database_path))
        if parent and not os.path.isdir(parent):
            os.makedirs(parent, mode=0o700, exist_ok=True)
        conn = sqlite3.connect(self._database_path)
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _init_schema(self, conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                model_id TEXT,
                artifact_filename TEXT,
                title TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL,
                turn_index INTEGER NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                UNIQUE(conversation_id, turn_index),
                FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
            );
            """
        )
        conn.execute("BEGIN IMMEDIATE")
        columns = {row[1] for row in conn.execute("PRAGMA table_info(conversations)").fetchall()}
        for name, kind in (
            ("title", "TEXT"), ("artifact_id", "TEXT"), ("content_id", "TEXT"),
            ("backend", "TEXT"), ("device", "TEXT"), ("quantization", "TEXT"),
            ("max_tokens", "INTEGER"), ("device_fingerprint", "TEXT"),
        ):
            if name not in columns:
                conn.execute(f"ALTER TABLE conversations ADD COLUMN {name} {kind}")
        message_columns = {row[1] for row in conn.execute("PRAGMA table_info(messages)")}
        if "max_tokens" not in message_columns:
            conn.execute("ALTER TABLE messages ADD COLUMN max_tokens INTEGER")
        if "runtime_metrics" not in message_columns:
            conn.execute("ALTER TABLE messages ADD COLUMN runtime_metrics TEXT")
        if "context_size" not in message_columns:
            conn.execute("ALTER TABLE messages ADD COLUMN context_size INTEGER")

    def _validate_id(self, conversation_id: Any) -> str:
        if not isinstance(conversation_id, str) or not conversation_id.strip():
            raise ValueError("conversation_id must be a non-empty string")
        return conversation_id

    def _normalize_messages(self, messages: Any) -> list[tuple]:
        if not isinstance(messages, (list, tuple)):
            raise ValueError("messages must be a list or tuple")
        normalized = []
        for idx, item in enumerate(messages):
            if not isinstance(item, dict):
                raise ValueError("each message must be a dict")
            role = item.get("role")
            content = item.get("content")
            if not isinstance(role, str) or not role.strip():
                raise ValueError("message role must be a non-empty string")
            if not isinstance(content, str):
                raise ValueError("message content must be a string")
            metrics = item.get("runtime_metrics")
            encoded = None
            if role == "assistant" and isinstance(metrics, dict):
                try:
                    encoded = json.dumps(metrics, sort_keys=True, allow_nan=False)
                except (TypeError, ValueError):
                    pass
            context = item.get("context_size")
            if role != "assistant" or type(context) is not int or context <= 0:
                context = None
            normalized.append((idx, role, content, item.get("max_tokens"), encoded, context))
        return normalized

    def save_conversation(
        self, conversation_id: str, messages: Any,
        model_id: str | None = None, artifact_filename: str | None = None, *,
        artifact_id: str | None = None, content_id: str | None = None,
        backend: str | None = None, device: str | None = None,
        quantization: str | None = None, max_tokens: int | None = None,
        device_fingerprint: str | None = None, restored_message_count: int = 0,
    ) -> None:
        cid = self._validate_id(conversation_id)
        normalized = self._normalize_messages(messages)
        first_prompt = next((content for _, role, content, _, _, _ in normalized if role == "user"), "")
        title = " ".join(first_prompt.split()) or "Conversación"
        if len(title) > 72:
            title = title[:71].rstrip() + "…"
        try:
            conn = self._connect()
        except Exception as exc:
            raise ConversationStoreError(str(exc)) from exc
        try:
            with conn:
                self._init_schema(conn)
                if restored_message_count:
                    persisted = conn.execute(
                        """SELECT turn_index, role, content, max_tokens FROM messages
                           WHERE conversation_id = ? ORDER BY turn_index""",
                        (cid,),
                    ).fetchall()
                    proposed_prefix = [message[:4] for message in normalized[:len(persisted)]]
                    if len(persisted) < restored_message_count or persisted != proposed_prefix:
                        raise ConversationStoreError("history changed after restoration")
                conn.execute(
                    """INSERT INTO conversations
                           (id, model_id, artifact_filename, title, artifact_id, content_id,
                            backend, device, quantization, max_tokens, device_fingerprint, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                               strftime('%Y-%m-%d %H:%M:%f', 'now'),
                               strftime('%Y-%m-%d %H:%M:%f', 'now'))
                       ON CONFLICT(id) DO UPDATE SET
                           model_id = excluded.model_id, artifact_filename = excluded.artifact_filename,
                           title = COALESCE(conversations.title, excluded.title),
                           artifact_id = excluded.artifact_id, content_id = excluded.content_id,
                           backend = excluded.backend, device = excluded.device,
                           quantization = excluded.quantization, max_tokens = excluded.max_tokens,
                           device_fingerprint = excluded.device_fingerprint,
                           updated_at = excluded.updated_at""",
                    (cid, model_id, artifact_filename, title, artifact_id, content_id,
                     backend, device, quantization, max_tokens, device_fingerprint),
                )
                conn.execute(
                    "DELETE FROM messages WHERE conversation_id = ? AND turn_index >= ?",
                    (cid, len(normalized)),
                )
                conn.executemany(
                    """INSERT INTO messages (conversation_id, turn_index, role, content, max_tokens, runtime_metrics, context_size)
                       VALUES (?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(conversation_id, turn_index) DO UPDATE SET
                           role = excluded.role, content = excluded.content, max_tokens = excluded.max_tokens,
                           runtime_metrics = excluded.runtime_metrics, context_size = excluded.context_size
                       WHERE role IS NOT excluded.role OR content IS NOT excluded.content
                           OR max_tokens IS NOT excluded.max_tokens
                           OR (runtime_metrics IS NULL AND excluded.runtime_metrics IS NOT NULL)""",
                    ((cid, *message) for message in normalized),
                )
        except sqlite3.Error as exc:
            raise ConversationStoreError("failed to save conversation") from exc
        finally:
            conn.close()

    def list_conversations(self) -> list[dict]:
        if not self._database_path or not os.path.exists(self._database_path):
            return []
        try:
            conn = self._connect(read_only=True)
        except Exception as exc:
            raise ConversationStoreError(str(exc)) from exc
        try:
            conn.row_factory = sqlite3.Row
            has_context = any(column[1] == "context_size" for column in conn.execute("PRAGMA table_info(messages)"))
            context_query = """(SELECT context_size FROM messages
                                 WHERE conversation_id = c.id AND role = 'assistant' AND context_size IS NOT NULL
                                 ORDER BY turn_index DESC LIMIT 1)""" if has_context else "NULL"
            rows = conn.execute(
                f"""SELECT c.*, {context_query} AS context_size,
                          (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id)
                              AS message_count
                   FROM conversations c ORDER BY c.updated_at DESC, c.rowid DESC"""
            )
            defaults = dict.fromkeys(
                ("title", "artifact_id", "content_id", "backend", "device", "quantization", "max_tokens", "device_fingerprint")
            )
            return [defaults | dict(row) for row in rows]
        except sqlite3.Error as exc:
            raise ConversationStoreError("failed to list conversations") from exc
        finally:
            conn.close()

    def load_conversation(self, conversation_id: str, *, include_generation_settings: bool = False) -> list[dict]:
        cid = self._validate_id(conversation_id)
        if not self._database_path or not os.path.exists(self._database_path):
            return []
        try:
            conn = self._connect(read_only=True)
        except Exception as exc:
            raise ConversationStoreError(str(exc)) from exc
        try:
            conn.row_factory = sqlite3.Row
            fields = ["role", "content"]
            if include_generation_settings:
                available = {column[1] for column in conn.execute("PRAGMA table_info(messages)")}
                fields.extend(name for name in ("max_tokens", "runtime_metrics", "context_size") if name in available)
            rows = conn.execute(
                f"SELECT {', '.join(fields)} FROM messages WHERE conversation_id = ? ORDER BY turn_index ASC, id ASC",
                (cid,),
            )
            messages = []
            for row in rows:
                message = dict(row)
                if message.get("context_size") is None:
                    message.pop("context_size", None)
                encoded = message.pop("runtime_metrics", None)
                if encoded is not None:
                    try:
                        metrics = json.loads(encoded)
                    except (TypeError, ValueError):
                        metrics = None
                    if isinstance(metrics, dict):
                        message["runtime_metrics"] = metrics
                messages.append(message)
            return messages
        except sqlite3.Error as exc:
            raise ConversationStoreError("failed to load conversation") from exc
        finally:
            conn.close()

    def rename_conversation(self, conversation_id: str, title: str) -> bool:
        cid = self._validate_id(conversation_id)
        if not isinstance(title, str) or not title.strip():
            raise ValueError("title must be a non-empty string")
        normalized_title = title.strip()
        if not self._database_path or not os.path.exists(self._database_path):
            return False
        try:
            conn = self._connect()
        except Exception as exc:
            raise ConversationStoreError(str(exc)) from exc
        try:
            with conn:
                self._init_schema(conn)
                cur = conn.execute(
                    "UPDATE conversations SET title = ? WHERE id = ?",
                    (normalized_title, cid),
                )
                return cur.rowcount > 0
        except sqlite3.Error as exc:
            raise ConversationStoreError("failed to rename conversation") from exc
        finally:
            conn.close()

    def delete_conversation(self, conversation_id: str) -> bool:
        cid = self._validate_id(conversation_id)
        if not self._database_path or not os.path.exists(self._database_path):
            return False
        try:
            conn = self._connect()
        except Exception as exc:
            raise ConversationStoreError(str(exc)) from exc
        try:
            with conn:
                cur = conn.execute(
                    "DELETE FROM conversations WHERE id = ?", (cid,)
                )
                return cur.rowcount > 0
        except sqlite3.Error as exc:
            raise ConversationStoreError("failed to delete conversation") from exc
        finally:
            conn.close()