/* Quality record page (docs/features/quality-records.md): the temperature graph of the whole print as SVG.
   Targets dashed, a gap where a value was unknown. While the record is recording it is fetched again every 15 s. */
(function () {
  "use strict";
  var box = document.getElementById("recChart");
  if (!box) return;
  var NS = ["http:", "", "www.w3.org", "2000", "svg"].join("/");  // the SVG namespace (a name, not a link)
  function L(k) { return box.getAttribute("data-l-" + k) || k; }
  function el(name, attrs, text) {
    var e = document.createElementNS(NS, name);
    for (var k in attrs) if (Object.prototype.hasOwnProperty.call(attrs, k)) e.setAttribute(k, attrs[k]);
    if (text != null) e.textContent = text;
    return e;
  }
  function pad(n) { return (n < 10 ? "0" : "") + n; }
  function hhmm(t) { var d = new Date(t * 1000); return pad(d.getHours()) + ":" + pad(d.getMinutes()); }
  function draw(d) {
    var pts = d.points || [];
    box.textContent = "";
    if (pts.length < 2) { var p = document.createElement("p"); p.className = "muted"; p.textContent = L("none"); box.appendChild(p); return; }
    var W = 900, H = 300, x0 = 44, y0 = 16, w = W - x0 - 12, h = H - y0 - 30;
    var t0 = pts[0][0], t1 = pts[pts.length - 1][0], span = Math.max(1, t1 - t0);
    var hi = 30;
    pts.forEach(function (r) { [1, 2, 3, 4, 5, 7, 8].forEach(function (i) { if (r[i] != null && r[i] > hi) hi = r[i]; }); });
    // Two nozzles (H2C, H2D): "Nozzle 1" and "Nozzle 2" in the graph and its legend (screen review 1.0.20, N2)
    var two = pts.some(function (r) { return r[7] != null; });
    hi = Math.ceil(hi / 30) * 30;
    function X(t) { return x0 + w * (t - t0) / span; }
    function Y(v) { return y0 + h - h * v / hi; }
    var svg = el("svg", { viewBox: "0 0 " + W + " " + H, "class": "rec-svg", role: "img", "aria-label": L("nozzle") + ", " + L("bed") });
    for (var v = 0; v <= hi; v += 30) {
      svg.appendChild(el("line", { x1: x0, x2: x0 + w, y1: Y(v), y2: Y(v), "class": "grid" }));
      svg.appendChild(el("text", { x: x0 - 6, y: Y(v) + 4, "class": "lbl", "text-anchor": "end" }, String(v)));
    }
    var ticks = 6;
    for (var k = 0; k <= ticks; k++) {
      var tt = t0 + span * k / ticks;
      svg.appendChild(el("text", { x: X(tt), y: H - 8, "class": "lbl", "text-anchor": "middle" }, hhmm(tt)));
    }
    var series = [[4, "noz", true], [5, "bed", true], [1, "noz", false], [2, "bed", false], [3, "ch", false]];
    if (two) series.push([8, "noz2", true], [7, "noz2", false]);
    var gapAfter = Math.max(60, 3 * (span / Math.max(1, pts.length)));
    series.forEach(function (s) {
      var dpath = "", on = false, prev = null;
      pts.forEach(function (r) {
        var v = r[s[0]];
        if (prev != null && r[0] - prev > gapAfter) on = false;
        prev = r[0];
        if (v == null || (s[2] && !v)) { on = false; return; }
        dpath += (on ? "L" : "M") + X(r[0]).toFixed(1) + " " + Y(v).toFixed(1);
        on = true;
      });
      if (dpath) svg.appendChild(el("path", { d: dpath, "class": "ln " + s[1] + (s[2] ? " tgt" : "") }));
    });
    box.appendChild(svg);
    var leg = document.createElement("p");
    leg.className = "rec-legend";
    (two ? [["noz", L("nozzle1")], ["noz2", L("nozzle2")], ["bed", L("bed")], ["ch", L("chamber")]]
      : [["noz", L("nozzle")], ["bed", L("bed")], ["ch", L("chamber")]]).forEach(function (x) {
      var s = document.createElement("span"); s.className = "key " + x[0]; s.textContent = x[1]; leg.appendChild(s);
    });
    var tg = document.createElement("span"); tg.className = "key tgt"; tg.textContent = L("target"); leg.appendChild(tg);
    box.appendChild(leg);
  }
  function load() {
    fetch(box.getAttribute("data-series"), { headers: { Accept: "application/json" }, cache: "no-store" })
      .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
      .then(draw)
      .catch(function () {});
  }
  load();
  if (box.getAttribute("data-live")) setInterval(load, 15000);
})();
