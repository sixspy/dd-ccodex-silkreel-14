"""缫丝台汇总看板。"""
from __future__ import annotations

from backend import (
    bobbin_flow,
    cocoon_flow,
    cohesion_flow,
    cook_flow,
    denier_seal_flow,
    denier_stub,
    bath_stub,
    factory_stamp_flow,
    lab_submit_flow,
    mutex,
    ship_flow,
    skein_flow,
    store,
)
from backend.policy import F14_INCIDENT_PHRASE, F14_STAMP_LOCK
from backend.silk_rules import process_steps, warehouse_slots


def pipeline_health(conn) -> list[dict]:
    batches = cocoon_flow.list_batches(conn)
    sessions = cook_flow.list_sessions(conn)
    curves = denier_seal_flow.list_curves(conn)
    checks = cohesion_flow.list_checks(conn)
    lots = skein_flow.list_lots(conn)
    locked_batches = sum(1 for b in batches if b["locked"])
    open_cook = sum(1 for s in sessions if not s["closed"])
    sealed_curves = sum(1 for c in curves if c["sealed"])
    formal_ok = sum(1 for ch in checks if ch["is_formal"] and ch["qualified"])
    in_stock = sum(1 for lot in lots if lot["status"] == "在库")
    steps = process_steps()
    counters = [
        locked_batches,
        len(sessions) - open_cook,
        sealed_curves,
        len(bobbin_flow.list_spools(conn)),
        formal_ok,
        in_stock,
        len(ship_flow.list_manifests(conn)),
    ]
    out = []
    for step, count in zip(steps, counters):
        row = dict(step)
        row["count"] = count
        out.append(row)
    return out


def dashboard(conn) -> dict:
    return {
        "cocoon": cocoon_flow.batch_board(conn),
        "cook": cook_flow.session_board(conn),
        "denier": denier_seal_flow.curve_board(conn),
        "bobbin": bobbin_flow.spool_board(conn),
        "cohesion": cohesion_flow.check_board(conn),
        "skein": skein_flow.lot_board(conn),
        "ship": ship_flow.ship_board(conn),
        "pipeline": pipeline_health(conn),
        "stubs": {
            "denier_meter": denier_stub.read(conn),
            "cook_bath": bath_stub.read(conn),
        },
        "warehouse_slots_free": _free_slots(conn),
    }


def _free_slots(conn) -> list[str]:
    used = {
        r["warehouse_slot"]
        for r in store.fetchall(conn, "SELECT warehouse_slot FROM skein_lots WHERE status='在库'")
    }
    return [s for s in warehouse_slots() if s not in used][:24]


def trace_recent(conn, limit: int = 40) -> list[dict]:
    return store.fetchall(
        conn,
        "SELECT * FROM event_journal ORDER BY id DESC LIMIT ?",
        (limit,),
    )


