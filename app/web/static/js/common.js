// A decimal number with the page's decimal sign: "0.4" in English, "0,4" in Norwegian and Ukrainian, as dec()
// in the templates (final design check of 1.0.11).
window.pfDec = function (v) {
  var s = String(v);
  return (document.documentElement.lang || "en").slice(0, 2) === "en" ? s : s.replace(/(\d)\.(\d)/g, "$1,$2");  // only a point between digits
};

// Shared by all pages: theme choice, confirmation before actions and a block against double submission.
(function () {
  "use strict";
  var root = document.documentElement;

  function currentTheme() {
    if (root.hasAttribute("data-palette-on")) return "custom";  // own colours, this device's or the farm's
    try { return localStorage.getItem("pf-theme") || "system"; } catch (e) { return "system"; }
  }
  function applyTheme(choice) {
    if (choice !== "custom" && window.pfPalette) window.pfPalette.clear();
    if (choice === "light" || choice === "dark") root.setAttribute("data-theme", choice);
    else if (choice !== "custom") root.removeAttribute("data-theme");
    document.querySelectorAll("#themes [data-theme-choice]").forEach(function (b) {
      b.setAttribute("aria-pressed", String(b.getAttribute("data-theme-choice") === choice));
    });
  }
  var themes = document.getElementById("themes");
  if (themes) {
    applyTheme(currentTheme());
    themes.addEventListener("click", function (e) {
      var b = e.target.closest("[data-theme-choice]");
      if (!b) return;
      var c = b.getAttribute("data-theme-choice");
      if (c === "custom") { applyTheme(c); return; }  // kept only with "Use on this device" (palette.js)
      try { localStorage.setItem("pf-theme", c); } catch (err) { /* no storage */ }
      applyTheme(c);
    });
  }

  // Own colours being tried on the wall (Settings › This device › Try on the wall): a line at the top with Keep and
  // Cancel. theme.js has put them on this page only; Cancel, leaving or reloading the page puts back the own.
  var trial = window.pfPalette && window.pfPalette.trying;
  if (trial && document.body) {
    var bar = document.createElement("div");
    bar.className = "pal-try-bar";
    bar.setAttribute("role", "region");
    bar.setAttribute("aria-label", document.body.getAttribute("data-l-pal-try") || "");
    var p = document.createElement("p");
    p.textContent = document.body.getAttribute("data-l-pal-try") || "";
    var keepBtn = document.createElement("button");
    keepBtn.type = "button"; keepBtn.className = "btn primary";
    keepBtn.textContent = document.body.getAttribute("data-l-pal-keep") || "OK";
    var cancelBtn = document.createElement("button");
    cancelBtn.type = "button"; cancelBtn.className = "btn";
    cancelBtn.textContent = document.body.getAttribute("data-l-pal-cancel") || "Cancel";
    bar.appendChild(p); bar.appendChild(keepBtn); bar.appendChild(cancelBtn);
    document.body.insertBefore(bar, document.body.firstChild);
    keepBtn.addEventListener("click", function () {
      var pal = trial.palette;
      try {
        localStorage.setItem("pf-theme", "custom");
        localStorage.setItem("pf-palette", JSON.stringify({ base: pal.base, vars: pal.vars, more: pal.more, extra: pal.extra }));
        localStorage.setItem("pf-palette-choice", JSON.stringify(trial.choice || {}));
      } catch (err) { /* no storage */ }
      window.pfPalette.trying = null;
      bar.remove();
    });
    cancelBtn.addEventListener("click", function () { window.location.reload(); });
  }

  // Collapsible menu and view options on narrow screens (button with aria-controls).
  document.querySelectorAll(".menu-btn, .tools-btn").forEach(function (btn) {
    var target = document.getElementById(btn.getAttribute("aria-controls"));
    if (!target) return;
    btn.addEventListener("click", function () {
      var open = !target.classList.contains("open");
      target.classList.toggle("open", open);
      btn.setAttribute("aria-expanded", String(open));
    });
  });

  // Confirmation first, then the block (the first barrier against double clicks; the server stops the rest).
  // A filter form marked data-auto-submit is sent as soon as one of its lists is changed; the button stays
  // for the search field.
  document.addEventListener("change", function (ev) {
    var sel = ev.target;
    if (sel instanceof HTMLSelectElement && sel.form && sel.form.hasAttribute("data-auto-submit")) sel.form.submit();
  });
  document.addEventListener("submit", function (ev) {
    var form = ev.target;
    if (!(form instanceof HTMLFormElement)) return;
    if (form.dataset.sent) { ev.preventDefault(); return; }
    var msg = form.getAttribute("data-confirm");
    if (msg && !form.dataset.confirmed) {
      ev.preventDefault();
      var submitter = ev.submitter;
      window.pfConfirm({ text: msg, ok: form.getAttribute("data-confirm-ok"), cancel: form.getAttribute("data-confirm-cancel"),
        danger: form.hasAttribute("data-confirm-danger") }).then(function (yes) {
        if (!yes) return;
        form.dataset.confirmed = "1";
        if (form.requestSubmit) form.requestSubmit(submitter && submitter.form === form ? submitter : undefined); else form.submit();
      });
      return;
    }
    delete form.dataset.confirmed;
    if (form.hasAttribute("data-once")) {
      form.dataset.sent = "1";
      form.querySelectorAll("button").forEach(function (b) { b.disabled = true; });
    }
  });
})();

