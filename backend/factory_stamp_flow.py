"""出厂盖章服务（silkreel-14，甲路径 · 唯一选定口径）。

落库边界（可断言）：
1. 先原子占锁「送检盖章锁」（mutex.acquire_stamp_lock，双成在库层面不可能）；
2. 送检齐套闸（lab_submit_flow.gate_stamp_order）与正式出厂章
   （factory_stamps 插入）进入**同一个数据库事务**；
3. 闸败/写败一律 rollback，正式区 factory_stamps 保持无新行；
4. 拦截事实在回滚后的独立事务里抄录事故原话「未送检却盖出厂章」与锁名，
   写入 event_journal（当班日志），绝不只改前端角标；
5. finally 按唯一持锁令牌释放锁。

本模块不实现乙路径的影子盖章匣/升正迁入——工单禁止两路并用。
"""
from __future__ import annotations

import os
import secrets
import sqlite3
import time

from fastapi import HTTPException

from backend import mutex, store
from backend.lab_submit_flow import compact_date, normalize_shift_date
from backend.policy import F14_INCIDENT_PHRASE, F14_STAMP_LOCK, PolicyError


def _resolve_order(
    conn,
    *,
    submission_id: int | None,
    submit_no: str | None,
    sample_code: str | None,
):
    if submission_id is not None:
        order = store.fetchone(
            conn, "SELECT * FROM lab_submission_orders WHERE id=?", (submission_id,)
        )
        if not order:
            raise LookupError(f"送检单 id={submission_id} 不存在，缺单禁盖")
        return order
    if submit_no:
        order = store.fetchone(
            conn, "SELECT * FROM lab_submission_orders WHERE submit_no=?", (submit_no,)
        )
        if not order:
            raise LookupError(f"送检单 {submit_no} 不存在，缺单禁盖")
        return order
    return None  # 按样号由齐套闸解析本班单


def _record_blocked(
    conn,
    *,
    actor: str,
    reason: str,
    sample_code: str,
    submit_no: str,
    shift_code: str,
    shift_date: str,
    lock_generation: int | None,
) -> None:
    """回滚后单独落拦截日志：事故原话 + 锁名必须进 event_journal。"""
    payload = {
        "incident": F14_INCIDENT_PHRASE,
        "scenario": "silkreel-14",
        "outcome": "blocked",
        "reason": reason,
        "sample_code": sample_code or "",
        "submit_no": submit_no or "",
        "shift_code": shift_code,
        "shift_date": shift_date,
        "lock_name": F14_STAMP_LOCK,
        "lock_generation": lock_generation,
    }
    store.write_journal(
        conn,
        actor,
        "sr_f14.stamp_blocked",
        F14_INCIDENT_PHRASE,
        payload,
    )
    conn.commit()


