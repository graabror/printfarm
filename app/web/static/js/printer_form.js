// Test connection on the printer form (feedback farm-42, operator 2026-12-11): sends what is in the form now to
// /admin/printers/test, without saving, and shows the answer under the buttons. The server only reads the status.
(function () {
  "use strict";
  // "Use P2S" beside a model warning (feedback 2026-12-11): picks the model the printer names; Save stores it
  var use = document.getElementById("modelUse");
  if (use) use.addEventListener("click", function () {
    var sel = use.form && use.form.elements.model;
    if (sel) { sel.value = use.getAttribute("data-model"); sel.dispatchEvent(new Event("change")); sel.focus(); }
  });
  // The left and right external spools are offered only for a model with two extruders (H2C); with another
  // model a chosen side spool falls back to the external spool, which is what the server accepts.
  var modelSel = document.querySelector("#printerForm select[name=model]");
  var feederSel = document.querySelector("#printerForm select[name=feeder]");
  if (modelSel && feederSel) modelSel.addEventListener("change", function () {
    var opt = modelSel.options[modelSel.selectedIndex];
    var two = !!(opt && opt.hasAttribute("data-two-extruders"));
    Array.prototype.forEach.call(feederSel.querySelectorAll("option[data-side]"), function (o) {
      o.hidden = !two; o.disabled = !two;
    });
    var cur = feederSel.options[feederSel.selectedIndex];
    if (cur && cur.disabled) feederSel.value = "external";
  });
  var btn = document.getElementById("connTest"), out = document.getElementById("connTestOut");
  var form = document.getElementById("printerForm");
  if (!btn || !out || !form) return;
  btn.addEventListener("click", function () {
    if (btn.getAttribute("aria-busy") === "true") return;
    var body = new URLSearchParams(new FormData(form));
    body.set("id", btn.getAttribute("data-id") || "");
    btn.setAttribute("aria-busy", "true");
    btn.disabled = true;
    out.className = "conn-test";
    out.textContent = btn.getAttribute("data-running");
    fetch("/admin/printers/test", { method: "POST", body: body, credentials: "same-origin",
                                    headers: { "Accept": "application/json" } })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        out.className = "conn-test " + (j.ok && !j.warn ? "ok" : "bad");
        out.textContent = j.text;
      })
      .catch(function () {
        out.className = "conn-test bad";
        out.textContent = btn.getAttribute("data-failed");
      })
      .then(function () { btn.disabled = false; btn.removeAttribute("aria-busy"); });
  });
})();
