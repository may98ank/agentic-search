from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from pathlib import Path
from typing import Protocol


class CacheStore(Protocol):
    async def get_json(self, namespace: str, key: str) -> dict | None:
        ...

    async def set_json(
        self,
        namespace: str,
        key: str,
        value: dict,
        ttl_seconds: int | None = None,
    ) -> None:
        ...

    async def close(self) -> None:
        ...


class NullCache:
    async def get_json(self, namespace: str, key: str) -> dict | None:
        return None

    async def set_json(
        self,
        namespace: str,
        key: str,
        value: dict,
        ttl_seconds: int | None = None,
    ) -> None:
        return None

    async def close(self) -> None:
        return None


class MemoryCache:
    def __init__(self) -> None:
        self._values: dict[tuple[str, str], tuple[dict, float | None]] = {}

    async def get_json(self, namespace: str, key: str) -> dict | None:
        item = self._values.get((namespace, key))
        if item is None:
            return None
        value, expires_at = item
        if expires_at is not None and expires_at <= time.time():
            self._values.pop((namespace, key), None)
            return None
        return value

    async def set_json(
        self,
        namespace: str,
        key: str,
        value: dict,
        ttl_seconds: int | None = None,
    ) -> None:
        expires_at = None if ttl_seconds in (None, 0) else time.time() + ttl_seconds
        self._values[(namespace, key)] = (value, expires_at)

    async def close(self) -> None:
        self._values.clear()


class SQLiteCache:
    def __init__(self, path: Path):
        self._path = path
        self._lock = asyncio.Lock()
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._path)
        conn.row_factory = sqlite3.Row
        return conn

    def _initialize(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS cache_entries (
                    namespace TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    expires_at REAL,
                    PRIMARY KEY (namespace, key)
                )
                """
            )
            conn.commit()

    async def get_json(self, namespace: str, key: str) -> dict | None:
        async with self._lock:
            return await asyncio.to_thread(self._get_json_sync, namespace, key)

    def _get_json_sync(self, namespace: str, key: str) -> dict | None:
        now = time.time()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT value, expires_at
                FROM cache_entries
                WHERE namespace = ? AND key = ?
                """,
                (namespace, key),
            ).fetchone()
            if row is None:
                return None
            expires_at = row["expires_at"]
            if expires_at is not None and expires_at <= now:
                conn.execute(
                    "DELETE FROM cache_entries WHERE namespace = ? AND key = ?",
                    (namespace, key),
                )
                conn.commit()
                return None
            return json.loads(row["value"])

    async def set_json(
        self,
        namespace: str,
        key: str,
        value: dict,
        ttl_seconds: int | None = None,
    ) -> None:
        async with self._lock:
            await asyncio.to_thread(
                self._set_json_sync,
                namespace,
                key,
                value,
                ttl_seconds,
            )

    def _set_json_sync(
        self,
        namespace: str,
        key: str,
        value: dict,
        ttl_seconds: int | None,
    ) -> None:
        expires_at = None if ttl_seconds in (None, 0) else time.time() + ttl_seconds
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO cache_entries(namespace, key, value, expires_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(namespace, key)
                DO UPDATE SET value = excluded.value, expires_at = excluded.expires_at
                """,
                (namespace, key, json.dumps(value), expires_at),
            )
            conn.commit()

    async def close(self) -> None:
        return None