// Times in local time (UI assessment item 2): <time datetime="ISO" data-local="time|datetime|date">. "date"
// (A4, 2026-11-24): only the date, in local time, so a file from 00:30 is not shown on the day before.
// Without scripts the UTC text from the server remains. Progress bars: width from data-w (no inline style,
// CSP). window.pfLocalize(root) is run again when a part of the page is replaced (the job page).
(function () {
  "use strict";
  window.pfLocalize = function (root) {
  root = root || document;
  var today = new Date().toDateString();
  root.querySelectorAll("time[data-local]").forEach(function (el) {
    var d = new Date(el.getAttribute("datetime"));
    if (isNaN(d)) return;
    if (el.getAttribute("data-local") === "date") {
      el.textContent = d.toLocaleDateString(document.documentElement.lang || undefined, { year: "numeric", month: "2-digit", day: "2-digit" });
      return;
    }
    var hm = d.toLocaleTimeString(document.documentElement.lang || undefined, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
    if (el.getAttribute("data-local") === "time" || d.toDateString() === today) { el.textContent = hm; return; }
    // "day": within the coming week the weekday ("Thursday 14:00"), the project's finish (operator 2026-12-08).
    if (el.getAttribute("data-local") === "day" && d > new Date() && d - new Date() < 6 * 86400000) {
      el.textContent = d.toLocaleDateString(document.documentElement.lang || undefined, { weekday: "long" }) + " " + hm;
      return;
    }
    el.textContent = d.toLocaleDateString(document.documentElement.lang || undefined, { day: "numeric", month: "short" }) + " " + hm;
  });
  root.querySelectorAll(".job-progress i[data-w], .stat-bar i[data-w], .proj-bar i[data-w]").forEach(function (i) {
    i.style.width = Math.max(0, Math.min(100, parseFloat(i.getAttribute("data-w")) || 0)) + "%";
  });
  };
  window.pfLocalize(document);
})();

// The first page in the tab has now been shown: later pages are navigation in the app (the start page is used
// only when the app is opened). The wall (/) sets the mark itself after it has checked the start page.
try { if (location.pathname !== "/") sessionStorage.setItem("pf-in-app", "1"); } catch (e) { /* no storage */ }

// Shared confirmation dialog (docs/features/tiles-and-control.md): the safe choice has focus and is the default (Esc =
// no). Used by forms with data-confirm and by the wall. window.pfConfirm({text, ok, cancel, danger}) →
// Promise<bool>.
(function () {
  "use strict";
  var L = document.getElementById("pfL");
  var defOk = L ? L.getAttribute("data-ok") : "OK", defCancel = L ? L.getAttribute("data-cancel") : "Cancel";
  window.pfConfirm = function (o) {
    return new Promise(function (resolve) {
      var dlg = document.createElement("dialog");
      dlg.className = "pf-dialog";
      dlg.setAttribute("aria-labelledby", "pfDlgText");
      var p = document.createElement("p"); p.id = "pfDlgText"; p.textContent = o.text;
      var row = document.createElement("div"); row.className = "actions";
      var no = document.createElement("button"); no.type = "button"; no.className = "btn"; no.textContent = o.cancel || defCancel;
      var yes = document.createElement("button"); yes.type = "button";
      yes.className = o.danger ? "btn danger-fill" : "btn primary"; yes.textContent = o.ok || defOk;
      row.appendChild(no); row.appendChild(yes); dlg.appendChild(p); dlg.appendChild(row);
      document.body.appendChild(dlg);
      var done = function (v) { if (dlg.open) dlg.close(); dlg.remove(); resolve(v); };
      no.addEventListener("click", function () { done(false); });
      yes.addEventListener("click", function () { done(true); });
      dlg.addEventListener("cancel", function (e) { e.preventDefault(); done(false); });
      if (dlg.showModal) dlg.showModal(); else { resolve(window.confirm(o.text)); dlg.remove(); return; }
      no.focus();
    });
  };
  // A short message without a reload (the wall): the same look as the confirmation after forms. Optional:
  // opts = {label, run, ms, error}. Review 2026-11-25, finding 27: the message stays while the pointer or
  // focus is on it, has a close button, and errors (error: true) stay until they are closed and are read as
  // alerts.
  window.pfToast = function (text, opts) {
    opts = opts || {};
    var el = document.getElementById("liveToast");
    if (!el) {
      el = document.createElement("div"); el.id = "liveToast"; el.className = "toast";
      document.body.appendChild(el);
    }
    el.setAttribute("role", opts.error ? "alert" : "status");
    el.setAttribute("aria-live", opts.error ? "assertive" : "polite");
    el.textContent = "";
    var span = document.createElement("span"); span.textContent = text; el.appendChild(span);
    if (opts.label && opts.run) {
      var b = document.createElement("button"); b.type = "button"; b.className = "btn link toast-undo";
      b.textContent = opts.label;
      b.addEventListener("click", function () { el.hidden = true; opts.run(); });
      el.appendChild(b);
    }
    var x = document.createElement("button"); x.type = "button"; x.className = "btn link toast-close";
    x.setAttribute("aria-label", (document.getElementById("pfL") || { getAttribute: function () { return "×"; } }).getAttribute("data-close") || "×");
    x.textContent = "×";
    x.addEventListener("click", function () { el.hidden = true; });
    el.appendChild(x);
    el.hidden = false;
    clearTimeout(el._t);
    if (opts.error) return;
    var arm = function (ms) {
      el._t = setTimeout(function () {
        if (el.matches(":hover") || el.contains(document.activeElement)) arm(2000); else el.hidden = true;
      }, ms);
    };
    if (opts.label && opts.run) {
      // A message with something to press stays until it is closed. When the action has a time limit (Undo
      // for 10 s), the button goes when the time is up and the message stays (hand trial 2026-12-08).
      // Only this message's button: a newer message may have taken the place meanwhile.
      if (opts.ms) { var mine = b; setTimeout(function () { if (mine.parentNode) mine.remove(); }, opts.ms); }
      return;
    }
    arm(opts.ms || 6000);
  };
})();

// A short confirmation after an action: disappears after 8 s, but not while it has focus or the pointer.
(function () {
  "use strict";
  var toast = document.getElementById("toast");
  if (!toast) return;
  var timer = null;
  function hide() { toast.hidden = true; }
  function arm() { clearTimeout(timer); timer = setTimeout(function () {
    if (!toast.matches(":hover") && !toast.contains(document.activeElement)) hide(); else arm();
  }, 8000); }
  toast.querySelector(".toast-close").addEventListener("click", hide);
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && !toast.hidden) hide(); });
  arm();
})();

