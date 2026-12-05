"""sr_f14 争用面：锁「送检盖章锁」。

争用失败测断言：并发双请求/双连接争用同一把锁时，「双成」（两边都拿到锁、
都写正式章）必须被钉死为红——即恰好一方胜出，另一方 409 落败并留 lost 痕迹，
正式区同一送检单至多一行出厂章。

外部并发双请求脚本：race_sr_f14_stamp.py（对在跑的 uvicorn 发双请求）。
"""
from __future__ import annotations

import asyncio
import threading

import httpx
import pytest
from fastapi import HTTPException

from conftest import F14_DATE, F14_LOCK_NAME, F14_SHIFT, f14_count_formal_stamps


# ---------------------------------------------------------------------------
# 1. 锁服务原子性：两条独立连接 + 屏障同时抢「送检盖章锁」，不得双成
# ---------------------------------------------------------------------------
def test_stamp_lock_double_acquire_must_not_both_win(client, f14_conn):
    from backend import mutex, store

    results: dict[int, tuple[str, object]] = {}
    barrier = threading.Barrier(2)
    conns = [store.open_db(store.resolve_db()), store.open_db(store.resolve_db())]

    def worker(idx: int, conn) -> None:
        barrier.wait()
        try:
            info = mutex.acquire_stamp_lock(conn, f"race-worker-{idx}")
            results[idx] = ("won", info)
        except HTTPException as exc:
            results[idx] = ("lost", exc.status_code)
        except Exception as exc:  # noqa: BLE001 - 红阶段任何缺失都要暴露
            results[idx] = ("error", repr(exc))

    threads = [threading.Thread(target=worker, args=(i, c)) for i, c in enumerate(conns)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)

    outcomes = [results.get(i, ("missing",))[0] for i in range(2)]
    # 断言「双成须红」：不允许两边都 won
    assert outcomes.count("won") == 1, f"送检盖章锁出现双成：{results}"
    assert "lost" in outcomes or outcomes.count("error") == 0, outcomes

    # 落败方必须是 409
    lost = [v for v in results.values() if v[0] == "lost"]
    assert lost and lost[0][1] == 409, results

    traces = f14_conn.execute(
        "SELECT outcome, COUNT(*) AS c FROM mutex_traces "
        "WHERE lock_name=? GROUP BY outcome",
        (F14_LOCK_NAME,),
    ).fetchall()
    trace_map = {r["outcome"]: r["c"] for r in traces}
    assert trace_map.get("won", 0) == 1
    assert trace_map.get("lost", 0) >= 1

    holder = f14_conn.execute(
        "SELECT lock_name, holder, generation FROM mutex_holders WHERE lock_name=?",
        (F14_LOCK_NAME,),
    ).fetchone()
    assert holder is not None and holder["lock_name"] == F14_LOCK_NAME
    winner = [v[1] for v in results.values() if v[0] == "won"][0]
    assert holder["holder"] == winner["holder"]

    for c in conns:
        c.close()


# ---------------------------------------------------------------------------
# 2. 端到端并发双请求：同一合规送检单同时盖章，恰一次 200、正式行仅一条
# ---------------------------------------------------------------------------
def test_concurrent_dual_stamp_requests_single_success(client, auth, f14_case, f14_conn):
    from conftest import f14_create_today_order

    order = f14_create_today_order(client, auth, f14_case, sample_code="XD-MAO-20261204-RACE")

    import app as app_mod

    async def dual_requests() -> list[httpx.Response]:
        transport = httpx.ASGITransport(app=app_mod.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://sr-f14") as ac:

            async def fire() -> httpx.Response:
                return await ac.post(
                    "/api/factory-stamps",
                    headers=auth,
                    json={
                        "submission_id": order["id"],
                        "shift_code": F14_SHIFT,
                        "shift_date": F14_DATE,
                    },
                )

            return await asyncio.gather(fire(), fire())

    responses = asyncio.run(dual_requests())
    statuses = [r.status_code for r in responses]

    # 双成必须红：恰好一个成功
    assert statuses.count(200) == 1, f"并发盖章双成/异常：{statuses} -> {[r.text for r in responses]}"
    for r in responses:
        if r.status_code != 200:
            assert r.status_code in (400, 409), r.text
            detail = r.json().get("detail", "")
            assert ("送检盖章锁" in detail) or ("重复盖章" in detail) or ("占用" in detail), detail

    # 落库边界：同一送检单在正式区只有一条出厂章
    assert f14_count_formal_stamps(f14_conn, submit_order_id=order["id"]) == 1

    traces = f14_conn.execute(
        "SELECT outcome, COUNT(*) AS c FROM mutex_traces WHERE lock_name=? GROUP BY outcome",
        (F14_LOCK_NAME,),
    ).fetchall()
    trace_map = {r["outcome"]: r["c"] for r in traces}
    assert trace_map.get("won", 0) >= 1


# ---------------------------------------------------------------------------
# 3. 外部双请求脚本必须就位（供 race_sr_f14_stamp 实跑）
# ---------------------------------------------------------------------------
def test_race_script_deliverable_present():
    root = __import__("pathlib").Path(__file__).resolve().parents[1]
    assert (root / "race_sr_f14_stamp.py").is_file()
    script = (root / "race_sr_f14_stamp.py").read_text(encoding="utf-8")
    assert "送检盖章锁" in script
    assert "concurrent" in script.lower() or "ThreadPool" in script or "threading" in script


# ---------------------------------------------------------------------------
# 4. 只读账号不得参与盖章写争用
# ---------------------------------------------------------------------------
def test_viewer_cannot_stamp(client, viewer_auth, f14_case):
    r = client.post(
        "/api/factory-stamps",
        headers=viewer_auth,
        json={"sample_code": "XD-VIEWER", "shift_code": F14_SHIFT, "shift_date": F14_DATE},
    )
    assert r.status_code == 403
