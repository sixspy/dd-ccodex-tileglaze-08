"""装车/喷釉位争用痕（只读列出 + 简化 race 记录）。

tileglaze-08 起同时提供“互斥车道”：按业务键（如 ``trial-sale:TG-...``）
登记进程内 ``threading.Lock``，把调度与质检的并发出售标记写串行化；
SQLite 侧再用 ``BEGIN IMMEDIATE`` 兜底跨连接/跨进程互斥。
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator


_now_lock_registry = threading.Lock()
_lane_locks: dict[str, threading.Lock] = {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def lane_lock(name: str) -> threading.Lock:
    """返回（必要时创建）某条互斥车道的进程内锁。"""
    with _now_lock_registry:
        lock = _lane_locks.get(name)
        if lock is None:
            lock = threading.Lock()
            _lane_locks[name] = lock
        return lock


@contextmanager
def lane_exclusive(name: str) -> Iterator[None]:
    """进入同名互斥车道临界区；并发请求在此排队，绝不重叠。"""
    lock = lane_lock(name)
    lock.acquire()
    try:
        yield
    finally:
        lock.release()


def record_lane_trace(
    conn: sqlite3.Connection,
    lock_name: str,
    holder: str,
    outcome: str,
) -> dict[str, Any]:
    """把一次车道争用/裁决写入 mutex_marks（winner=持锁方，loser=结果码）。"""
    return record_race(conn, lock_name, winner=holder, loser=outcome)


def record_race(
    conn: sqlite3.Connection, lock_name: str, winner: str, loser: str
) -> dict[str, Any]:
    conn.execute(
        """INSERT INTO mutex_marks(lock_name, winner, loser, created_at)
        VALUES (?,?,?,?)""",
        (lock_name, winner, loser, _now()),
    )
    conn.commit()
    return {"lock": lock_name, "winner": winner, "loser": loser, "recorded": True}


def recent(conn: sqlite3.Connection, limit: int = 50) -> list[dict[str, Any]]:
    cur = conn.execute(
        "SELECT * FROM mutex_marks ORDER BY id DESC LIMIT ?", (limit,)
    )
    return [dict(r) for r in cur.fetchall()]


def locks_for_car(conn: sqlite3.Connection, car_no: str) -> list[dict[str, Any]]:
    like = f"%{car_no}%"
    cur = conn.execute(
        "SELECT * FROM mutex_marks WHERE lock_name LIKE ? ORDER BY id DESC LIMIT 20",
        (like,),
    )
    return [dict(r) for r in cur.fetchall()]


def locks_for_booth(conn: sqlite3.Connection, booth: str) -> list[dict[str, Any]]:
    like = f"%{booth}%"
    cur = conn.execute(
        "SELECT * FROM mutex_marks WHERE lock_name LIKE ? ORDER BY id DESC LIMIT 20",
        (like,),
    )
    return [dict(r) for r in cur.fetchall()]