// Buttons that open and close a <dialog> (for example "Upload" on Files, feedback 10).
document.addEventListener("click", function (e) {
  var open = e.target.closest && e.target.closest("[data-dialog-open]");
  if (open) {
    var d = document.getElementById(open.getAttribute("data-dialog-open"));
    if (d && d.showModal) { d.showModal(); var f = d.querySelector("input:not([type=hidden])"); if (f) f.focus(); }
    return;
  }
  var close = e.target.closest && e.target.closest("[data-dialog-close]");
  if (close) { var dd = close.closest("dialog"); if (dd) dd.close(); }
});

// What the app does in the background (operator 2026-11-28): messages at the bottom right on all pages, not
// in TV view. Ordinary messages disappear after 6 s, "needs you" after at most one minute (the matter is
// under Attention). A batch (one send to several printers) is one message with a progress bar and a status
// line.
(function () {
  "use strict";
  var KEY = "pf.activity", INFO_MS = 6000, NEED_MS = 60000, MAX = 4;
  var toggle = document.getElementById("actToggle");
  if (toggle) {
    try { toggle.checked = localStorage.getItem(KEY) !== "off"; } catch (e) { /* private mode */ }
    toggle.addEventListener("change", function () {
      try { localStorage.setItem(KEY, toggle.checked ? "on" : "off"); } catch (e) { /* private mode */ }
    });
  }
  var stack = document.getElementById("actStack");
  if (!stack) return;
  var L = function (k) { return stack.getAttribute("data-l-" + k) || ""; };
  var seq = -1, boxes = {};
  function infoOn() { try { return localStorage.getItem(KEY) !== "off"; } catch (e) { return true; } }
  function tv() { return !!document.body.dataset.wall; }
  function trim() {
    var items = stack.querySelectorAll(".toast");
    for (var i = 0; items.length - i > MAX; i++) {
      var old = stack.querySelector(".toast:not(.need)") || items[i];
      drop(old);
    }
  }
  function drop(el) {
    if (!el || !el.parentNode) return;
    el.parentNode.removeChild(el);
    Object.keys(boxes).forEach(function (k) { if (boxes[k] === el) delete boxes[k]; });
  }
  function box(level) {
    var el = document.createElement("div");
    el.className = "toast act" + (level === "need" ? " need" : "");
    el.setAttribute("role", level === "need" ? "alert" : "status");
    var body = document.createElement("div"); body.className = "act-body"; el.appendChild(body);
    var x = document.createElement("button"); x.type = "button"; x.className = "btn link toast-close";
    x.setAttribute("aria-label", L("close")); x.textContent = "×";
    x.addEventListener("click", function () { drop(el); });
    el.appendChild(x);
    stack.appendChild(el);
    trim();
    return el;
  }
  function show(e) {
    var el = box(e.level), body = el.querySelector(".act-body");
    var span = document.createElement("span"); span.textContent = e.text; body.appendChild(span);
    if (e.level === "need" && e.href) {
      var a = document.createElement("a"); a.className = "btn link"; a.href = e.href; a.textContent = L("show");
      body.appendChild(a);
    }
    setTimeout(function () { drop(el); }, e.level === "need" ? NEED_MS : INFO_MS);
  }
  function batch(b) {
    var el = boxes[b.id];
    if (!el) {
      if (b.done || !infoOn()) return;
      el = boxes[b.id] = box("info");
      el.classList.add("act-batch");
      el.querySelector(".act-body").innerHTML = '<b class="act-title"></b><div class="act-bar"><i></i></div><span class="act-status"></span>';
      setTimeout(function () { drop(el); }, 3600 * 1000);
    }
    el.querySelector(".act-title").textContent = b.title;
    el.querySelector(".act-status").textContent = b.status;
    el.querySelector(".act-bar i").style.width = Math.round(100 * (b.started + b.stopped) / Math.max(1, b.total)) + "%";
    if (b.done && !el.dataset.ending) { el.dataset.ending = "1"; setTimeout(function () { drop(el); }, INFO_MS); }
  }
  // Polling (operator 2026-12-01): no request when the tab is hidden (asks at once when it is shown again),
  // every 3 seconds while something is in progress (a send that is not finished, or something happened in the
  // last minute), otherwise every 15.
  var FAST = 3000, SLOW = 15000, timer = null, busy = false, lastNews = 0;
  function active() {
    if (Date.now() - lastNews < 60000) return true;
    return Object.keys(boxes).some(function (k) { return boxes[k] && !boxes[k].dataset.ending; });
  }
  function later(ms) {
    clearTimeout(timer);
    timer = document.hidden ? null : setTimeout(poll, ms);
  }
  function poll() {
    timer = null;
    if (busy || document.hidden) return;
    busy = true;
    fetch("/api/activity?after=" + seq, { headers: { Accept: "application/json" }, cache: "no-store" })
      .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
      .then(function (d) {
        var first = seq < 0;
        seq = d.seq;
        if (!first && ((d.events || []).length || (d.batches || []).some(function (b) { return !b.done; }))) lastNews = Date.now();
        if (!tv()) {
          (d.batches || []).forEach(function (b) { if (!first || !b.done) batch(b); });
          (d.events || []).forEach(function (e) {
            if (e.level !== "need" && (!infoOn() || (e.batch && boxes[e.batch]))) return;
            show(e);
          });
        }
        busy = false;
        later(active() && !tv() ? FAST : SLOW);
      })
      .catch(function () { busy = false; later(SLOW); });
  }
  document.addEventListener("visibilitychange", function () {
    if (document.hidden) { clearTimeout(timer); timer = null; } else if (!timer && !busy) poll();
  });
  // A send from this page: follow it closely from the first second
  window.pfActivityNow = function () { lastNews = Date.now(); if (!busy) { clearTimeout(timer); poll(); } };
  poll();
})();


