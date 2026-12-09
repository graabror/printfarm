// "Choose printers" for a project or the pool (docs/features/projects.md, sketch approved 2026-12-08). A tree Row →
// Rack → Printer with tri-state boxes, filters, the chosen printers grouped on the right, and one Save. Saving sends
// the printers; the server keeps a whole row or rack as the row or rack, so printers added there later come along.
(function () {
  "use strict";
  var dlg = document.getElementById("pickDlg");
  if (!dlg || typeof dlg.showModal !== "function") return;
  var L = JSON.parse(document.getElementById("pickL").textContent);
  var csrf = dlg.getAttribute("data-csrf"), project = dlg.getAttribute("data-project") || "";
  var $ = function (id) { return document.getElementById(id); };
  var tree = $("pickTree");
  var data = null, mode = project ? "res" : "pool", pick = { res: {}, pool: {} }, start = { res: "", pool: "" };
  // A row is saved as a row only when it was ticked as a row (or is saved so now); entries that cover no printer
  // now (an empty rack, an archived printer) are kept until removed in Chosen (review of part B, L1 and L2).
  var rowsWhole = { res: {}, pool: {} }, empties = { res: [], pool: [] }, dropped = { res: {}, pool: {} };
  var open = {}, cur = 0, nodes = [], focusTree = false;

  function f(s, o) { return String(s).replace(/\{(\w+)\}/g, function (m, k) { return o && k in o ? o[k] : m; }); }
  function esc(s) { return String(s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  function ids(set) { return Object.keys(set).sort().join(","); }
  function key(m) { return ids(pick[m]) + "|" + ids(rowsWhole[m]) + "|" + ids(dropped[m]); }
  function rowOf(p) { var r = rackOf[p.rack]; return r ? r.row : null; }
  function other() { return mode === "res" ? "pool" : "res"; }
  function blocked(p) { return mode === "res" && !!p.other; }
  function noz(p) { return p.nozzle ? String(p.nozzle) : ""; }

  function vis(p) {
    var q = $("pickQ").value.trim().toLowerCase();
    var rk = rackOf[p.rack];
    if (q && (p.name + " " + (rk ? rk.name : "") + " " + p.model).toLowerCase().indexOf(q) < 0) return false;
    if ($("pickModel").value && p.model !== $("pickModel").value) return false;
    if ($("pickNoz").value && noz(p) !== $("pickNoz").value) return false;
    if (mode === "res" && $("pickFile") && $("pickFile").checked && p.file !== true) return false;
    if ($("pickFree").checked && (p.other || pick[other()][p.id])) return false;
    return true;
  }
  var rackOf = {}, byRack = {};
  function index() {
    rackOf = {}; byRack = {};
    data.racks.forEach(function (r) { rackOf[r.id] = r; });
    data.printers.forEach(function (p) { var k = rackOf[p.rack] ? p.rack : ""; (byRack[k] = byRack[k] || []).push(p); });
    var models = {}, nozzles = {};
    data.printers.forEach(function (p) { models[p.model] = 1; if (p.nozzle) nozzles[noz(p)] = 1; });
    $("pickModel").innerHTML = '<option value="">' + esc(L.all_models) + "</option>" + Object.keys(models).sort().map(function (m) { return "<option>" + esc(m) + "</option>"; }).join("");
    $("pickNoz").innerHTML = '<option value="">' + esc(L.all_nozzles) + "</option>" + Object.keys(nozzles).sort().map(function (n) { return '<option value="' + esc(n) + '">' + esc(window.pfDec(n)) + "</option>"; }).join("");
  }
  function state(list) {
    var ok = list.filter(function (p) { return !blocked(p); }), k = ok.filter(function (p) { return pick[mode][p.id]; }).length;
    return !ok.length || k === 0 ? "false" : k === ok.length ? "true" : "mixed";
  }
  // The tree as nodes: {level, label, printers, kind, id, open}
  function build() {
    var out = [], rowsSeen = {};
    function rack(r, level) {
      var ps = (byRack[r ? r.id : ""] || []).filter(vis);
      if (!ps.length) return;
      var id = r ? "rack:" + r.id : "rack:";
      out.push({ level: level, kind: "rack", id: id, label: r ? r.name : L.no_rack, printers: ps });
      if (open[id]) ps.forEach(function (p) { out.push({ level: level + 1, kind: "p", id: "p:" + p.id, p: p, printers: [p] }); });
    }
    data.racks.forEach(function (r) {
      if (!r.row) return;
      if (rowsSeen[r.row]) return;
      rowsSeen[r.row] = 1;
      var row = data.rows.filter(function (x) { return x.id === r.row; })[0];
      var racks = data.racks.filter(function (x) { return x.row === r.row; });
      var ps = [];
      racks.forEach(function (x) { ps = ps.concat((byRack[x.id] || []).filter(vis)); });
      if (!ps.length) return;
      var id = "row:" + r.row;
      out.push({ level: 1, kind: "row", id: id, label: row ? row.name : r.row, printers: ps });
      if (open[id]) racks.forEach(function (x) { rack(x, 2); });
    });
    data.racks.forEach(function (r) { if (!r.row) rack(r, 1); });
    rack(null, 1);
    return out;
  }
  function render() {
    nodes = build();
    var h = nodes.map(function (n, i) {
      var st = state(n.printers), lv = n.level, tags = "", cls = "pick-ti lv" + lv;
      if (n.kind === "p") {
        var p = n.p;
        if (p.other) tags += '<span class="tag' + (blocked(p) ? " taken" : "") + '">' + esc(f(L.other, { name: p.other })) + "</span>";
        else if (pick[other()][p.id]) tags += '<span class="tag">' + esc(mode === "res" ? L.in_pool : L.here) + "</span>";
        if (mode === "res" && p.file === false) tags += '<span class="tag warn">' + esc(f(L.no_file, { type: window.pfDec(p.file_why) })) + "</span>";
        if (blocked(p) || (mode === "res" && p.file === false)) cls += " dim";
        return '<li role="treeitem" class="' + cls + '" aria-level="' + lv + '" aria-checked="' + st + '"' + (blocked(p) ? ' aria-disabled="true"' : "") +
          ' data-i="' + i + '" tabindex="-1"><span class="tw"></span><input type="checkbox" tabindex="-1" aria-hidden="true"' + (st === "true" ? " checked" : "") + (blocked(p) ? " disabled" : "") + ">" +
          '<span class="dot' + (p.contact ? "" : " no") + '" title="' + esc(p.contact ? L.contact : L.no_contact) + '"></span><span class="nm">' + esc(p.name) +
          (p.contact ? "" : '<span class="visually-hidden">, ' + esc(L.no_contact) + "</span>") + '</span><span class="meta">' + esc(p.model) + (p.nozzle ? " " + esc(window.pfDec(noz(p))) + " mm" : "") + "</span>" + tags + "</li>";
      }
      var k = n.printers.filter(function (p) { return pick[mode][p.id]; }).length;
      return '<li role="treeitem" class="' + cls + '" aria-level="' + lv + '" aria-expanded="' + !!open[n.id] + '" aria-checked="' + st + '" data-i="' + i + '" tabindex="-1">' +
        '<span class="tw" data-tw aria-hidden="true">' + (open[n.id] ? "▾" : "▸") + '</span><input type="checkbox" tabindex="-1" aria-hidden="true"' + (st === "true" ? " checked" : "") + ">" +
        '<span class="nm">' + esc(n.label) + '</span><span class="meta">' + esc(k ? f(L.k_of_n, { k: k, n: n.printers.length }) : f(L.n_printers, { n: n.printers.length })) + "</span></li>";
    }).join("");
    tree.innerHTML = h || '<li class="muted">' + esc(L.no_match) + "</li>";
    tree.querySelectorAll('[aria-checked="mixed"] > input').forEach(function (c) { c.indeterminate = true; });
    cur = Math.min(cur, Math.max(0, nodes.length - 1));
    var el = tree.querySelector('[data-i="' + cur + '"]');
    if (el) { el.tabIndex = 0; if (focusTree) el.focus(); }
    chosen();
  }
  function groups() {
    var s = pick[mode], out = [], taken = {};
    function full(list) { return list.length && list.every(function (p) { return s[p.id]; }); }
    data.rows.forEach(function (row) {
      var ps = [];
      data.racks.forEach(function (r) { if (r.row === row.id) ps = ps.concat(byRack[r.id] || []); });
      if (rowsWhole[mode][row.id] && full(ps)) { out.push({ kind: L.row, label: row.name, n: ps.length, ids: ps, row: row.id }); ps.forEach(function (p) { taken[p.id] = 1; }); }
    });
    data.racks.forEach(function (r) {
      var ps = byRack[r.id] || [];
      if (ps.some(function (p) { return taken[p.id]; })) return;
      if (full(ps)) { out.push({ kind: L.rack, label: r.name, n: ps.length, ids: ps }); ps.forEach(function (p) { taken[p.id] = 1; }); }
    });
    data.printers.forEach(function (p) { if (s[p.id] && !taken[p.id]) out.push({ kind: L.printer, label: p.name, n: 1, ids: [p] }); });
    empties[mode].forEach(function (a) {
      if (!dropped[mode][a.id]) out.push({ kind: L[a.scope] || a.scope, label: a.name, n: 0, ids: [], drop: a.id });
    });
    return out;
  }
  var shown = [];
  function chosen() {
    shown = groups();
    var n = Object.keys(pick[mode]).length;
    $("pickN").textContent = "(" + n + ")";
    $("pickChosen").innerHTML = shown.map(function (g, i) {
      return '<li><span class="k">' + esc(g.kind) + "</span><span>" + esc(g.label) + (g.n !== 1 ? ' <span class="muted">' + esc(f(L.n_printers, { n: g.n })) + "</span>" : "") +
        '</span><button type="button" class="btn link" data-rm="' + i + '" aria-label="' + esc(L.remove + ": " + g.label) + '">' + esc(L.remove) + "</button></li>";
    }).join("") || '<li class="muted">' + esc(L.nothing) + "</li>";
    $("pickModeHelp").textContent = mode === "res" ? L.help_res : L.help_pool;
    $("pickChHelp").textContent = mode === "res" ? L.chosen_res : L.chosen_pool;
    $("pickSum").textContent = f(L.sum, { n: n });
    var fl = $("pickFileL"); if (fl) fl.hidden = mode !== "res";
    // No approved file in the project yet: the filter would show nothing, so it is off and says why.
    var fb = $("pickFile"), fw = $("pickFileWhy");
    if (fb && data) { fb.disabled = !data.approved; if (!data.approved) fb.checked = false; }
    if (fw && data) fw.hidden = mode !== "res" || !!data.approved;
    dlg.querySelectorAll("[data-pick-mode]").forEach(function (b) { b.setAttribute("aria-pressed", String(b.getAttribute("data-pick-mode") === mode)); });
  }
  function toggle(n) {
    var ok = n.printers.filter(function (p) { return !blocked(p); });
    if (!ok.length) return;
    var all = ok.every(function (p) { return pick[mode][p.id]; });
    ok.forEach(function (p) { if (all) delete pick[mode][p.id]; else pick[mode][p.id] = 1; });
    if (n.kind === "row") { var rid = n.id.slice(4); if (all) delete rowsWhole[mode][rid]; else rowsWhole[mode][rid] = 1; }
    else if (all) ok.forEach(function (p) { var r = rowOf(p); if (r) delete rowsWhole[mode][r]; });
    render();
  }
  function err(text) { var e = $("pickErr"); e.textContent = text || ""; e.hidden = !text; }

  function load(then) {
    tree.innerHTML = '<li class="muted">' + esc(L.loading) + "</li>";
    fetch("/api/projects/picker" + (project ? "?project=" + encodeURIComponent(project) : ""), { headers: { Accept: "application/json" }, cache: "no-store" })
      .then(function (r) { if (!r.ok) throw new Error(); return r.json(); })
      .then(function (d) {
        data = d; index();
        pick = { res: {}, pool: {} }; rowsWhole = { res: {}, pool: {} }; empties = { res: [], pool: [] }; dropped = { res: {}, pool: {} };
        d.printers.forEach(function (p) { if (project && p.chosen) pick.res[p.id] = 1; if (!project && p.chosen) pick.pool[p.id] = 1; });
        (d.pool || []).forEach(function (p) { if (p.chosen) pick.pool[p.id] = 1; });
        [[project ? "res" : "pool", d.allocs || []], ["pool", project ? d.pool_allocs || [] : []]].forEach(function (x) {
          x[1].forEach(function (a) {
            if (a.scope === "row" && a.printers) rowsWhole[x[0]][a.ref] = 1;
            if (!a.printers) empties[x[0]].push(a);
          });
        });
        start = { res: key("res"), pool: key("pool") };
        data.racks.forEach(function (r) { if (r.row) open["row:" + r.row] = 0; });
        if (then) then();
        render();
      })
      .catch(function () { err(L.network); });
  }
  function show(m, then) {
    mode = project ? (m || "res") : "pool";
    err("");
    if (!dlg.open) dlg.showModal();
    focusTree = false;
    load(then);
    $("pickQ").focus();
  }

  tree.addEventListener("click", function (e) {
    var li = e.target.closest("[data-i]"); if (!li) return;
    cur = +li.getAttribute("data-i"); focusTree = true;
    var n = nodes[cur];
    if (e.target.closest("[data-tw]")) { open[n.id] = !open[n.id]; render(); return; }
    if (li.getAttribute("aria-disabled") !== "true") toggle(n);
  });
  tree.addEventListener("keydown", function (e) {
    var n = nodes[cur]; if (!n) return;
    var go = null, k = e.key;
    if (k === "ArrowDown") go = cur + 1;
    else if (k === "ArrowUp") go = cur - 1;
    else if (k === "Home") go = 0;
    else if (k === "End") go = nodes.length - 1;
    else if (k === "ArrowRight" && n.kind !== "p" && !open[n.id]) { open[n.id] = 1; focusTree = true; render(); }
    else if (k === "ArrowRight" && n.kind !== "p") go = cur + 1;
    else if (k === "ArrowLeft" && n.kind !== "p" && open[n.id]) { open[n.id] = 0; focusTree = true; render(); }
    else if (k === "ArrowLeft") { for (var i = cur - 1; i >= 0; i--) if (nodes[i].level < n.level) { go = i; break; } }
    else if (k === " " || k === "Enter") { if (n.kind !== "p" || !blocked(n.p)) { focusTree = true; toggle(n); } }
    else return;
    e.preventDefault();
    if (go !== null && go >= 0 && go < nodes.length) {
      var was = tree.querySelector('[data-i="' + cur + '"]'); if (was) was.tabIndex = -1;
      cur = go; var el = tree.querySelector('[data-i="' + cur + '"]'); el.tabIndex = 0; el.focus();
    }
  });
  $("pickChosen").addEventListener("click", function (e) {
    var b = e.target.closest("[data-rm]"); if (!b) return;
    var g = shown[+b.getAttribute("data-rm")];
    g.ids.forEach(function (p) { delete pick[mode][p.id]; var r = rowOf(p); if (r) delete rowsWhole[mode][r]; });
    if (g.drop) dropped[mode][g.drop] = 1;
    focusTree = false; render(); $("pickChH").focus();
  });
  $("pickClear").addEventListener("click", function () {
    pick[mode] = {}; rowsWhole[mode] = {};
    empties[mode].forEach(function (a) { dropped[mode][a.id] = 1; });
    focusTree = false; render();
  });
  ["pickQ", "pickModel", "pickNoz", "pickFile", "pickFree"].forEach(function (id) {
    var el = $(id); if (!el) return;
    el.addEventListener("input", function () {
      var on = $("pickQ").value || $("pickModel").value || $("pickNoz").value || ($("pickFile") && $("pickFile").checked) || $("pickFree").checked;
      nodes.forEach(function (n) { if (n.kind !== "p") open[n.id] = on ? 1 : open[n.id]; });
      if (on) data.racks.forEach(function (r) { open["rack:" + r.id] = 1; if (r.row) open["row:" + r.row] = 1; });
      if (on) open["rack:"] = 1;
      focusTree = false; cur = 0; render();
    });
  });
  dlg.querySelectorAll("[data-pick-mode]").forEach(function (b) {
    b.addEventListener("click", function () { mode = b.getAttribute("data-pick-mode"); focusTree = false; render(); });
  });
  dlg.querySelectorAll("[data-pick-close]").forEach(function (b) { b.addEventListener("click", function () { dlg.close(); }); });
  function part(m) {
    return { printers: Object.keys(pick[m]), rows: Object.keys(rowsWhole[m]),
      drop: Object.keys(dropped[m]).map(function (x) { return +x; }) };
  }
  // One Save, one request: the reservation and the pool together, all or nothing (review of part B, L3).
  $("pickSave").addEventListener("click", function () {
    var dirty = ["res", "pool"].filter(function (m) { return (m === "pool" || project) && key(m) !== start[m]; });
    if (!dirty.length) { dlg.close(); return; }
    var btn = this; btn.disabled = true; err("");
    var body = { project: project ? +project : null };
    if (dirty.indexOf("res") >= 0) body.reserved = part("res");
    if (dirty.indexOf("pool") >= 0) body.pool = part("pool");
    fetch("/api/projects/choose", { method: "POST", headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return [r.ok, d]; }); })
      .then(function (res) {
        if (!res[0] || !res[1].ok) { err(res[1].message || L.network); btn.disabled = false; return; }
        location.replace(location.pathname + location.search.replace(/([?&])pick=[^&]*&?/, "$1").replace(/[?&]$/, ""));
      })
      .catch(function () { err(L.network); btn.disabled = false; });
  });
  // Choose on Status: the Status page in Select mode with this choice ticked; "Use for …" there comes back here.
  $("pickOnStatus").addEventListener("click", function () {
    var back = location.pathname + (project ? "?tab=printers&pick=back" : "?pick=back");
    try {
      sessionStorage.setItem("pf-pick", JSON.stringify({ back: back, project: project, name: dlg.getAttribute("data-project-name"),
        mode: mode, chosen: Object.keys(pick[mode]), keep: pick[other()], keepMode: other(), start: start,
        rows: rowsWhole, dropped: dropped }));
    } catch (e) { return; }
    location.href = "/?pick=1";
  });
  document.querySelectorAll("[data-pick-open]").forEach(function (b) {
    b.hidden = false;
    b.addEventListener("click", function () { show(b.getAttribute("data-pick-open")); });
  });
  dlg.addEventListener("close", function () {
    var b = document.querySelector("[data-pick-open]"); if (b) b.focus();
  });
  // Back from the Status page: open with what was ticked there.
  if (new URLSearchParams(location.search).get("pick") === "back") {
    var back = null;
    try { back = JSON.parse(sessionStorage.getItem("pf-pick") || "null"); sessionStorage.removeItem("pf-pick"); } catch (e) { back = null; }
    if (back && String(back.project || "") === project) {
      show(back.mode, function () {
        pick[back.mode] = {}; (back.chosen || []).forEach(function (id) { pick[back.mode][id] = 1; });
        if (back.keep && back.keepMode) pick[back.keepMode] = back.keep;
        if (back.start) start = back.start;
        if (back.rows) rowsWhole = back.rows;
        if (back.dropped) dropped = back.dropped;
      });
    }
    history.replaceState(null, "", location.pathname + (project ? "?tab=printers" : ""));
  }
})();
