// Settings › Printers: one line per printer (2026-12-18, option A), one selection for every action on several
// printers (feedback #33), search, filters as chips, state chips, sort by the column headings and a count.
// Everything works on the rows already on the page: no request per keystroke, and with 1000 printers a pass
// takes a few milliseconds. The view (search, state, filters, sort) is kept in the page address, so Back and a
// bookmark keep it; the address only ever holds what was typed, a state, and rack, row, brand and model keys,
// never a printer's address or serial number. Without scripts every printer is shown in name order and the
// actions still work; only the bar's buttons stay visible all the time and the count is the server's.
(function () {
  "use strict";
  var form = document.getElementById("bulkPrinters");
  if (!form) return;
  var bar = document.getElementById("bulkBar");
  var restore = document.getElementById("bulkRestore");
  var menuBtn = document.getElementById("bulkMenuBtn"), acts = document.getElementById("bulkActs");
  if (bar) bar.classList.add("js");
  var picks = Array.prototype.slice.call(document.querySelectorAll("input.printer-pick"));
  var all = document.getElementById("selectAll");
  var count = document.getElementById("selCount");
  var body = document.getElementById("pBody"), table = document.getElementById("pTable");
  var rows = Array.prototype.slice.call(document.querySelectorAll("tr.prow"));
  var filter = document.querySelector(".plist-filter");
  var q = document.getElementById("pSearch"), sortSel = document.getElementById("pSort");
  var pop = document.getElementById("filterPop"), label = document.getElementById("filterLabel");
  var opts = Array.prototype.slice.call(document.querySelectorAll("input.f-opt"));
  var chipsBox = document.getElementById("pChips"), clearAll = document.getElementById("filterClear");
  var states = document.getElementById("pStates");
  var stateBtns = states ? Array.prototype.slice.call(states.querySelectorAll("[data-state]")) : [];
  var shown = document.getElementById("pShown");
  var none = document.getElementById("pNoMatch");
  var collator = new Intl.Collator(table && table.dataset.collator || undefined, { numeric: true, sensitivity: "base" });
  var SORTS = ["name", "model", "place", "conn", "seen"];
  var CONN_ORDER = { look: 0, off: 1, ok: 2, archived: 3 };
  var view = { q: "", state: "", f: [], sort: "name", desc: false };

  // Puts a value into a text from the page. A function as the replacement, so "$&" or "$'" in a name stays as
  // written instead of being read as a replacement pattern.
  function fill(tpl, mark, value) { return tpl.replace(mark, function () { return String(value); }); }

  function visible(p) { var r = p.closest(".prow"); return !r || !r.hidden; }

  function update() {
    var n = picks.filter(function (p) { return p.checked; }).length;
    var vis = picks.filter(visible);
    var nShown = vis.filter(function (p) { return p.checked; }).length;
    if (count) count.textContent = n ? fill(count.dataset.template, "§", n) : "";
    if (bar) bar.classList.toggle("has-selection", n > 0);
    if (n === 0) setMenu(false);
    // Restore only when an archived printer is among the ticked ones (operator 2026-12-09).
    if (restore) restore.hidden = !picks.some(function (p) { return p.checked && p.dataset.archived; });
    if (all) {
      all.checked = nShown > 0 && nShown === vis.length;
      all.indeterminate = nShown > 0 && nShown < vis.length;
    }
    picks.forEach(function (p) { var r = p.closest(".prow"); if (r) r.classList.toggle("selected", p.checked); });
  }

  // Several choices of one kind mean "any of these" (rack A or rack B); the kinds together mean "all of these"
  // (rack A and a Bambu Lab printer). Brand and model are one kind, rows, racks and "Not in a rack" another.
  function kindOf(v) { return (v.indexOf("v:") === 0 || v.indexOf("m:") === 0) ? "model" : "place"; }
  function hit(r, v) {
    if (v === "-") return r.dataset.rack === "-";
    if (v.indexOf("row:") === 0) return r.dataset.row === v.slice(4);
    if (v.indexOf("r:") === 0) return r.dataset.rack === v.slice(2);
    var parts = v.split(":");  // v:<vendor> or m:<vendor>:<model>
    if (r.dataset.vendor !== parts[1]) return false;
    return parts[0] === "v" || r.dataset.model === parts.slice(2).join(":");
  }
  function matches(r, text, byKind) {
    var st = r.dataset.state;
    if (view.state === "archived" ? st !== "archived" : st === "archived") return false;
    if (view.state && view.state !== "archived" && st !== view.state) return false;
    if (text && r.dataset.name.indexOf(text) < 0) return false;
    for (var k in byKind) {
      if (!byKind[k].some(function (v) { return hit(r, v); })) return false;
    }
    return true;
  }

  function cmp(a, b) {
    var x = a.dataset, y = b.dataset, d = 0;
    if (view.sort === "model") d = collator.compare(x.vendor + " " + x.model, y.vendor + " " + y.model);
    else if (view.sort === "place") d = x.rackSort < y.rackSort ? -1 : x.rackSort > y.rackSort ? 1 : 0;
    else if (view.sort === "conn") d = (CONN_ORDER[x.state] || 0) - (CONN_ORDER[y.state] || 0);
    else if (view.sort === "seen") d = Number(y.seen || 0) - Number(x.seen || 0);  // newest first, never seen last
    if (!d) d = collator.compare(x.sname, y.sname);
    return view.desc ? -d : d;
  }

  // Sorted by place, a thin line names each rack where it begins (no folding: option A, 2026-12-18).
  function rackLines() {
    Array.prototype.slice.call(body.querySelectorAll("tr.rack-line")).forEach(function (l) { l.remove(); });
    if (view.sort !== "place") return;
    var last = null, line = null, n = 0;
    rows.forEach(function (r) {
      if (r.hidden) return;
      var key = r.dataset.rack;
      if (key !== last) {
        if (line) line.querySelector(".n").textContent = String(n);
        last = key; n = 0;
        line = document.createElement("tr");
        line.className = "rack-line";
        var td = document.createElement("td"); td.colSpan = 7;
        var b = document.createElement("b"); b.textContent = r.dataset.rackName || table.dataset.unassigned || "";
        td.appendChild(b);
        if (r.dataset.rowName) td.appendChild(document.createTextNode(" · " + r.dataset.rowName));
        var c = document.createElement("span"); c.className = "n"; td.appendChild(document.createTextNode(" "));
        td.appendChild(c);
        line.appendChild(td);
        body.insertBefore(line, r);
      }
      n++;
    });
    if (line) line.querySelector(".n").textContent = String(n);
  }

  function chips() {
    if (!chipsBox) return;
    Array.prototype.slice.call(chipsBox.querySelectorAll(".fchip")).forEach(function (c) { c.remove(); });
    view.f.forEach(function (v) {
      var o = opts.filter(function (x) { return x.value === v; })[0];
      if (!o) return;
      var b = document.createElement("button");
      b.type = "button"; b.className = "fchip"; b.dataset.value = v;
      b.setAttribute("aria-label", fill(chipsBox.dataset.remove, "§", o.dataset.label));
      b.appendChild(document.createTextNode(o.dataset.label + " "));
      var x = document.createElement("span"); x.setAttribute("aria-hidden", "true"); x.textContent = "×";
      b.appendChild(x);
      chipsBox.insertBefore(b, clearAll);
    });
    chipsBox.hidden = view.f.length === 0;
  }

  function apply(keepUrl) {
    var text = view.q.trim().toLowerCase();
    var byKind = {};
    view.f.forEach(function (v) { (byKind[kindOf(v)] = byKind[kindOf(v)] || []).push(v); });
    var n = 0, total = 0;
    rows.forEach(function (r) {
      var inScope = view.state === "archived" ? r.dataset.state === "archived" : r.dataset.state !== "archived";
      if (inScope) total++;
      var ok = matches(r, text, byKind);
      r.hidden = !ok;
      if (ok) n++;
    });
    rows.sort(cmp);
    var frag = document.createDocumentFragment();
    rows.forEach(function (r) { frag.appendChild(r); });
    body.appendChild(frag);
    rackLines();
    // Headings: the sorted one says so to a screen reader.
    Array.prototype.slice.call(table.querySelectorAll("th[data-sort]")).forEach(function (th) {
      if (th.dataset.sort === view.sort) th.setAttribute("aria-sort", view.desc ? "descending" : "ascending");
      else th.removeAttribute("aria-sort");
    });
    if (sortSel) sortSel.value = view.sort;
    stateBtns.forEach(function (b) { b.setAttribute("aria-pressed", b.dataset.state === view.state ? "true" : "false"); });
    opts.forEach(function (o) { o.checked = view.f.indexOf(o.value) >= 0; });
    if (label) label.textContent = label.dataset.l + (view.f.length ? " · " + view.f.length : "");
    var btn = document.getElementById("filterBtn");
    if (btn) { if (view.f.length) btn.setAttribute("data-active", ""); else btn.removeAttribute("data-active"); }
    chips();
    if (shown) { shown.hidden = false; shown.textContent = fill(fill(shown.dataset.template, "§", n), "¤", total); }
    if (none) {
      none.hidden = n > 0;
      var cs = document.getElementById("pClearSearch"), cf = document.getElementById("pClearFilters");
      if (cs) cs.hidden = !text;
      if (cf) cf.hidden = !(view.f.length || view.state);
    }
    if (table) table.hidden = n === 0;
    if (!keepUrl) toUrl();
    update();
  }

  // The view in the address: q, state, f (several) and sort ("-" in front for the other direction). Only these
  // keys are written, and only values offered on the page are read back.
  function toUrl() {
    var p = new URLSearchParams();
    if (view.q.trim()) p.set("q", view.q.trim());
    if (view.state) p.set("state", view.state);
    view.f.forEach(function (v) { p.append("f", v); });
    if (view.sort !== "name" || view.desc) p.set("sort", (view.desc ? "-" : "") + view.sort);
    var s = p.toString();
    try { history.replaceState(history.state, "", location.pathname + (s ? "?" + s : "")); } catch (e) { /* none */ }
  }
  function fromUrl() {
    var p = new URLSearchParams(location.search);
    view.q = (p.get("q") || "").slice(0, 100);
    var st = p.get("state") || "";
    view.state = stateBtns.some(function (b) { return b.dataset.state === st; }) ? st : "";
    var offered = opts.map(function (o) { return o.value; });
    view.f = p.getAll("f").filter(function (v, i, a) { return offered.indexOf(v) >= 0 && a.indexOf(v) === i; });
    var s = p.get("sort") || "name";
    view.desc = s.charAt(0) === "-";
    if (view.desc) s = s.slice(1);
    view.sort = SORTS.indexOf(s) >= 0 ? s : "name";
    if (q) q.value = view.q;
  }

  // Phone: "Actions" opens the rest of the actions above the fixed bar. Escape or a tap elsewhere closes it.
  function setMenu(open) {
    if (!menuBtn || !bar) return;
    bar.classList.toggle("menu-open", open);
    menuBtn.setAttribute("aria-expanded", open ? "true" : "false");
  }
  if (menuBtn) {
    menuBtn.addEventListener("click", function () {
      var open = !bar.classList.contains("menu-open");
      setMenu(open);
      if (open) { var f = acts && acts.querySelector("button:not([hidden]), select"); if (f) f.focus(); }
    });
    document.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape" && bar.classList.contains("menu-open")) { setMenu(false); menuBtn.focus(); }
    });
    document.addEventListener("click", function (ev) { if (!bar.contains(ev.target)) setMenu(false); });
    bar.addEventListener("focusout", function (ev) { if (ev.relatedTarget && !bar.contains(ev.relatedTarget)) setMenu(false); });
  }

  if (filter && body && table) {
    filter.hidden = false;
    if (states) states.hidden = false;
    table.classList.add("js");
    fromUrl();
    var timer = null;
    if (q) q.addEventListener("input", function () {
      clearTimeout(timer);
      timer = setTimeout(function () { view.q = q.value; apply(); }, 120);
    });
    opts.forEach(function (o) {
      o.addEventListener("change", function () {
        view.f = view.f.filter(function (v) { return v !== o.value; });
        if (o.checked) view.f.push(o.value);
        apply();
      });
    });
    if (chipsBox) chipsBox.addEventListener("click", function (e) {
      var c = e.target.closest(".fchip");
      if (!c) return;
      view.f = view.f.filter(function (v) { return v !== c.dataset.value; });
      apply();
      if (q) q.focus();
    });
    function clearFilters() { view.f = []; view.state = ""; apply(); }
    if (clearAll) clearAll.addEventListener("click", clearFilters);
    var cf = document.getElementById("pClearFilters"), cs = document.getElementById("pClearSearch");
    if (cf) cf.addEventListener("click", clearFilters);
    if (cs) cs.addEventListener("click", function () { view.q = ""; if (q) { q.value = ""; q.focus(); } apply(); });
    stateBtns.forEach(function (b) {
      b.addEventListener("click", function () { view.state = b.dataset.state; apply(); });
    });
    Array.prototype.slice.call(table.querySelectorAll("th[data-sort] button")).forEach(function (btn) {
      btn.addEventListener("click", function () {
        var k = btn.closest("th").dataset.sort;
        if (view.sort === k) view.desc = !view.desc; else { view.sort = k; view.desc = false; }
        apply();
      });
    });
    if (sortSel) sortSel.addEventListener("change", function () { view.sort = sortSel.value; view.desc = false; apply(); });
    // A long list of racks gets a box that narrows it.
    var find = document.querySelector(".f-find");
    if (find) find.addEventListener("input", function () {
      var t = find.value.trim().toLowerCase();
      Array.prototype.slice.call(document.querySelectorAll(".f-racks .fopt")).forEach(function (l) {
        l.hidden = !!t && l.textContent.toLowerCase().indexOf(t) < 0;
      });
    });
    // The filter menu closes on a click outside and with Escape, as on Status.
    if (pop) {
      document.addEventListener("click", function (e) { if (pop.open && !pop.contains(e.target)) pop.open = false; });
      pop.addEventListener("keydown", function (e) {
        if (e.key === "Escape" && pop.open) { e.stopPropagation(); pop.open = false; pop.querySelector("summary").focus(); }
      });
    }
    // A ticked archived printer (after a failed export, say) stays in sight.
    if (!view.state && picks.some(function (p) { return p.checked && p.dataset.archived; })) view.state = "archived";
    apply(true);
  }
  picks.forEach(function (p) { p.addEventListener("change", update); });
  // The heading's box takes the printers that are shown: a search or a filter narrows what is ticked.
  if (all) all.addEventListener("change", function () {
    picks.forEach(function (p) { if (visible(p)) p.checked = all.checked; });
    update();
  });
  var clear = document.getElementById("selClear");
  if (clear) clear.addEventListener("click", function () { picks.forEach(function (p) { p.checked = false; }); update(); });

  // Export: with scripts a dialog opened from "Export…" in the bar; the fields move into it and stay in the form.
  var exp = document.getElementById("exportOpen"), box = document.getElementById("exportBox");
  var dlg = document.getElementById("exportDlg");
  var useDlg = !!(dlg && box && typeof dlg.showModal === "function");
  if (useDlg) {
    var inner = box.querySelector(".export-body");
    dlg.appendChild(inner);
    box.hidden = true;
    Array.prototype.slice.call(dlg.querySelectorAll("[data-dialog-close]")).forEach(function (b) {
      b.hidden = false;
      b.addEventListener("click", function () { dlg.close(); if (exp) exp.focus(); });
    });
  }
  function openExport() {
    setMenu(false);
    if (useDlg) { if (!dlg.open) dlg.showModal(); } else if (box) box.open = true;
    var f = (useDlg ? dlg : box).querySelector("input[type=password]");
    if (f) f.focus();
  }
  if (exp) exp.addEventListener("click", openExport);
  if (box && box.hasAttribute("open")) openExport();  // came back with an error: the fields are in front again
  update();
})();
