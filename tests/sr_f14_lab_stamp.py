"""sr_f14 甲路径：纤度样未送检禁盖出厂合格章。

口径（只定一路：甲）——送检齐套闸与正式出厂章写入进入同一数据库事务，
闸败则回滚，正式区 factory_stamps 保持无新行；争用面占锁「送检盖章锁」。

本文件是「失败测甲」：先用夹具「未送检却盖出厂章」复现事故，
断言未送检时系统不得新增正式出厂章行（红阶段这些断言先失败）。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import (
    F14_INCIDENT_PHRASE,
    F14_LOCK_NAME,
    F14_SHIFT,
    F14_DATE,
    f14_count_formal_stamps,
    f14_create_today_order,
    f14_table_exists,
)

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 0. 夹具本身必须存在且就是「未送检却盖出厂章」
# ---------------------------------------------------------------------------
def test_incident_fixture_named_unsubmitted_stamp(f14_case):
    assert f14_case["scenario_id"] == "silkreel-14"
    assert f14_case["scenario_name"] == F14_INCIDENT_PHRASE
    assert f14_case["lock_name"] == F14_LOCK_NAME
    inc = f14_case["incident_sample"]
    assert f14_case["shift_code"] == F14_SHIFT
    assert f14_case["shift_date"] == F14_DATE
    assert inc["curve_sealed"] is True
    assert inc["submission_orders"] == []  # 事故核心：无送检单


def test_incident_fixture_file_is_json_and_loadable():
    p = ROOT / "fixtures" / "sr_f14_incident.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["scenario_name"] == "未送检却盖出厂章"


# ---------------------------------------------------------------------------
# 1. 事故复现：夹具样（已封存、未送检）盖出厂章必须被拒，且正式区零新行
# ---------------------------------------------------------------------------
def test_reproduce_incident_unsubmitted_stamp_rejected_and_no_formal_row(
    client, auth, f14_case, f14_incident, f14_conn
):
    before = f14_count_formal_stamps(f14_conn)

    r = client.post(
        "/api/factory-stamps",
        headers=auth,
        json={
            "sample_code": f14_incident["sample_code"],
            "shift_code": F14_SHIFT,
            "shift_date": F14_DATE,
        },
    )

    # 事故态必须被策略闸拦下（400 业务拒绝），而不是 200 假盖章
    assert r.status_code == 400, r.text
    detail = r.json()["detail"]
    assert "未送检" in detail, detail
    assert "出厂" in detail or "盖章" in detail

    # 落库边界可断言：正式出厂章区没有任何新行
    after = f14_count_formal_stamps(f14_conn)
    assert after == before == 0, (before, after)


def test_blocked_attempt_must_be_journaled_with_exact_incident_phrase(
    client, auth, f14_incident, f14_conn
):
    r = client.post(
        "/api/factory-stamps",
        headers=auth,
        json={
            "sample_code": f14_incident["sample_code"],
            "shift_code": F14_SHIFT,
            "shift_date": F14_DATE,
        },
    )
    assert r.status_code == 400, r.text

    rows = f14_conn.execute(
        "SELECT actor, verb, subject, payload FROM event_journal "
        "WHERE subject LIKE ? OR payload LIKE ? OR verb LIKE ? "
        "ORDER BY id DESC",
        (f"%{F14_INCIDENT_PHRASE}%", f"%{F14_INCIDENT_PHRASE}%", "%sr_f14%"),
    ).fetchall()
    blob = json.dumps([dict(r) for r in rows], ensure_ascii=False)
    assert F14_INCIDENT_PHRASE in blob, "当班日志必须另抄事故原话，不能只改角标"
    assert F14_LOCK_NAME in blob, "日志必须记录争用锁「送检盖章锁」"


# ---------------------------------------------------------------------------
# 2. 缺单禁盖：不存在的送检单号 / 既无单也无样
# ---------------------------------------------------------------------------
def test_missing_submit_no_stamp_forbidden(client, auth, f14_conn):
    r = client.post(
        "/api/factory-stamps",
        headers=auth,
        json={
            "submit_no": "SJ-卯班-20261204-NOT-EXIST",
            "shift_code": F14_SHIFT,
            "shift_date": F14_DATE,
        },
    )
    assert r.status_code in (400, 404), r.text
    assert f14_count_formal_stamps(f14_conn) == 0


def test_stamp_requires_authorization(client):
    r = client.post(
        "/api/factory-stamps",
        json={"sample_code": "XD-NO-AUTH", "shift_code": F14_SHIFT, "shift_date": F14_DATE},
    )
    assert r.status_code == 401


# ---------------------------------------------------------------------------
# 3. 卯班只认本班回执：禁抄昨日送检单
# ---------------------------------------------------------------------------
def test_mao_shift_rejects_yesterday_receipt(client, auth, f14_case, f14_conn):
    y = f14_case["yesterday_trap"]
    # 昨日卯班回执齐套单
    r = client.post(
        "/api/lab-submissions",
        headers=auth,
        json={
            "sample_code": y["sample_code"],
            "submit_no": y["submit_no"],
            "shift_code": y["shift_code"],
            "shift_date": y["shift_date"],
            "item_count": y["item_count"],
            "complete": True,
            "receipt_no": y["receipt_no"],
        },
    )
    assert r.status_code == 200, r.text

    # 今日卯班盖章时若抄昨日单（显式 submit_no 或按样号查本班），必须拒
    r_by_sample = client.post(
        "/api/factory-stamps",
        headers=auth,
        json={
            "sample_code": y["sample_code"],
            "shift_code": F14_SHIFT,
            "shift_date": F14_DATE,
        },
    )
    assert r_by_sample.status_code == 400, r_by_sample.text
    assert ("昨日" in r_by_sample.json()["detail"]) or ("本班" in r_by_sample.json()["detail"])

    r_by_no = client.post(
        "/api/factory-stamps",
        headers=auth,
        json={
            "submit_no": y["submit_no"],
            "shift_code": F14_SHIFT,
            "shift_date": F14_DATE,
        },
    )
    assert r_by_no.status_code == 400, r_by_no.text
    assert "昨日" in r_by_no.json()["detail"] or "本班" in r_by_no.json()["detail"]

    assert f14_count_formal_stamps(f14_conn) == 0


def test_mao_shift_accepts_same_day_receipt_and_writes_formal_row_in_window(
    client, auth, f14_case, f14_conn
):
    order = f14_create_today_order(client, auth, f14_case)
    order_id = order["id"]

    r = client.post(
        "/api/factory-stamps",
        headers=auth,
        json={
            "submission_id": order_id,
            "shift_code": F14_SHIFT,
            "shift_date": F14_DATE,
        },
    )
    assert r.status_code == 200, r.text
    stamp = r.json()

    # 出厂章主键与送检单号同窗（同一事务落库、互相指向）
    assert isinstance(stamp["id"], int) and stamp["id"] > 0
    assert stamp["submit_order_id"] == order_id
    assert stamp["submit_no"] == f14_case["valid_today"]["submit_no"]
    assert stamp["receipt_no"] == f14_case["valid_today"]["receipt_no"]
    assert stamp["lock_name"] == F14_LOCK_NAME
    assert stamp["lock_generation"] >= 1
    assert stamp["seal_text"] == "出厂合格章"

    rows = f14_conn.execute(
        "SELECT id, stamp_no, submit_order_id, submit_no, receipt_no, lock_name "
        "FROM factory_stamps WHERE submit_order_id=?",
        (order_id,),
    ).fetchall()
    assert len(rows) == 1
    assert rows[0]["id"] == stamp["id"]
    assert rows[0]["submit_no"] == order["submit_no"]


# ---------------------------------------------------------------------------
# 4. 甲路径事务边界：闸败零新行；事务中后段失败整体回滚，正式区无残行
# ---------------------------------------------------------------------------
def test_gate_failure_leaves_no_formal_row(client, auth, f14_case, f14_conn):
    # 登记一张已送检但无回执、不齐套的单
    r = client.post(
        "/api/lab-submissions",
        headers=auth,
        json={
            "sample_code": "XD-MAO-20261204-INCOMPLETE",
            "submit_no": "SJ-卯班-20261204-INC",
            "shift_code": F14_SHIFT,
            "shift_date": F14_DATE,
            "item_count": 5,
            "complete": False,
            "receipt_no": "",
        },
    )
    assert r.status_code == 200, r.text
    order_id = r.json()["id"]

    r = client.post(
        "/api/factory-stamps",
        headers=auth,
        json={"submission_id": order_id, "shift_code": F14_SHIFT, "shift_date": F14_DATE},
    )
    assert r.status_code == 400, r.text
    assert f14_count_formal_stamps(f14_conn, submit_order_id=order_id) == 0


def test_transaction_rollback_on_mid_write_failure(
    client, auth, f14_case, f14_conn, monkeypatch
):
    """策略闸已过、章行待写时若同事务日志写入失败，整笔回滚，正式区无新行。"""
    from backend import factory_stamp_flow, store

    order = f14_create_today_order(client, auth, f14_case, sample_code="XD-MAO-20261204-RB")
    # 该样号的自动单号/回执与 helper 规则一致即可
    order_id = order["id"]

    def _boom(*_args, **_kwargs):
        raise RuntimeError("injected journal failure for transaction boundary")

    monkeypatch.setattr(store, "write_journal", _boom)
    # factory_stamp_flow 以 `from backend import ... store` 引用同一模块对象
    monkeypatch.setattr(factory_stamp_flow.store, "write_journal", _boom)

    with pytest.raises(RuntimeError, match="injected journal failure"):
        factory_stamp_flow.stamp_factory(
            f14_conn,
            submission_id=order_id,
            shift_code=F14_SHIFT,
            shift_date=F14_DATE,
            actor="reeler",
        )

    assert f14_count_formal_stamps(f14_conn, submit_order_id=order_id) == 0


def test_duplicate_stamp_same_order_rejected_and_single_row(
    client, auth, f14_case, f14_conn
):
    order = f14_create_today_order(client, auth, f14_case, sample_code="XD-MAO-20261204-DUP")
    payload = {"submission_id": order["id"], "shift_code": F14_SHIFT, "shift_date": F14_DATE}
    first = client.post("/api/factory-stamps", headers=auth, json=payload)
    assert first.status_code == 200, first.text
    second = client.post("/api/factory-stamps", headers=auth, json=payload)
    assert second.status_code in (400, 409), second.text
    assert f14_count_formal_stamps(f14_conn, submit_order_id=order["id"]) == 1


# ---------------------------------------------------------------------------
# 5. 盖章页与送检页可达（五页之两页），且甲栏容器存在
# ---------------------------------------------------------------------------
def test_stamp_and_lab_pages_served(client):
    for page in ("/stamp.html", "/lab.html", "/denier.html", "/index.html", "/login.html"):
        r = client.get(page)
        assert r.status_code == 200, page
    stamp_html = client.get("/stamp.html").text
    assert "送检盖章锁" in stamp_html
    assert 'data-f14-panel="formal"' in stamp_html or "正式出厂章" in stamp_html
    lab_html = client.get("/lab.html").text
    assert "送检" in lab_html and "卯班" in lab_html


def test_factory_stamps_list_endpoint_matches_db(client, auth, f14_case, f14_conn):
    order = f14_create_today_order(client, auth, f14_case, sample_code="XD-MAO-20261204-LIST")
    r = client.post(
        "/api/factory-stamps",
        headers=auth,
        json={"submission_id": order["id"], "shift_code": F14_SHIFT, "shift_date": F14_DATE},
    )
    assert r.status_code == 200, r.text
    listing = client.get(
        f"/api/factory-stamps?shift_code={F14_SHIFT}&shift_date={F14_DATE}", headers=auth
    )
    assert listing.status_code == 200, listing.text
    items = listing.json()
    assert any(s["submit_order_id"] == order["id"] for s in items)
    assert f14_table_exists(f14_conn, "factory_stamps")