// A "Show" button on every password field, so a person can see what they typed before saving it.
(function () {
  "use strict";
  var body = document.body, show = body.dataset.lPwShow, hide = body.dataset.lPwHide;
  if (!show) return;
  document.querySelectorAll('input[type="password"]').forEach(function (input) {
    var wrap = document.createElement("span"), btn = document.createElement("button");
    wrap.className = "pw-field";
    input.parentNode.insertBefore(wrap, input);
    wrap.appendChild(input);
    btn.type = "button";
    btn.className = "btn pw-toggle";
    btn.textContent = show;
    btn.setAttribute("aria-pressed", "false");
    btn.addEventListener("click", function () {
      var visible = input.type === "password";
      input.type = visible ? "text" : "password";
      btn.textContent = visible ? hide : show;
      btn.setAttribute("aria-pressed", visible ? "true" : "false");
    });
    wrap.appendChild(btn);
    // Never leave a password readable when the form is sent or the page is left in the history
    if (input.form) input.form.addEventListener("submit", function () { input.type = "password"; });
  });
})();

// "Open in OrcaSlicer" (docs/features/slicer-link.md): the app makes an address that is good once, and the
// browser hands it to OrcaSlicer on this PC. A form cannot do it: the page's policy lets a form lead only to
// the app itself.
(function () {
  document.addEventListener("click", function (e) {
    var b = e.target && e.target.closest ? e.target.closest("[data-slicer-open]") : null;
    if (!b || b.disabled) return;
    e.preventDefault();
    b.disabled = true;
    fetch("/print-host/open", {
      method: "POST", cache: "no-store",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": b.getAttribute("data-csrf") || "" },
      body: b.getAttribute("data-slicer-open")
    }).then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
      .then(function (d) { b.disabled = false; window.location.href = d.url; })
      .catch(function () { b.disabled = false; b.textContent = b.getAttribute("data-fail") || b.textContent; });
  });
})();

// Settings on a phone: the menu folds to one line with the name of the page, so the page itself is on the
// first screen (operator 2026-12-08). The style sheet shows the line on narrow screens only.
(function () {
  "use strict";
  var b = document.getElementById("settingsToggle"), nav = b && b.parentNode;
  if (!b) return;
  var cur = nav.querySelector('a[aria-current="page"]');
  b.firstChild.textContent = (cur || nav.querySelector("h2")).firstChild.textContent.trim();
  b.hidden = false;
  nav.classList.add("fold");
  b.addEventListener("click", function () {
    b.setAttribute("aria-expanded", nav.classList.toggle("open") ? "true" : "false");
  });
})();

