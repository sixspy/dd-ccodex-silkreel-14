/* silkreel 前端：丝绸米白 + 胭脂粉步骤条 */
(function () {
  const TOKEN_KEY = "silkreel_token";
  const USER_KEY = "silkreel_user";

  function token() {
    return localStorage.getItem(TOKEN_KEY) || "";
  }

  function authHeaders() {
    const t = token();
    return t ? { Authorization: "Bearer " + t } : {};
  }

  function saveSession(data) {
    localStorage.setItem(TOKEN_KEY, data.token);
    localStorage.setItem(USER_KEY, JSON.stringify(data.user || {}));
  }

  function clearSession() {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(USER_KEY);
    window.location.href = "/login.html";
  }

  function requireAuth() {
    if (!token()) {
      window.location.href = "/login.html";
      return false;
    }
    return true;
  }

  async function api(path, options) {
    const opts = Object.assign({ headers: {} }, options || {});
    opts.headers = Object.assign({}, authHeaders(), opts.headers || {});
    if (opts.body && typeof opts.body === "object" && !(opts.body instanceof FormData)) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.body);
    }
    const res = await fetch(path, opts);
    const text = await res.text();
    let data;
    try {
      data = text ? JSON.parse(text) : null;
    } catch (e) {
      data = { detail: text || res.statusText };
    }
    if (!res.ok) {
      const msg = (data && data.detail) || res.statusText;
      throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
    }
    return data;
  }

  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach((k) => {
        if (k === "className") node.className = attrs[k];
        else if (k === "text") node.textContent = attrs[k];
        else if (k.startsWith("on") && typeof attrs[k] === "function") {
          node.addEventListener(k.slice(2).toLowerCase(), attrs[k]);
        } else node.setAttribute(k, attrs[k]);
      });
    }
    (children || []).forEach((c) => {
      if (typeof c === "string") node.appendChild(document.createTextNode(c));
      else if (c) node.appendChild(c);
    });
    return node;
  }

  function flash(container, message, kind) {
    if (!container) return;
    container.innerHTML = "";
    container.appendChild(el("div", { className: "flash " + (kind || "err"), text: message }));
  }

  function renderTable(columns, rows) {
    const table = el("table", { className: "data" });
    const thead = el("thead");
    const hr = el("tr");
    columns.forEach((c) => hr.appendChild(el("th", { text: c.label })));
    thead.appendChild(hr);
    table.appendChild(thead);
    const tbody = el("tbody");
    rows.forEach((row) => {
      const tr = el("tr");
      columns.forEach((c) => {
        const val = typeof c.render === "function" ? c.render(row) : row[c.key];
        tr.appendChild(el("td", { text: val == null ? "" : String(val) }));
      });
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    return table;
  }

  function paintUserBar() {
    const bar = document.getElementById("userbar");
    if (!bar) return;
    let user = {};
    try {
      user = JSON.parse(localStorage.getItem(USER_KEY) || "{}");
    } catch (e) {
      user = {};
    }
    bar.textContent = user.display ? user.display + "（" + user.role_code + "）" : "";
    const logout = document.getElementById("logout-btn");
    if (logout) logout.addEventListener("click", clearSession);
  }

  function paintStepbar(steps, counts) {
    const host = document.getElementById("stepbar");
    if (!host || !steps) return;
    host.innerHTML = "";
    steps.forEach((s, i) => {
      const cnt = counts && counts[i] != null ? counts[i] : 0;
      const done = cnt > 0;
      host.appendChild(
        el("div", { className: "step" + (done ? " done" : "") }, [
          el("strong", { text: s.label }),
          el("span", { text: s.hint + " · " + cnt }),
        ])
      );
    });
  }

  async function loadMetaStepbar() {
    try {
      const meta = await api("/api/meta");
      const dash = await api("/api/dashboard");
      const counts = (dash.pipeline || []).map((p) => p.count);
      paintStepbar(meta.process_steps, counts);
    } catch (e) {
      /* 首页可忽略 */
    }
  }

  async function loginPage() {
    const form = document.getElementById("login-form");
    const err = document.getElementById("login-err");
    if (!form) return;
    form.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fd = new FormData(form);
      try {
        const data = await api("/api/login", {
          method: "POST",
          body: {
            login_name: fd.get("login_name"),
            password: fd.get("password"),
          },
        });
        saveSession(data);
        window.location.href = "/index.html";
      } catch (e) {
        flash(err, e.message, "err");
      }
    });
  }

  async function dashboardPage() {
    if (!requireAuth()) return;
    paintUserBar();
    const err = document.getElementById("dash-err");
    const kpi = document.getElementById("kpi-grid");
    const pipe = document.getElementById("pipeline-list");
    try {
      const data = await api("/api/dashboard");
      const meta = await api("/api/meta");
      paintStepbar(
        meta.process_steps,
        (data.pipeline || []).map((p) => p.count)
      );
      if (kpi) {
        kpi.innerHTML = "";
        const items = [
          ["锁定茧批", data.cocoon.locked],
          ["在煮场次", data.cook.open],
          ["封存曲线", data.denier.sealed],
          ["落丝筒管", data.bobbin.count],
          ["正式合格检", data.cohesion.formal_ok],
          ["在库丝绞", data.skein.in_stock],
        ];
        items.forEach(([label, num]) => {
          kpi.appendChild(
            el("div", { className: "kpi" }, [
              el("div", { className: "num", text: String(num) }),
              el("div", { className: "muted", text: label }),
            ])
          );
        });
      }
      if (pipe) {
        pipe.innerHTML = "";
        (data.pipeline || []).forEach((p) => {
          pipe.appendChild(
            el("div", { className: "card" }, [
              el("h3", { text: p.label + " · " + p.count }),
              el("p", { className: "muted", text: p.hint }),
            ])
          );
        });
      }
      // silkreel-14 甲乙双栏：正式章落库边界 + 总览假绿巡查
      loadF14Overview().catch(() => {});
    } catch (e) {
      flash(err, e.message, "err");
    }
  }

  async function cocoonPage() {
    if (!requireAuth()) return;
    paintUserBar();
    loadMetaStepbar();
    const list = document.getElementById("batch-list");
    const err = document.getElementById("page-err");
    const form = document.getElementById("batch-form");
    async function reload() {
      try {
        const rows = await api("/api/batches");
        if (list) {
          list.innerHTML = "";
          list.appendChild(
            renderTable(
              [
                { key: "batch_code", label: "批号" },
                { key: "sort_grade", label: "分级" },
                { key: "net_kg", label: "净重kg" },
                {
                  key: "locked",
                  label: "锁定",
                  render: (r) => (r.locked ? "已锁" : "未锁"),
                },
              ],
              rows
            )
          );
        }
      } catch (e) {
        flash(err, e.message, "err");
      }
    }
    if (form) {
      form.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const fd = new FormData(form);
        try {
          await api("/api/batches", {
            method: "POST",
            body: {
              batch_code: fd.get("batch_code"),
              origin_hall: fd.get("origin_hall"),
              gross_kg: parseFloat(fd.get("gross_kg")),
              net_kg: parseFloat(fd.get("net_kg")),
              note: fd.get("note") || "",
            },
          });
          form.reset();
          reload();
        } catch (e) {
          flash(err, e.message, "err");
        }
      });
    }
    const lockForm = document.getElementById("lock-form");
    if (lockForm) {
      lockForm.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const id = parseInt(new FormData(lockForm).get("batch_id"), 10);
        try {
          await api("/api/batches/" + id + "/lock", { method: "POST" });
          reload();
        } catch (e) {
          flash(err, e.message, "err");
        }
      });
    }
    reload();
  }

  async function cookPage() {
    if (!requireAuth()) return;
    paintUserBar();
    loadMetaStepbar();
    const err = document.getElementById("page-err");
    const list = document.getElementById("cook-list");
    const form = document.getElementById("cook-form");
    async function reload() {
      try {
        const rows = await api("/api/cook-sessions");
        if (list) {
          list.innerHTML = "";
          list.appendChild(
            renderTable(
              [
                { key: "session_code", label: "场次" },
                { key: "batch_code", label: "茧批" },
                { key: "bath_lane", label: "槽列" },
                {
                  key: "closed",
                  label: "状态",
                  render: (r) => (r.closed ? "已收锅" : "煮茧中"),
                },
              ],
              rows
            )
          );
        }
      } catch (e) {
        flash(err, e.message, "err");
      }
    }
    if (form) {
      form.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const fd = new FormData(form);
        try {
          await api("/api/cook-sessions", {
            method: "POST",
            body: {
              session_code: fd.get("session_code"),
              batch_id: parseInt(fd.get("batch_id"), 10),
              bath_lane: fd.get("bath_lane"),
              target_cycles: parseInt(fd.get("target_cycles") || "3", 10),
              note: fd.get("note") || "",
            },
          });
          reload();
        } catch (e) {
          flash(err, e.message, "err");
        }
      });
    }
    reload();
  }

  async function denierPage() {
    if (!requireAuth()) return;
    paintUserBar();
    loadMetaStepbar();
    const err = document.getElementById("page-err");
    const list = document.getElementById("curve-list");
    async function reload() {
      try {
        const rows = await api("/api/curves");
        if (list) {
          list.innerHTML = "";
          list.appendChild(
            renderTable(
              [
                { key: "curve_code", label: "曲线号" },
                { key: "avg_denier", label: "均纤" },
                { key: "cv_pct", label: "不匀%" },
                {
                  key: "sealed",
                  label: "封存",
                  render: (r) => (r.sealed ? "已封存" : "草稿"),
                },
              ],
              rows
            )
          );
        }
      } catch (e) {
        flash(err, e.message, "err");
      }
    }
    const form = document.getElementById("curve-form");
    if (form) {
      form.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const fd = new FormData(form);
        try {
          await api("/api/curves", {
            method: "POST",
            body: {
              curve_code: fd.get("curve_code"),
              session_id: parseInt(fd.get("session_id"), 10),
              spindle_lane: fd.get("spindle_lane"),
              as_shadow: fd.get("as_shadow") === "1",
            },
          });
          reload();
        } catch (e) {
          flash(err, e.message, "err");
        }
      });
    }
    reload();
  }

  async function skeinPage() {
    if (!requireAuth()) return;
    paintUserBar();
    loadMetaStepbar();
    const err = document.getElementById("page-err");
    const lots = document.getElementById("lot-list");
    const ships = document.getElementById("ship-list");
    async function reload() {
      try {
        const lotRows = await api("/api/skein-lots");
        const shipRows = await api("/api/ship-manifests");
        if (lots) {
          lots.innerHTML = "";
          lots.appendChild(
            renderTable(
              [
                { key: "lot_code", label: "丝绞号" },
                { key: "warehouse_slot", label: "库位" },
                { key: "remaining_m", label: "余长m" },
                { key: "status", label: "状态" },
              ],
              lotRows
            )
          );
        }
        if (ships) {
          ships.innerHTML = "";
          ships.appendChild(
            renderTable(
              [
                { key: "manifest_code", label: "运单" },
                { key: "ship_kg", label: "出库kg" },
                { key: "deducted_m", label: "扣余m" },
                { key: "remaining_m_after", label: "剩余m" },
              ],
              shipRows
            )
          );
        }
      } catch (e) {
        flash(err, e.message, "err");
      }
    }
    reload();
  }

  async function stubsPage() {
    if (!requireAuth()) return;
    paintUserBar();
    const err = document.getElementById("page-err");
    const denierBox = document.getElementById("denier-stub");
    const bathBox = document.getElementById("bath-stub");
    async function reload() {
      try {
        const d = await api("/api/stubs/denier");
        const b = await api("/api/stubs/bath");
        if (denierBox) {
          denierBox.textContent =
            "纤度仪：" + (d.linked ? "已联机" : "空桩") + "，末读 " + (d.last_denier ?? "—");
        }
        if (bathBox) {
          bathBox.textContent =
            "槽温探针：" + (b.linked ? "已联机" : "空桩") + "，末读 " + (b.last_temp_c ?? "—") + "℃";
        }
      } catch (e) {
        flash(err, e.message, "err");
      }
    }
    const dForm = document.getElementById("denier-stub-form");
    if (dForm) {
      dForm.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const fd = new FormData(dForm);
        try {
          await api("/api/stubs/denier", {
            method: "PATCH",
            body: {
              linked: fd.get("linked") === "1",
              last_denier: parseFloat(fd.get("last_denier")),
            },
          });
          reload();
        } catch (e) {
          flash(err, e.message, "err");
        }
      });
    }
    const bForm = document.getElementById("bath-stub-form");
    if (bForm) {
      bForm.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const fd = new FormData(bForm);
        try {
          await api("/api/stubs/bath", {
            method: "PATCH",
            body: {
              linked: fd.get("linked") === "1",
              last_temp_c: parseFloat(fd.get("last_temp_c")),
            },
          });
          reload();
        } catch (e) {
          flash(err, e.message, "err");
        }
      });
    }
    reload();
  }

  function markNav() {
    const path = window.location.pathname.split("/").pop() || "";
    document.querySelectorAll(".hnav a").forEach((a) => {
      const href = a.getAttribute("href") || "";
      if (href.endsWith(path)) a.classList.add("active");
    });
  }

  /* ===================== silkreel-14 卯班送检盖章 ===================== */
  function f14Today() {
    const d = new Date();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return d.getFullYear() + "-" + m + "-" + day;
  }

  function f14Badge(text, kind) {
    return el("span", { className: "badge " + (kind || ""), text: text });
  }

  // 与 renderTable 同形，但 render 允许返回 DOM 节点（用于彩色徽章分栏）
  function f14Table(columns, rows) {
    const table = el("table", { className: "data f14-table" });
    const thead = el("thead");
    const hr = el("tr");
    columns.forEach((c) => hr.appendChild(el("th", { text: c.label })));
    thead.appendChild(hr);
    table.appendChild(thead);
    const tbody = el("tbody");
    (rows || []).forEach((row) => {
      const tr = el("tr");
      columns.forEach((c) => {
        const v = typeof c.render === "function" ? c.render(row) : row[c.key];
        const td = el("td");
        if (v && v.nodeType) td.appendChild(v);
        else td.textContent = v == null ? "" : String(v);
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    return table;
  }

  function f14ShortTime(s) {
    return (s || "").replace("T", " ").slice(0, 19);
  }

  async function loadF14Overview() {
    const formalHost = document.getElementById("f14-formal-list");
    const mirageHost = document.getElementById("f14-mirage-list");
    const kpi = document.getElementById("f14-kpi");
    if (!formalHost && !mirageHost && !kpi) return;
    const data = await api("/api/sr-f14/overview");
    if (kpi) {
      kpi.innerHTML = "";
      const readiness = data.readiness || [];
      const blocked = (data.blocked_events || []).filter((e) => e.verb === "sr_f14.stamp_blocked").length;
      const items = [
        ["正式出厂章", (data.formal_stamps || []).length],
        ["假绿巡查样", readiness.filter((r) => r.false_green).length],
        ["本班可盖样", readiness.filter((r) => r.stampable).length],
        ["拦截日志", blocked],
      ];
      items.forEach(([label, num]) => {
        kpi.appendChild(el("div", { className: "kpi" }, [
          el("div", { className: "num", text: String(num) }),
          el("div", { className: "muted", text: label }),
        ]));
      });
    }
    if (formalHost) {
      formalHost.innerHTML = "";
      const rows = data.formal_stamps || [];
      if (!rows.length) {
        formalHost.appendChild(el("p", { className: "muted", text: "本班正式区暂无出厂章行：未送检/被拦截的盖章不会落正式区。" }));
      } else {
        formalHost.appendChild(f14Table([
          { key: "id", label: "章主键" },
          { key: "stamp_no", label: "章编号" },
          { key: "submit_no", label: "送检单号" },
          { key: "receipt_no", label: "回执号" },
          { key: "actor", label: "盖章人" },
          { key: "lock_generation", label: "锁代次" },
          { key: "stamped_at", label: "盖章时间", render: (r) => f14ShortTime(r.stamped_at) },
        ], rows));
      }
    }
    if (mirageHost) {
      mirageHost.innerHTML = "";
      const rows = data.readiness || [];
      if (!rows.length) {
        mirageHost.appendChild(el("p", { className: "muted", text: "暂无当班纤度样台账。" }));
      } else {
        mirageHost.appendChild(f14Table([
          { key: "sample_code", label: "纤度样" },
          { label: "班次/班日", render: (r) => r.shift_code + " " + r.shift_date },
          { key: "curve_sealed", label: "曲线封存", render: (r) => (r.curve_sealed ? "已封存" : "未封存") },
          { key: "current_submit_no", label: "本班送检单", render: (r) => r.current_submit_no || "—" },
          {
            label: "可盖判定",
            render: (r) =>
              r.stampable
                ? f14Badge("可盖·本班回执齐套", "good")
                : f14Badge("禁盖·假绿已拦", "err"),
          },
          { key: "false_green_reason", label: "巡查口径", render: (r) => r.false_green_reason || (r.stampable ? "齐套" : "—") },
        ], rows));
      }
    }
  }

  async function labPage() {
    if (!requireAuth()) return;
    paintUserBar();
    loadMetaStepbar();
    const err = document.getElementById("page-err");
    const ok = document.getElementById("page-ok");
    const form = document.getElementById("submission-form");
    const receiptForm = document.getElementById("receipt-form");
    const list = document.getElementById("submission-list");
    const sampleList = document.getElementById("sample-list");
    const dateInput = form ? form.querySelector('[name="shift_date"]') : null;
    if (dateInput && !dateInput.value) dateInput.value = f14Today();

    async function reload() {
      const [orders, samples] = await Promise.all([
        api("/api/lab-submissions"),
        api("/api/lab-samples"),
      ]);
      if (list) {
        list.innerHTML = "";
        list.appendChild(f14Table([
          { key: "id", label: "ID" },
          { key: "submit_no", label: "送检单号" },
          { key: "sample_code", label: "纤度样" },
          { label: "班次/班日", render: (r) => r.shift_code + " " + r.shift_date },
          { key: "item_count", label: "件数" },
          { label: "齐套", render: (r) => (r.complete ? f14Badge("齐套", "good") : f14Badge("未齐套", "lock")) },
          { key: "status", label: "状态", render: (r) => f14Badge(r.status, r.status === "已回执" ? "good" : "lock") },
          { key: "receipt_no", label: "回执号", render: (r) => r.receipt_no || "—" },
        ], orders));
      }
      if (sampleList) {
        sampleList.innerHTML = "";
        sampleList.appendChild(f14Table([
          { key: "sample_code", label: "纤度样" },
          { label: "班次/班日", render: (r) => r.shift_code + " " + r.shift_date },
          { key: "curve_code", label: "封存曲线", render: (r) => r.curve_code || "—" },
          { key: "state", label: "台账状态" },
          { key: "submit_no", label: "送检单", render: (r) => r.submit_no || "—" },
          { key: "receipt_no", label: "回执", render: (r) => r.receipt_no || "—" },
        ], samples));
      }
    }

    if (form) {
      form.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const fd = new FormData(form);
        try {
          const data = await api("/api/lab-submissions", {
            method: "POST",
            body: {
              sample_code: (fd.get("sample_code") || "").trim(),
              shift_code: fd.get("shift_code") || "卯班",
              shift_date: fd.get("shift_date") || f14Today(),
              item_count: parseInt(fd.get("item_count") || "1", 10),
              submit_no: (fd.get("submit_no") || "").trim(),
              receipt_no: (fd.get("receipt_no") || "").trim(),
              note: fd.get("note") || "",
            },
          });
          flash(ok, "送检单 " + data.submit_no + " 已登记（" + data.status + "）", "ok");
          form.reset();
          if (dateInput) dateInput.value = f14Today();
          reload();
        } catch (e) {
          flash(err, e.message, "err");
        }
      });
    }

    if (receiptForm) {
      receiptForm.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const fd = new FormData(receiptForm);
        const orderId = parseInt(fd.get("order_id"), 10);
        try {
          const data = await api("/api/lab-submissions/" + orderId + "/receipt", {
            method: "POST",
            body: {
              receipt_no: (fd.get("receipt_no") || "").trim(),
              complete: fd.get("complete") === "1",
            },
          });
          flash(ok, "回执已登记：" + data.submit_no + " → " + data.receipt_no, "ok");
          receiptForm.reset();
          reload();
        } catch (e) {
          flash(err, e.message, "err");
        }
      });
    }

    reload().catch((e) => flash(err, e.message, "err"));
  }

  async function stampPage() {
    if (!requireAuth()) return;
    paintUserBar();
    const err = document.getElementById("page-err");
    const ok = document.getElementById("page-ok");
    const form = document.getElementById("stamp-form");
    const dateInput = form ? form.querySelector('[name="shift_date"]') : null;
    if (dateInput && !dateInput.value) dateInput.value = f14Today();
    const lockState = document.getElementById("lock-state");
    const lockTraces = document.getElementById("lock-traces");
    const stampList = document.getElementById("stamp-list");
    const eventsBox = document.getElementById("f14-events");
    const datalist = document.getElementById("submit-no-list");
    const replayBtn = document.getElementById("incident-replay-btn");

    async function loadLock() {
      const s = await api("/api/sr-f14/lock");
      if (lockState) {
        lockState.innerHTML = "";
        if (s.holder) {
          lockState.appendChild(f14Badge("持锁中：" + s.holder.holder + "（代次 " + s.holder.generation + "）", "lock"));
        } else {
          lockState.appendChild(f14Badge("「送检盖章锁」空闲，可盖章", "good"));
        }
      }
      if (lockTraces) {
        lockTraces.innerHTML = "";
        const traces = s.traces || [];
        if (traces.length) {
          lockTraces.appendChild(f14Table([
            { key: "created_at", label: "时间", render: (r) => f14ShortTime(r.created_at) },
            { key: "actor", label: "工号" },
            { key: "outcome", label: "争用结果", render: (r) => f14Badge(r.outcome === "won" ? "won 胜出" : "lost 落败", r.outcome === "won" ? "good" : "err") },
          ], traces.slice(0, 12)));
        }
      }
    }

    async function loadStamps() {
      const rows = await api("/api/factory-stamps");
      if (stampList) {
        stampList.innerHTML = "";
        if (!rows.length) {
          stampList.appendChild(el("p", { className: "muted", text: "正式区暂无出厂章行。" }));
        } else {
          stampList.appendChild(f14Table([
            { key: "id", label: "出厂章主键" },
            { key: "stamp_no", label: "章编号" },
            { key: "submit_no", label: "送检单号" },
            { key: "receipt_no", label: "本班回执号" },
            { key: "sample_code", label: "纤度样" },
            { label: "班次/班日", render: (r) => r.shift_code + " " + r.shift_date },
            { key: "lock_generation", label: "锁代次" },
            { key: "actor", label: "盖章人" },
            { key: "stamped_at", label: "盖章时间", render: (r) => f14ShortTime(r.stamped_at) },
          ], rows));
        }
      }
    }

    async function loadOrders() {
      const rows = await api("/api/lab-submissions");
      if (datalist) {
        datalist.innerHTML = "";
        rows.forEach((o) => datalist.appendChild(el("option", { value: o.submit_no })));
      }
    }

    async function loadEvents() {
      const data = await api("/api/sr-f14/events?limit=50");
      if (eventsBox) {
        eventsBox.innerHTML = "";
        const rows = data.journal || [];
        if (!rows.length) {
          eventsBox.appendChild(el("p", { className: "muted", text: "暂无 sr_f14 日志。" }));
        } else {
          eventsBox.appendChild(f14Table([
            { key: "created_at", label: "时间", render: (r) => f14ShortTime(r.created_at) },
            { key: "actor", label: "工号" },
            { key: "verb", label: "动作" },
            { key: "subject", label: "对象" },
            { key: "payload", label: "抄录内容", render: (r) => r.payload },
          ], rows));
        }
      }
    }

    async function reloadAll() {
      await Promise.all([loadLock(), loadStamps(), loadOrders(), loadEvents()]);
    }

    if (form) {
      form.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const fd = new FormData(form);
        const body = {
          submit_no: (fd.get("submit_no") || "").trim(),
          sample_code: (fd.get("sample_code") || "").trim(),
          shift_code: fd.get("shift_code") || "卯班",
          shift_date: fd.get("shift_date") || f14Today(),
          stamp_no: (fd.get("stamp_no") || "").trim(),
        };
        try {
          const data = await api("/api/factory-stamps", { method: "POST", body });
          flash(ok, "出厂合格章已落库：章主键 #" + data.id + "，章号 " + data.stamp_no +
            "，同窗送检单 " + data.submit_no + "，锁代次 " + data.lock_generation, "ok");
          form.reset();
          if (dateInput) dateInput.value = f14Today();
          reloadAll();
        } catch (e) {
          flash(err, e.message, "err");
          reloadAll();
        }
      });
    }

    if (replayBtn && form) {
      replayBtn.addEventListener("click", () => {
        const set = (name, value) => {
          const node = form.querySelector('[name="' + name + '"]');
          if (node) node.value = value;
        };
        set("submit_no", "");
        set("sample_code", "XD-MAO-20261204-14");
        set("shift_code", "卯班");
        set("shift_date", "2026-12-04");
        set("stamp_no", "");
        form.requestSubmit();
      });
    }

    reloadAll().catch((e) => flash(err, e.message, "err"));
  }

  const page = document.body && document.body.dataset.page;
  markNav();
  if (page === "login") loginPage();
  else if (page === "dashboard") dashboardPage();
  else if (page === "cocoon") cocoonPage();
  else if (page === "cook") cookPage();
  else if (page === "denier") denierPage();
  else if (page === "lab") labPage();
  else if (page === "stamp") stampPage();
  else if (page === "skein") skeinPage();
  else if (page === "stubs") stubsPage();
})();