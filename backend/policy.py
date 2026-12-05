"""缫丝业务不变量与口径。"""
from __future__ import annotations

from backend.silk_rules import HANDBOOK_EXTRA


class PolicyError(Exception):
    pass


# ===== silkreel-14：卯班纤度样送检 → 出厂合格章（主链路唯一口径） =====
F14_SCENARIO = "silkreel-14"
F14_INCIDENT_PHRASE = "未送检却盖出厂章"
F14_STAMP_LOCK = "送检盖章锁"
F14_MAO_SHIFT = "卯班"


def assert_batch_locked(batch: dict) -> None:
    if not batch.get("locked"):
        raise PolicyError("茧批分拣未锁定，禁止开煮茧场次")


def assert_cook_closed(session: dict) -> None:
    if not session.get("closed"):
        raise PolicyError("煮茧场次未收锅，禁止封存纤度曲线")


def assert_curve_sealed(curve: dict) -> None:
    if not curve.get("sealed"):
        raise PolicyError("纤度曲线未封存，禁止出具正式抱合检出证")


def assert_formal_cohesion(check: dict) -> None:
    if check.get("is_shadow") or not check.get("is_formal"):
        raise PolicyError("须绑定合格正式抱合检出证方可出库扣绞余长")
    if not check.get("qualified"):
        raise PolicyError("抱合检出未合格，禁止出库扣余")


def assert_same_shift_receipt(order: dict, *, shift_code: str, shift_date: str) -> None:
    """卯班只认本班送检回执：单据班次/班日必须与盖章上下文一致，禁抄昨日单。"""
    if order.get("shift_code") != shift_code or order.get("shift_date") != shift_date:
        raise PolicyError(
            f"出厂章禁抄昨日送检单：{shift_code}只认本班送检回执"
            f"（送检单 {order.get('submit_no')} 属 {order.get('shift_code')}/"
            f"{order.get('shift_date')}，当前盖章班次为 {shift_code}/{shift_date}）"
        )


def assert_submission_complete(order: dict) -> None:
    """送检齐套闸：有本班回执、齐套标志、状态已回执，三者齐备才许盖章。"""
    if not order.get("receipt_no") or not order.get("complete") or order.get("status") != "已回执":
        raise PolicyError(
            f"送检齐套闸未过：送检单 {order.get('submit_no')} 缺本班回执或未齐套，缺单禁盖"
        )


def assert_no_existing_stamp(conn, order_id: int) -> None:
    from backend import store

    row = store.fetchone(
        conn, "SELECT id, stamp_no FROM factory_stamps WHERE submit_order_id=?", (order_id,)
    )
    if row:
        raise PolicyError(f"送检单已盖出厂合格章（章号 {row['stamp_no']}），禁止重复盖章")


def handbook_blocks() -> list[dict]:
    base = [
        {
            "title": "茧批锁定",
            "body": "分拣称重后核对笼数与上茧率，锁定后禁止改批。未锁批次煮茧入口拒写。",
        },
        {
            "title": "煮茧收锅",
            "body": "槽温空桩未接通时不得用缓存温度顶替。收锅后才能正式封存纤度曲线。",
        },
        {
            "title": "纤度封存",
            "body": "外置纤度仪未联机不得自动写入曲线点。正式抱合检须绑定已封存曲线。",
        },
        {
            "title": "丝绞发运",
            "body": "出库扣绞余长必须持合格正式抱合证，影子检不得顶替。",
        },
    ]
    return base + list(HANDBOOK_EXTRA)


DOMAIN_BLURB = """
缫丝煮茧纤度封存与丝绞发运台，记录茧批分拣锁定、煮茧场次、纤度曲线封存、
筒管落丝、抱合切断检、丝绞入库与出库扣绞余长。强调封存戳与正式检的账实一致。
""".strip()