// Sub-menu (operator 2026-12-09, item 21): a Settings page in several sections (<details class="fold-sec"
// data-section id=…>) gets a list of them under its entry in the menu. A click opens the section and jumps to it;
// the section in view is marked. Without scripts the sections still fold, and there is no sub-menu.
(function () {
  "use strict";
  var nav = document.querySelector("nav.settings-nav");
  var cur = nav && nav.querySelector('a[aria-current="page"]');
  var secs = Array.prototype.slice.call(document.querySelectorAll(".settings-main details[data-section][id]"));
  if (!cur || secs.length < 2) return;
  var ul = document.createElement("ul");
  ul.className = "settings-sub";
  ul.setAttribute("aria-label", cur.textContent.trim());
  var links = secs.map(function (d) {
    var li = document.createElement("li"), a = document.createElement("a");
    var head = d.querySelector("summary");
    a.href = "#" + d.id;
    a.textContent = (head ? head.textContent : d.id).trim();
    a.addEventListener("click", function () { d.open = true; });
    li.appendChild(a); ul.appendChild(li);
    return a;
  });
  cur.parentNode.insertBefore(ul, cur.nextSibling);
  function mark(i) {
    links.forEach(function (a, j) { if (j === i) a.setAttribute("aria-current", "location"); else a.removeAttribute("aria-current"); });
  }
  // An address with #section opens that section (a link from elsewhere, or after a save)
  function openHash() {
    var d = location.hash && document.getElementById(location.hash.slice(1));
    if (d && d.tagName === "DETAILS") d.open = true;
  }
  openHash();
  window.addEventListener("hashchange", openHash);
  function onScroll() {
    var best = 0;
    secs.forEach(function (d, i) { if (d.getBoundingClientRect().top < window.innerHeight * 0.35) best = i; });
    mark(best);
  }
  window.addEventListener("scroll", onScroll, { passive: true });
  onScroll();
})();

// The Settings menu keeps its place (operator 2026-12-09): on the wide layout the menu scrolls by itself, so
// the next page opens with the menu where it was, and the current page is always in view. Only the menu
// scrolls here, never the page. On the narrow layout the menu is in the page's flow and folds to one line.
(function () {
  "use strict";
  var nav = document.querySelector("nav.settings-nav");
  if (!nav) return;
  var KEY = "pf-settings-nav-top";
  // The menu ends where the window ends (feedback #37): at the top of the page it starts below the top bar, so a
  // height of the whole window put its last pages below the window's edge, out of reach when scrolled over the
  // menu. Its height is what is visible below its top, kept as the page scrolls and the window changes.
  var GAP = 12, queued = false;
  function fit() {
    queued = false;
    if (getComputedStyle(nav).position !== "sticky") { nav.style.maxHeight = ""; return; }
    var top = Math.max(nav.getBoundingClientRect().top, GAP);
    nav.style.maxHeight = Math.max(window.innerHeight - top - GAP, 120) + "px";
  }
  function refit() { if (!queued) { queued = true; window.requestAnimationFrame(fit); } }
  window.addEventListener("scroll", refit, { passive: true });
  window.addEventListener("resize", refit);
  // Something above the menu can change height after load (the "No connection" alert, a closed message), which
  // moves the menu without a scroll or resize (Kvalitet N1): any change in the page's size fits it again.
  if (window.ResizeObserver) new ResizeObserver(refit).observe(document.body);
  function scrolls() { return nav.scrollHeight > nav.clientHeight + 1; }
  function place() {
    fit();
    if (!scrolls()) return;
    try { var top = sessionStorage.getItem(KEY); if (top != null) nav.scrollTop = parseInt(top, 10) || 0; } catch (e) { /* no storage */ }
    var cur = nav.querySelector('a[aria-current="page"]');
    if (!cur) return;
    var navBox = nav.getBoundingClientRect(), box = cur.getBoundingClientRect();
    if (box.top < navBox.top || box.bottom > navBox.bottom) {
      nav.scrollTop += (box.top - navBox.top) - (nav.clientHeight - box.height) / 2;
    }
  }
  nav.addEventListener("click", function (e) {
    if (!e.target.closest("a")) return;
    try { sessionStorage.setItem(KEY, String(nav.scrollTop)); } catch (err) { /* no storage */ }
  });
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", place); else place();
})();