def stamp_factory(
    conn,
    *,
    actor: str,
    submission_id: int | None = None,
    submit_no: str | None = None,
    sample_code: str | None = None,
    shift_code: str = "卯班",
    shift_date: str | None = None,
    stamp_no: str | None = None,
    seal_text: str = "出厂合格章",
) -> dict:
    shift_date = normalize_shift_date(shift_date)

    # 争用面：钉死「送检盖章锁」。落败直接抛 409（mutex_traces 已记 lost）。
    try:
        lock_info = mutex.acquire_stamp_lock(conn, actor)
    except HTTPException as exc:
        if exc.status_code == 409:
            try:
                store.write_journal(
                    conn,
                    actor,
                    "sr_f14.stamp_lock_lost",
                    F14_STAMP_LOCK,
                    {
                        "incident": F14_INCIDENT_PHRASE,
                        "outcome": "lock_lost",
                        "lock_name": F14_STAMP_LOCK,
                        "shift_code": shift_code,
                        "shift_date": shift_date,
                        "sample_code": sample_code or "",
                    },
                )
                conn.commit()
            except Exception:
                pass
        raise

    holder_token = lock_info["holder"]
    # 争用演练钩子：默认关闭（0）；race 脚本实测时可由服务端
    # SR_F14_RACE_HOLD_MS 拉开持锁窗口，让双请求在锁面真实交叠。
    hold_ms = int(os.environ.get("SR_F14_RACE_HOLD_MS", "0") or "0")
    if hold_ms > 0:
        time.sleep(max(0.0, hold_ms / 1000.0))
    order: dict | None = None
    stamp_id: int | None = None
    try:
        # —— 甲路径边界：齐套闸 + 正式章写入同一事务 ——
        conn.execute("BEGIN")
        order = _resolve_order(
            conn,
            submission_id=submission_id,
            submit_no=submit_no,
            sample_code=sample_code,
        )
        from backend.lab_submit_flow import gate_stamp_order, now_cst_iso

        order = gate_stamp_order(
            conn,
            order=order,
            sample_code=sample_code,
            shift_code=shift_code,
            shift_date=shift_date,
        )

        stamped_at = now_cst_iso()
        final_stamp_no = stamp_no or (
            f"CHU-{shift_code}-{compact_date(shift_date)}-{secrets.token_hex(3)}"
        )
        try:
            cur = conn.execute(
                """INSERT INTO factory_stamps(
                     stamp_no, submit_order_id, submit_no, receipt_no, sample_code,
                     shift_code, shift_date, seal_text, lock_name, lock_generation,
                     actor, stamped_at, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    final_stamp_no,
                    order["id"],
                    order["submit_no"],
                    order["receipt_no"],
                    order["sample_code"],
                    order["shift_code"],
                    order["shift_date"],
                    seal_text,
                    F14_STAMP_LOCK,
                    lock_info["generation"],
                    actor,
                    stamped_at,
                    stamped_at,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise PolicyError(
                f"出厂章落库冲突（同一送检单仅许一章或章号重复）：{final_stamp_no}"
            ) from exc
        stamp_id = cur.lastrowid

        store.write_journal(
            conn,
            actor,
            "sr_f14.stamp",
            f"factory_stamp:{stamp_id}",
            {
                "incident": F14_INCIDENT_PHRASE,
                "outcome": "stamped",
                "stamp_id": stamp_id,
                "stamp_no": final_stamp_no,
                "submit_order_id": order["id"],
                "submit_no": order["submit_no"],
                "receipt_no": order["receipt_no"],
                "sample_code": order["sample_code"],
                "shift_code": order["shift_code"],
                "shift_date": order["shift_date"],
                "seal_text": seal_text,
                "lock_name": F14_STAMP_LOCK,
                "lock_generation": lock_info["generation"],
            },
        )
        conn.commit()
    except Exception as exc:
        # 甲路径关键断言点：任何失败整体回滚，正式区无新行
        conn.rollback()
        try:
            _record_blocked(
                conn,
                actor=actor,
                reason=str(exc),
                sample_code=sample_code or (order["sample_code"] if order else ""),
                submit_no=submit_no or (order["submit_no"] if order else ""),
                shift_code=shift_code,
                shift_date=shift_date,
                lock_generation=lock_info.get("generation"),
            )
        except Exception:
            # 日志失败不得掩盖原始业务拒绝
            pass
        raise
    finally:
        mutex.release_holder(conn, F14_STAMP_LOCK, holder_token)

    return store.fetchone(conn, "SELECT * FROM factory_stamps WHERE id=?", (stamp_id,))


def list_stamps(
    conn, *, shift_code: str | None = None, shift_date: str | None = None
) -> list[dict]:
    sql = "SELECT * FROM factory_stamps WHERE 1=1"
    args: list = []
    if shift_code:
        sql += " AND shift_code=?"
        args.append(shift_code)
    if shift_date:
        sql += " AND shift_date=?"
        args.append(shift_date)
    sql += " ORDER BY id DESC"
    return store.fetchall(conn, sql, tuple(args))
