// Projects (docs/features/projects.md): clearing plates from Attention › Waiting to be cleared and from a project's
// Overview tab. One tap per printer, or several ticked at once; no question, and Undo for 10 seconds. The same
// endpoints as the tile: /api/projects/clear, /api/printers/bulk, /api/projects/undo.
//
// Attention reads the page again afterwards. The Overview tab ([data-live-url]) swaps in its live part instead, and
// reads it again every 15 seconds while nobody is ticking or has focus in it.
(function () {
  "use strict";
  // A link to a folded part of the Projects page (/projects#ppool) opens it.
  function openHash() {
    var el = location.hash.length > 1 && document.getElementById(decodeURIComponent(location.hash.slice(1)));
    if (el && el.tagName === "DETAILS") el.open = true;
  }
  openHash();
  window.addEventListener("hashchange", openHash);
  var box = document.querySelector("[data-plates]");
  if (!box) return;
  var csrf = box.getAttribute("data-csrf");
  var liveUrl = box.getAttribute("data-live-url");
  var busy = 0, lastAct = 0;
  function L(k) { return box.getAttribute("data-l-" + k) || ""; }
  function call(url, body) {
    return fetch(url, { method: "POST", headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return [r.ok, d]; }); });
  }
  function refresh(force) {
    if (!liveUrl) { location.reload(); return; }
    // Not while a request is in flight, boxes are ticked, or a control in the box has the focus. A heading that got
    // the focus after a clear does not stop it (review M1, 2026-12-08).
    var ae = document.activeElement;
    var onControl = ae && box.contains(ae) && ae.matches("input, button, select, a, textarea");
    if (!force && (document.hidden || busy || picked().length || onControl)) return;
    fetch(liveUrl, { headers: { Accept: "text/html" }, cache: "no-store" })
      .then(function (r) { return r.ok ? r.text() : null; })
      .then(function (html) {
        if (html === null) return;
        // Keep the place of the focus: a button that was tapped is gone, so focus goes to the list's heading.
        var had = box.contains(document.activeElement);
        // The Projects page: the parts marked data-live-swap are swapped one by one by their id (the cards, and the
        // shared printers further down the page, outside the box).
        var tpl = document.createElement("template");
        tpl.innerHTML = html;
        var parts = tpl.content.querySelectorAll("[data-live-swap][id]");
        if (parts.length) {
          parts.forEach(function (p) {
            var cur = document.getElementById(p.id);
            if (cur) { cur.innerHTML = p.innerHTML; if (window.pfLocalize) window.pfLocalize(cur); }
          });
        } else {
          box.innerHTML = html;
          if (window.pfLocalize) window.pfLocalize(box);
        }
        count();
        if (had) {
          var h = box.querySelector("#pwait-h") || box.querySelector("#pprn-h") || box.querySelector("h3");
          if (h) { h.setAttribute("tabindex", "-1"); h.focus(); }
        }
      })
      .catch(function () {});
  }
  function done(res, ids) {
    var d = res[1] || {};
    if (!res[0] || (!d.ok && !(d.undo && d.undo.length))) {
      if (window.pfToast) window.pfToast(d.message || L("network"), { error: true });
      return;
    }
    lastAct = Date.now();
    if (window.pfToast) window.pfToast(d.message || "", { ms: 10000, label: L("undo"), run: function () {
      call("/api/projects/undo", { ids: d.undo || ids }).then(function (r) {
        if (r[1] && r[1].message && window.pfToast) window.pfToast(r[1].message, { error: !r[1].ok });
        refresh(true);
      });
    } });
    if (liveUrl) { refresh(true); return; }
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
      busy++;
      var body = { printer: id, verdict: a === "accept" ? "accepted" : a === "reject" ? "rejected" : null };
      var send = function (confirmed) {
        body.confirm = confirmed || null;
        return call("/api/projects/clear", body).then(function (res) {
          var d = res[1] || {};
          // The printer stopped during a print: ask first, naming it and the reason (operator 2026-12-09).
          // The confirmation names the question it answers (d.kind), so a different question is asked again.
          var ask = !res[0] && d.confirm && d.kind && confirmed !== d.kind;
          if (ask && !window.pfConfirm) return [false, { message: d.confirm }];  // never silent
          if (ask) {
            return window.pfConfirm({ text: d.confirm, ok: d.confirm_ok, cancel: L("not-now"), danger: true }).then(function (yes) {
              return yes ? send(d.kind) : null;
            });
          }
          return res;
        });
      };
      send(false)
        .then(function (res) { busy--; if (res) done([res[0], Object.assign({ undo: res[0] && res[1].ok ? [id] : [] }, res[1])], [id]); })
        .catch(function () { busy--; if (window.pfToast) window.pfToast(L("network"), { error: true }); })
        .then(function () { one.disabled = false; });
      return;
    }
    var again = e.target.closest("[data-try-again]");
    if (again) {
      again.disabled = true;
      call("/api/projects/try-again", { part: again.getAttribute("data-try-again"), printer: again.getAttribute("data-for") })
        .then(function (res) {
          if (window.pfToast) window.pfToast((res[1] || {}).message || L("network"), { error: !res[0] });
          refresh(true);
        })
        .catch(function () { if (window.pfToast) window.pfToast(L("network"), { error: true }); });
      return;
    }
    var bulk = e.target.closest("[data-plate-bulk]");
    if (bulk) {
      var ids = picked();
      if (!ids.length) return;
      bulk.disabled = true;
      busy++;
      call("/api/printers/bulk", { action: bulk.getAttribute("data-plate-bulk"), ids: ids })
        .then(function (res) { busy--; done(res, ids); })
        .catch(function () { busy--; if (window.pfToast) window.pfToast(L("network"), { error: true }); })
        .then(function () { count(); });
    }
  });
  if (liveUrl) {
    setInterval(function () { if (Date.now() - lastAct > 3000) refresh(false); }, 15000);
    document.addEventListener("visibilitychange", function () { if (!document.hidden) refresh(false); });
  }
})();
