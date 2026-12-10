// Feedback from all pages: the screenshot is taken first (before the dialog opens, so it is not included),
// then the user writes what it is about. The screenshot is made locally with html2canvas, which is loaded
// only when needed.
(function () {
  "use strict";
  var btn = document.getElementById("feedbackBtn");
  if (!btn) return;
  var L = function (k) { return btn.getAttribute("data-l-" + k) || k; };
  // The address with the file's version in it (assets.py), from the script tag; kept for a year like the others.
  var me = document.querySelector("script[data-lib]");
  var LIB = (me && me.getAttribute("data-lib")) || "/static/vendor/html2canvas-1.4.1/html2canvas.min.js";

  function loadLib() {
    if (window.html2canvas) return Promise.resolve(window.html2canvas);
    return new Promise(function (resolve, reject) {
      var s = document.createElement("script");
      s.src = LIB; s.onload = function () { resolve(window.html2canvas); }; s.onerror = reject;
      document.head.appendChild(s);
    });
  }

  // html2canvas 1.4.1 does not understand color(srgb …), which color-mix() in the style sheet becomes. In the
  // copy of the page (never the real one) such colours are turned into rgba() via CSSOM, which CSP allows.
  var COLOR_PROPS = ["color", "background-color", "border-top-color", "border-right-color", "border-bottom-color",
    "border-left-color", "outline-color", "text-decoration-color", "fill", "stroke", "box-shadow"];
  function toRgba(v) {
    return v.replace(/color\(srgb\s+([\d.e+-]+)\s+([\d.e+-]+)\s+([\d.e+-]+)(?:\s*\/\s*([\d.e+-]+))?\)/g,
      function (_, r, g, b, a) {
        var c = function (x) { return Math.round(Math.max(0, Math.min(1, parseFloat(x))) * 255); };
        return "rgba(" + c(r) + ", " + c(g) + ", " + c(b) + ", " + (a == null ? 1 : parseFloat(a)) + ")";
      });
  }
  function fixColors(doc) {
    var win = doc.defaultView;
    // html2canvas draws the content of closed <details> (menus, "New folder"). Remove it in the copy, so the
    // screenshot shows the page as it looks (feedback 8, 9 and 10).
    doc.querySelectorAll("details:not([open])").forEach(function (d) {
      Array.prototype.slice.call(d.children).forEach(function (c) { if (c.tagName !== "SUMMARY") c.remove(); });
    });
    // html2canvas draws a <summary>'s marker as a list number ("1.", "2." outside the box) and the hidden "Skip to
    // content" link over the farm's name (feedback #36). Neither is on the page as it looks.
    doc.querySelectorAll("summary").forEach(function (sm) { sm.style.listStyle = "none"; });
    doc.querySelectorAll(".skip-link").forEach(function (a) { a.remove(); });
    doc.querySelectorAll("*").forEach(function (node) {
      var cs = win.getComputedStyle(node);
      COLOR_PROPS.forEach(function (prop) {
        var v = cs.getPropertyValue(prop);
        if (v && v.indexOf("color(") >= 0) node.style.setProperty(prop, toRgba(v));
      });
    });
  }

  function screenshot() {
    return loadLib().then(function (h2c) {
      return h2c(document.body, { logging: false, useCORS: false, onclone: fixColors,
        backgroundColor: toRgba(getComputedStyle(document.body).backgroundColor),
        scale: Math.min(1, 1600 / Math.max(1, window.innerWidth)), windowWidth: window.innerWidth,
        x: window.scrollX, y: window.scrollY, width: window.innerWidth, height: window.innerHeight,
        ignoreElements: function (el) { return el.id === "feedbackDlg" || el.classList.contains("toast"); } });
    }).then(function (canvas) {
      return new Promise(function (resolve) { canvas.toBlob(function (b) { resolve({ blob: b, url: canvas.toDataURL("image/png") }); }, "image/png"); });
    }).catch(function () { return null; });
  }

  // Printers the page is about: an open panel first, otherwise cards and other elements with a printer id.
  function printersOnPage() {
    var ids = [];
    var drawer = document.getElementById("drawer");
    if (drawer && !drawer.hidden && drawer.getAttribute("data-printer")) ids.push(drawer.getAttribute("data-printer"));
    document.querySelectorAll("[data-printer-id], .tile[data-id]").forEach(function (el) {
      var id = el.getAttribute("data-printer-id") || el.getAttribute("data-id");
      if (id && ids.indexOf(id) < 0) ids.push(id);
    });
    return ids.slice(0, 50);
  }

  function client() {
    var theme = document.documentElement.getAttribute("data-theme") ||
      (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "system-dark" : "system-light");
    return { width: window.innerWidth, height: window.innerHeight, theme: theme, lang: document.documentElement.lang || "",
      browser: navigator.userAgent.slice(0, 200), view: document.body.hasAttribute("data-fs") ? "full screen" : document.body.getAttribute("data-size") || "" };
  }

  function el(tag, attrs, text) {
    var e = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) { e.setAttribute(k, attrs[k]); });
    if (text != null) e.textContent = text;
    return e;
  }

  btn.addEventListener("click", function () {
    btn.disabled = true;
    var pageAtClick = location.pathname + location.search, printers = printersOnPage();
    // Open menus are closed first, so the screenshot shows the page and not the menus on top (feedback 8).
    document.querySelectorAll("details.pop[open]").forEach(function (d) { d.open = false; });
    screenshot().then(function (shot) {
      btn.disabled = false;
      var dlg = el("dialog", { id: "feedbackDlg", "class": "pf-dialog feedback-dlg", "aria-labelledby": "fbTitle" });
      var form = el("form", { method: "dialog" });
      form.appendChild(el("h3", { id: "fbTitle" }, L("title")));
      form.appendChild(el("p", { "class": "note" }, L("help")));
      var kinds = el("div", { "class": "seg", role: "radiogroup", "aria-label": L("title") });
      ["bug", "idea", "other"].forEach(function (k, i) {
        var lab = el("label", { "class": "seg-opt" });
        var r = el("input", { type: "radio", name: "kind", value: k });
        if (i === 0) r.checked = true;
        lab.appendChild(r); lab.appendChild(document.createTextNode(" " + L(k)));
        kinds.appendChild(lab);
      });
      form.appendChild(kinds);
      var lab = el("label", { "class": "fb-text" }, L("text"));
      var ta = el("textarea", { rows: "5", maxlength: "4000", required: "" });
      lab.appendChild(ta); form.appendChild(lab);
      var inc = null;
      if (shot && shot.blob) {
        var row = el("label", { "class": "check fb-shot" });
        inc = el("input", { type: "checkbox" }); inc.checked = true;
        row.appendChild(inc); row.appendChild(document.createTextNode(" " + L("shot")));
        var img = el("img", { alt: "", "class": "fb-thumb", src: shot.url });
        row.appendChild(img);
        form.appendChild(row);
      }
      form.appendChild(el("p", { "class": "muted small" }, L("attached")));
      var mine = el("p", { "class": "small" }); mine.appendChild(el("a", { href: "/feedback/mine" }, L("mine")));
      form.appendChild(mine);
      var acts = el("div", { "class": "actions" });
      var cancel = el("button", { type: "button", "class": "btn" }, L("cancel"));
      var send = el("button", { type: "submit", "class": "btn primary" }, L("send"));
      acts.appendChild(cancel); acts.appendChild(send); form.appendChild(acts);
      dlg.appendChild(form);
      document.body.appendChild(dlg);
      var close = function () { if (dlg.open) dlg.close(); dlg.remove(); };
      cancel.addEventListener("click", close);
      dlg.addEventListener("cancel", function (e) { e.preventDefault(); close(); });
      form.addEventListener("submit", function (e) {
        e.preventDefault();
        if (!ta.value.trim()) { ta.focus(); return; }
        send.disabled = true; send.textContent = L("busy");
        var fd = new FormData();
        fd.append("kind", (form.querySelector("input[name=kind]:checked") || {}).value || "other");
        fd.append("text", ta.value);
        fd.append("page", pageAtClick);
        fd.append("client", JSON.stringify(client()));
        fd.append("printers", JSON.stringify(printers));
        if (inc && inc.checked && shot.blob) fd.append("screenshot", shot.blob, "screenshot.png");
        fetch("/api/feedback", { method: "POST", headers: { "X-CSRF-Token": btn.getAttribute("data-csrf") || "" }, body: fd })
          .then(function (r) { return r.json().catch(function () { return {}; }); })
          .then(function (d) {
            close();
            if (window.pfToast) window.pfToast((d && d.message) || L("failed"), { error: true });
          })
          .catch(function () { send.disabled = false; send.textContent = L("send"); if (window.pfToast) window.pfToast(L("failed"), { error: true }); });
      });
      if (dlg.showModal) dlg.showModal(); else dlg.setAttribute("open", "");
      ta.focus();
    });
  });
})();
