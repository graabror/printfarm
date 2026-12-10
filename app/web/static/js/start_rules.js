// Settings › Start rules: reads the simple rule back in plain words while the numbers are changed, the same as
// app/domain/scheduler.py readback() does on the server ("30 printers take about 18 minutes to get going").
(function () {
  "use strict";
  var form = document.getElementById("startRules");
  var out = document.getElementById("readback");
  if (!form || !out) return;
  function num(name) {
    var v = parseFloat(String(form.elements[name].value || "").replace(",", "."));
    return isFinite(v) ? v : NaN;
  }
  function fill(s, vals) {
    return s.replace(/\{(\w+)\}/g, function (m, k) { return vals[k] != null ? String(vals[k]) : m; });
  }
  function fmt(x) {
    var r = Math.round(x * 10) / 10;
    var s = String(r);
    return form.querySelector("[name=batch_gap_min]").value.indexOf(",") >= 0 ? s.replace(".", ",") : s;
  }
  function update() {
    var p = parseInt(form.getAttribute("data-printers"), 10) || 30;
    var n = Math.floor(num("batch_n")), gap = num("batch_gap_min"), parts = [];
    if (!(n >= 1) || !(gap >= 0)) return;  // a half-typed number: keep the last sentence
    if (!form.elements.batch_on.checked || n >= p) {
      parts.push(fill(form.getAttribute("data-t-once"), { p: p }));
    } else {
      var minutes = (Math.ceil(p / n) - 1) * gap;
      parts.push(fill(form.getAttribute("data-t-steps"), { p: p, min: fmt(minutes), n: n, gap: fmt(gap) }));
    }
    if (form.elements.heat_on.checked) {
      var h = Math.floor(num("heat_n"));
      if (h >= 1) parts.push(fill(form.getAttribute("data-t-heat"), { h: h }));
    }
    out.textContent = parts.join(" ");
  }
  form.addEventListener("input", update);
  form.addEventListener("change", update);
})();
