// Rack setup: put a printer on a level of a rack. Three ways that do the same: drag it, tap it and then tap
// where it goes, or move the chosen one with the arrow keys. A printer dropped on another takes its place and
// the others move along; dropped on the row itself it ends up last.
(function () {
  "use strict";
  var csrf = document.body.dataset.csrf || "";
  var dragged = null, chosen = null;
  var $err = document.getElementById("dragError"), $live = document.getElementById("rackLive");
  var KEEP = "pf-rack-moved";

  function slotsOf(zone) { return Array.prototype.slice.call(zone.querySelectorAll(".slot")); }
  function place(el, zone, position) {
    var level = zone.dataset.level ? Number(zone.dataset.level) : null;
    return fetch("/admin/printers/" + encodeURIComponent(el.dataset.printer) + "/place", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
      body: JSON.stringify({ rack_id: zone.dataset.rack || null, level: level, position: position }),
    }).then(function (r) {
      if (r.ok) {
        try { sessionStorage.setItem(KEEP, JSON.stringify({ id: el.dataset.printer, name: el.dataset.name || "" })); } catch (e) { /* no storage */ }
        window.location.reload();
        return;
      }
      return r.json().then(function (j) { $err.textContent = j.detail || String(r.status); $err.hidden = false; });
    });
  }
  // The place a printer gets when it is put where ``target`` stands (1 = first in the row).
  function placeOf(zone, target) { return slotsOf(zone).indexOf(target) + 1; }
  function choose(el) {
    if (chosen) { chosen.classList.remove("chosen"); chosen.setAttribute("aria-pressed", "false"); }
    chosen = el === chosen ? null : el;
    if (chosen) { chosen.classList.add("chosen"); chosen.setAttribute("aria-pressed", "true"); }
  }

  // After a move the page is read again: put the focus back on the printer and say what happened.
  try {
    var kept = JSON.parse(sessionStorage.getItem(KEEP) || "null");
    sessionStorage.removeItem(KEEP);
    if (kept) {
      var again = document.querySelector('.slot[data-printer="' + String(kept.id).replace(/"/g, "") + '"]');
      if (again) again.focus();
      if ($live) $live.textContent = ($live.dataset.moved || "").replace("{name}", kept.name);
    }
  } catch (e) { /* no storage */ }

  document.querySelectorAll(".slot").forEach(function (el) {
    el.addEventListener("dragstart", function (e) { dragged = el; el.classList.add("dragging"); e.dataTransfer.setData("text/plain", el.dataset.printer); });
    el.addEventListener("dragend", function () { el.classList.remove("dragging"); dragged = null; });
    el.addEventListener("click", function (e) {
      e.stopPropagation();
      if (chosen && chosen !== el) { place(chosen, el.closest(".slots"), placeOf(el.closest(".slots"), el)); return; }
      choose(el);
    });
    el.addEventListener("keydown", function (e) {
      var zone = el.closest(".slots"), row = slotsOf(zone), i = row.indexOf(el);
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); el.click(); return; }
      if (e.key === "Escape" && chosen) { choose(chosen); return; }
      if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
        var j = i + (e.key === "ArrowLeft" ? -1 : 1);
        if (j < 0 || j >= row.length) return;
        e.preventDefault();
        place(el, zone, j + 1);
      } else if (e.key === "ArrowUp" || e.key === "ArrowDown") {
        // The rows of the same rack, the top level first.
        var shelves = zone.closest(".shelves");
        if (!shelves) return;
        var zones = Array.prototype.slice.call(shelves.querySelectorAll(".slots"));
        var to = zones[zones.indexOf(zone) + (e.key === "ArrowUp" ? -1 : 1)];
        if (!to) return;
        e.preventDefault();
        place(el, to, Math.min(i + 1, slotsOf(to).length + 1));
      }
    });
  });
  document.querySelectorAll(".slots").forEach(function (zone) {
    zone.addEventListener("dragover", function (e) { e.preventDefault(); zone.classList.add("over"); });
    zone.addEventListener("dragleave", function () { zone.classList.remove("over"); });
    zone.addEventListener("drop", function (e) {
      e.preventDefault();
      zone.classList.remove("over");
      if (!dragged) return;
      var target = e.target.closest(".slot");
      place(dragged, zone, target && target !== dragged ? placeOf(zone, target) : null);
    });
    // A tap on the row itself puts the chosen printer last in it.
    zone.addEventListener("click", function () { if (chosen) place(chosen, zone, null); });
  });
})();
