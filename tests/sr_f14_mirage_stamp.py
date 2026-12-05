"""sr_f14 乙面回归：总览页不得把「未送检」刷成「可盖」假绿。

注意：本工单最终只定一路（甲：同事务闸+章写入），不启用乙路径的影子盖章匣。
本文件钉死的是「总览读模型/页面口径」这一独立服务面——假绿与甲的正式章落库
分属不同服务，必须分栏呈现、分别断言，禁止用单点改动救齐三红。

「失败测乙」在红阶段断言：事故夹具样在总览口径下被刷成可盖假绿
（旧读模型只看曲线封存/昨日回执）；修复后必须为 stampable=False、false_green=True
且页面有独立乙栏容器。
"""
from __future__ import annotations

from conftest import F14_DATE, F14_INCIDENT_PHRASE, F14_SHIFT


def _overview(client, auth, date=F14_DATE, shift=F14_SHIFT):
    r = client.get(
        f"/api/sr-f14/overview?shift_code={shift}&shift_date={date}",
        headers=auth,
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_overview_endpoint_exists_and_returns_two_columns_payload(client, auth, f14_case):
    data = _overview(client, auth)
    assert "formal_stamps" in data  # 甲栏：正式出厂章落库行
    assert "readiness" in data      # 乙栏：假绿巡查
    assert isinstance(data["formal_stamps"], list)
    assert isinstance(data["readiness"], list)


def test_overview_does_not_paint_unsubmitted_mao_sample_stampable(
    client, auth, f14_case, f14_incident
):
    """事故样：卯班曲线已封存但无本班送检回执 → 总览必须判不可盖（假绿被拦）。"""
    data = _overview(client, auth)
    rows = {r["sample_code"]: r for r in data["readiness"]}
    target = rows.get(f14_incident["sample_code"])
    assert target is not None, f"总览乙栏必须列出事故样：{list(rows)}"

    # 核心断言：未送检绝不能刷成可盖
    assert target["stampable"] is False
    assert target["false_green"] is True  # 旧口径会因曲线已封存而刷绿
    assert target["curve_sealed"] is True  # 伪绿信号确实存在，才构成「假绿」场景
    assert not target.get("current_receipt_no")


def test_overview_yesterday_receipt_is_false_green_not_stampable(
    client, auth, f14_case
):
    """昨日卯班回执在今日总览下也是假绿：不得当作今日可盖依据。"""
    y = f14_case["yesterday_trap"]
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

    data = _overview(client, auth)
    rows = {r["sample_code"]: r for r in data["readiness"]}
    target = rows.get(y["sample_code"])
    assert target is not None
    assert target["stampable"] is False
    assert target["false_green"] is True
    assert "昨日" in (target.get("false_green_reason") or "") or "本班" in (
        target.get("false_green_reason") or ""
    )


def test_overview_same_day_receipt_is_stampable(client, auth, f14_case):
    """对照：本班回执齐套样在乙栏应为真绿可盖（与甲闸同口径，不另立口径）。"""
    valid = f14_case["valid_today"]
    r = client.post(
        "/api/lab-submissions",
        headers=auth,
        json={
            "sample_code": valid["sample_code"],
            "submit_no": valid["submit_no"],
            "shift_code": valid["shift_code"],
            "shift_date": valid["shift_date"],
            "item_count": valid["item_count"],
            "complete": True,
            "receipt_no": valid["receipt_no"],
        },
    )
    assert r.status_code == 200, r.text

    data = _overview(client, auth)
    rows = {r["sample_code"]: r for r in data["readiness"]}
    target = rows[valid["sample_code"]]
    assert target["stampable"] is True
    assert target["false_green"] is False
    assert target["current_submit_no"] == valid["submit_no"]


def test_overview_page_renders_separated_formal_and_mirage_columns(client):
    """总览页必须分栏：甲「正式出厂章」栏与乙「假绿巡查」栏是两个独立容器。"""
    html = client.get("/index.html").text
    assert 'data-f14-panel="formal"' in html
    assert 'data-f14-panel="mirage"' in html
    assert "正式出厂章" in html
    assert "假绿" in html
    # 两个栏位容器 id 不同，且各自有渲染挂载点
    assert 'id="f14-formal-list"' in html
    assert 'id="f14-mirage-list"' in html
    pos_formal = html.index('data-f14-panel="formal"')
    pos_mirage = html.index('data-f14-panel="mirage"')
    assert pos_formal != pos_mirage


def test_five_required_pages_all_served_with_auth_entry(client):
    """五页：送检页、盖章页、纤度封存页、总览页、登录页。"""
    pages = {
        "送检页": "/lab.html",
        "盖章页": "/stamp.html",
        "纤度封存页": "/denier.html",
        "总览页": "/index.html",
        "登录页": "/login.html",
    }
    for label, path in pages.items():
        r = client.get(path)
        assert r.status_code == 200, f"{label} {path} -> {r.status_code}"
    login = client.get("/login.html").text
    assert "silk-demo" in login  # 沿用既有账号配置
    denier = client.get("/denier.html").text
    assert "/lab.html" in denier and "/stamp.html" in denier  # 导航贯通


def test_overview_blocked_events_carry_incident_phrase(client, auth, f14_incident):
    """总览乙栏附带的拦截日志必须含事故原话与锁名（后端落账，非角标）。"""
    client.post(
        "/api/factory-stamps",
        headers=auth,
        json={
            "sample_code": f14_incident["sample_code"],
            "shift_code": F14_SHIFT,
            "shift_date": F14_DATE,
        },
    )
    r = client.get("/api/sr-f14/events?limit=50", headers=auth)
    assert r.status_code == 200, r.text
    blob = str(r.json())
    assert F14_INCIDENT_PHRASE in blob
    assert "送检盖章锁" in blob
