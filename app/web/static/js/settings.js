// Settings for this device (user settings part 1): stored in the browser, work without login. The keys are
// shared with the wall (wall.js): pf-start, pf-notify, pf-notify-events, pf-wall, pf-wall-racks, pf-size,
// pf-wall-zoom.
(function () {
  "use strict";
  var form = document.getElementById("deviceForm");
  if (!form) return;
  var get = function (k, d) { try { var v = localStorage.getItem(k); return v == null ? d : v; } catch (e) { return d; } };
  var set = function (k, v) { try { localStorage.setItem(k, v); } catch (e) { /* no storage */ } };
  var DEFAULT_EVENTS = { attention: true, done: true, failed: true, maint: false };
  function events() {
    try { return Object.assign({}, DEFAULT_EVENTS, JSON.parse(get("pf-notify-events", "{}"))); } catch (e) { return DEFAULT_EVENTS; }
  }
  function say(key) { if (window.pfToast) window.pfToast(form.getAttribute("data-" + key) || ""); }

  function load() {
    form.start.value = get("pf-start", "status");
    form.notify.checked = get("pf-notify", "0") === "1";
    var ev = events();
    form.ev_attention.checked = ev.attention; form.ev_done.checked = ev.done;
    form.ev_failed.checked = ev.failed; form.ev_maint.checked = ev.maint;
    form.wall.value = get("pf-wall", "off");
    form.rack.value = get("pf-wall-racks", "");
    form.size.value = get("pf-size", window.matchMedia && window.matchMedia("(max-width: 600px)").matches ? "S" : "M");
    notifyState();
  }
  function notifyState() {
    var el = document.getElementById("notifyState");
    if (!("Notification" in window)) { el.textContent = form.getAttribute("data-unsupported"); form.notify.disabled = true; return; }
    el.textContent = Notification.permission === "denied" ? form.getAttribute("data-denied") : "";
  }
  function save() {
    set("pf-start", form.start.value);
    set("pf-notify-events", JSON.stringify({ attention: form.ev_attention.checked, done: form.ev_done.checked,
      failed: form.ev_failed.checked, maint: form.ev_maint.checked }));
    set("pf-wall", form.wall.value);
    set("pf-wall-racks", form.rack.value);
    set("pf-size", form.size.value);
    say("saved");
  }
  form.addEventListener("change", function (e) {
    if (e.target.name === "notify") {
      if (!form.notify.checked) { set("pf-notify", "0"); say("saved"); return; }
      Notification.requestPermission().then(function (p) {
        form.notify.checked = p === "granted";
        set("pf-notify", p === "granted" ? "1" : "0");
        notifyState();
        say("saved");
      });
      return;
    }
    save();
  });
  // The three buttons stand last in the panel, after the parts that are not in the form.
  (form.closest("section") || form).addEventListener("click", function (e) {
    var b = e.target.closest("[data-dev]");
    if (!b) return;
    if (b.dataset.dev === "tv") {
      // TV: everything on one screen, small tiles, Status as the start page, no notifications (nobody sits in
      // front of it)
      form.wall.value = "fit"; form.size.value = "S"; form.start.value = "status";
      form.notify.checked = false; set("pf-notify", "0");
      save();
    } else if (b.dataset.dev === "zoom") {
      set("pf-wall-zoom", "1"); say("saved");
    } else if (b.dataset.dev === "reset") {
      window.pfConfirm({ text: form.getAttribute("data-reset-confirm"), ok: b.textContent, danger: true }).then(function (yes) {
        if (!yes) return;
        try {
          Object.keys(localStorage).filter(function (k) { return k.indexOf("pf-") === 0; })
            .forEach(function (k) { localStorage.removeItem(k); });
        } catch (err) { /* no storage */ }
        document.documentElement.removeAttribute("data-theme");
        load();
        say("saved");
      });
    }
  });
  load();
})();
