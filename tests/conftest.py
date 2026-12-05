"""测试：独立临时库。"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]

# ---- silkreel-14 卯班送检盖章工单常量（口径唯一，禁止两路混用） ----
F14_SCENARIO_FILE = ROOT / "fixtures" / "sr_f14_incident.json"
F14_LOCK_NAME = "送检盖章锁"
F14_INCIDENT_PHRASE = "未送检却盖出厂章"
F14_SHIFT = "卯班"
F14_DATE = "2026-12-04"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "test_silkreel.db"
    monkeypatch.setenv("SILKREEL_DB", str(db_path))
    import app as app_mod
    import backend.identity as identity

    app_mod._CONN = None
    identity._TOKENS.clear()
    with TestClient(app_mod.app) as c:
        yield c
    app_mod._CONN = None
    identity._TOKENS.clear()


@pytest.fixture()
def auth(client):
    r = client.post("/api/login", json={"login_name": "reeler", "password": "silk-demo"})
    assert r.status_code == 200, r.text
    token = r.json()["token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def viewer_auth(client):
    r = client.post("/api/login", json={"login_name": "viewer", "password": "silk-demo"})
    assert r.status_code == 200, r.text
    token = r.json()["token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def f14_case() -> dict:
    """夹具「未送检却盖出厂章」：加载 fixtures/sr_f14_incident.json。"""
    return json.loads(F14_SCENARIO_FILE.read_text(encoding="utf-8"))


@pytest.fixture()
def f14_conn(client):
    """直连同一临时库的独立连接，用于落库边界断言与并发争用。"""
    from backend import store

    conn = store.open_db(store.resolve_db())
    try:
        yield conn
    finally:
        conn.close()


def f14_table_exists(conn, name: str) -> bool:
    return bool(
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()
    )


@pytest.fixture()
def f14_incident(client, auth, f14_conn, f14_case):
    """
    事故夹具「未送检却盖出厂章」。

    播种卯班 2026-12-04 的纤度样 XD-MAO-20261204-14：
    煮茧已收锅、纤度曲线已封存（伪绿信号齐备），但没有任何本班送检单/回执。
    另在新台账表登记该样（表未建的红阶段跳过该步，不影响事故复现）。
    """
    inc = f14_case["incident_sample"]
    now = "2026-12-04T06:30:00+08:00"
    cur = f14_conn.execute(
        """INSERT INTO cook_sessions(
             session_code, batch_id, bath_lane, status, closed, closed_at,
             target_cycles, operator, note, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (
            "煮-卯14-事故",
            2,  # 种子库中已锁定的茧批 茧-春-02
            inc["spindle_lane"],
            "已收锅",
            1,
            now,
            3,
            "reeler",
            "sr_f14 事故夹具：未送检却盖出厂章",
            now,
        ),
    )
    session_id = cur.lastrowid
    cur = f14_conn.execute(
        """INSERT INTO denier_curves(
             curve_code, session_id, spindle_lane, avg_denier, cv_pct,
             sealed, seal_token, sealed_at, is_shadow, status, operator, created_at)
           VALUES (?,?,?,?,?,1,?,?,0,?,?,?)""",
        (
            inc["curve_code"],
            session_id,
            inc["spindle_lane"],
            inc["avg_denier"],
            inc["cv_pct"],
            "seed-f14-seal-token",
            now,
            "已封存·合格",
            "reeler",
            now,
        ),
    )
    curve_id = cur.lastrowid
    f14_conn.commit()
    if f14_table_exists(f14_conn, "lab_samples"):
        f14_conn.execute(
            """INSERT INTO lab_samples(
                 sample_code, shift_code, shift_date, curve_id, denier_avg,
                 grade, state, note, created_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                inc["sample_code"],
                f14_case["shift_code"],
                f14_case["shift_date"],
                curve_id,
                inc["avg_denier"],
                "合格",
                "待送检",
                inc["note"],
                now,
            ),
        )
        f14_conn.commit()
    return {
        "sample_code": inc["sample_code"],
        "curve_code": inc["curve_code"],
        "curve_id": curve_id,
        "session_id": session_id,
        "shift_code": f14_case["shift_code"],
        "shift_date": f14_case["shift_date"],
    }


def f14_create_today_order(client, auth, case: dict, *, sample_code: str | None = None) -> dict:
    """通过送检服务 API 造一张本班已回执齐套送检单（合规路径）。"""
    valid = case["valid_today"]
    r = client.post(
        "/api/lab-submissions",
        headers=auth,
        json={
            "sample_code": sample_code or valid["sample_code"],
            "submit_no": valid["submit_no"] if sample_code is None else f"SJ-卯班-20261204-{sample_code[-2:]}",
            "shift_code": case["shift_code"],
            "shift_date": case["shift_date"],
            "item_count": valid["item_count"],
            "complete": True,
            "receipt_no": valid["receipt_no"] if sample_code is None else f"HS-卯-20261204-{sample_code[-2:]}",
        },
    )
    assert r.status_code == 200, r.text
    return r.json()


def f14_count_formal_stamps(conn, *, submit_order_id: int | None = None) -> int:
    if not f14_table_exists(conn, "factory_stamps"):
        return 0
    if submit_order_id is None:
        return int(conn.execute("SELECT COUNT(*) FROM factory_stamps").fetchone()[0])
    return int(
        conn.execute(
            "SELECT COUNT(*) FROM factory_stamps WHERE submit_order_id=?",
            (submit_order_id,),
        ).fetchone()[0]
    )