// Drag and drop on every file upload (operator 2026-12-08): a form with a file field takes files dropped on it.
// A form marked data-drop-submit sends at once, on a drop or when files are chosen; any other form gets the
// files in its field and the focus on its button, so nothing is sent without a press.
(function () {
  "use strict";
  function fieldOf(form) { return form.querySelector('input[type="file"]'); }
  function forms() { return document.querySelectorAll("form"); }
  function setup(form) {
    var input = fieldOf(form);
    if (!input || form.dataset.dropReady) return;
    form.dataset.dropReady = "1";
    var depth = 0;
    form.addEventListener("dragenter", function (e) {
      if (!e.dataTransfer || Array.prototype.indexOf.call(e.dataTransfer.types || [], "Files") < 0) return;
      e.preventDefault(); depth++; form.classList.add("pf-drop-over");
    });
    form.addEventListener("dragover", function (e) {
      if (e.dataTransfer && Array.prototype.indexOf.call(e.dataTransfer.types || [], "Files") >= 0) { e.preventDefault(); e.dataTransfer.dropEffect = "copy"; }
    });
    form.addEventListener("dragleave", function () { if (--depth <= 0) { depth = 0; form.classList.remove("pf-drop-over"); } });
    form.addEventListener("drop", function (e) {
      if (!e.dataTransfer || !e.dataTransfer.files || !e.dataTransfer.files.length) return;
      e.preventDefault(); depth = 0; form.classList.remove("pf-drop-over");
      var dt = new DataTransfer();
      Array.prototype.slice.call(e.dataTransfer.files, 0, input.multiple ? 20 : 1).forEach(function (f) { dt.items.add(f); });
      input.files = dt.files;
      input.dispatchEvent(new Event("change", { bubbles: true }));
      if (!form.hasAttribute("data-drop-submit")) {
        var b = form.querySelector('button[type="submit"], button:not([type])');
        if (b) b.focus();
      }
    });
    if (form.hasAttribute("data-drop-submit")) {
      input.addEventListener("change", function () { if (input.files && input.files.length) form.requestSubmit ? form.requestSubmit() : form.submit(); });
    }
  }
  function all() { forms().forEach(setup); }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", all); else all();
  // A file dropped beside a form must not open the file in the browser and leave the app.
  function files(e) { return e.dataTransfer && Array.prototype.indexOf.call(e.dataTransfer.types || [], "Files") >= 0; }
  window.addEventListener("dragover", function (e) { if (files(e) && !e.defaultPrevented) e.preventDefault(); });
  // While a file is dragged over a page that takes it anywhere, "drop the file" is shown over it (.page-drop).
  var dragDepth = 0;
  function dragOff() { dragDepth = 0; document.body.classList.remove("pf-file-drag"); }
  window.addEventListener("dragenter", function (e) {
    if (!files(e) || !document.querySelector("dialog[data-page-drop]")) return;
    dragDepth++; document.body.classList.add("pf-file-drag");
  });
  window.addEventListener("dragleave", function () { if (--dragDepth <= 0) dragOff(); });
  window.addEventListener("dragend", dragOff);
  window.addEventListener("drop", dragOff, true);
  // A drag that leaves the window without a dragleave (another app, Esc) must not leave the overlay up (Kvalitet L3):
  // no drag moves the pointer, so the first pointer move ends it, and so does leaving the tab.
  window.addEventListener("pointermove", function () { if (dragDepth) dragOff(); });
  document.addEventListener("visibilitychange", function () { if (document.hidden) dragOff(); });
  // A page whose upload is in a dialog (data-page-drop, the file archive) takes a file dropped anywhere on it:
  // the dialog opens with the file in its field, and nothing is sent without a press (design review M10).
  window.addEventListener("drop", function (e) {
    if (!files(e) || e.defaultPrevented) return;
    e.preventDefault();
    var dlg = document.querySelector("dialog[data-page-drop]"), form = dlg && dlg.querySelector("form");
    var input = form && fieldOf(form);
    if (!input || !e.dataTransfer.files.length) return;
    var dt = new DataTransfer();
    Array.prototype.slice.call(e.dataTransfer.files, 0, input.multiple ? 20 : 1).forEach(function (f) { dt.items.add(f); });
    input.files = dt.files;
    input.dispatchEvent(new Event("change", { bubbles: true }));
    if (!dlg.open && dlg.showModal) dlg.showModal();
    var b = form.querySelector('button[type="submit"]');
    if (b) b.focus();
  });
})();

