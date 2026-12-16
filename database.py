# database.py (Owner: Member A)
# Provides pooled database connection helpers to PostgreSQL.

import os
import threading
import psycopg2
from fastapi import HTTPException, status
from psycopg2.extras import RealDictCursor
from psycopg2.pool import PoolError, ThreadedConnectionPool
from config import DATABASE_URL


def _parse_maxconn() -> int:
    raw = os.getenv("DB_POOL_MAXCONN", "10")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = 10
    return max(1, value)


_pool = None
_pool_lock = threading.Lock()


class _PooledConnection:
    """
    Wraps a psycopg2 connection so close() rolls back any open transaction and
    returns healthy connections to the pool (or closes direct fallback connections).
    """

    def __init__(self, raw_conn, pool=None, default_cursor_factory=None) -> None:
        self._conn = raw_conn
        self._pool = pool
        self._default_cursor_factory = default_cursor_factory
        self._closed = False

    def _ensure_open(self) -> None:
        if self._closed:
            raise psycopg2.InterfaceError("connection already closed")

    @property
    def closed(self) -> int:
        if self._closed:
            return 1
        return getattr(self._conn, "closed", 0)

    def cursor(self, *args, **kwargs):
        self._ensure_open()
        if (
            self._default_cursor_factory is not None
            and "cursor_factory" not in kwargs
            and len(args) < 2
        ):
            kwargs["cursor_factory"] = self._default_cursor_factory
        return self._conn.cursor(*args, **kwargs)

    def commit(self):
        self._ensure_open()
        return self._conn.commit()

    def rollback(self):
        self._ensure_open()
        return self._conn.rollback()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True

        if self._pool is not None:
            discard = bool(getattr(self._conn, "closed", 0))
            if not discard:
                try:
                    self._conn.rollback()
                except Exception:
                    discard = True
            try:
                self._pool.putconn(self._conn, close=discard)
            except Exception:
                try:
                    self._conn.close()
                except Exception:
                    pass
        else:
            try:
                if not getattr(self._conn, "closed", 0):
                    self._conn.rollback()
            except Exception:
                pass
            try:
                self._conn.close()
            except Exception:
                pass

    def __enter__(self):
        self._ensure_open()
        self._conn.__enter__()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        return self._conn.__exit__(exc_type, exc_val, exc_tb)

    def __getattr__(self, name):
        self._ensure_open()
        return getattr(self._conn, name)


def _get_pool():
    global _pool
    if _pool is not None and not getattr(_pool, "closed", False):
        return _pool
    with _pool_lock:
        if _pool is not None and not getattr(_pool, "closed", False):
            return _pool
        try:
            _pool = ThreadedConnectionPool(
                minconn=1,
                maxconn=_parse_maxconn(),
                dsn=DATABASE_URL,
            )
            return _pool
        except Exception:
            return None


def _checkout_conn(default_cursor_factory=None) -> _PooledConnection:
    pool = _get_pool()
    if pool is not None:
        try:
            raw_conn = pool.getconn()
        except PoolError:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Database connection pool is exhausted. Please try again shortly.",
            )
        return _PooledConnection(
            raw_conn,
            pool=pool,
            default_cursor_factory=default_cursor_factory,
        )

    raw_conn = psycopg2.connect(DATABASE_URL)
    return _PooledConnection(
        raw_conn,
        pool=None,
        default_cursor_factory=default_cursor_factory,
    )


def get_conn():
    """
    Checks out a pooled PostgreSQL connection wrapper (with direct-connect fallback).
    Callers must call close(), which rolls back open transactions and returns the connection.
    """
    return _checkout_conn(default_cursor_factory=None)


def get_dict_conn():
    """
    Helper returning a pooled connection wrapper whose cursors default to RealDictCursor.
    """
    return _checkout_conn(default_cursor_factory=RealDictCursor)
