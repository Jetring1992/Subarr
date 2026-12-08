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
      if (!on) { $$(".sel").forEach((c) => (c.checked = false)); if (selall) selall.checked = false; }
      selUpdate();
      return;
    }
    if (e.target.closest("[data-select-all],[data-select-none]")) {
      const all = !!e.target.closest("[data-select-all]");
      $$(".sel").forEach((c) => (c.checked = all));
      if (selall) selall.checked = all;
      selUpdate();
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
      if (!data.ids.length) { toast("Select some first", true); return; }
      if (b.dataset.extra) { try { Object.assign(data, JSON.parse(b.dataset.extra)); } catch (err) { /* ignore */ } }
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
    if (selbar) {
      selbar.classList.toggle("show", n > 0 || document.body.classList.contains("selecting"));
      $("#selcount").textContent = n;
    }
    $$(".sel").forEach((c) => { const tr = c.closest("tr"); if (tr) tr.classList.toggle("sel", c.checked); });
  }
  if (selall) selall.addEventListener("change", () => { $$(".sel").forEach((c) => (c.checked = selall.checked)); selUpdate(); });
  $$(".sel").forEach((c) => c.addEventListener("change", selUpdate));

  // ---------------------------------------------------------- Regenerate menus float above the table
  document.addEventListener("toggle", (e) => {
    const d = e.target;
    if (!d.classList || !d.classList.contains("regen") || !d.open) return;
    $$("details.regen[open]").forEach((o) => { if (o !== d) o.open = false; });
    const m = $(".menu", d), r = d.querySelector("summary").getBoundingClientRect();
    m.style.position = "fixed";
    m.style.right = "auto";
    const w = m.offsetWidth || 260;
    m.style.left = Math.max(8, Math.min(r.right - w, window.innerWidth - w - 12)) + "px";
    const below = r.bottom + 6, h = m.offsetHeight || 200;
    m.style.top = (below + h > window.innerHeight ? Math.max(8, r.top - h - 6) : below) + "px";
  }, true);
  window.addEventListener("scroll", () => $$("details.regen[open]").forEach((o) => { o.open = false; }), { passive: true });

  // ---------------------------------------------------------- copy buttons (work on plain http too)
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-copy]");
    if (!b) return;
    const input = b.dataset.copy ? $(b.dataset.copy) : b.parentElement.querySelector("input");
    if (!input) return;
    let done = false;
    try {
      if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(input.value); done = true; }
    } catch (err) { done = false; }
    if (!done) {  // http://192.168.x.x isn't a "secure context": fall back to the old way
      input.focus(); input.select();
      try { done = document.execCommand("copy"); } catch (err) { done = false; }
      window.getSelection && window.getSelection().removeAllRanges();
    }
    toast(done ? "Copied" : "Couldn't copy: select it and press Ctrl+C", !done);
  });

  // ---------------------------------------------------------- per-show word list
  const sw = $("#save-words");
  if (sw) sw.addEventListener("click", async () => {
    try { const j = await api(sw.dataset.url, { words: $("#words").value }); toast("Saved " + j.count + " word" + (j.count === 1 ? "" : "s")); }
    catch (err) { toast(err.message, true); }
  });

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
    const rk = $("#regen-key");
    if (rk) rk.addEventListener("click", async () => {
      if (!confirm("Make a new API key? The old one stops working: update the webhook URLs in Sonarr/Radarr and the key in Dubbarr.")) return;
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

  // ---------------------------------------------------------- keep the view across refreshes
  // Which sections are open and how far down you were, per page, for this browser tab.
  const VIEW_KEY = "subarr:view:" + location.pathname + location.search;
  const sections = () => $$("details:not(.tbmenu)");
  const keyOf = (d, i) => d.dataset.key || "d" + i;
  function saveView() {
    try {
      const open = {};
      sections().forEach((d, i) => { open[keyOf(d, i)] = d.open; });
      sessionStorage.setItem(VIEW_KEY, JSON.stringify({ y: window.scrollY, open: open }));
    } catch (e) { /* storage off: nothing to remember */ }
  }
  function restoreView() {
    let v = null;
    try { v = JSON.parse(sessionStorage.getItem(VIEW_KEY) || "null"); } catch (e) { v = null; }
    if (!v) return;
    sections().forEach((d, i) => { const k = keyOf(d, i); if (v.open && k in v.open) d.open = v.open[k]; });
    const y = v.y || 0;
    window.scrollTo(0, y);
    requestAnimationFrame(() => window.scrollTo(0, y));   // again once images/fonts settle
    setTimeout(() => { if (Math.abs(window.scrollY - y) > 4) window.scrollTo(0, y); }, 250);
  }
  if ("scrollRestoration" in history) history.scrollRestoration = "manual";
  restoreView();
  let saveTimer = null;
  const saveSoon = () => { clearTimeout(saveTimer); saveTimer = setTimeout(saveView, 150); };
  window.addEventListener("scroll", saveSoon, { passive: true });
  document.addEventListener("toggle", (e) => { if (!e.target.classList.contains("tbmenu")) { saveSoon(); toggleLabels(); } }, true);
  window.addEventListener("pagehide", saveView);
  window.addEventListener("beforeunload", saveView);

  // Expand all / Collapse all (like Sonarr)
  function toggleLabels() {
    $$("[data-toggle-all]").forEach((b) => {
      const ds = $$(b.dataset.toggleAll);
      b.textContent = ds.length && ds.every((d) => d.open) ? "Collapse all" : "Expand all";
    });
  }
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-toggle-all]");
    if (!b) return;
    const ds = $$(b.dataset.toggleAll);
    const open = !ds.every((d) => d.open);
    ds.forEach((d) => { d.open = open; });
    toggleLabels();
    saveView();
  });
  toggleLabels();

  // ---------------------------------------------------------- live status
  (function live() {
    const mode = $(".topmode");
    if (!mode) return;
    let lastAct = null;
    const refreshable = /^\/(series|movies|queue|activity|item|tasks)/.test(location.pathname);
    const onTasks = location.pathname.startsWith("/tasks");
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
        const key = onTasks ? [st.activity, st.current, st.queued, st.paused].join("|") : st.activity;
        if (lastAct !== null && key !== lastAct && refreshable && !document.body.classList.contains("selecting") &&
            !document.querySelector("input:checked.sel, details[open] details[open], details.tbmenu[open]") &&
            !(document.activeElement && document.activeElement.matches("input,select,textarea"))) {
          const html = await (await fetch(location.href, { credentials: "same-origin" })).text();
          const fresh = new DOMParser().parseFromString(html, "text/html").querySelector("main.main");
          const cur = $("main.main");
          if (fresh && cur) {
            const open = {};
            $$("details:not(.tbmenu)", cur).forEach((d, i) => { open[keyOf(d, i)] = d.open; });
            const y = window.scrollY;
            cur.innerHTML = fresh.innerHTML;
            $$("details:not(.tbmenu)", cur).forEach((d, i) => { const k = keyOf(d, i); if (k in open) d.open = open[k]; });
            toggleLabels();
            window.scrollTo(0, y);
          }
        }
        lastAct = key;
      } catch (e) { /* next time */ }
    }
    tick();
    setInterval(tick, 4000);
  })();
})();

// Settings: how much room the backups take
(() => {
  const el = document.getElementById("backup-usage");
  if (!el) return;
  const gb = b => b >= 1e9 ? (b / 1e9).toFixed(1) + " GB" : (b / 1e6).toFixed(0) + " MB";
  fetch("/api/backups").then(r => r.json()).then(u => {
    const v = u.videos, s = u.subtitles;
    el.textContent = (v.n || s.n)
      ? `${gb(v.bytes + s.bytes)} in ${u.folders} folder(s): ${v.n} original video(s), ${gb(v.bytes)}; ${s.n} subtitle(s), ${gb(s.bytes)}.`
      : "No backups right now.";
  }).catch(() => { el.textContent = "Couldn't count the backups."; });
})();
