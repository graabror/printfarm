// Projects (docs/features/projects.md): clearing plates from Attention › Waiting to be cleared. One tap per
// printer, or several ticked at once; no question, and Undo for 10 seconds. The page is read again afterwards.
(function () {
  "use strict";
  var box = document.querySelector("[data-plates]");
  if (!box) return;
  var csrf = box.getAttribute("data-csrf");
  function L(k) { return box.getAttribute("data-l-" + k) || ""; }
  function call(url, body) {
    return fetch(url, { method: "POST", headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return [r.ok, d]; }); });
  }
  function done(res, ids) {
    var d = res[1] || {};
    if (!res[0] || (!d.ok && !(d.undo && d.undo.length))) {
      if (window.pfToast) window.pfToast(d.message || L("network"), { error: true });
      return;
    }
    if (window.pfToast) window.pfToast(d.message || "", { ms: 10000, label: L("undo"), run: function () {
      call("/api/projects/undo", { ids: d.undo || ids }).then(function () { location.reload(); });
    } });
    setTimeout(function () { location.reload(); }, 10500);
    (d.undo || ids).forEach(function (id) {
      var li = box.querySelector('[data-printer-id="' + CSS.escape(id) + '"]');
      if (li) li.hidden = true;
    });
  }
  function picked() {
    return Array.prototype.map.call(box.querySelectorAll("[data-plate-pick]:checked"), function (c) { return c.value; });
  }
  function count() {
    var n = picked().length;
    box.querySelectorAll("[data-plate-bulk]").forEach(function (b) { b.disabled = !n; b.querySelector("[data-n]").textContent = n; });
  }
  box.addEventListener("change", function (e) {
    if (e.target.matches("[data-plate-all]")) {
      box.querySelectorAll("[data-plate-pick]").forEach(function (c) { if (!c.closest("li").hidden) c.checked = e.target.checked; });
    }
    count();
  });
  box.addEventListener("click", function (e) {
    var one = e.target.closest("[data-plate-one]");
    if (one) {
      var a = one.getAttribute("data-plate-one"), id = one.getAttribute("data-for");
      one.disabled = true;
      call("/api/projects/clear", { printer: id, verdict: a === "accept" ? "accepted" : a === "reject" ? "rejected" : null })
        .then(function (res) { done([res[0], Object.assign({ undo: res[0] && res[1].ok ? [id] : [] }, res[1])], [id]); })
        .catch(function () { if (window.pfToast) window.pfToast(L("network"), { error: true }); })
        .then(function () { one.disabled = false; });
      return;
    }
    var bulk = e.target.closest("[data-plate-bulk]");
    if (bulk) {
      var ids = picked();
      if (!ids.length) return;
      bulk.disabled = true;
      call("/api/printers/bulk", { action: bulk.getAttribute("data-plate-bulk"), ids: ids })
        .then(function (res) { done(res, ids); })
        .catch(function () { if (window.pfToast) window.pfToast(L("network"), { error: true }); })
        .then(function () { count(); });
    }
  });
})();
