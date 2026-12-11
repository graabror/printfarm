// Own colours under Settings › This device (operator 2026-12-11). Four colours, and more under Advanced; the server
// works out the rest (POST /appearance/derive, app/domain/palette.py) and says which chosen colours it moved to keep
// them readable and which state colours look alike. Changes are shown on this page at once and kept only with
// "Use on this device"; "Try on the wall" shows them on Status first, with Keep and Cancel (common.js).
(function () {
  "use strict";
  var box = document.getElementById("palette");
  if (!box || !window.pfPalette) return;
  var csrf = box.getAttribute("data-csrf") || "";
  var presets = {};
  try { presets = JSON.parse(box.getAttribute("data-presets") || "{}"); } catch (e) { presets = {}; }
  var notes = document.getElementById("palNotes");
  var inputs = {};
  box.querySelectorAll('input[type="color"]').forEach(function (i) { inputs[i.name] = i; });
  // An advanced colour nobody chose shows the one worked out (dashed edge) and stays automatic.
  var VAR = { rack: "--rack-bg", line: "--line", muted: "--muted", print: "--print", pause: "--pause",
              error: "--error", done: "--done", idle: "--idle" };
  // last is the newest derived palette and lastChoice the choice it was derived from: they are stored together, and
  // Use on this device and Try wait while a derive is pending, so a palette is never saved with another choice
  // (screen review 1.0.20, L1)
  var choice = {}, last = null, lastChoice = null, timer = null, seq = 0;

  function L(k) { return box.getAttribute("data-l-" + k) || ""; }
  function say(text) { notes.textContent = text; }
  function get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
  function set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* no storage */ } }
  function parse(s) { try { return s ? JSON.parse(s) : null; } catch (e) { return null; } }

  function fill(c) {
    choice = {};
    Object.keys(inputs).forEach(function (k) {
      var i = inputs[k];
      if (c && c[k]) { choice[k] = c[k]; i.value = c[k]; i.removeAttribute("data-auto"); }
      else if (i.hasAttribute("data-adv")) i.setAttribute("data-auto", "");
    });
  }
  function busy(on) {
    box.querySelectorAll('[data-pal="save"], [data-pal="try"]').forEach(function (b) { b.disabled = on; });
  }
  function show(p, sent) {
    last = p;
    lastChoice = sent;
    window.pfPalette.clear();
    window.pfPalette.apply(p);
    Object.keys(VAR).forEach(function (k) {
      if (inputs[k] && inputs[k].hasAttribute("data-auto") && p.vars[VAR[k]]) inputs[k].value = p.vars[VAR[k]];
    });
    var parts = [];
    if (p.notes && p.notes.length) {
      parts.push(L("moved").replace("{colours}", p.notes.map(function (k) { return L("c-" + k); }).join(", ")));
    }
    (p.warnings || []).forEach(function (w) {
      parts.push(L("alike").replace("{a}", L("c-" + w[0])).replace("{b}", L("c-" + w[1])).replace("{vision}", L("v-" + w[2])));
    });
    say(parts.join(" "));
  }
  function derive() {
    var mine = ++seq, sent = JSON.parse(JSON.stringify(choice));
    busy(true);
    fetch("/appearance/derive", {
      method: "POST", cache: "no-store",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
      body: JSON.stringify({ choice: choice })
    }).then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
      .then(function (p) { if (mine === seq) { show(p, sent); busy(false); } })
      .catch(function () { if (mine === seq) busy(false); say(L("failed")); });
  }
  function later() { busy(true); clearTimeout(timer); timer = setTimeout(derive, 150); }
  function keep(p, c) {
    set("pf-theme", "custom");
    set("pf-palette", JSON.stringify({ base: p.base, vars: p.vars, more: p.more, extra: p.extra }));
    set("pf-palette-choice", JSON.stringify(c));
  }
  function pressed(c) {
    document.querySelectorAll("#themes [data-theme-choice]").forEach(function (b) {
      b.setAttribute("aria-pressed", String(b.getAttribute("data-theme-choice") === c));
    });
  }
  function open() {
    box.hidden = false;
    pressed("custom");
    var farm = window.pfPalette.farm();
    var dark = document.documentElement.getAttribute("data-theme") === "dark" ||
      (!document.documentElement.getAttribute("data-theme") && window.matchMedia &&
       window.matchMedia("(prefers-color-scheme: dark)").matches);
    fill(parse(get("pf-palette-choice")) || (farm && farm.choice) || presets[dark ? "night" : "slate"]);
    derive();
  }

  Object.keys(inputs).forEach(function (k) {
    inputs[k].addEventListener("input", function () {
      choice[k] = inputs[k].value;
      inputs[k].removeAttribute("data-auto");
      later();
    });
  });
  box.addEventListener("click", function (e) {
    var b = e.target.closest("button");
    if (!b) return;
    var preset = b.getAttribute("data-preset");
    if (preset && presets[preset]) { fill(presets[preset]); derive(); return; }
    var act = b.getAttribute("data-pal");
    if (act === "auto") {
      Object.keys(VAR).forEach(function (k) { delete choice[k]; inputs[k].setAttribute("data-auto", ""); });
      derive();
    } else if (act === "save" && last) {
      keep(last, lastChoice);
      say(document.getElementById("deviceForm").getAttribute("data-saved"));
    } else if (act === "try" && last) {
      try { sessionStorage.setItem("pf-palette-try", JSON.stringify({ palette: last, choice: lastChoice })); } catch (err) { return; }
      window.location.href = "/";
    } else if (act === "reset") {
      ["pf-theme", "pf-palette", "pf-palette-choice"].forEach(function (k) {
        try { localStorage.removeItem(k); } catch (err) { /* no storage */ }
      });
      window.location.reload();
    } else if (act === "farm" || act === "farm-off") {
      fetch("/settings/appearance", {
        method: "POST", cache: "no-store",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
        body: JSON.stringify({ choice: act === "farm" ? choice : null })
      }).then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
        .then(function () { say(L(act === "farm" ? "farm-saved" : "farm-off")); })
        .catch(function () { say(L("failed")); });
    }
  });
  // The theme buttons (common.js handles System, Light and Dark): Custom opens the pickers.
  var themes = document.getElementById("themes");
  if (themes) themes.addEventListener("click", function (e) {
    var b = e.target.closest("[data-theme-choice]");
    if (!b) return;
    if (b.getAttribute("data-theme-choice") === "custom") open();
    else box.hidden = true;
  });
  if (get("pf-theme") === "custom" || (!get("pf-theme") && window.pfPalette.farm())) open();
})();