# ---------------------------------------------------------------------------
# silkreel-14 卯班送检盖章：总览双栏读模型
# 甲栏 formal_stamps：正式出厂章落库行（事务边界的产物）
# 乙栏 readiness：假绿巡查——stampable 与送检齐套闸完全同源，
#   曲线已封存/仅有昨日回执等旧信号只能置 false_green，绝不能刷成可盖。
# ---------------------------------------------------------------------------
def _f14_readiness(conn, shift_code: str, shift_date: str) -> list[dict]:
    codes = [
        r["sample_code"]
        for r in store.fetchall(
            conn,
            "SELECT DISTINCT sample_code FROM lab_samples "
            "UNION SELECT DISTINCT sample_code FROM lab_submission_orders",
        )
    ]
    out: list[dict] = []
    for code in codes:
        sample = store.fetchone(
            conn,
            "SELECT s.*, c.curve_code AS curve_code, c.sealed AS curve_sealed "
            "FROM lab_samples s LEFT JOIN denier_curves c ON c.id=s.curve_id "
            "WHERE s.sample_code=? ORDER BY s.id DESC LIMIT 1",
            (code,),
        )
        current = lab_submit_flow.find_current_order(conn, code, shift_code, shift_date)
        latest_any = store.fetchone(
            conn,
            "SELECT * FROM lab_submission_orders WHERE sample_code=? ORDER BY id DESC LIMIT 1",
            (code,),
        )
        curve_sealed = bool(sample and sample.get("curve_sealed"))
        stampable = bool(
            current
            and current["status"] == "已回执"
            and current["complete"]
            and current["receipt_no"]
        )
        naive_green = curve_sealed or bool(latest_any and latest_any["receipt_no"])
        false_green = (not stampable) and naive_green

        reasons: list[str] = []
        if curve_sealed:
            reasons.append("纤度曲线已封存")
        if latest_any and (
            not current
            or latest_any["shift_date"] != shift_date
            or latest_any["shift_code"] != shift_code
        ):
            if latest_any["shift_date"] < shift_date:
                when = f"昨日/往期 {latest_any['shift_date']}"
            elif latest_any["shift_code"] != shift_code:
                when = f"异班 {latest_any['shift_code']}"
            else:
                when = "非同班次"
            reasons.append(
                f"仅有{when}送检回执；{shift_code}只认本班回执，出厂章禁抄昨日送检单"
            )
        if current and not stampable:
            reasons.append("本班送检单回执/齐套不全")
        if not reasons:
            reasons.append("无封存曲线亦无送检回执")

        out.append(
            {
                "sample_code": code,
                "shift_code": (sample["shift_code"] if sample else (latest_any["shift_code"] if latest_any else shift_code)),
                "shift_date": (sample["shift_date"] if sample else (latest_any["shift_date"] if latest_any else shift_date)),
                "curve_id": sample["curve_id"] if sample else None,
                "curve_code": sample["curve_code"] if sample else "",
                "curve_sealed": curve_sealed,
                "registered": bool(sample),
                "state": sample["state"] if sample else "未登记样台账",
                "current_submit_no": current["submit_no"] if current else "",
                "current_receipt_no": current["receipt_no"] if current else "",
                "order_status": current["status"] if current else "",
                "complete": bool(current["complete"]) if current else False,
                "stampable": stampable,
                "false_green": false_green,
                "false_green_reason": "；".join(reasons) if false_green else "",
            }
        )
    # 事故/假绿样排在前面，便于总览巡查
    out.sort(key=lambda r: (not r["false_green"], r["sample_code"]))
    return out


def sr_f14_board(conn, shift_code: str = "卯班", shift_date: str | None = None) -> dict:
    shift_date = shift_date or lab_submit_flow.today_cst()
    return {
        "scenario": "silkreel-14",
        "incident_phrase": F14_INCIDENT_PHRASE,
        "shift": {"shift_code": shift_code, "shift_date": shift_date},
        "lock": mutex.stamp_lock_state(conn),
        # 甲栏：正式出厂章（落库边界）
        "formal_stamps": factory_stamp_flow.list_stamps(
            conn, shift_code=shift_code, shift_date=shift_date
        ),
        # 乙栏：总览假绿巡查（与甲闸同口径）
        "readiness": _f14_readiness(conn, shift_code, shift_date),
        "blocked_events": sr_f14_events(conn, limit=30)["journal"],
    }


def sr_f14_events(conn, limit: int = 50) -> dict:
    journal = store.fetchall(
        conn,
        """
        SELECT * FROM event_journal
        WHERE verb LIKE 'sr_f14.%'
           OR subject LIKE ?
           OR payload LIKE ?
        ORDER BY id DESC LIMIT ?
        """,
        (f"%{F14_INCIDENT_PHRASE}%", f"%{F14_STAMP_LOCK}%", limit),
    )
    lock_traces = store.fetchall(
        conn,
        "SELECT * FROM mutex_traces WHERE lock_name=? ORDER BY id DESC LIMIT ?",
        (F14_STAMP_LOCK, limit),
    )
    return {"journal": journal, "lock_traces": lock_traces}