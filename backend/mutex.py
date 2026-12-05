"""缫丝写口互斥。"""
from __future__ import annotations

import secrets
import sqlite3
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from backend import store

# silkreel-14 争用面钉死的锁名（口径唯一，不得另立锁名）
STAMP_LOCK_NAME = "送检盖章锁"


def acquire(conn, lock_name: str, actor: str, ttl_seconds: int = 120) -> dict:
    now = datetime.now(timezone.utc)
    held = store.fetchone(conn, "SELECT * FROM mutex_holders WHERE lock_name=?", (lock_name,))
    if held and held["holder"] != actor:
        exp = held.get("expires_at")
        if exp and datetime.fromisoformat(exp) > now:
            conn.execute(
                "INSERT INTO mutex_traces(lock_name, actor, outcome, created_at) VALUES (?,?,?,?)",
                (lock_name, actor, "lost", now.isoformat()),
            )
            conn.commit()
            raise HTTPException(status_code=409, detail="互斥锁被占用")
    gen = (int(held["generation"]) + 1) if held else 1
    expires = (now + timedelta(seconds=ttl_seconds)).isoformat()
    conn.execute(
        """
        INSERT INTO mutex_holders(lock_name, holder, generation, expires_at)
        VALUES (?,?,?,?)
        ON CONFLICT(lock_name) DO UPDATE SET
          holder=excluded.holder,
          generation=excluded.generation,
          expires_at=excluded.expires_at
        """,
        (lock_name, actor, gen, expires),
    )
    conn.execute(
        "INSERT INTO mutex_traces(lock_name, actor, outcome, created_at) VALUES (?,?,?,?)",
        (lock_name, actor, "won", now.isoformat()),
    )
    conn.commit()
    return {"lock_name": lock_name, "holder": actor, "generation": gen, "expires_at": expires}


def release(conn, lock_name: str, actor: str) -> dict:
    held = store.fetchone(conn, "SELECT * FROM mutex_holders WHERE lock_name=?", (lock_name,))
    if not held:
        return {"ok": True}
    if held["holder"] != actor:
        raise HTTPException(status_code=403, detail="非持锁人")
    conn.execute("DELETE FROM mutex_holders WHERE lock_name=?", (lock_name,))
    conn.commit()
    return {"ok": True}


def require_holder(conn, lock_name: str, actor: str) -> dict:
    held = store.fetchone(conn, "SELECT * FROM mutex_holders WHERE lock_name=?", (lock_name,))
    if not held or held["holder"] != actor:
        raise HTTPException(status_code=409, detail="未持锁不得写正式行")
    return held


def list_state(conn) -> dict:
    return {
        "holders": store.fetchall(conn, "SELECT * FROM mutex_holders"),
        "traces": store.fetchall(
            conn, "SELECT * FROM mutex_traces ORDER BY id DESC LIMIT 80"
        ),
    }


# ---------------------------------------------------------------------------
# silkreel-14：送检盖章锁（原子争用，双成必红）
# ---------------------------------------------------------------------------
def _is_active(expires_at: str | None, now: datetime) -> bool:
    if not expires_at:
        return True
    try:
        return datetime.fromisoformat(expires_at) > now
    except ValueError:
        return True


def acquire_stamp_lock(conn, actor: str, ttl_seconds: int = 120) -> dict:
    """
    以 BEGIN IMMEDIATE 串行化抢锁；每次获取使用唯一持锁令牌，
    即使两个并发请求来自同一工号（同 actor）也不会被当成可重入。
    落败方写 mutex_traces(outcome='lost') 并抛 409；双成在库层面不可能。
    """
    lock_name = STAMP_LOCK_NAME
    holder_token = f"{actor}#{secrets.token_hex(6)}"
    now = datetime.now(timezone.utc)
    expires = (now + timedelta(seconds=ttl_seconds)).isoformat()
    now_iso = now.isoformat()

    try:
        conn.execute("BEGIN IMMEDIATE")
        explicit_tx = True
    except sqlite3.OperationalError:
        # 调用方已显式开启事务时，沿用其事务边界
        explicit_tx = False

    try:
        held = store.fetchone(
            conn, "SELECT * FROM mutex_holders WHERE lock_name=?", (lock_name,)
        )
        if held and held["holder"] != holder_token and _is_active(
            held.get("expires_at"), now
        ):
            conn.execute(
                "INSERT INTO mutex_traces(lock_name, actor, outcome, created_at) "
                "VALUES (?,?,?,?)",
                (lock_name, actor, "lost", now_iso),
            )
            if explicit_tx:
                conn.commit()
            raise HTTPException(
                status_code=409,
                detail=f"互斥锁「{lock_name}」被占用，本次送检盖章争用落败",
            )

        gen = int(held["generation"]) + 1 if held else 1
        conn.execute(
            """
            INSERT INTO mutex_holders(lock_name, holder, generation, expires_at)
            VALUES (?,?,?,?)
            ON CONFLICT(lock_name) DO UPDATE SET
              holder=excluded.holder,
              generation=excluded.generation,
              expires_at=excluded.expires_at
            """,
            (lock_name, holder_token, gen, expires),
        )
        conn.execute(
            "INSERT INTO mutex_traces(lock_name, actor, outcome, created_at) "
            "VALUES (?,?,?,?)",
            (lock_name, actor, "won", now_iso),
        )
        if explicit_tx:
            conn.commit()
        return {
            "lock_name": lock_name,
            "holder": holder_token,
            "actor": actor,
            "generation": gen,
            "expires_at": expires,
        }
    except HTTPException:
        raise
    except Exception:
        if explicit_tx:
            conn.rollback()
        raise


def release_holder(conn, lock_name: str, holder_token: str) -> dict:
    """仅删除本令牌持有的锁行，避免误释放他人持有的锁。"""
    conn.execute(
        "DELETE FROM mutex_holders WHERE lock_name=? AND holder=?",
        (lock_name, holder_token),
    )
    conn.commit()
    return {"ok": True, "lock_name": lock_name}


def stamp_lock_state(conn) -> dict:
    return {
        "lock_name": STAMP_LOCK_NAME,
        "holder": store.fetchone(
            conn, "SELECT * FROM mutex_holders WHERE lock_name=?", (STAMP_LOCK_NAME,)
        ),
        "traces": store.fetchall(
            conn,
            "SELECT * FROM mutex_traces WHERE lock_name=? ORDER BY id DESC LIMIT 40",
            (STAMP_LOCK_NAME,),
        ),
    }