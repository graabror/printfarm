// Loaded synchronously in <head>: set the theme before the page is drawn. System, Light or Dark (stored per
// device), or Custom: own colours from a palette worked out by the server (app/domain/palette.py).
// Which palette: one being tried out (this page only), else this device's own when it chose Custom, else
// the farm's standard when this device never chose a theme. The colours are set as custom properties through the
// CSSOM, which the page's content policy allows (no inline style attributes, no <style>).
(function () {
  var root = document.documentElement;
  function parse(s) { try { return s ? JSON.parse(s) : null; } catch (e) { return null; } }
  // Only what the server works out: a variable name, and a colour, a share or the tile's shadow (review N1: a value
  // changed in the browser's storage is not set).
  var NAME = /^--[a-z0-9-]+$/;
  var VALUE = /^(#[0-9a-f]{6}|\d{1,3}%|none|0 1px 2px rgb\(0 0 0 \/ 0\.\d+\))$/;
  function ok(k, v) { return NAME.test(k) && typeof v === "string" && VALUE.test(v); }
  function apply(p) {
    if (!p || !p.vars || (p.base !== "light" && p.base !== "dark")) return false;
    var more = window.matchMedia && window.matchMedia("(prefers-contrast: more)").matches;
    var vars = more && p.more ? p.more : p.vars;
    var extra = p.extra || {};
    root.setAttribute("data-theme", p.base);
    root.setAttribute("data-palette-on", "");
    Object.keys(vars).forEach(function (k) { if (ok(k, vars[k])) root.style.setProperty(k, vars[k]); });
    Object.keys(extra).forEach(function (k) { if (ok(k, extra[k])) root.style.setProperty(k, extra[k]); });
    return true;
  }
  window.pfPalette = {
    apply: apply,
    clear: function () {
      root.removeAttribute("style");
      root.removeAttribute("data-palette-on");
    },
    farm: function () { return parse(root.getAttribute("data-palette")); },
    trying: null
  };
  var t = null;
  try {
    t = localStorage.getItem("pf-theme");
    var trial = parse(sessionStorage.getItem("pf-palette-try"));
    sessionStorage.removeItem("pf-palette-try");  // for this page only: leaving it or reloading puts back the own
    if (trial && apply(trial.palette)) { window.pfPalette.trying = trial; return; }
    if (t === "custom" && apply(parse(localStorage.getItem("pf-palette")))) return;
  } catch (e) { /* no storage: follow the farm's standard or the system */ }
  if (t === "light" || t === "dark") root.setAttribute("data-theme", t);
  else if (!t) apply(window.pfPalette.farm());
})();
