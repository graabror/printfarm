// Rack setup: drag a printer to a rack (ends up last) or drop it on another printer (swaps places).
(function () {
  "use strict";
  var csrf = document.body.dataset.csrf || "";
  var dragged = null;
  var $err = document.getElementById("dragError");
  function place(pid, rack, position) {
    return fetch("/admin/printers/" + encodeURIComponent(pid) + "/place", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
      body: JSON.stringify({ rack_id: rack, position: position }),
    }).then(function (r) {
      if (r.ok) { window.location.reload(); return; }
      return r.json().then(function (j) { $err.textContent = j.detail || String(r.status); $err.hidden = false; });
    });
  }
  document.querySelectorAll(".slot").forEach(function (el) {
    el.addEventListener("dragstart", function (e) { dragged = el; el.classList.add("dragging"); e.dataTransfer.setData("text/plain", el.dataset.printer); });
    el.addEventListener("dragend", function () { el.classList.remove("dragging"); });
  });
  document.querySelectorAll(".slots").forEach(function (zone) {
    zone.addEventListener("dragover", function (e) { e.preventDefault(); zone.classList.add("over"); });
    zone.addEventListener("dragleave", function () { zone.classList.remove("over"); });
    zone.addEventListener("drop", function (e) {
      e.preventDefault();
      zone.classList.remove("over");
      if (!dragged) return;
      var target = e.target.closest(".slot");
      var rack = zone.dataset.rack || null;
      var position = null;
      if (target && target !== dragged && rack) {
        var slots = Array.prototype.slice.call(zone.querySelectorAll(".slot"));
        position = slots.indexOf(target) + 1;
      }
      place(dragged.dataset.printer, rack, position);
    });
  });
})();
