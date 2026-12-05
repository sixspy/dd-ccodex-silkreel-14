"""纤度送检服务（silkreel-14）：卯班纤度样台账、送检单与本班回执、送检齐套闸。

口径唯一（工单选定甲路径）：
- 卯班只认本班（shift_code + shift_date 相同）送检回执；
- 「送检齐套闸」由本服务提供判定，出厂盖章服务在**同一数据库事务**内调用；
- 本服务不写出厂正式章，正式章落笔只在 factory_stamp_flow。
"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from backend import store
from backend.policy import (
    F14_MAO_SHIFT,
    PolicyError,
    assert_same_shift_receipt,
    assert_submission_complete,
)

CST = timezone(timedelta(hours=8))
SHIFT_CODES = ("卯班", "辰班", "午班", "酉班", "夜班")


def now_cst_iso() -> str:
    return datetime.now(CST).isoformat(timespec="seconds")


def today_cst() -> str:
    return datetime.now(CST).date().isoformat()


def compact_date(shift_date: str) -> str:
    return shift_date.replace("-", "")


def normalize_shift_date(shift_date: str | None) -> str:
    return shift_date or today_cst()


# ---------------------------------------------------------------------------
# 当班纤度样台账
# ---------------------------------------------------------------------------
def register_sample(
    conn,
    *,
    sample_code: str,
    shift_code: str = F14_MAO_SHIFT,
    shift_date: str | None = None,
    curve_id: int | None = None,
    denier_avg: float = 0.0,
    grade: str = "",
    note: str = "",
    actor: str = "reeler",
) -> dict:
    sample_code = (sample_code or "").strip()
    if not sample_code:
        raise PolicyError("纤度样编号不能为空")
    shift_date = normalize_shift_date(shift_date)
    now = now_cst_iso()
    try:
        cur = conn.execute(
            """INSERT INTO lab_samples(
                 sample_code, shift_code, shift_date, curve_id, denier_avg,
                 grade, state, note, created_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (sample_code, shift_code, shift_date, curve_id, denier_avg, grade, "待送检", note, now),
        )
    except Exception as exc:  # UNIQUE 冲突等
        raise PolicyError(f"纤度样 {sample_code} 已登记，禁止重复建样") from exc
    sample_id = cur.lastrowid
    store.write_journal(
        conn,
        actor,
        "sr_f14.sample_register",
        f"lab_sample:{sample_id}",
        {"sample_code": sample_code, "shift_code": shift_code, "shift_date": shift_date},
    )
    conn.commit()
    return get_sample(conn, sample_id)


def get_sample(conn, sample_id: int) -> dict | None:
    return store.fetchone(conn, "SELECT * FROM lab_samples WHERE id=?", (sample_id,))


def list_samples(conn, *, shift_code: str | None = None, shift_date: str | None = None) -> list[dict]:
    sql = """
        SELECT s.*, c.curve_code AS curve_code, c.sealed AS curve_sealed
        FROM lab_samples s
        LEFT JOIN denier_curves c ON c.id = s.curve_id
        WHERE 1=1
    """
    args: list = []
    if shift_code:
        sql += " AND s.shift_code=?"
        args.append(shift_code)
    if shift_date:
        sql += " AND s.shift_date=?"
        args.append(shift_date)
    sql += " ORDER BY s.id DESC"
    rows = store.fetchall(conn, sql, tuple(args))
    for row in rows:
        order = find_current_order(
            conn, row["sample_code"], row["shift_code"], row["shift_date"]
        )
        row["submit_no"] = order["submit_no"] if order else ""
        row["receipt_no"] = order["receipt_no"] if order else ""
        row["order_status"] = order["status"] if order else ""
        row["order_complete"] = bool(order["complete"]) if order else False
    return rows


# ---------------------------------------------------------------------------
# 纤度送检单（送检登记 / 回执齐套）
# ---------------------------------------------------------------------------
def get_submission(conn, order_id: int) -> dict | None:
    return store.fetchone(
        conn, "SELECT * FROM lab_submission_orders WHERE id=?", (order_id,)
    )


def get_submission_by_no(conn, submit_no: str) -> dict | None:
    return store.fetchone(
        conn, "SELECT * FROM lab_submission_orders WHERE submit_no=?", (submit_no,)
    )


def find_current_order(
    conn, sample_code: str, shift_code: str, shift_date: str
) -> dict | None:
    """本班（同班次 + 同班日）送检单；跨日/跨班单不在此列。"""
    return store.fetchone(
        conn,
        """SELECT * FROM lab_submission_orders
           WHERE sample_code=? AND shift_code=? AND shift_date=?""",
        (sample_code, shift_code, shift_date),
    )


def list_submissions(
    conn, *, shift_code: str | None = None, shift_date: str | None = None
) -> list[dict]:
    sql = "SELECT * FROM lab_submission_orders WHERE 1=1"
    args: list = []
    if shift_code:
        sql += " AND shift_code=?"
        args.append(shift_code)
    if shift_date:
        sql += " AND shift_date=?"
        args.append(shift_date)
    sql += " ORDER BY id DESC"
    return store.fetchall(conn, sql, tuple(args))


