// The attention page: listens to the status stream and, when the list of what needs attention changes, draws the
// page's lists again in place: no reload, the scroll position kept, nothing opening and closing (operator
// 2026-12-21). The page itself is drawn on the server, so it also works without scripts.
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

  // Each group's fold, remembered on this device (operator review 2026-12-09). A group seen for the first time keeps
  // the state the page gave it, and from then on only a person changes it: a folded group never opens by itself,
  // when new items come or the group's size changes; its count still follows the page. So a group of printers with
  // no contact that was first seen small, and saved open, stays open as it grows: that is the operator's rule
  // (Kvalitet N1), and a person folds it once. The key is the reason's key (attn.*), never the words or the order.
  // The folds are kept in a small cookie the server reads, so the page is drawn with them and no group opens and
  // closes after loading (operator 2026-12-21). Only the page's own keys go in it: "attn.off:c/app:o".
  var KEY = "pf-attn-fold", OK_KEY = /^(?:attn\.[a-z0-9_.]{1,60}|count\.attention|plates|stock|app|projects)$/;
  var folds = {};
  (document.cookie.split("; ").filter(function (c) { return c.indexOf(KEY + "=") === 0; })[0] || "")
    .slice(KEY.length + 1).split("/").forEach(function (part) {
      var i = part.lastIndexOf(":"), k = part.slice(0, i), v = part.slice(i + 1);
      if (OK_KEY.test(k) && (v === "o" || v === "c")) folds[k] = v === "o" ? "open" : "closed";
    });
  try {  // folds saved before 1.0.26 were in localStorage; brought over once
    var old = JSON.parse(localStorage.getItem(KEY) || "{}") || {};
    Object.keys(old).forEach(function (k) { if (!(k in folds)) folds[k] = old[k]; });
    localStorage.removeItem(KEY);
  } catch (e) { /* private mode */ }
  function saveFolds() {
    var v = Object.keys(folds).filter(function (k) { return OK_KEY.test(k); }).slice(0, 60)
      .map(function (k) { return k + ":" + (folds[k] === "open" ? "o" : "c"); }).join("/");
    document.cookie = KEY + "=" + v + "; path=/attention; max-age=31536000; samesite=lax";
  }
  function wireFolds() {
    document.querySelectorAll("details[data-fold]").forEach(function (d) {
      var k = d.getAttribute("data-fold");
      if (folds[k] === "open") d.open = true;
      else if (folds[k] === "closed") d.open = false;
      else folds[k] = d.open ? "open" : "closed";
      if (d.dataset.foldWired) return;
      d.dataset.foldWired = "1";
      d.addEventListener("toggle", function () { folds[k] = d.open ? "open" : "closed"; saveFolds(); });
    });
    saveFolds();
  }
  wireFolds();

  // A form that is really sent (not one waiting in its confirmation, which common.js has stopped) keeps the page
  // as it is until the next page comes.
  document.addEventListener("submit", function (e) { if (!e.defaultPrevented) e.target.setAttribute("data-busy", ""); });

  // Review 2026-11-25, finding 28: do not change the list while the operator is in it (focus in <main>). Then a
  // button "The list has changed – update" is shown instead, and the operator chooses when. Nor while a
  // confirmation is open, or a form is being sent.
  var notice = null, timer = null, last = shown, DELAY = 2000;
  function dropNotice() { if (notice) { notice.remove(); notice = null; } }
  // Wait about 2 s after the last change, so a code that comes and goes gives one update, not many.
  function check() {
    var s = sig();
    if (s === shown) { clearTimeout(timer); timer = null; last = s; dropNotice(); return; }
    if (s !== last || !timer) { last = s; clearTimeout(timer); timer = setTimeout(update, DELAY); }
  }
  function update() {
    timer = null;
    if (sig() === shown || document.querySelector("form[data-busy], dialog[open]")) return;
    var a = document.activeElement, main = document.querySelector("main");
    if (!(a && a !== document.body && main && main.contains(a))) { refresh(); return; }
    if (notice) return;
    notice = document.createElement("p");
    notice.className = "attn-changed";
    notice.setAttribute("role", "status");
    var b = document.createElement("button");
    b.type = "button"; b.className = "btn";
    b.textContent = body.dataset.attnChanged || "Update";
    b.addEventListener("click", function () { refresh(true); });
    notice.appendChild(b);
    main.insertBefore(notice, main.firstChild);
  }
  // Fetch the page and put its lists in place of these. The forms on the cards are plain forms: their confirmation
  // (common.js) listens on the document, so the new ones work as the old did. Anything unexpected: a full reload.
  var fetching = false;
  function refresh(byHand) {
    if (fetching) return;
    fetching = true;
    var want = sig();
    fetch("/attention", { credentials: "same-origin", headers: { Accept: "text/html" } }).then(function (r) {
      if (!r.ok || new URL(r.url).pathname !== "/attention") throw new Error("not the page");
      return r.text();
    }).then(function (html) {
      var doc = new DOMParser().parseFromString(html, "text/html");
      var parts = document.querySelectorAll("[data-attn-swap]");
      // The plates have their own script, loaded only when there are plates: a change there needs the whole page.
      if (!parts.length || !doc.querySelector("[data-attn-swap]") ||
          !!doc.querySelector("[data-plates]") !== !!document.querySelector("[data-plates]")) throw new Error("reload");
      var y = window.scrollY;
      parts.forEach(function (el) {
        var n = doc.querySelector('[data-attn-swap="' + el.getAttribute("data-attn-swap") + '"]');
        if (n) el.replaceWith(document.importNode(n, true));
      });
      var nb = doc.getElementById("navAttn"), b = document.getElementById("navAttn");  // the count in the menu
      if (nb && b) { b.textContent = nb.textContent; b.hidden = nb.hidden; b.setAttribute("aria-label", nb.getAttribute("aria-label") || ""); }
      if (window.pfLocalize) window.pfLocalize(document.querySelector("main"));
      wireFolds();
      shown = want; last = want;
      var hadFocus = notice && notice.contains(document.activeElement);
      dropNotice();
      if (hadFocus || byHand) { var main = document.querySelector("main"); if (main) main.focus({ preventScroll: true }); }
      window.scrollTo(window.scrollX, y);
      fetching = false;
      check();
    }).catch(function () { location.reload(); });
  }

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
