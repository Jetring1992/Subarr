(function () {
  "use strict";
  const $ = (s, el) => (el || document).querySelector(s);
  const $$ = (s, el) => Array.from((el || document).querySelectorAll(s));

  function csrf() {
    const m = document.cookie.match(/(?:^|; )subarr_csrf=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : "";
  }
  function toast(msg, err) {
    let t = $(".toast");
    if (!t) { t = document.createElement("div"); t.className = "toast"; t.setAttribute("role", "status"); document.body.appendChild(t); }
    t.textContent = msg;
    t.classList.toggle("err", !!err);
    t.classList.add("show");
    clearTimeout(t._h);
    t._h = setTimeout(() => t.classList.remove("show"), 3500);
  }
  async function api(path, data) {
    const r = await fetch(path, {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf() },
      body: JSON.stringify(data || {}),
    });
    let j = {};
    try { j = await r.json(); } catch (e) { /* empty */ }
    if (!r.ok) throw new Error(j.error || (j.errors ? "Check these fields: " + j.errors.join(", ") : "Request failed (" + r.status + ")"));
    return j;
  }
  function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }

  // ---------------------------------------------------------- menu
  const side = $("#side"), scrim = $("#scrim"), mb = $("#menu-btn");
  if (mb) mb.addEventListener("click", () => {
    if (window.innerWidth > 1100) { document.body.classList.toggle("side-hidden"); return; }
    const open = !document.body.classList.contains("side-open");
    document.body.classList.toggle("side-open", open);
    scrim.hidden = !open;
    mb.setAttribute("aria-expanded", open);
  });
  if (scrim) scrim.addEventListener("click", () => { document.body.classList.remove("side-open"); scrim.hidden = true; });

  // ---------------------------------------------------------- buttons with data-post / bulk actions
  document.addEventListener("click", async (e) => {
    // close an open toolbar menu when clicking elsewhere
    $$("details.tbmenu[open]").forEach((d) => { if (!d.contains(e.target)) d.open = false; });
    const sm = e.target.closest("[data-select-mode]");
    if (sm) {
      const on = document.body.classList.toggle("selecting");
      sm.classList.toggle("on", on);
      if (!on) { $$(".pcheck").forEach((c) => (c.checked = false)); selUpdate(); }
      return;
    }
    if (document.body.classList.contains("selecting")) {
      const pa = e.target.closest("a.poster");
      if (pa) {
        e.preventDefault();
        const cb = $(".pcheck", pa);
        if (cb && e.target !== cb) cb.checked = !cb.checked;
        selUpdate();
        return;
      }
    }
    const b = e.target.closest("[data-post],[data-bulk]");
    if (!b) return;
    e.preventDefault();
    if (b.dataset.confirm && !confirm(b.dataset.confirm)) return;
    let path = b.dataset.post, data = {};
    if (b.dataset.bulk) {
      path = b.dataset.bulk;
      data = { app: $("#selbar").dataset.app, ids: $$(".sel:checked").map((c) => +c.value) };
    } else if (b.dataset.body) {
      try { data = JSON.parse(b.dataset.body); } catch (err) { data = {}; }
    }
    b.disabled = true;
    try {
      const j = await api(path, data);
      toast(j.queued != null ? "Queued " + j.queued : "Done");
      setTimeout(() => location.reload(), 600);
    } catch (err) { toast(err.message, true); } finally { b.disabled = false; }
  });

  const selbar = $("#selbar");
  const selall = $("#selall");
  function selUpdate() {
    const n = $$(".sel:checked").length;
    if (selbar) { selbar.classList.toggle("show", n > 0); $("#selcount").textContent = n; }
    $$(".sel").forEach((c) => { const tr = c.closest("tr"); if (tr) tr.classList.toggle("sel", c.checked); });
  }
  if (selall) selall.addEventListener("change", () => { $$(".sel").forEach((c) => (c.checked = selall.checked)); selUpdate(); });
  $$(".sel").forEach((c) => c.addEventListener("change", selUpdate));

  // ---------------------------------------------------------- settings
  const form = $("#settings");
  function collect() {
    const data = { notify_events: [] };
    $$("input,select,textarea", form).forEach((i) => {
      if (!i.name || i.disabled) return;
      if (i.name === "notify_events") { if (i.checked) data.notify_events.push(i.value); return; }
      if (i.name === "check_days") { data.check_days = data.check_days || []; if (i.checked) data.check_days.push(+i.value); return; }
      if (i.type === "checkbox") data[i.name] = i.checked;
      else if (i.type === "number") data[i.name] = i.value === "" ? null : Number(i.value);
      else data[i.name] = i.value;
    });
    return data;
  }
  if (form) {
    form.addEventListener("submit", (e) => e.preventDefault());
    $("#save-settings").addEventListener("click", async () => {
      try { await api("/api/settings", collect()); toast("Saved"); setTimeout(() => location.reload(), 500); }
      catch (err) { toast(err.message, true); }
    });
    $$("[data-test]").forEach((b) => b.addEventListener("click", async () => {
      const a = b.dataset.test, d = collect();
      try { const j = await api("/api/settings/test/" + a, { url: d[a + "_url"], api_key: d[a + "_api_key"] }); toast("Connected to " + a + " v" + j.version); }
      catch (err) { toast(err.message, true); }
    }));
    $("#regen-key").addEventListener("click", async () => {
      if (!confirm("Make a new API key? The webhook URLs in Sonarr/Radarr must be updated.")) return;
      try { await api("/api/settings/regenerate-key"); location.reload(); } catch (err) { toast(err.message, true); }
    });
    $("#test-notify").addEventListener("click", async () => {
      try { await api("/api/settings", collect()); const j = await api("/api/settings/test-notify"); toast(j.ok ? "Sent" : "Couldn't send (check the URLs)", !j.ok); }
      catch (err) { toast(err.message, true); }
    });
    $("#save-cred").addEventListener("click", async () => {
      try { await api("/api/settings/credentials", { username: $("#cred-user").value, password: $("#cred-pass").value }); toast("Login changed"); $("#cred-pass").value = ""; }
      catch (err) { toast(err.message, true); }
    });
    $("#run-diag").addEventListener("click", async (e) => {
      const out = $("#diag"); out.textContent = "Running… (loading the Whisper model can take a minute the first time)";
      e.target.disabled = true;
      try {
        const j = await api("/api/diagnostics");
        out.textContent = "";
        j.checks.forEach((c) => {
          const row = el("div", "row");
          row.appendChild(el("span", c.ok ? "g" : "r", c.ok ? "✓" : "✗"));
          const t = el("div", "t"); t.appendChild(el("b", null, c.name)); t.appendChild(el("small", null, c.msg));
          row.appendChild(t); out.appendChild(row);
        });
      } catch (err) { out.textContent = err.message; } finally { e.target.disabled = false; }
    });
  }

  // ---------------------------------------------------------- live status
  (function live() {
    const mode = $(".topmode");
    if (!mode) return;
    let lastAct = null;
    const refreshable = /^\/(series|movies|queue|activity|item)/.test(location.pathname);
    async function tick() {
      try {
        const r = await fetch("/api/status", { credentials: "same-origin" });
        if (!r.ok) return;
        const st = await r.json();
        mode.textContent = "";
        if (st.busy) { mode.appendChild(el("span", "g", st.current + "…" + (st.queued ? " (" + st.queued + " queued)" : ""))); mode.appendChild(document.createTextNode(" · ")); }
        else if (st.paused) { mode.appendChild(el("span", "y", "Paused")); mode.appendChild(document.createTextNode(" · ")); }
        else if (st.scheduled) { mode.appendChild(el("span", "y", "Waiting for schedule (" + st.queued + " queued)")); mode.appendChild(document.createTextNode(" · ")); }
        mode.appendChild(st.dry_run ? el("span", "y", "Dry run") : el("span", "g", "Live"));
        if (lastAct !== null && st.activity !== lastAct && refreshable && !document.body.classList.contains("selecting") &&
            !document.querySelector("input:checked.sel, details[open] details[open], details.tbmenu[open]") &&
            !(document.activeElement && document.activeElement.matches("input,select,textarea"))) {
          const html = await (await fetch(location.href, { credentials: "same-origin" })).text();
          const fresh = new DOMParser().parseFromString(html, "text/html").querySelector("main.main");
          const cur = $("main.main");
          if (fresh && cur) {
            const open = $$("details", cur).map((d) => d.open);
            cur.innerHTML = fresh.innerHTML;
            $$("details", cur).forEach((d, i) => { if (open[i] !== undefined) d.open = open[i]; });
          }
        }
        lastAct = st.activity;
      } catch (e) { /* next time */ }
    }
    tick();
    setInterval(tick, 4000);
  })();
})();