def create_submission(
    conn,
    *,
    sample_code: str,
    submit_no: str | None = None,
    shift_code: str = F14_MAO_SHIFT,
    shift_date: str | None = None,
    item_count: int = 1,
    complete: bool = False,
    receipt_no: str = "",
    note: str = "",
    actor: str = "reeler",
) -> dict:
    sample_code = (sample_code or "").strip()
    if not sample_code:
        raise PolicyError("送检单必须填写纤度样编号（缺单禁盖）")
    shift_date = normalize_shift_date(shift_date)
    if int(item_count) < 1:
        raise PolicyError("送检件数至少为 1（齐套闸按件核对）")
    now = now_cst_iso()
    has_receipt = bool(receipt_no and str(receipt_no).strip())
    status = "已回执" if has_receipt else "已送检"
    complete_flag = 1 if (has_receipt or complete) else 0
    final_submit_no = (submit_no or "").strip() or (
        f"SJ-{shift_code}-{compact_date(shift_date)}-{secrets.token_hex(3)}"
    )

    # 送检单引用的样若未在台账登记，自动补登，保证总览乙栏可见
    conn.execute(
        """INSERT OR IGNORE INTO lab_samples(
             sample_code, shift_code, shift_date, denier_avg, grade, state,
             note, created_at)
           VALUES (?,?,?,0,'','待送检','',?)""",
        (sample_code, shift_code, shift_date, now),
    )
    sample_row = store.fetchone(
        conn,
        "SELECT id FROM lab_samples WHERE sample_code=? AND shift_date=? AND shift_code=?",
        (sample_code, shift_date, shift_code),
    )

    try:
        cur = conn.execute(
            """INSERT INTO lab_submission_orders(
                 submit_no, sample_code, sample_id, shift_code, shift_date,
                 item_count, complete, status, receipt_no, submitted_by,
                 received_by, submitted_at, receipted_at, note, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                final_submit_no,
                sample_code,
                sample_row["id"] if sample_row else None,
                shift_code,
                shift_date,
                int(item_count),
                complete_flag,
                status,
                receipt_no.strip() if has_receipt else "",
                actor,
                actor if has_receipt else "",
                now,
                now if has_receipt else "",
                note,
                now,
            ),
        )
    except Exception as exc:
        raise PolicyError(f"送检单写入失败（单号或本班样重复）：{final_submit_no}") from exc
    order_id = cur.lastrowid

    conn.execute(
        "UPDATE lab_samples SET state=? WHERE sample_code=? AND shift_date=? AND shift_code=?",
        ("已回执" if has_receipt else "已送检", sample_code, shift_date, shift_code),
    )
    store.write_journal(
        conn,
        actor,
        "sr_f14.submit",
        f"submit:{order_id}",
        {
            "submit_no": final_submit_no,
            "sample_code": sample_code,
            "shift_code": shift_code,
            "shift_date": shift_date,
            "item_count": int(item_count),
            "complete": bool(complete_flag),
            "receipt_no": receipt_no.strip() if has_receipt else "",
        },
    )
    conn.commit()
    return get_submission(conn, order_id)


def register_receipt(
    conn,
    order_id: int,
    *,
    receipt_no: str,
    complete: bool = True,
    received_by: str | None = None,
    actor: str = "reeler",
) -> dict:
    order = get_submission(conn, order_id)
    if not order:
        raise LookupError("送检单不存在")
    receipt_no = (receipt_no or "").strip()
    if not receipt_no:
        raise PolicyError("送检回执号不能为空")
    now = now_cst_iso()
    conn.execute(
        """UPDATE lab_submission_orders
           SET receipt_no=?, complete=?, status='已回执',
               received_by=?, receipted_at=?
           WHERE id=?""",
        (
            receipt_no,
            1 if complete else 0,
            received_by or actor,
            now,
            order_id,
        ),
    )
    conn.execute(
        "UPDATE lab_samples SET state='已回执' WHERE sample_code=? AND shift_date=? AND shift_code=?",
        (order["sample_code"], order["shift_date"], order["shift_code"]),
    )
    store.write_journal(
        conn,
        actor,
        "sr_f14.receipt",
        f"submit:{order_id}",
        {"submit_no": order["submit_no"], "receipt_no": receipt_no, "complete": bool(complete)},
    )
    conn.commit()
    return get_submission(conn, order_id)


# ---------------------------------------------------------------------------
# 送检齐套闸（甲路径闸口；出厂盖章服务在同一事务内调用）
# ---------------------------------------------------------------------------
def gate_stamp_order(
    conn,
    *,
    order: dict | None = None,
    sample_code: str | None = None,
    shift_code: str = F14_MAO_SHIFT,
    shift_date: str | None = None,
) -> dict:
    """
    校验通过则返回可盖章的本班回执齐套送检单；否则抛 PolicyError。
    判定口径与总览乙栏 stampable 完全同源，禁止另立口径。
    """
    shift_date = normalize_shift_date(shift_date)
    if order is None:
        if not sample_code or not str(sample_code).strip():
            raise PolicyError("盖章须指定送检单号或纤度样号：缺单禁盖")
        order = find_current_order(conn, str(sample_code).strip(), shift_code, shift_date)
        if order is None:
            raise PolicyError(
                f"纤度样 {sample_code} 未送检：{shift_date} {shift_code} 无本班送检回执，"
                f"禁止盖出厂合格章"
            )
    # 无论按单号还是样号解析，都强制班次归属：禁抄昨日送检单
    assert_same_shift_receipt(order, shift_code=shift_code, shift_date=shift_date)
    assert_submission_complete(order)
    stamped = store.fetchone(
        conn, "SELECT id, stamp_no FROM factory_stamps WHERE submit_order_id=?", (order["id"],)
    )
    if stamped:
        raise PolicyError(
            f"送检单 {order['submit_no']} 已盖出厂合格章（章号 {stamped['stamp_no']}），禁止重复盖章"
        )
    return order
