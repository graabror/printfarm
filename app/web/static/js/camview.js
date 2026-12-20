// One printer's camera picture (docs/features/camera-addon.md): the still picture, fetched every 10 seconds while it
// is shown, or the live view (MJPEG) where the printer has it. A live view stops by itself after 5 minutes and offers
// "Keep watching"; when the server refuses one (busy, or 2 open in this session already) the still picture is shown
// with the reason. Used by the status wall (wall.js) and the camera window (camera_window.js).
//
// The live view has an <img> of its own, made new for every start and laid over the still picture, so the still
// stays in sight until the stream's first picture comes. Taking the live <img> away closes the stream's connection.
(function () {
  "use strict";
  var LIVE_MS = 5 * 60 * 1000;
  var STILL_MS = 10000;
  var HIDDEN_MS = 10000;
  function two(n) { return String(n).padStart(2, "0"); }
  function clock() { var d = new Date(); return [d.getHours(), d.getMinutes(), d.getSeconds()].map(two).join(":"); }
  function button(text, cls) {
    var b = document.createElement("button");
    b.type = "button";
    b.className = "btn" + (cls ? " " + cls : "");
    b.textContent = text;
    return b;
  }

  // A phone or another narrow screen gets the smaller view (640 px at 2 pictures a second); the server also gives
  // it to every sign-in from outside the local network.
  function small() {
    return Math.min(window.innerWidth || 9999, (window.screen && window.screen.width) || 9999) < 700;
  }

  // opts: t (the page's translate function), window (true: an "Open in window" button).
  window.PfCamView = function (opts) {
    var t = opts.t;
    var v = { id: null, name: "", live: false, liveOn: false, untried: false, timer: null, liveTimer: null, note: "",
      paused: false, retried: false, liveImg: null, hideTimer: null };
    var fig = document.createElement("figure");
    fig.className = "cam";
    var img = document.createElement("img");  // the still picture
    var cap = document.createElement("figcaption");
    cap.setAttribute("aria-live", "polite");
    var bar = document.createElement("div");
    bar.className = "cam-bar";
    var liveBtn = button(t("camera.live.button"), "cam-live");
    var keepBtn = button(t("camera.live.keep"), "primary");
    var winBtn = opts.window ? button(t("camera.window"), "link") : null;
    bar.appendChild(liveBtn);
    bar.appendChild(keepBtn);
    if (winBtn) bar.appendChild(winBtn);
    fig.appendChild(img);
    fig.appendChild(cap);
    fig.appendChild(bar);

    function base() { return "/api/printers/" + encodeURIComponent(v.id); }
    function caption(text) { cap.textContent = text; }
    function show() {
      liveBtn.hidden = !v.liveOn || v.note === "ended";
      liveBtn.textContent = v.live ? t("camera.live.stop") : t("camera.live.button");
      liveBtn.setAttribute("aria-pressed", v.live ? "true" : "false");
      keepBtn.hidden = v.note !== "ended";
      fig.classList.toggle("cam-is-live", v.live);
      bar.hidden = liveBtn.hidden && keepBtn.hidden && !winBtn;
    }
    function stillLoad() {
      if (!v.id || document.hidden) return;
      img.src = base() + "/camera?t=" + Date.now();
    }
    function startStill() {
      clearInterval(v.timer);
      stillLoad();
      v.timer = setInterval(function () { if (!v.live) stillLoad(); }, STILL_MS);
    }
    function dropLive() {  // takes the live <img> away, which closes its connection
      var li = v.liveImg;
      v.liveImg = null;
      if (!li) return;
      li.removeAttribute("src");
      if (li.parentNode) li.parentNode.removeChild(li);
    }
    function openLive() {
      dropLive();
      var li = document.createElement("img");
      li.className = "cam-live-img";  // see-through until its first picture
      li.alt = img.alt;
      li.addEventListener("load", function () {
        if (v.liveImg !== li) return;
        fig.classList.remove("cam-err");
        caption(t("camera.live.on") + (v.untried ? " · " + t("camera.live.untried") : ""));
      });
      li.addEventListener("error", function () {
        if (v.liveImg !== li) return;
        dropLive();
        if (!v.retried) {  // once more after a moment: a view just closed may not have reached the server yet
          v.retried = true;
          setTimeout(function () { if (v.live && !v.liveImg) openLive(); }, 1500);
          return;
        }
        fetch(base() + "/live/state").then(function (r) { return r.json(); })
          .then(function (d) { endLive(d.text || t("camera.live.failed")); })
          .catch(function () { endLive(t("camera.live.failed")); });
      });
      v.liveImg = li;
      fig.insertBefore(li, cap);
      li.src = base() + "/live?t=" + Date.now() + (small() ? "&small=1" : "");
    }
    function goLive() {
      if (!v.id) return;
      clearTimeout(v.liveTimer);
      v.live = true; v.note = ""; v.paused = false; v.retried = false;
      caption(t("camera.live.starting"));
      openLive();
      v.liveTimer = setTimeout(function () { endLive("ended"); }, LIVE_MS);
      show();
    }
    function endLive(note) {
      clearTimeout(v.liveTimer); v.liveTimer = null;
      v.live = false;
      v.note = note || "";
      dropLive();
      stillLoad();
      if (note === "ended") caption(t("camera.live.ended"));
      else if (note) caption(note);
      show();
    }
    img.addEventListener("load", function () {
      fig.classList.remove("cam-err");
      if (v.live) return;  // the live picture's words stay
      if (v.note === "ended") caption(t("camera.live.ended") + " " + t("camera.updated", { time: clock() }));
      else if (v.note) caption(v.note + " " + t("camera.updated", { time: clock() }));
      else caption(t("camera.updated", { time: clock() }));
    });
    img.addEventListener("error", function () {
      if (!v.id || !img.getAttribute("src") || v.live) return;
      fetch(base() + "/camera").then(function (r) { return r.json(); })
        .then(function (d) { caption(d.text || t("camera.err")); })
        .catch(function () { caption(t("camera.err")); });
      fig.classList.add("cam-err");
    });
    liveBtn.addEventListener("click", function () { if (v.live) endLive(""); else goLive(); });
    keepBtn.addEventListener("click", goLive);
    if (winBtn) winBtn.addEventListener("click", function () { window.PfCamView.openWindow(v.id); });
    // A tab hidden for 10 s holds no stream; a quick look at another tab keeps it.
    document.addEventListener("visibilitychange", function () {
      if (!v.id) return;
      clearTimeout(v.hideTimer);
      if (document.hidden && v.live) {
        v.hideTimer = setTimeout(function () {
          if (!document.hidden || !v.live) return;
          clearTimeout(v.liveTimer);
          dropLive();
          v.paused = true;
        }, HIDDEN_MS);
      } else if (!document.hidden && v.paused) {
        goLive();
      } else if (!document.hidden && !v.live) {
        stillLoad();
      }
    });

    return {
      fig: fig,
      get id() { return v.id; },
      get live() { return v.live; },
      // name: for the picture's text; liveOn: the printer has a live view; live: start with it; untried: say that
      // live view from this model has not been tried on a printer yet
      start: function (id, name, liveOn, live, untried) {
        this.stop();
        v.id = id; v.name = name || id; v.liveOn = !!liveOn; v.untried = !!untried; v.note = "";
        img.alt = t("camera.alt", { name: v.name });
        fig.classList.remove("cam-err");
        caption(t("camera.loading"));
        startStill();
        if (live && liveOn) goLive(); else show();
      },
      setLiveOn: function (on) { v.liveOn = !!on; show(); },
      goLive: function () { if (v.id && v.liveOn) goLive(); },
      stop: function () {
        clearInterval(v.timer); clearTimeout(v.liveTimer); clearTimeout(v.hideTimer);
        dropLive();
        v.timer = v.liveTimer = null; v.id = null; v.live = false; v.paused = false; v.note = "";
        img.removeAttribute("src");
        if (fig.parentNode) fig.parentNode.removeChild(fig);
      },
    };
  };

  // The camera in a browser window of its own, named per printer, so a second click brings the same window forward.
  // On a phone it opens as a new tab.
  window.PfCamView.openWindow = function (id) {
    var url = "/printers/" + encodeURIComponent(id) + "/camera";
    var phone = matchMedia("(max-width: 600px)").matches;
    var w = phone ? window.open(url, "pfcam-" + id) : window.open(url, "pfcam-" + id, "popup,width=720,height=480");
    if (w) w.focus();
  };
})();
