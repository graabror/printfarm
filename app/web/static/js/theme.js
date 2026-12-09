// Loaded synchronously in <head>: set the theme before the page is drawn (System, Light or Dark, stored per
// device).
(function () {
  try {
    var t = localStorage.getItem("pf-theme");
    if (t === "light" || t === "dark") document.documentElement.setAttribute("data-theme", t);
    // A device set to open in full screen (Settings › General): known before the page is drawn, so Status never
    // flashes what full screen hides (Getting started).
    var w = localStorage.getItem("pf-wall");
    if (w && w !== "off") document.documentElement.setAttribute("data-wall-start", w);
  } catch (e) { /* no storage: follow the system */ }
})();
