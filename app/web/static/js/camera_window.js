// The camera window (/printers/<id>/camera): the printer's name, state and progress on top, refreshed every 10 seconds,
// and its camera below (camview.js), live where the printer has it.
(function () {
  "use strict";
  var body = document.body;
  var I = {};
  try { I = JSON.parse(document.getElementById("i18n").textContent || "{}"); } catch (e) { I = {}; }
  function t(key, params) {
    var s = I[key] != null ? I[key] : key;
    if (params) Object.keys(params).forEach(function (k) { s = s.split("{" + k + "}").join(String(params[k])); });
    return s;
  }
  var pid = body.dataset.pid;
  var view = window.PfCamView({ t: t, window: false });
  view.start(pid, body.dataset.name, body.dataset.live === "1", false, body.dataset.untried === "1");
  document.getElementById("camMain").appendChild(view.fig);
  // Live once the page has loaded: a stream started before would keep the page loading for as long as it runs.
  if (document.readyState === "complete") view.goLive();
  else window.addEventListener("load", function () { view.goLive(); });

  var $name = document.getElementById("camName");
  var $state = document.getElementById("camState");
  function brief() {
    if (document.hidden) return;
    fetch("/api/printers/" + encodeURIComponent(pid) + "/brief").then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (!d) return;
        $name.textContent = d.name || body.dataset.name;
        document.title = t("camera.window_title", { name: d.name || body.dataset.name });
        var running = d.cls === "print" || d.cls === "pause";
        $state.textContent = [d.state].concat(running ? [d.progress, d.remaining] : []).filter(Boolean).join(" · ");
      })
      .catch(function () { /* the next try in 10 s */ });
  }
  brief();
  setInterval(brief, 10000);
  document.addEventListener("visibilitychange", brief);
})();
