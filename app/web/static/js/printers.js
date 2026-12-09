// Settings › Printers: one selection for every action on several printers (feedback #33), with select all and a
// count, plus search and filters. Without scripts every printer is shown and the actions still work; only the
// bar's buttons stay visible all the time and the count is the server's.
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
  var rows = Array.prototype.slice.call(document.querySelectorAll(".prow"));
  var filter = document.querySelector(".plist-filter");
  var q = document.getElementById("pSearch"), fm = document.getElementById("pModel"),
      fr = document.getElementById("pRack"), fs = document.getElementById("pState"), sortSel = document.getElementById("pSort");
  var pop = document.getElementById("filterPop"), label = document.getElementById("filterLabel");
  var shown = document.getElementById("pShown");
  var none = document.getElementById("pNoMatch");
  var archivedPart = document.querySelector(".archived-printers");

  function visible(p) { var r = p.closest(".prow"); return !r || !r.hidden; }

  function update() {
    var n = picks.filter(function (p) { return p.checked; }).length;
    var shown = picks.filter(visible);
    var nShown = shown.filter(function (p) { return p.checked; }).length;
    if (count) count.textContent = n ? count.dataset.template.replace("§", String(n)) : "";
    if (bar) bar.classList.toggle("has-selection", n > 0);
    if (n === 0) setMenu(false);
    // Restore only when an archived printer is among the ticked ones (operator 2026-12-09).
    if (restore) restore.hidden = !picks.some(function (p) { return p.checked && p.dataset.archived; });
    if (all) {
      all.checked = nShown > 0 && nShown === shown.length;
      all.indeterminate = nShown > 0 && nShown < shown.length;
    }
    picks.forEach(function (p) { var r = p.closest(".prow"); if (r) r.classList.toggle("selected", p.checked); });
  }

  function matches(r, text, m, rk, st) {
    if (text && r.dataset.name.indexOf(text) < 0) return false;
    if (m) {
      var parts = m.split(":");  // v:<vendor> or m:<vendor>:<model>
      if (r.dataset.vendor !== parts[1]) return false;
      if (parts[0] === "m" && r.dataset.model !== parts.slice(2).join(":")) return false;
    }
    if (rk) {
      if (rk === "-") { if (r.dataset.rack !== "-") return false; }
      else if (rk.indexOf("row:") === 0) { if (r.dataset.row !== rk.slice(4)) return false; }
      else if (r.dataset.rack !== rk.slice(2)) return false;
    }
    // "Archived" shows only the archived part; another state only the printers in use.
    if (st && r.dataset.state !== st) return false;
    return true;
  }

  function applyFilter() {
    var text = (q && q.value || "").trim().toLowerCase();
    var m = fm ? fm.value : "", rk = fr ? fr.value : "", st = fs ? fs.value : "";
    var n = 0, total = rows.length;
    rows.forEach(function (r) {
      var ok = matches(r, text, m, rk, st);
      r.hidden = !ok;
      if (ok) n++;
    });
    var active = (m ? 1 : 0) + (rk ? 1 : 0) + (st ? 1 : 0);
    if (label) label.textContent = label.dataset.l + (active ? " (" + active + ")" : "");
    var btn = document.getElementById("filterBtn");
    if (btn) { if (active) btn.setAttribute("data-active", ""); else btn.removeAttribute("data-active"); }
    if (archivedPart) {
      var anyArchived = rows.some(function (r) { return !r.hidden && r.closest(".archived-printers"); });
      archivedPart.hidden = (text || m || rk || st) && !anyArchived;
      if (st === "archived") archivedPart.open = true;
    }
    if (none) none.hidden = n > 0;
    if (shown) shown.textContent = (text || active) ? shown.dataset.template.replace("§", n).replace("¤", total) : "";
    update();
  }

  // Sort inside each list (in use, archived). By name, rack and position, model, or last contact (newest first,
  // never seen last). The order is remembered in this browser.
  function sortKey(r, by) {
    if (by === "rack") return r.dataset.rackSort + "|" + r.dataset.sname;
    if (by === "model") return r.dataset.vendor + "|" + r.dataset.model.toLowerCase() + "|" + r.dataset.sname;
    if (by === "seen") return String(9999999999 - Number(r.dataset.seen || 0)).padStart(10, "0") + "|" + r.dataset.sname;
    return r.dataset.sname;
  }
  function applySort() {
    var by = sortSel ? sortSel.value : "name";
    document.querySelectorAll(".plist").forEach(function (list) {
      Array.prototype.slice.call(list.children)
        .map(function (r) { return { r: r, k: sortKey(r, by) }; })
        .sort(function (a, b) { return a.k < b.k ? -1 : a.k > b.k ? 1 : 0; })
        .forEach(function (x) { list.appendChild(x.r); });
    });
    try { localStorage.setItem("pf-printers-sort", by); } catch (e) { /* no storage */ }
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

  if (filter) {
    filter.hidden = false;
    if (q) q.addEventListener("input", applyFilter);
    [fm, fr, fs].forEach(function (el) { if (el) el.addEventListener("change", applyFilter); });
    var clearF = document.getElementById("filterClear");
    if (clearF) clearF.addEventListener("click", function () {
      [fm, fr, fs].forEach(function (el) { if (el) el.value = ""; });
      applyFilter();
    });
    if (sortSel) {
      try { var saved = localStorage.getItem("pf-printers-sort"); if (saved) sortSel.value = saved; } catch (e) { /* none */ }
      if (!sortSel.value) sortSel.value = "name";
      sortSel.addEventListener("change", applySort);
      applySort();
    }
    // The filter menu closes on a click outside and with Escape, as on Status.
    if (pop) {
      document.addEventListener("click", function (e) { if (pop.open && !pop.contains(e.target)) pop.open = false; });
      pop.addEventListener("keydown", function (e) {
        if (e.key === "Escape" && pop.open) { e.stopPropagation(); pop.open = false; pop.querySelector("summary").focus(); }
      });
    }
  }
  picks.forEach(function (p) { p.addEventListener("change", update); });
  // "Select all" takes the printers that are shown: a search narrows what is ticked.
  if (all) all.addEventListener("change", function () {
    picks.forEach(function (p) { if (visible(p)) p.checked = all.checked; });
    update();
  });
  var clear = document.getElementById("selClear");
  if (clear) clear.addEventListener("click", function () { picks.forEach(function (p) { p.checked = false; }); update(); });
  var exp = document.getElementById("exportOpen"), box = document.getElementById("exportBox");
  if (exp && box) exp.addEventListener("click", function () {
    setMenu(false);
    box.open = true;
    var f = box.querySelector("input[type=password]");
    if (f) f.focus();
  });
  update();
})();
