// The attention page: listens to the status stream and reloads the page when the list of what needs attention
// changes. The page itself is drawn on the server, so it also works without scripts.
(function () {
  "use strict";
  var body = document.body;
  var shown = body.dataset.attnSig || "";
  var tiles = {};
  function sig() {
    return Object.keys(tiles).map(function (k) { return tiles[k]; })
      .filter(function (p) { return p.attention; })
      .map(function (p) { return p.id + ":" + (p.attention_text || []).join("|"); })
      .sort().join(";");
  }
  // Review 2026-11-25, finding 28: do not reload the page while the operator is in the list (focus in
  // <main>). Then a button "The list has changed – update" is shown instead, and the operator chooses when.
  var notice = null;
  function check() {
    if (sig() === shown || document.querySelector("form[data-busy]")) return;
    var a = document.activeElement, main = document.querySelector("main");
    if (!(a && a !== document.body && main && main.contains(a))) { location.reload(); return; }
    if (notice) return;
    notice = document.createElement("p");
    notice.className = "attn-changed";
    notice.setAttribute("role", "status");
    var b = document.createElement("button");
    b.type = "button"; b.className = "btn";
    b.textContent = body.dataset.attnChanged || "Oppdater";
    b.addEventListener("click", function () { location.reload(); });
    notice.appendChild(b);
    main.insertBefore(notice, main.firstChild);
  }
  // Each group's fold, remembered on this device (operator review 2026-12-09). A group seen for the first time keeps
  // the state the page gave it, and from then on only a person changes it: a folded group never opens by itself,
  // when new items come or the group's size changes; its count still follows the page. So a group of printers with
  // no contact that was first seen small, and saved open, stays open as it grows: that is the operator's rule
  // (Kvalitet N1), and a person folds it once. The key is the reason's key (attn.*), never the words or the order.
  var KEY = "pf-attn-fold", folds = {};
  try { folds = JSON.parse(localStorage.getItem(KEY) || "{}") || {}; } catch (e) { folds = {}; }
  function saveFolds() { try { localStorage.setItem(KEY, JSON.stringify(folds)); } catch (e) { /* private mode */ } }
  document.querySelectorAll("details[data-fold]").forEach(function (d) {
    var k = d.getAttribute("data-fold");
    if (folds[k] === "open") d.open = true;
    else if (folds[k] === "closed") d.open = false;
    else folds[k] = d.open ? "open" : "closed";
    d.addEventListener("toggle", function () { folds[k] = d.open ? "open" : "closed"; saveFolds(); });
  });
  saveFolds();
  document.addEventListener("submit", function (e) { e.target.setAttribute("data-busy", ""); });
  // Only the fields this page reads come on its stream (performance review 2026-12-09, M1).
  var es = new EventSource("/events?only=attention");
  es.addEventListener("snapshot", function (ev) {
    tiles = {};
    (JSON.parse(ev.data).tiles || []).forEach(function (p) { tiles[p.id] = p; });
    check();
  });
  es.addEventListener("update", function (ev) {
    var u = JSON.parse(ev.data);
    (u.patches || u.tiles || []).forEach(function (q) {
      var p = Object.assign({}, tiles[q.id] || {}, q);
      (q._del || []).forEach(function (k) { delete p[k]; });
      tiles[q.id] = p;
    });
    (u.removed || []).forEach(function (id) { delete tiles[id]; });
    check();
  });
})();
