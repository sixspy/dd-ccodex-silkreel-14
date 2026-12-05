#!/usr/bin/env python3
"""race_sr_f14_stamp · silkreel-14 送检盖章锁并发双请求演练脚本。

用法（先起服务，例如）：
    SILKREEL_DB=/tmp/sr14_race.db \
      /home/node/venv-sr14/bin/python -m uvicorn app:app --host 127.0.0.1 --port 13340
    python3 race_sr_f14_stamp.py

脚本流程：
  1. 沿用既有鉴权配置登录（reeler / silk-demo，Bearer 令牌）；
  2. 先用夹具口径复现「未送检却盖出厂章」：对一个无本班回执的样号盖章，必须被拒；
  3. 造一张本班（卯班）已回执齐套送检单；
  4. 对同一送检单同时发出两个盖章请求（屏障对齐），断言「双成必红」：
     恰好一个 200，另一个 409（锁落败）或 400（重复章），正式区仅一行；
  5. 拉取正式章列表与「送检盖章锁」痕迹核验。

退出码：0 = 锁争用正确（无双成、无多余正式行）；1 = 事故未拦住或双成。
仅使用 Python 标准库。
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

LOCK_NAME = "送检盖章锁"
INCIDENT_PHRASE = "未送检却盖出厂章"


def cst_today() -> str:
    return datetime.now(timezone(timedelta(hours=8))).date().isoformat()


class Client:
    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.token: str | None = None

    def call(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict | str]:
        # 查询串含中文（班次）时必须 percent-encode，urllib 才不会按 ascii 报错
        if "?" in path:
            base, query = path.split("?", 1)
            path = base + "?" + urllib.parse.quote(query, safe="=&")
        url = self.base_url + path
        data = None
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = resp.read().decode("utf-8")
                try:
                    return resp.status, json.loads(raw)
                except json.JSONDecodeError:
                    return resp.status, raw
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", errors="replace")
            try:
                return e.code, json.loads(raw)
            except json.JSONDecodeError:
                return e.code, raw


def detail_of(resp: tuple[int, dict | str]) -> str:
    _, payload = resp
    if isinstance(payload, dict):
        return str(payload.get("detail") or payload)
    return str(payload)


def main() -> int:
    ap = argparse.ArgumentParser(description="silkreel-14 送检盖章锁并发双请求")
    ap.add_argument("--base-url", default=os.environ.get("SR_F14_BASE_URL", "http://127.0.0.1:13340"))
    ap.add_argument("--user", default=os.environ.get("SR_F14_USER", "reeler"))
    ap.add_argument("--password", default=os.environ.get("SR_F14_PASSWORD", "silk-demo"))
    ap.add_argument("--shift", default="卯班")
    ap.add_argument("--shift-date", default=cst_today())
    args = ap.parse_args()

    cli = Client(args.base_url)
    stamp = secrets.token_hex(3)
    print(f"== race_sr_f14_stamp  target={args.base_url}  shift={args.shift}/{args.shift_date}")
    print(f"   锁名钉死：{LOCK_NAME}；事故口径：{INCIDENT_PHRASE}")

    status, login = cli.call("POST", "/api/login", {"login_name": args.user, "password": args.password})
    if status != 200 or not isinstance(login, dict) or not login.get("token"):
        print(f"[FATAL] 登录失败 {status}: {detail_of((status, login))}")
        return 2
    cli.token = login["token"]
    print(f"[1] 登录成功：{login['user']['login_name']}（{login['user']['role_code']}）")

    # ---- 2. 事故复现：未送检样必须被拒，且不落正式章 ----
    incident_code = f"XD-RACE-INC-{stamp}"
    s_inc, r_inc = cli.call(
        "POST",
        "/api/factory-stamps",
        {"sample_code": incident_code, "shift_code": args.shift, "shift_date": args.shift_date},
    )
    print(f"[2] 事故复现 未送检样 {incident_code} -> HTTP {s_inc}：{detail_of((s_inc, r_inc))}")
    incident_blocked = s_inc == 400 and "未送检" in detail_of((s_inc, r_inc))
    if not incident_blocked:
        print("    [RED] 未送检却被放行！事故未复现拦截，终止争用演练。")
        return 1

    # ---- 3. 造本班合规送检单（已回执齐套） ----
    sample_code = f"XD-RACE-OK-{stamp}"
    submit_no = f"SJ-{args.shift}-{args.shift_date.replace('-', '')}-R{stamp}"
    receipt_no = f"HS-{args.shift[0]}-{args.shift_date.replace('-', '')}-R{stamp}"
    s_sub, r_sub = cli.call(
        "POST",
        "/api/lab-submissions",
        {
            "sample_code": sample_code,
            "submit_no": submit_no,
            "shift_code": args.shift,
            "shift_date": args.shift_date,
            "item_count": 3,
            "complete": True,
            "receipt_no": receipt_no,
        },
    )
    if s_sub != 200:
        print(f"[FATAL] 造送检单失败 {s_sub}: {detail_of((s_sub, r_sub))}")
        return 2
    order_id = r_sub["id"] if isinstance(r_sub, dict) else None
    print(f"[3] 本班回执齐套单：{submit_no} id={order_id} receipt={receipt_no}")

    # ---- 4. 并发双请求（屏障对齐） ----
    barrier = threading.Barrier(2)

    def fire(idx: int) -> tuple[int, str]:
        barrier.wait()
        st, body = cli.call(
            "POST",
            "/api/factory-stamps",
            {"submission_id": order_id, "shift_code": args.shift, "shift_date": args.shift_date},
        )
        return idx, st, detail_of((st, body))  # type: ignore[return-value]

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(fire, (0, 1)))

    success = [r for r in results if r[1] == 200]
    rejected = [r for r in results if r[1] != 200]
    for idx, st, msg in results:
        print(f"[4] 并发请求#{idx} -> HTTP {st}：{msg[:160]}")

    # ---- 5. 落库与锁痕迹核验 ----
    s_list, stamps = cli.call(
        "GET",
        f"/api/factory-stamps?shift_code={args.shift}&shift_date={args.shift_date}",
    )
    rows = stamps if isinstance(stamps, list) else []
    mine = [r for r in rows if r.get("submit_no") == submit_no]
    print(f"[5] 正式区中送检单 {submit_no} 的出厂章行数 = {len(mine)}")
    for r in mine:
        print(f"    章主键 id={r.get('id')} stamp_no={r.get('stamp_no')} "
              f"lock={r.get('lock_name')} gen={r.get('lock_generation')} actor={r.get('actor')}")

    s_lock, lock = cli.call("GET", "/api/sr-f14/lock")
    traces = lock.get("traces", []) if isinstance(lock, dict) else []
    won = [t for t in traces if t.get("outcome") == "won"]
    lost = [t for t in traces if t.get("outcome") == "lost"]
    print(f"[6] 锁痕迹（最近）：won={len(won)} lost={len(lost)}；"
          f"当前持锁={ (lock or {}).get('holder') if isinstance(lock, dict) else None }")
    for t in traces[:6]:
        print(f"    trace {t.get('lock_name')} {t.get('actor')} -> {t.get('outcome')} @ {t.get('created_at')}")

    double_success = len(success) != 1
    double_row = len(mine) != 1
    ok = incident_blocked and not double_success and not double_row
    if ok:
        print("\n[GREEN] 送检盖章锁争用正确：事故样被拦；双请求恰一成一败；正式区仅一行章。")
        return 0
    print("\n[RED] 争用面失守："
          f"success_count={len(success)} formal_rows={len(mine)} incident_blocked={incident_blocked}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