// Back on the row or part a form was sent from (#file-12, #part-3): the browser scrolls there, and the focus
// goes there too, so the keyboard and a screen reader go on from the same place (operator 2026-12-08).
(function () {
  function focusTarget() {
    var m = /^#((?:file|part)-\d+)$/.exec(location.hash || "");
    var el = m && document.getElementById(m[1]);
    if (el && el.hasAttribute("tabindex")) el.focus({ preventScroll: true });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", focusTarget); else focusTarget();
})();

// On a phone the bottom bar can be wider than the screen: show the page you are on (on-screen check of 1.0.12, M3).
(function () {
  function showCurrent() {
    var nav = document.querySelector("nav.nav"), cur = nav && nav.querySelector('a[aria-current="page"]');
    if (cur && nav.scrollWidth > nav.clientWidth) nav.scrollLeft = cur.offsetLeft - (nav.clientWidth - cur.offsetWidth) / 2;
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", showCurrent); else showCurrent();
})();

// The printfarm machine's clock against this device's. A Raspberry Pi with no network and no clock of its own
// starts with the last saved time, so logs, jobs, plates and backups get the wrong time. Nothing else breaks:
// update signatures and the printers' certificates do not use dates (docs/operations/deb.md, "The clock").
(function () {
  function two(n) { return (n < 10 ? "0" : "") + n; }
  function stamp(d, utc) {
    return utc ? d.getUTCFullYear() + "-" + two(d.getUTCMonth() + 1) + "-" + two(d.getUTCDate()) + " " + two(d.getUTCHours()) + ":" + two(d.getUTCMinutes()) + ":" + two(d.getUTCSeconds())
      : d.getFullYear() + "-" + two(d.getMonth() + 1) + "-" + two(d.getDate()) + " " + two(d.getHours()) + ":" + two(d.getMinutes());
  }
  function check() {
    var box = document.getElementById("clockWarn");
    if (!box || !box.dataset.now) return;
    var server = parseInt(box.dataset.now, 10) * 1000, here = Date.now();
    if (!(Math.abs(here - server) > 5 * 60 * 1000)) return;
    try { if (sessionStorage.getItem("pfClockSeen") === "1") return; } catch (e) { /* private mode */ }
    // Either clock may be the wrong one: say how far apart they are, and what to do if this device is right
    // (Kvalitet N8). The line itself only for operators and administrators.
    var ps = box.querySelectorAll("p"), mins = Math.round(Math.abs(here - server) / 60000);
    var diff = mins < 120 ? box.dataset.lMin.replace("{n}", mins)
      : mins < 2880 ? box.dataset.lHours.replace("{n}", Math.round(mins / 60)) : box.dataset.lDays.replace("{n}", Math.round(mins / 1440));
    ps[0].textContent = box.dataset.lText.replace("{diff}", diff).replace("{machine}", stamp(new Date(server), false)).replace("{device}", stamp(new Date(here), false));
    if (box.dataset.lFix) {
      var parts = box.dataset.lFix.split("{cmd}"), code = document.createElement("code");
      code.textContent = "sudo date -u -s '" + stamp(new Date(), true) + "'";
      ps[1].textContent = "";
      ps[1].append(parts[0], code, parts.slice(1).join(""));
    } else {
      ps[1].hidden = true;
    }
    box.hidden = false;
    box.querySelector("button").addEventListener("click", function () {
      box.hidden = true;
      try { sessionStorage.setItem("pfClockSeen", "1"); } catch (e) { /* private mode */ }
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", check); else check();
})();

// Search above the Settings menu (docs/design/first-run-and-settings.md, 2d): the server finds the pages this
// person may see whose name or texts hold every word; the hits replace the menu while there is a query.
(function () {
  "use strict";
  var box = document.getElementById("settingsSearch"), q = document.getElementById("settingsQ");
  if (!box || !q || !window.fetch) return;
  var hits = document.getElementById("settingsHits"), count = document.getElementById("settingsCount");
  var nav = box.parentNode, timer = 0, seq = 0;
  box.hidden = false;
  function clear() { hits.textContent = ""; count.textContent = ""; nav.classList.remove("searching"); }
  function show(list, n) {
    if (n !== seq) return;  // an older answer that came late
    hits.textContent = "";
    nav.classList.add("searching");
    // The number goes to the status line (read out); the list itself is not a live region (Kvalitet, part 1).
    count.textContent = list.length ? q.getAttribute("data-count").replace("{n}", String(list.length)) : q.getAttribute("data-none");
    if (!list.length) return;
    list.forEach(function (h) {
      var a = document.createElement("a"); a.href = h.href; a.className = "settings-hit";
      var b = document.createElement("b"); b.textContent = h.title; a.appendChild(b);
      if (h.group) { var g = document.createElement("span"); g.className = "muted small"; g.textContent = " · " + h.group; a.appendChild(g); }
      if (h.snippet) { var s = document.createElement("span"); s.className = "muted small hit-snippet"; s.textContent = h.snippet; a.appendChild(s); }
      hits.appendChild(a);
    });
  }
  q.addEventListener("input", function () {
    clearTimeout(timer);
    var v = q.value.trim();
    if (v.length < 2) { seq++; clear(); return; }
    timer = setTimeout(function () {
      var n = ++seq;
      fetch("/settings/search?q=" + encodeURIComponent(v), { headers: { Accept: "application/json" } })
        .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
        .then(function (d) { show(d.hits || [], n); })
        .catch(function () { if (n === seq) clear(); });
    }, 200);
  });
  q.addEventListener("keydown", function (e) {
    if (e.key === "Escape") { q.value = ""; seq++; clear(); }
    if (e.key === "Enter") { var first = hits.querySelector("a"); if (first) { e.preventDefault(); window.location.href = first.href; } }
  });
})();

// "More" in the bar at the bottom of a phone (docs/design/first-run-and-settings.md, 2d): the pages a feature can
// switch off (Projects, Stock, Statistics) go behind one button, so the bar fits. Without scripts, or on a wide
// screen, they stand in the bar as before. The sheet follows the button in the page, so Tab and a screen reader
// reach it next (Kvalitet, part 1, M1); it is fixed above the bar, so the layout does not change.
(function () {
  "use strict";
  var nav = document.querySelector(".top .nav"), btn = document.getElementById("navMore");
  if (!nav || !btn) return;
  var opts = nav.querySelectorAll("a.nav-opt");
  if (!opts.length) return;
  var sheet = document.createElement("div");
  sheet.className = "menu-more"; sheet.id = "navSheet"; sheet.hidden = true;
  var label = btn.textContent.trim(), here = "";
  opts.forEach(function (a) {
    var c = a.cloneNode(true); c.classList.remove("nav-opt"); sheet.appendChild(c);
    if (a.getAttribute("aria-current") === "page") here = a.textContent.trim();
  });
  if (here) { btn.setAttribute("aria-current", "page"); btn.setAttribute("aria-label", label + ": " + here); }
  btn.after(sheet);
  nav.classList.add("has-more");
  btn.hidden = false;
  function close(back) {
    if (sheet.hidden) return;
    sheet.hidden = true; btn.setAttribute("aria-expanded", "false");
    if (back) btn.focus();
  }
  btn.addEventListener("click", function (e) {
    e.stopPropagation();
    if (!sheet.hidden) { close(false); return; }
    sheet.hidden = false; btn.setAttribute("aria-expanded", "true");
    var first = sheet.querySelector("a"); if (first) first.focus();
  });
  document.addEventListener("click", function (e) { if (!sheet.contains(e.target)) close(false); });
  sheet.addEventListener("focusout", function (e) {
    if (e.relatedTarget && !sheet.contains(e.relatedTarget) && e.relatedTarget !== btn) close(false);
  });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") close(true); });
  // Wider than a phone: the bar shows the pages again and the sheet must not stay open behind it.
  var wide = window.matchMedia ? window.matchMedia("(min-width: 701px)") : null;
  if (wide) {
    var onWide = function () { if (wide.matches) close(false); };
    if (wide.addEventListener) wide.addEventListener("change", onWide); else if (wide.addListener) wide.addListener(onWide);
  }
})();

// Copy a line to paste in a terminal (Settings › Add-ons): the button names the element that holds the line.
(function () {
  "use strict";
  document.querySelectorAll("button[data-copy]").forEach(function (b) {
    b.addEventListener("click", function () {
      var el = document.getElementById(b.getAttribute("data-copy"));
      if (!el) return;
      var text = el.textContent, label = b.textContent;
      function done(attr) { b.textContent = b.getAttribute(attr || "data-copied") || label; setTimeout(function () { b.textContent = label; }, attr ? 4000 : 2000); }
      if (navigator.clipboard && window.isSecureContext) { navigator.clipboard.writeText(text).then(done, function () {}); return; }
      var r = document.createRange(); r.selectNodeContents(el);  // plain HTTP: select it for Ctrl/Cmd+C
      var sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(r);
      var ok = false;
      try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
      done(ok ? null : "data-selected");  // otherwise it is selected, and the button says how to copy it
    });
  });
})();

// The hidden game. Two ways in, both secret: seven quick clicks or taps on the version number on About (or Enter
// seven times when it has the focus), and the code ↑ ↑ ↓ ↓ ← → ← → B A on a keyboard. Only then are its window
// (/snake, in the page's language, which also says where js/snake.js is) and the script fetched, so no other page
// carries them (Kvalitet N1). The farm name in the top bar is a plain link home again (operator 2026-12-18).
(function () {
  "use strict";
  var CLICKS = 7, WINDOW_MS = 7000;
  var CODE = ["arrowup", "arrowup", "arrowdown", "arrowdown", "arrowleft", "arrowright", "arrowleft", "arrowright", "b", "a"];
  var loading = false;
  function open() {
    if (window.pfSnake) { window.pfSnake.open(); return; }
    if (loading) return;
    loading = true;
    fetch("/snake", { credentials: "same-origin" }).then(function (r) {
      if (!r.ok) throw new Error(String(r.status));
      return r.text();
    }).then(function (html) {
      if (!document.getElementById("snakeTpl")) document.body.insertAdjacentHTML("beforeend", html);
      var tpl = document.getElementById("snakeTpl");
      var s = document.createElement("script");
      s.src = tpl.getAttribute("data-script");
      s.onload = function () { loading = false; if (window.pfSnake) window.pfSnake.open(); };
      s.onerror = function () { loading = false; };
      document.head.appendChild(s);
    }).catch(function () { loading = false; });
  }

  // The version on About. The page does not reload between the clicks, so they are counted in memory.
  var tap = document.querySelector("[data-game-tap]");
  if (tap) {
    var taps = [];
    var count = function () {
      var now = Date.now();
      taps = taps.filter(function (t) { return now - t >= 0 && now - t < WINDOW_MS; });
      taps.push(now);
      if (taps.length >= CLICKS) { taps = []; open(); }
    };
    tap.addEventListener("click", function (e) {
      if (e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
      count();
    });
    tap.addEventListener("keydown", function (e) { if (e.key === "Enter" && !e.repeat) count(); });
  }

  // The code on a keyboard. Not while typing in a field, not with a window open, and never on the status wall
  // (where a TV may have a keyboard) or in full screen. The keys are only watched: each one does what it always
  // does, and only the last one, when the whole code is right, opens the game instead.
  var at = 0;
  function quiet(e) {
    if (e.ctrlKey || e.metaKey || e.altKey) return true;
    var el = e.target;
    if (el && el.closest && el.closest("input, textarea, select, [contenteditable]:not([contenteditable=false])")) return true;
    if (document.querySelector("dialog[open]")) return true;
    return !!(window.pfStatus || document.getElementById("fs") || document.fullscreenElement);
  }
  document.addEventListener("keydown", function (e) {
    var k = (e.key || "").toLowerCase();
    if (quiet(e)) { at = 0; return; }
    if (k === CODE[at]) at++;
    else at = k === CODE[0] ? 1 : 0;
    if (at === CODE.length) { at = 0; e.preventDefault(); open(); }
  });
})();
