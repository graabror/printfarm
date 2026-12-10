// Full screen's "Active projects" and "One project" boxes (operator 2026-12-09, item 8; 2026-12-10): a project in
// large type, a new one every 15 seconds (or always the same one), and what needs a person in yellow. The data, with
// its texts ready to show, comes with the board's one data request (/api/fullscreen/data, part "projects") every 30 s. Both are box types of Full
// screen (app/web/full_screen.py), registered below in window.pfFsPanels (docs/features/tiles-and-control.md).
(function () {
  "use strict";
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function w(n) { return Math.max(0, Math.min(100, Number(n) || 0)); }
  // One board may show Active projects and One project side by side: each box is its own instance, with its own
  // timer. o.every: seconds per project (15 when none is given); o.only: one project's id, shown without turning.
  function makeWall(o) {
    var host = null, view = null, live = null, timer = null, data = null, idx = 0, heard = null;
    // A screen reader hears only what newly needs a person, not the whole card at every turn (quality review
    // 2026-12-09, L1); the first load says nothing, so a screen on the wall stays quiet until something happens.
    function announce(d) {
      var now = {}, fresh = [];
      (d.projects || []).forEach(function (p) {
        (p.needs || []).forEach(function (n) {
          var k = p.name + ": " + n;
          now[k] = true;
          if (heard && !heard[k]) fresh.push(k);
        });
      });
      heard = now;
      if (live && fresh.length) live.textContent = fresh.join(". ");
    }
    function list() {
      var ps = (data && data.projects) || [];
      if (!o.only) return ps;
      if (o.only === "first") return ps.slice(0, 1);  // a box dropped without a project chosen: the first active one
      return ps.filter(function (p) { return String(p.id) === String(o.only); });
    }
    function show() {
      if (!view || !data) return;
      var ps = list();
      if (!ps.length) { view.innerHTML = '<p class="pw-empty">' + esc(o.only ? data.gone || data.empty : data.empty) + "</p>"; fit(); return; }
      var p = ps[idx % ps.length];
      var needs = p.needs && p.needs.length ? '<section class="pw-needs" aria-label="' + esc(p.needs_title) + '"><h3>' +
        esc(p.needs_title) + "</h3><ul>" + p.needs.map(function (n) { return "<li>" + esc(n) + "</li>"; }).join("") +
        "</ul></section>" : "";
      view.innerHTML =
        '<article class="pw-card">' +
        '<h2 class="pw-name">' + esc(p.name) + (p.reference ? ' <span class="pw-ref">' + esc(p.reference) + "</span>" : "") + "</h2>" +
        '<p class="pw-count tnum">' + esc(p.count) + "</p>" +
        '<div class="proj-bar pw-bar" aria-hidden="true"><i data-w="' + w(p.pct_good) + '"></i><i class="prog" data-w="' +
        w(p.pct_progress) + '"></i><i class="bad" data-w="' + w(p.pct_rejected) + '"></i></div>' +
        '<p class="pw-sub tnum">' + [p.printing, p.rejected].filter(Boolean).map(esc).join(" · ") + "</p>" +
        '<ul class="pw-facts tnum"><li>' + esc(p.done) + "</li><li>" + esc(p.pace) + "</li><li>" + esc(p.printers) + "</li></ul>" +
        needs +
        (ps.length > 1 ? '<p class="pw-pos tnum">' + ((idx % ps.length) + 1) + " / " + ps.length + "</p>" : "") +
        "</article>";
      // The widths are set from data-w, not written into the markup (no inline styles: the page's CSP).
      view.querySelectorAll("[data-w]").forEach(function (i) { i.style.width = i.getAttribute("data-w") + "%"; });
      fit();
    }
    // The base size follows the box, and steps down until the card fits its height (operator 2026-12-10).
    function fit() {
      if (!host) return;
      var f = Math.max(9, Math.min((host.clientWidth || window.innerWidth) / 40, (host.clientHeight || window.innerHeight) / 24));
      for (var i = 0; i < 30; i++) {
        host.style.fontSize = f.toFixed(1) + "px";
        if (!host.clientHeight || host.scrollHeight <= host.clientHeight + 1 || f <= 6) break;
        f *= 0.92;
      }
    }
    function step() { idx++; show(); }
    return {
      mount: function (el) {
        // The screen's time zone goes to the server in the cookie pf_tz (as on Statistics), so "Done about" is its time.
        try {
          var zone = Intl.DateTimeFormat().resolvedOptions().timeZone || "";
          if (zone) document.cookie = "pf_tz=" + encodeURIComponent(zone) + "; path=/; max-age=31536000; SameSite=Lax";
        } catch (e) { /* no time zone: the machine's is used */ }
        host = el; idx = 0; heard = null;
        host.classList.add("pw-host");
        host.innerHTML = '<div class="pw-view"></div><p class="visually-hidden" role="status" aria-live="polite"></p>';
        view = host.firstChild; live = host.lastChild;
        // "Each project for N seconds"; 15 s when none is given (operator 2026-12-09). One project does not turn.
        if (!o.only) timer = setInterval(step, 1000 * (Number(o.every) >= 5 ? Number(o.every) : 15));
      },
      // The projects come with the board's one data request every 30 s (part "projects"), never on their own.
      data: function (d) { if (d && d.projects && host) { data = d.projects; announce(data); show(); } },
      update: function () {},
      resize: function () { fit(); },
      unmount: function () {
        clearInterval(timer); timer = null;
        if (host) { host.innerHTML = ""; host.style.fontSize = ""; host.classList.remove("pw-host"); }
        host = view = live = null; heard = null;
      }
    };
  }
  // Full screen's box types (app/web/full_screen.py: "projects" and "project"); fullscreen.js makes one per box.
  window.pfFsPanels = window.pfFsPanels || {};
  window.pfFsPanels.projects = { create: function (o) { return makeWall({ every: o && o.every }); } };
  window.pfFsPanels.project = { create: function (o) { return makeWall({ only: (o && o.project) || "first" }); } };
})();
