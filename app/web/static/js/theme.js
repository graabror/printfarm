// Loaded synchronously in <head>: set the theme before the page is drawn (System, Light or Dark, stored per
// device).
(function () {
  try {
    var t = localStorage.getItem("pf-theme");
    if (t === "light" || t === "dark") document.documentElement.setAttribute("data-theme", t);
  } catch (e) { /* no storage: follow the system */ }
})();
