// Status wall: tiles per rack from the merged status stream (/events). The server sends finished formatted
// and translated tiles; here only what is shown and how is chosen.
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
  var store = {
    get: function (k, d) { try { var v = localStorage.getItem(k); return v == null ? d : v; } catch (e) { return d; } },
    set: function (k, v) { try { localStorage.setItem(k, v); } catch (e) { /* no storage */ } },
  };
  var csrf = body.dataset.csrf || "";
  var canOperate = body.dataset.canOperate === "1";
  var hasJobs = body.dataset.hasJobs === "1";

  // --- tilstand ---------------------------------------------------------------
  var racks = [], rows = [], tiles = {}, received = Date.now(), serverSkew = 0, groupColour = "off";
  var filter = null, query = "", modelFilter = "", matFilter = "", nozFilter = "";
  var rackFilter = store.get("pf-wall-racks", "");
  var defaultSize = window.matchMedia && window.matchMedia("(max-width: 600px)").matches ? "S" : "M";
  // Features (Settings › Features, 2026-12-09): the camera button on the tiles can be off
  var camTiles = body.dataset.camTiles !== "0";
  // Views (feedback 2026-12-09, item 4): Tiles or Map (only while Floor map is on), and the tile size. The map is
  // drawn as the size "MAP" inside this file; the browser keeps the view (pf-view) apart from the size (pf-size).
  var mapOn = !!document.getElementById("views");
  if (store.get("pf-size", "") === "MAP") { store.set("pf-view", "map"); store.set("pf-size", defaultSize); }  // before 1.0.16
  var tileSize = function () { var z = store.get("pf-size", defaultSize); return /^(S|M|L|XL)$/.test(z) ? z : defaultSize; };
  var size = mapOn && store.get("pf-view", "tiles") === "map" ? "MAP" : tileSize();
  // Full screen (Status › Full screen, fullscreen.js): while it is on, the page's own tiles are not drawn.
  var fsOn = false, openId = null;
  // Actions on selected printers (step 5b): selection mode with checkboxes on cards and racks.
  var selecting = false, selected = {};
  var notify = store.get("pf-notify", "0") === "1";
  // User settings part 1 (per device): the start page when the app is opened, and which events are notified.
  var START_PAGES = { attention: "/attention", files: "/files", queues: "/queues", jobs: "/jobs" };
  var startPage = START_PAGES[store.get("pf-start", "status")];
  // "Opened" = the first page in this tab (new tab, bookmark, a TV that starts). Navigation in the app sets
  // pf-in-app in sessionStorage, so Status in the menu shows the wall. (The app sends no referrer, see the
  // CSP headers.)
  var inApp = false;
  try { inApp = sessionStorage.getItem("pf-in-app") === "1"; sessionStorage.setItem("pf-in-app", "1"); } catch (e) { inApp = true; }
  if (startPage && !inApp && location.pathname === "/") { location.replace(startPage); return; }
  var notifyEvents = { attention: true, done: true, failed: true, maint: false };
  try { notifyEvents = Object.assign(notifyEvents, JSON.parse(store.get("pf-notify-events", "{}"))); } catch (e) { /* standard */ }

  var $counts = document.getElementById("counts"), $racks = document.getElementById("racks");
  var $drawer = document.getElementById("drawer"), $live = document.getElementById("live");
  var esc = function (v) {
    return String(v == null ? "" : v).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  };

  function now() { return Date.now() / 1000 + serverSkew; }
  function hhmm(ts) { var d = new Date(ts * 1000); return String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0"); }
  // K5: end time with the day when it is not today: "tomorrow 00:57", "Fri 09:12" (within a week), otherwise
  // "28.11. 09:12". Always the 24-hour clock (design test). short: tomorrow as its weekday too, for a narrow place.
  function when(ts, short) {
    var d = new Date(ts * 1000), today = new Date();
    today.setHours(0, 0, 0, 0);
    var day = new Date(d.getTime()); day.setHours(0, 0, 0, 0);
    var diff = Math.round((day - today) / 86400000);
    if (diff <= 0) return hhmm(ts);
    if (diff === 1 && !short) return t("time.tomorrow", { time: hhmm(ts) });
    if (diff < 7) return t(["time.day_0", "time.day_1", "time.day_2", "time.day_3", "time.day_4", "time.day_5", "time.day_6"][d.getDay()]) + " " + hhmm(ts);
    return d.getDate() + "." + (d.getMonth() + 1) + ". " + hhmm(ts);
  }
  // The last contact of a printer without a connection, kept across restarts (operator 2026-12-08): "11:40"
  // today, "yesterday 11:40", then days, then months and years. Always the 24-hour clock.
  function seenText(ts) {
    var today = new Date(), day = new Date(ts * 1000);
    today.setHours(0, 0, 0, 0); day.setHours(0, 0, 0, 0);
    var days = Math.round((today - day) / 86400000);
    if (days <= 0) return hhmm(ts);
    if (days === 1) return t("time.yesterday", { time: hhmm(ts) });
    if (days < 45) return t("tile.seen_days", { n: days });
    if (days < 365) { var m = Math.max(1, Math.round(days / 30.44)); return t(m === 1 ? "tile.seen_month_one" : "tile.seen_months", { n: m }); }
    var y = Math.max(1, Math.floor(days / 365));
    return t(y === 1 ? "tile.seen_year_one" : "tile.seen_years", { n: y });
  }
  function pad2(n) { return String(n).padStart(2, "0"); }
  function fullDate(ts) { var d = new Date(ts * 1000); return pad2(d.getDate()) + "." + pad2(d.getMonth() + 1) + "." + d.getFullYear() + " " + hhmm(ts); }
  function age(tile) {
    if (tile.seen_ts && (tile.cls === "off" || tile.cls === "access" || tile.age_s == null)) return seenText(tile.seen_ts);
    if (tile.age_s == null) return t("tile.never");
    var a = Math.max(0, Math.round(tile.age_s + (Date.now() - (tile._rx || received)) / 1000));
    if (a < 60) return t("tile.age_s", { n: a });
    if (a < 3600) return t("tile.age_m", { n: Math.floor(a / 60) });
    return t("tile.age_h", { n: Math.floor(a / 3600) });
  }
  var CLOCK_SVG = '<svg class="ico" aria-hidden="true" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/></svg>';
  // #39: the mark of a warning said once above the racks (a triangle with "!")
  var WARN_SVG = '<svg class="ico warn-mark" aria-hidden="true" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4l9 16H3z"/><path d="M12 10v4M12 17v.5"/></svg>';
  var LAYERS_SVG = '<svg class="ico" aria-hidden="true" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M12 4l8 4-8 4-8-4z"/><path d="M4 12l8 4 8-4M4 16l8 4 8-4"/></svg>';
  function label(tile) { return tile.short || tile.name; }
  // The state line: connection errors and "remove" are shown as the state, otherwise the printer's own state.
  // K3: the print phase ("Heating the bed") after the state. On the card only L and XL (CSS), always in the
  // panel.
  function stageSpan(p) {
    if (!p.d.stage || p.start_uncertain || p.cls === "off" || p.cls === "access" || p.cls === "maint") return "";
    return '<span class="stage"> · ' + esc(p.d.stage) + "</span>";
  }
  // Review 2026-11-25, finding 8: what the screen reader hears is the same as what the sighted see on the
  // card: name and model, state and phase, job, time and error, and what needs attention.
  function tileLabel(p, showJob) {
    var d = p.d, parts = [p.name + " (" + p.model + ")", (stateLine(p) || stateText(p)) + (p.d.stage ? ", " + p.d.stage : "")];
    if (p.stale) parts.push(t("tile.seen_at", { time: seenAt(p) }));
    parts.push(kitText(p));
    if ((p.cls === "off" || p.cls === "access") && !neverSeen(p)) parts.push(t("tile.contact") + ": " + age(p));
    if (showJob && d.job) parts.push(d.job);  // as the tile says it ("Calibration"); the title keeps the whole name
    if (printing(p) && p.progress_value != null) parts.push(d.progress);
    if ((p.cls === "print" || p.cls === "pause") && p.eta_ts) parts.push(t("tile.ends", { time: when(p.eta_ts) }));
    if (p.errors && p.errors.length) parts.push(p.errors.map(function (e) { return e.text || e.code; }).join("; "));
    if (p.attention && p.attention_text && p.attention_text.length) parts.push(p.attention_text.join(", "));
    if (p.queue_text) parts.push(p.queue_text);
    if (p.next_text) parts.push(p.next_text);
    if (p.door_text) parts.push(p.door_text);
    return parts.filter(function (x, i) { return x && parts.indexOf(x) === i; }).join(". ");  // without repetitions
  }
  // One short line for everything other than ordinary printing: the state, and for errors what the error is.
  // One short line (operator 2026-11-26): for errors only the error itself, shortened to the first part. The
  // whole text is in the panel and on Attention. The card thus never gets taller because of an error.
  // Feedback 9: an error is shown as "!" by the name, with the text when the pointer hovers. If it is
  // printing, there is no state line (red dot, red line and "!" say enough); otherwise the state is shown
  // ("Paused", "Error"). The cards 2026-11-29: percent, time and layer only when the printer is actually
  // printing. Otherwise status and job.
  function printing(p) {
    return p.cls === "print" || p.cls === "pause" ||
      (p.cls === "error" && ["PRINTING", "PREPARING", "PAUSED"].indexOf(p.state_code) >= 0);
  }
  function neverSeen(p) { return (p.cls === "off" || p.cls === "access") && p.age_s == null && !p.seen_ts; }
  function stateLine(p) {
    if (p.cls === "error") return printing(p) ? "" : t("cls.error");
    if (neverSeen(p)) return t("tile.never_connected");
    if (ENDED.indexOf(p.state_code) >= 0 && p.since_ts && !p.start_uncertain && p.cls !== "maint") {
      var line = t("tile.state_at", { state: stateText(p), time: when(p.since_ts) }), more = resultMore(p);
      // The figure keeps together with its "·", so a narrow tile moves it to a second line whole (N1).
      return more ? line + " ·\u00a0" + more.replace(/ /g, "\u00a0") : line;
    }
    return stateText(p);
  }
  // B1 (operator 2026-12-10, the result strip): how the print that just ended went, on the state line and a
  // coloured left edge; the rest of the tile is as before (nothing of the 1.0.15 layout is taken away).
  var ENDED = ["FINISHED", "FAILED", "STOPPED"];
  function result(p) {
    var x = p.last_print;
    return x && x.result === p.state_code && ENDED.indexOf(p.state_code) >= 0 ? x : null;
  }
  function resultMore(p) {
    var x = result(p);
    if (!x) return "";
    if (x.result === "FINISHED") {
      if (!x.took_s || x.took_s < 60) return "";
      var h = Math.floor(x.took_s / 3600), m = Math.floor((x.took_s % 3600) / 60);
      return h ? t("tile.result.took_h", { h: h, m: m }) : t("tile.result.took_m", { m: m });
    }
    return x.progress != null && x.progress < 100 ? t("tile.result.pct", { pct: x.progress }) : "";
  }
  function resultClass(p) {
    if (p.cls !== "idle" || p.door_text || !result(p)) return "";
    // A stop is yellow, also a Bambu's FAILED with only the leftover cancel code (Kvalitet M1).
    return result(p).stopped ? " res-stop" : { FINISHED: " res-ok", STOPPED: " res-stop", FAILED: " res-fail" }[p.state_code];
  }
  function resultWhy(p) {
    var x = result(p);
    return x && x.reason && p.cls === "idle" ? '<div class="res-why" title="' + esc(x.reason) + '">' + esc(x.reason) + "</div>" : "";
  }
  // The "!" takes the dot's place, so a long name with an error still fits inside the card (feedback
  // 2026-12-08: name, dot and "!" together were wider than the card, and the "!" stood out over its edge).
  // 1.0.14 (operator review): the dot names its state when the pointer rests on it, with the same word as the
  // counts above the tiles. The screen reader hears the state in the tile's label.
  function dotName(p) { return p.stale ? t("tile.seen_at", { time: seenAt(p) }) : stateText(p); }
  // "Out of date" read as if the printer or its firmware were out of date. The tile now says when the printer
  // was last heard from: "last seen 14:02" (yesterday and older as on a printer without a connection).
  function seenAt(p) {
    if (p.age_s == null) return p.seen_ts ? seenText(p.seen_ts) : t("tile.never");
    return seenText((p._rx || received) / 1000 + serverSkew - p.age_s);
  }
  function warnMark(p) {
    if (!p.errors || !p.errors.length || p.cls === "off" || p.cls === "access") return "";
    var full = p.errors.map(function (e) { return (e.text || e.code) + (e.text && e.code ? " (" + e.code + ")" : ""); }).join("\n");
    return '<span class="warnmark" title="' + esc(full) + '" aria-hidden="true">!</span>';
  }

  function stateText(p) {
    if (p.start_uncertain) return t("cls.uncertain");
    if (p.cls === "maint") return t("cls.maint");
    if (p.cls === "off" || p.cls === "access") return p.d.connection;
    if (p.cls === "done") return t("cls.done");
    return p.d.state;
  }
  // CSP does not allow style attributes in HTML; the values are set via CSSOM after insertion.
  var COLOR_RE = /^#[0-9a-fA-F]{6}$/;
  function applyStyles(root) {
    root.querySelectorAll("[data-w]").forEach(function (el) { el.style.width = el.getAttribute("data-w") + "%"; });
    root.querySelectorAll("[data-cols]").forEach(function (el) { el.style.setProperty("--cols", el.getAttribute("data-cols")); });
    root.querySelectorAll("[data-rw]").forEach(function (el) { el.style.setProperty("--rw", el.getAttribute("data-rw")); });
    root.querySelectorAll("[data-tile-min]").forEach(function (el) { el.style.setProperty("--tile-min", el.getAttribute("data-tile-min") + "px"); });
    root.querySelectorAll("[data-color]").forEach(function (el) {
      var c = el.getAttribute("data-color");
      if (COLOR_RE.test(c)) el.style.background = c;
    });
  }
  function racksById() { var m = {}; racks.forEach(function (r) { m[r.id] = r; }); return m; }

  // B1 (design review 2026-11-24): live updates must not take focus or tap targets from the user. Elements
  // are found again after a redraw via the same attributes, and focus is set back.
  var KEY_ATTRS = ["data-id", "data-card-act", "data-for", "data-cam-for", "data-act", "data-action", "data-level", "data-name", "data-filter",
    "data-next-free", "href"];
  function selectorFor(el) {
    var sel = el.tagName.toLowerCase();
    KEY_ATTRS.forEach(function (a) { var v = el.getAttribute(a); if (v != null) sel += "[" + a + '="' + CSS.escape(v) + '"]'; });
    return sel;
  }
  function keepFocus(root, fn) {
    var a = document.activeElement;
    var sel = a && a !== body && root.contains(a) ? selectorFor(a) : null;
    fn();
    if (sel && !root.contains(document.activeElement)) {
      var n = root.querySelector(sel);
      if (n) n.focus({ preventScroll: true });
    }
  }
  // A press in progress (the pointer is down) postpones the redraw of that area until the pointer is
  // released.
  var pressed = null, deferred = false;
  function isPressed(el) { return !!(pressed && el && (el === pressed || el.contains(pressed))); }
  var pressTimer = null;
  document.addEventListener("pointerdown", function (e) {
    pressed = e.target;
    clearTimeout(pressTimer);
    pressTimer = setTimeout(release, 5000);  // safety net if the pointer is never released (for example a context menu)
  }, true);
  function release() {
    if (!pressed) return;
    pressed = null;
    if (deferred) { deferred = false; setTimeout(function () { update(Object.keys(tiles)); }, 0); }  // after the click
  }
  document.addEventListener("pointerup", release, true);
  document.addEventListener("pointercancel", release, true);

  // --- tiles -------------------------------------------------------------------
  // B3: "No contact" gets its own icon (broken connection), so it can be told apart from attention at a
  // distance and without colour.
  var OFF_SVG = '<svg class="ico off-ico" aria-hidden="true" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M9 15l-2 2a3.5 3.5 0 0 1-5-5l3-3M15 9l2-2a3.5 3.5 0 0 1 5 5l-3 3M8 4v3M4 8h3M16 20v-3M20 16h-3"/></svg> ';
  // #29/#30 (operator 2026-12-09): one short line under the model on every card size, "0.4 · PETG" with the
  // colour dot. Several feeders: the one in use, else "AMS" (or the count). Unknown parts are left out. L and
  // XL add the unit and the feeder, which they showed before in the list below.
  // Review 2026-12-09 (M1): while a material filter is on and the tray in use is not that material, the card
  // says why it matches: "0.4 · PLA (AMS)" on S/M, "0.4 · PETG · PLA in AMS 1, slot 2" on L/XL. An idle AMS
  // lists what it holds on L/XL ("AMS: PLA, PETG"). Material names are compared case folded.
  function kitMatch(k) {
    if (!matFilter || (k.material && k.material.toLowerCase() === matFilter)) return null;
    return (k.trays || []).filter(function (x) { return x.m.toLowerCase() === matFilter; })[0] || null;
  }
  function kitDot(c) { return c ? '<i class="kit-dot" data-color="' + esc(c) + '"></i>' : ""; }
  function kitText(p) {
    var k = p.kit || {}, parts = [], hit = kitMatch(k);
    if (k.nozzle) parts.push(t("tile.kit.nozzle", { n: window.pfDec(k.nozzle) }));
    if (k.material) parts.push(k.material + (k.feeder ? ", " + k.feeder : ""));
    else if (k.ams) parts.push(k.ams_list || k.ams);
    if (hit) parts.push(t("tile.kit.match", { material: hit.m, feeder: hit.f }));
    return parts.join(", ");
  }
  // Nozzle and loaded material under the state chip on every size (feedback, operator 2026-12-11: the bottom line
  // squeezed it to "0.4 · F" beside the camera and the button). L and XL name the material here too, beside the spool
  // list (operator 2026-12-11, in place of B3); its title says it all.
  function kitLine(p) {
    var k = p.kit || {}, parts = [], hit = kitMatch(k);
    if (k.nozzle) parts.push('<span class="kit-noz">' + esc(window.pfDec(k.nozzle)) + '<span class="kit-unit"> mm</span></span>');
    var mat = "";
    if (k.material) {
      mat = kitDot(k.color) + '<span class="kit-mt">' + esc(k.material) + "</span>" +
        (k.feeder && !hit ? '<span class="kit-feed">· ' + esc(k.feeder) + "</span>" : "");  // room for the match
    } else if (k.ams) {
      mat = '<span class="kit-mt kit-s">' + esc(k.ams) + "</span>" +
        '<span class="kit-mt kit-l">' + esc(k.ams_list || k.ams) + "</span>";
    }
    if (hit) {
      // S/M: the matching tray takes the place of the material; L/XL: it comes after it
      parts.push((mat ? '<span class="kit-mat kit-l kit-keep">' + mat + "</span>" : "") +
        '<span class="kit-mat kit-s">' + kitDot(hit.c) + '<span class="kit-mt">' + esc(t("tile.kit.match_short", { material: hit.m, where: hit.s })) + "</span></span>" +
        '<span class="kit-mat kit-l kit-hit">' + (mat ? '<span class="kit-sep" aria-hidden="true">·</span>' : "") + kitDot(hit.c) +
        '<span class="kit-mt">' + esc(t("tile.kit.match", { material: hit.m, feeder: hit.f })) + "</span></span>");
    } else if (mat) parts.push('<span class="kit-mat">' + mat + "</span>");
    if (!parts.length) return "";
    return '<span class="kit" title="' + esc(kitText(p)) + '">' + parts.join('<span class="kit-sep" aria-hidden="true">·</span>') + "</span>";
  }
  // 1.0.15 (operator 2026-12-09): one order on every size. Name and model; state; detail (job and progress, the
  // error, or the last print). Nozzle and loaded filament stand under the name and state (operator 2026-12-11); the
  // bottom line has the Wi-Fi symbol, a warning mark, and the camera and the main button. S is the short form, M adds the job and the printer image, L adds the plate picture, temperatures,
  // spools and one muted line about the connection, and XL sets L's content in two columns with the
  // temperature graph. The sizes are chosen here (size), so each one gets only what it shows.
  function tileHTML(p) {
    var d = p.d, big = size === "L" || size === "XL";
    var showJob = p.cls !== "off" && p.cls !== "access" && d.job && !p.no_job && (p.cls !== "idle" || p.state_code === "FINISHED");
    var err = errBlock(p);
    var run = !err && printing(p);
    var act = cardAction(p), cam = camIcon(p);
    // #39 option B on M (operator 2026-12-10): the state in a coloured chip before the model, in place of the dot;
    // the tile's left stripe has the same colour. S (option A, operator 2026-12-10) has the stripe without a chip:
    // its state line says the word, and the dot goes there too. L and XL have the chip (below).
    // The chip uses the words of the counts above the racks for printing, paused and idle (Kvalitet L2: "Ledig",
    // not the printer's "Klar"); a print that just ended, an error and the other states keep their own words.
    // L and XL have the chip too (L option B, XL option A, operator 2026-12-10), with calm content: see app.css.
    var chip = ["M", "L", "XL"].indexOf(size) < 0 ? "" : ["print", "pause", "idle"].indexOf(p.cls) >= 0 && !result(p) && !p.start_uncertain
      ? t("cls." + p.cls) : stateText(p);
    var kit = kitLine(p);
    var head = '<div class="name"><span class="nm"><span class="nm1"><span class="n" title="' + esc(p.name) + '">' + esc(size === "S" ? label(p) : p.name) + "</span>" +
      (warnMark(p) || (chip || size === "S" ? "" : '<i class="dot" title="' + esc(dotName(p)) + '"></i>')) + "</span>" +
      (size === "S" ? "" : '<span class="model"' + (chip ? ' title="' + esc(p.model) + '"' : "") + ">" + (chip ? '<span class="st-chip">' + esc(chip) + "</span>" : "") + esc(p.model) + "</span>") +
      (kit ? '<span class="t-kit">' + kit + "</span>" : "") + "</span>" +
      (size === "S" ? modelLabel(p) : modelVisual(p, 34, "t-img")) + "</div>";
    // The state line: not while printing or paused by a person (the dot, the bar and "Paused" say it), and not
    // for an error (the error line names the state). L and XL add the print phase.
    var st = err || ((p.cls === "print" || p.cls === "pause") && !p.stale && !(big && d.stage)) ? "" : stateLine(p);
    if (!err && p.cls === "error" && !st) st = t("cls.error");  // an error state without an error the app can name
    // On M the chip says the state: the line keeps only what follows it ("14:02 · 3 h 12 min"), or goes.
    if (chip && st.indexOf(chip) === 0) st = st.slice(chip.length).replace(/^[\s\u00a0·]+/, "");
    else if (chip && st === stateText(p)) st = "";  // the printer's own word for the same state
    // On S the state line is the state's word now the dot is gone: the counts' words, as M's chip (Kvalitet L1)
    var sWord = size === "S" && ["print", "pause", "idle"].indexOf(p.cls) >= 0 && !result(p) && !p.start_uncertain ? t("cls." + p.cls) : "";
    if (sWord && st.indexOf(stateText(p)) === 0) st = sWord + st.slice(stateText(p).length);
    var state = st || p.stale || (big && run && d.stage)
      ? '<div class="state' + (st && resultMore(p) ? " state-more" : "") + '">' + (p.cls === "off" && !chip ? OFF_SVG : "") + esc(st || (run || chip ? "" : sWord || stateText(p))) + (big ? stageSpan(p) : "") +
        (p.stale ? (st || !chip ? " · " : "") + '<span class="stale" title="' + esc(t("tile.stale_help", { time: seenAt(p) })) + '">' + esc(t("tile.seen_at", { time: seenAt(p) })) + "</span>" : "") + "</div>"
      : "";
    var job = showJob && size !== "S" ? '<div class="job" title="' + esc(d.job_full || d.job) + '">' + esc(d.job) + "</div>" : "";
    var detail = "";
    var warn = err ? "" : warnLine(p);
    if (err) detail = job + err;
    else if (run) detail = job + progressRows(p);
    else if ((p.cls === "off" || p.cls === "access") && !neverSeen(p)) {
      detail = '<div class="time"><span' + (p.seen_ts ? ' title="' + esc(fullDate(p.seen_ts)) + '"' : "") + ">" + esc(t("tile.contact")) + ": " +
        '<span data-age="' + esc(p.id) + '">' + esc(age(p)) + "</span></span></div>";
    } else detail = job + resultWhy(p) + lastPrint(p, big);
    if (size === "XL") detail += timeLine(p);
    detail += warn;
    var extra = (p.maintenance && p.cls !== "maint" ? '<div class="queue">' + esc(t("tile.maint_after")) + "</div>" : "") +
      (p.door_text ? '<div class="queue door">' + esc(p.door_text) + "</div>" : "") +
      (p.queue_text ? '<div class="queue">' + CLOCK_SVG + " " + esc(p.queue_text) + "</div>" : "") +
      (p.next_text ? '<div class="queue next" title="' + esc(p.next_text) + '"><svg class="ico" aria-hidden="true" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h13M13 6l6 6-6 6"/></svg> ' + esc(p.next_text) + "</div>" +
        (p.next_why_short ? '<div class="queue why">' + esc(p.next_why_short) + "</div>" : "") : "") +
      projectLine(p);
    var body, sp = "";
    if (big) {
      // L: picture beside the job, then temperatures, spools and the connection line. XL: the same in two
      // columns, the graph under the temperatures, and the connection line in the footer.
      var pic = plateImg(p, size === "XL" ? 80 : 64);
      var jobRow = '<div class="t-job' + (pic ? "" : " no-thumb") + '">' + pic + '<div class="t-jobinfo">' + detail + "</div></div>";
      var temps = tempRow(p);
      sp = spools(p);
      body = size === "XL"
        ? '<div class="t-cols"><div class="t-col">' + jobRow + extra + sp + metaLine(p) + '</div><div class="t-col">' + temps + tempChart(p) + tuneLines(p) + "</div></div>"
        : jobRow + extra + temps + sp + metaLine(p);
    } else body = detail + extra;
    var foot = wifiMark(p) + (err ? "" : footWarn(p));
    return '<div class="tile-wrap' + (cam ? " has-cam" : "") + (act || cam ? " has-btns" : "") + '"><button type="button" class="tile c-' + p.cls + resultClass(p) + '" data-id="' + esc(p.id) + '"' + (p.stale ? " data-stale" : "") + (p.attention ? " data-attn" : "") + (act ? " data-has-act" : "") +
      (selecting ? ' aria-pressed="' + (selected[p.id] ? "true" : "false") + '"' + (selected[p.id] ? " data-sel" : "") : "") +
      ' aria-label="' + esc(tileLabel(p, showJob)) + '">' + (selecting ? '<span class="selmark" aria-hidden="true"></span>' : "") +
      head + state + body + "</button>" +
      '<div class="t-bar"><div class="t-foot">' + foot + "</div>" + (cam || act ? '<div class="t-acts">' + cam + act + "</div>" : "") + "</div></div>";
  }
  // The error itself on the tile (1.0.15): "Paused: AMS slot 2 is empty", or only the code when the app has no
  // text for it ("error 0300-8000"). Cut to two lines on S and three on the larger sizes; the whole text and the
  // codes are in its title and in the panel.
  function errCode(c) { return String(c || "").replace(/_/g, "-"); }
  // B2 (operator 2026-12-10): a code without text says warning or error as the printer does, a hint from the
  // codes next to it when they agree ("probably the camera or USB storage"), and where to write an own text.
  function errShort(e) {
    if (e.text) return e.text;
    var err = e.severity === "error";
    return e.hint ? t(err ? "tile.err_hint" : "tile.warn_hint", { hint: e.hint })
      : t(err ? "tile.err_code" : "tile.warn_code", { code: errCode(e.code) });
  }
  function errFull(e) {
    if (e.text) return e.code ? e.text + " (" + errCode(e.code) + ")" : e.text;  // no code: the app's own warning
    return t("tile.no_text", { code: errCode(e.code) }) + (e.hint ? " " + t("tile.no_text_hint", { hint: e.hint }) : "") +
      " " + t("tile.no_text_own");
  }
  function errBlock(p) {
    // An error, or a pause with a cause the printer reports (it waits for a person, like an error)
    if ((p.cls !== "error" && p.cls !== "pause") || !p.errors || !p.errors.some(function (e) { return e.code; })) return "";
    var head = ["PAUSED", "FAILED", "ERROR"].indexOf(p.state_code) >= 0 ? p.d.state : t("cls.error");
    var text = p.errors.map(function (e) { return errShort(e); }).join("; ");
    var full = p.errors.map(function (e) { return errFull(e); }).join("\n");
    return '<div class="err" title="' + esc(full) + '">' + esc(t("tile.err_line", { state: head, text: text })) + "</div>";
  }
  // A warning or error on a tile that is not stopped by it (printing, idle): short yellow text on the detail line,
  // on every size, cut like the error text; the progress stays (operator 2026-12-09, review L2).
  // #39 (operator 2026-12-10, less noise): a warning that many printers have at once is said once above the racks;
  // the tile keeps a mark, and its title and its label for a screen reader keep the whole text.
  // A mark with no text of its own (every warning is said above the racks) stands beside the Wi-Fi symbol instead
  // (footWarn, operator 2026-12-11).
  function warnLine(p) {
    if (!p.errors || !p.errors.length || p.cls === "off" || p.cls === "access") return "";
    var own = p.errors.filter(function (e) { return !isShared(e); });
    if (!own.length) return "";
    var mark = own.length < p.errors.length ? WARN_SVG : "";
    var text = own.map(function (e) { return errShort(e); }).join("; ");
    var full = p.errors.map(function (e) { return errFull(e); }).join("\n");
    return '<div class="warn-line" title="' + esc(full) + '">' + mark + esc(text) + "</div>";
  }
  function footWarn(p) {
    if (!p.errors || !p.errors.length || p.cls === "off" || p.cls === "access") return "";
    if (p.errors.some(function (e) { return !isShared(e); })) return "";
    var full = p.errors.map(function (e) { return errFull(e); }).join("\n");
    return '<span class="m-warn" title="' + esc(full) + '">' + WARN_SVG + "</span>";
  }
  // A warning (never an error) with the same code on SHARED_MIN printers or more that can be reached.
  var SHARED_MIN = 5, shared = {}, sharedKey = "";
  function isShared(e) { return e.severity === "warning" && !!e.code && Object.prototype.hasOwnProperty.call(shared, e.code); }
  function sharedWarnings() {
    var by = {};
    Object.keys(tiles).forEach(function (id) {
      var p = tiles[id], seen = {};
      if (p.cls === "off" || p.cls === "access" || errBlock(p)) return;  // Kvalitet M1: those tiles show the text in full
      (p.errors || []).forEach(function (e) {
        if (e.severity !== "warning" || !e.code || seen[e.code]) return;
        seen[e.code] = true;
        (by[e.code] = by[e.code] || { n: 0, e: e }).n++;
      });
    });
    var out = {};
    Object.keys(by).forEach(function (c) { if (by[c].n >= SHARED_MIN) out[c] = by[c]; });
    return out;
  }
  // True when the set of shared codes changed, so the tiles must be drawn again (a count alone does not).
  function refreshShared() {
    shared = sharedWarnings();
    var k = Object.keys(shared).sort().join(","), changed = k !== sharedKey;
    sharedKey = k;
    return changed;
  }
  // The bar and one line of numbers: "38 %  27 min  19:12  93/240" ("layer 93/240" on L and XL). Paused by a
  // person: "Paused" where the end time would be.
  function progressRows(p) {
    var d = p.d, nums = [];
    if (p.progress_value != null) nums.push('<span class="pct">' + esc(d.progress) + "</span>");
    if (p.remaining_known) nums.push('<span class="left">' + CLOCK_SVG + esc(d.remaining) + "</span>");
    if (p.cls === "pause") nums.push('<span class="eta paused">' + esc(t("cls.pause")) + "</span>");
    else if (p.eta_ts) nums.push('<span class="eta" title="' + esc(t("tile.ends", { time: when(p.eta_ts) })) + '">' + esc(when(p.eta_ts)) + "</span>");
    if (d.layers && size !== "S") {
      var lay = String(d.layers).replace(/\s+/g, "");
      nums.push('<span class="layers" title="' + esc(t("detail.layer", { layers: d.layers })) + '">' +
        (size === "M" ? LAYERS_SVG + esc(lay) : esc(t("tile.layer", { n: lay }))) + "</span>");
    }
    var bar = p.progress_value != null ? '<div class="bar"><i data-w="' + Math.max(0, Math.min(100, p.progress_value)) + '"></i></div>' : "";
    return bar + (nums.length ? '<div class="time">' + nums.join("") + "</div>" : "");
  }
  // The last print on an idle tile (1.0.14; 1.0.15 on every size): "Last: <job>", and on L and XL the result on
  // a line of its own, "finished 14:02". Only while the printer is idle again: when it still says Finished or
  // Stopped, its state line says it already. Left out when the app does not know.
  function lastPrint(p, big) {
    var x = p.last_print;
    if (!x || !x.ts || p.cls !== "idle" || ["FINISHED", "FAILED", "STOPPED"].indexOf(p.state_code) >= 0) return "";
    var look = x.stopped ? "STOPPED" : x.result;  // a Bambu's stop reads FAILED (M1)
    var res = t("tile.last." + look, { time: seenText(x.ts) });
    var full = x.job ? t("tile.last_job", { job: x.job, result: res }) : t("tile.last_nojob", { result: res });
    var cls = "last last-" + esc(look.toLowerCase());
    if (!big) return '<div class="' + cls + '" title="' + esc(full) + '">' + esc(x.job ? t("tile.last", { job: x.job }) : full) + "</div>";
    return (x.job ? '<div class="' + cls + '" title="' + esc(full) + '">' + esc(t("tile.last", { job: x.job })) + "</div>" : "") +
      '<div class="time last-res">' + esc(x.job ? res : full) + "</div>";
  }
  // The picture on L and XL: the plate from the file, or the last job's picture on an idle printer. Without one
  // there is no box: the job or state text takes the full width (operator 2026-12-09, option A).
  function plateImg(p, px) {
    var src = p.thumb && p.cls !== "idle" ? p.thumb : p.cls === "idle" && p.last_print ? p.last_thumb : p.thumb;
    return src ? '<span class="t-thumb" data-px="' + px + '"><img alt="" loading="lazy" src="' + esc(src) + '"></span>' : "";
  }
  // Temperatures on one row: nozzle (or nozzles), bed and chamber, "–" when the printer has none.
  function tempRow(p) {
    if (p.cls === "off" || p.cls === "access") return "";
    // XL (operator 2026-12-10): the line is the graph's legend too, a short stroke in each series' colour: the
    // nozzle the graph draws (the active one, or the first), the bed (always last in the list) and the chamber.
    var temps = p.temps || [], bed = temps.length - 1, lead = 0, leg = size === "XL" && chartHas(p.id);
    for (var i = 0; i < bed; i++) if (temps[i].active) { lead = i; break; }
    var mark = function (k) { return leg ? '<i class="s' + k + '" aria-hidden="true"></i>' : ""; };
    var cells = temps.map(function (x, i) {
      return '<div class="ttemp" title="' + esc(x.label + ": " + x.value) + '"><span>' + (i === bed ? mark(2) : i === lead ? mark(1) : "") + esc(x.label) + "</span><b>" + esc(x.now || x.value) + "</b></div>";
    });
    cells.push('<div class="ttemp"><span>' + (p.d.chamber ? mark(3) : "") + esc(t("tile.chamber")) + "</span><b>" + esc(p.d.chamber || "–") + "</b></div>");
    return '<div class="ttemps">' + cells.join("") + "</div>";
  }
  // The spools: the four slots of the AMS in use (or the first), each with colour and material, the slot in use
  // marked, and "+1 AMS" when there are more. Without an AMS: one slot, "External spool".
  function spools(p) {
    if (p.cls === "off" || p.cls === "access") return "";
    var trays = (p.trays || []).filter(function (x) { return x.unit != null; });
    var slot = function (c, m, label, on, empty) {
      return '<li class="spool' + (on ? " on" : "") + (empty ? " empty" : "") + '" title="' + esc(label + ": " + m + (on ? " · " + t("tile.spool.in_use") : "")) + '">' +
        '<i class="kit-dot' + (c ? "" : " none") + '"' + (c ? ' data-color="' + esc(c) + '"' : "") + "></i><span>" + esc(m) + "</span></li>";
    };
    var ext = (p.trays || []).filter(function (x) { return x.unit == null && x.active; })[0];
    if (!trays.length || ext) {  // no AMS, or the external spool is the one in use
      var k = p.kit || {}, one = ext || (p.trays || []).filter(function (x) { return x.unit == null; })[0];
      var m = k.material || (one && !one.empty ? one.type : "–");
      if (m === "–" && !ext) return '<ul class="spools one unknown"><li class="spool-note">' + esc(t("tile.spool.unknown")) + "</li></ul>";
      // Two extruders: the spool's own name, "Left external spool" (screen review 1.0.20, N1)
      var name = (one && one.label) || t("tile.spool.external");
      return '<ul class="spools one">' + slot(k.color || (one && one.color), m, name, !!ext, m === "–") +
        '<li class="spool-note">' + esc(name) + "</li></ul>";
    }
    var act = trays.filter(function (x) { return x.active; })[0];
    var unit = act ? act.unit : trays[0].unit, units = {};
    trays.forEach(function (x) { units[x.unit] = 1; });
    var mine = trays.filter(function (x) { return x.unit === unit; }).sort(function (a, b) { return a.slot - b.slot; }).slice(0, 4);
    var more = Object.keys(units).length - 1;
    // XL (operator 2026-12-10): every AMS on a row of its own, "AMS 1", "AMS 2", in place of "+1 AMS"
    if (size === "XL" && more > 0) {
      return '<div class="spool-units">' + Object.keys(units).map(Number).sort(function (a, b) { return a - b; }).map(function (u) {
        var row = trays.filter(function (x) { return x.unit === u; }).sort(function (a, b) { return a.slot - b.slot; }).slice(0, 4);
        return '<ul class="spools"><li class="spool-note unit">' + esc(row[0].unit_name || t("tile.spool.unit", { n: u + 1 })) + "</li>" +
          row.map(function (x) { return slot(x.color, x.empty ? "–" : x.type, x.label, x.active, x.empty); }).join("") + "</ul>";
      }).join("") + "</div>";
    }
    return '<ul class="spools">' + mine.map(function (x) { return slot(x.color, x.empty ? "–" : x.type, x.label, x.active, x.empty); }).join("") +
      (more > 0 ? '<li class="spool-note">' + esc(t("tile.spool.more_ams", { n: more })) + "</li>" : "") + "</ul>";
  }
  // One small muted line in place of the badges (L, and XL's footer): the Wi-Fi symbol, then the operating hours.
  // The symbol (operator 2026-12-09) fills one, two or three arcs for a weak, fair or strong signal, and is struck
  // through when the printer has no connection; its words ("Connected · Wi-Fi strong") are in its title.
  var WIFI_ARCS = ["M8.5 15.5a5 5 0 0 1 7 0", "M5.5 12.3a9.5 9.5 0 0 1 13 0", "M2.5 9a14 14 0 0 1 19 0"];
  function wifiIcon(level, off) {
    return '<svg class="ico wifi-ico" aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round">' +
      WIFI_ARCS.map(function (d, i) { return '<path class="' + (!off && i < level ? "on" : "dim") + '" d="' + d + '"/>'; }).join("") +
      '<circle cx="12" cy="19" r="1.1"' + (off ? ' class="dim"' : "") + "/>" + (off ? '<path class="cut" d="M4 4l16 16"/>' : "") + "</svg>";
  }
  // The Wi-Fi symbol first on the bottom line of every size, full screen too (operator 2026-12-09, corner B).
  // The pointer shows its words; a screen reader hears them (role="img").
  function wifiMark(p) {
    var by = {};
    (p.badges || []).forEach(function (b) { by[b.kind] = b; });
    var c = by.conn, w = by.wifi;
    if (!c) return "";
    var off = c.tone === "bad", words = c.text + (w && !off ? " · " + w.text : "") + (w && w.title && !off ? " (" + w.title + ")" : "");
    return '<span class="m-wifi' + (off ? " m-off" : w && w.tone === "bad" ? " m-weak" : "") + '" role="img" aria-label="' + esc(words) + '" title="' + esc(words) + '">' +
      wifiIcon(w ? w.level || 0 : 0, off) + "</span>";
  }
  // One small muted line on L (on XL under the spools, operator 2026-12-11): maintenance and an old last contact only when they apply
  // (operator 2026-12-09, review L1; "Last contact" by the panel's rule, finding 49), then the operating hours.
  function metaLine(p) {
    var by = {}, parts = [];
    (p.badges || []).forEach(function (b) { by[b.kind] = b; });
    // A quality record is being taken of this print (docs/features/quality-records.md)
    if (by.rec) parts.push('<span class="m-rec">' + esc(by.rec.text) + "</span>");
    // While a print runs, "Maintenance after this print" says it already (operator 2026-12-09)
    if (by.maint && p.cls !== "maint" && !printing(p)) parts.push('<span class="m-maint">' + esc(by.maint.text) + "</span>");
    if (p.cls !== "off" && p.cls !== "access" && !p.stale && p.age_s > 120)
      parts.push("<span>" + esc(t("tile.contact")) + ': <span data-age="' + esc(p.id) + '">' + esc(age(p)) + "</span></span>");
    // The panel's label before the hours, so "1 h since 10.12.2026" is not read as a time ago (operator 2026-12-11)
    if (by.hours) parts.push("<span>" + esc(t("detail.hours") + ": " + by.hours.text) + "</span>");
    // XL names the firmware too (operator 2026-12-10)
    if (size === "XL" && p.d.firmware && p.d.firmware !== t("ui.unknown") && p.cls !== "off" && p.cls !== "access")
      parts.push('<span title="' + esc(t("tile.firmware")) + '">' + esc(t("tile.fw", { v: p.d.firmware })) + "</span>");
    return parts.length ? '<div class="t-meta">' + parts.join('<span class="kit-sep" aria-hidden="true">·</span>') + "</div>" : "";
  }
  // XL's graph is asked for after the tiles are drawn, not while their HTML is made (review N4)
  function chartFetch(roots) {
    if (size !== "XL" || fsOn) return;
    roots.forEach(function (r) {
      r.querySelectorAll(".t-chart").forEach(function (c) {
        var tile = c.closest(".tile");
        if (tile && onScreen[tile.dataset.id] !== false) fetchTemps(tile.dataset.id, false);  // off screen: when seen
      });
    });
  }
  // XL: the graph the panel has (nozzle, bed and chamber over the last 30 min). The history is in the app's
  // memory; nothing is asked of the printer.
  // No box until there is something to draw (operator 2026-12-10): the empty container stays for chartFetch.
  // The tile's temperature line is the legend, so the graph's own legend is hidden on the tile (app.css).
  function tempChart(p) {
    if (p.cls === "off" || p.cls === "access") return "";
    return '<div class="t-chart">' + (chartHas(p.id) ? chartHtml(p.id) : "") + "</div>";
  }
  function chartHas(id) {
    var pts = hist[id] || [];
    return pts.length >= 2 && SERIES.some(function (s) { return pts.some(function (q) { return q[s.k] != null; }); });
  }
  // XL, under the graph (operator 2026-12-10): speed and chamber light, then the fans, as the printer reports them.
  function tuneLines(p) {
    if (p.cls === "off" || p.cls === "access") return "";
    var a = [];
    if (p.speed) a.push("<span>" + esc(t("detail.speed")) + " <b>" + esc(p.speed) + "</b></span>");
    if (p.light_on === true || p.light_on === false) a.push("<span>" + esc(t("detail.light")) + " <b>" + esc(t("tuning.light." + (p.light_on ? "on" : "off"))) + "</b></span>");
    var out = a.length ? '<div class="t-tune">' + a.join('<span class="kit-sep" aria-hidden="true">·</span>') + "</div>" : "";
    if (p.fans && p.fans.length)
      out += '<div class="t-tune">' + p.fans.map(function (f, i) { return "<span>" + (i ? "" : esc(t("detail.fans")) + ": ") + esc(f.label) + " <b>" + esc(f.value) + "</b></span>"; })
        .join('<span class="kit-sep" aria-hidden="true">·</span>') + "</div>";
    return out;
  }
  // XL's time line (operator 2026-12-10): "Started 15:52 · 52 min gone" while a print runs or waits, and "Free for
  // 2 h 10 min" on an idle printer. Left out when the app has not seen the print begin (after a restart). The
  // durations are counted locally between the updates ([data-dur-from]).
  function durText(s) {
    var m = Math.max(0, Math.floor(s / 60));
    return m < 60 ? t("dur.m", { m: m }) : t("dur.h_m", { h: Math.floor(m / 60), m: m % 60 });
  }
  function durSpan(ts) {
    return '<span data-dur-from="' + ts + '">' + esc(durText(Date.now() / 1000 + serverSkew - ts)) + "</span>";
  }
  function withDur(key, ts) { return t(key, { dur: "\u0000" }).split("\u0000").map(esc).join(durSpan(ts)); }
  function timeLine(p) {
    if (p.stale) return "";
    if ((p.cls === "print" || p.cls === "pause") && p.started_ts)
      return '<div class="t-when">' + esc(t("tile.started", { time: hhmm(p.started_ts) })) + " · " + withDur("tile.gone", p.started_ts) + "</div>";
    if (p.cls === "idle" && p.since_ts) return '<div class="t-when">' + withDur("tile.free_for", p.since_ts) + "</div>";
    return "";
  }

  // K6: graph of the last 30 min in the panel. The history is in memory on the server
  // (/api/printers/{id}/temps) and is fetched when the panel is opened and every 30 seconds while it is open.
  // An unknown temperature gives a gap in the line.
  var hist = {}, histAt = {};
  var SERIES = [{ k: 1, key: "tile.nozzle" }, { k: 2, key: "tile.bed" }, { k: 3, key: "tile.chamber" }];
  // The graphs wanted are gathered for a moment and fetched together, up to 100 printers a request (performance
  // review 2026-12-09, M4: one request per XL tile made 40 a second at 1000 printers).
  var tempWant = {}, tempTimer = null;
  function fetchTemps(id, force) {
    if (!force && histAt[id] && Date.now() - histAt[id] < 25000) return;
    histAt[id] = Date.now();
    tempWant[id] = true;
    if (force && tempTimer) { clearTimeout(tempTimer); tempTimer = null; }
    if (!tempTimer) tempTimer = setTimeout(fetchTempBatch, force ? 0 : 500);
  }
  function fetchTempBatch() {
    tempTimer = null;
    var ids = Object.keys(tempWant);
    tempWant = {};
    for (var i = 0; i < ids.length; i += 100) fetchTempIds(ids.slice(i, i + 100));
  }
  function fetchTempIds(ids) {
    fetch("/api/temps?ids=" + ids.map(encodeURIComponent).join(","), { credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (all) {
        if (!all) return;
        var drawn = [];
        Object.keys(all).forEach(function (id) {
          hist[id] = (all[id] || {}).points || [];
          var slot = openId === id && $drawer.querySelector(".pd-chart-wrap");
          if (slot) slot.innerHTML = chartHtml(id);
          if (tiles[id]) drawn.push(id);
        });
        if (drawn.length && size === "XL" && !fsOn) redraw(drawn);  // the graph on the XL tile (1.0.15)
      })
      .catch(function () { /* without contact: the graph stays as it was */ });
  }
  setInterval(function () { if (openId && !$drawer.hidden) fetchTemps(openId, true); }, 30000);
  function chartGeom(pts) {
    var W = 320, H = 112, L = 30, R = 6, T = 6, B = 16;
    var vals = [];
    pts.forEach(function (q) { for (var i = 1; i <= 3; i++) if (q[i] != null) vals.push(q[i]); });
    var lo = Math.min.apply(null, vals), hi = Math.max.apply(null, vals);
    lo = Math.max(0, Math.floor((lo - 5) / 10) * 10); hi = Math.ceil((hi + 5) / 10) * 10;
    if (hi - lo < 20) hi = lo + 20;
    // The time axis follows the measurements until they cover 30 minutes (right after start-up: the few
    // minutes that exist).
    var t1 = pts[pts.length - 1][0], t0 = Math.max(pts[0][0], t1 - 30 * 60);
    return { W: W, H: H, L: L, R: R, T: T, B: B, lo: lo, hi: hi, t0: t0, t1: t1, mins: Math.max(1, Math.round((t1 - t0) / 60)),
      x: function (ts) { return L + (W - L - R) * (ts - t0) / (t1 - t0); },
      y: function (v) { return T + (H - T - B) * (1 - (v - lo) / (hi - lo)); } };
  }
  function chartHtml(id) {
    var pts = hist[id] || [];
    var has = SERIES.filter(function (s) { return pts.some(function (q) { return q[s.k] != null; }); });
    if (pts.length < 2 || !has.length) return '<p class="muted">' + esc(t("detail.chart_wait")) + "</p>";
    var g = chartGeom(pts), out = [];
    var mid = Math.round((g.lo + g.hi) / 20) * 10;
    [g.lo, mid, g.hi].forEach(function (v) {
      out.push('<line class="grid" x1="' + g.L + '" x2="' + (g.W - g.R) + '" y1="' + g.y(v).toFixed(1) + '" y2="' + g.y(v).toFixed(1) + '"/>' +
        '<text class="ax" x="' + (g.L - 4) + '" y="' + (g.y(v) + 3).toFixed(1) + '" text-anchor="end">' + v + "°</text>");
    });
    out.push('<text class="ax" x="' + g.L + '" y="' + (g.H - 2) + '">' + esc(t("detail.chart_ago", { n: g.mins })) + "</text>" +
      '<text class="ax" x="' + (g.W - g.R) + '" y="' + (g.H - 2) + '" text-anchor="end">' + esc(t("detail.chart_now")) + "</text>");
    has.forEach(function (s) {
      var d = "", pen = false;
      pts.forEach(function (q) {
        if (q[s.k] == null || q[0] < g.t0) { pen = false; return; }
        d += (pen ? "L" : "M") + g.x(q[0]).toFixed(1) + " " + g.y(q[s.k]).toFixed(1);
        pen = true;
      });
      out.push('<path class="ln s' + s.k + '" d="' + d + '"/>');
    });
    out.push('<g class="hover" hidden><line class="xh" y1="' + g.T + '" y2="' + (g.H - g.B) + '"/>' +
      has.map(function (s) { return '<circle class="dot s' + s.k + '" r="4"/>'; }).join("") + "</g>");
    var last = pts[pts.length - 1];
    var legend = '<ul class="pd-legend">' + has.map(function (s) {
      return '<li><i class="s' + s.k + '"></i>' + esc(t(s.key)) + " <b>" + (last[s.k] != null ? Math.round(last[s.k]) + " °C" : esc(t("ui.unknown"))) + "</b></li>";
    }).join("") + "</ul>";
    var summary = has.map(function (s) {
      var v = pts.map(function (q) { return q[s.k]; }).filter(function (x) { return x != null; });
      return t(s.key) + " " + Math.round(Math.min.apply(null, v)) + "–" + Math.round(Math.max.apply(null, v)) + " °C";
    }).join(", ");
    return legend + '<div class="pd-chart" data-chart-for="' + esc(id) + '">' +
      '<svg viewBox="0 0 ' + g.W + " " + g.H + '" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8">' + out.join("") + "</svg>" +
      '<div class="pd-tip" hidden></div><p class="visually-hidden">' + esc(t("detail.chart_title") + ": " + summary) + "</p></div>";
  }
  // The pointer over the graph: a vertical line, points and the values at the nearest measurement.
  function chartHover(e) {
    var box = e.target.closest && e.target.closest(".pd-chart");
    if (!box) return;
    var id = box.dataset.chartFor, pts = hist[id] || [];
    var svg = box.querySelector("svg"), hover = svg.querySelector(".hover"), tip = box.querySelector(".pd-tip");
    if (e.type === "pointerleave" || pts.length < 2) { hover.setAttribute("hidden", ""); tip.hidden = true; return; }
    var g = chartGeom(pts), rect = svg.getBoundingClientRect();
    var vx = (e.clientX - rect.left) * g.W / rect.width;
    var best = pts[0];
    pts.forEach(function (q) { if (Math.abs(g.x(q[0]) - vx) < Math.abs(g.x(best[0]) - vx)) best = q; });
    var x = g.x(best[0]);
    hover.removeAttribute("hidden");
    var xh = hover.querySelector(".xh"); xh.setAttribute("x1", x); xh.setAttribute("x2", x);
    var parts = [hhmm(best[0])];
    SERIES.forEach(function (s) {
      var c = hover.querySelector(".dot.s" + s.k);
      if (!c) return;
      if (best[s.k] == null) { c.setAttribute("hidden", ""); parts.push(t(s.key) + " " + t("ui.unknown")); return; }
      c.removeAttribute("hidden"); c.setAttribute("cx", x); c.setAttribute("cy", g.y(best[s.k]));
      parts.push(t(s.key) + " " + Math.round(best[s.k]) + " °C");
    });
    tip.textContent = parts.join(" · ");
    tip.hidden = false;
    var px = x * rect.width / g.W;
    tip.style.left = Math.max(0, Math.min(rect.width - tip.offsetWidth, px - tip.offsetWidth / 2)) + "px";
    tip.style.top = "-" + (tip.offsetHeight + 4) + "px";
  }


  // Camera (phase 5): hidden until someone asks for it. An icon on the tile opens the image in its own
  // window.
  var CAM_SVG = '<svg class="ico" aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 8h3l2-2.5h6L17 8h3v11H4z"/><circle cx="12" cy="13" r="3.5"/></svg>';
  function hasCam(p) { return camTiles && !selecting && p.camera && p.cls !== "off" && p.cls !== "access" && size !== "S"; }
  function camIcon(p) {
    if (!hasCam(p)) return "";
    return '<button type="button" class="tile-cam" data-cam-for="' + esc(p.id) + '" aria-label="' + esc(t("camera.show_for", { name: p.name })) + '">' + CAM_SVG + "</button>";
  }

  // Small model image per form family (operator test B): our own line drawings, never product images.
  var FORM_PATHS = {
    enclosed: '<rect x="4" y="3" width="16" height="18" rx="2"/><rect x="7" y="6" width="10" height="9" rx="1"/><path d="M8 18h8"/>',
    "prusa-enclosed": '<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M12 3v18M14.5 10v4"/><path d="M7 17h3"/>',
    open: '<path d="M4 21V4h16v17M4 8h16"/><rect x="10" y="8" width="4" height="3"/><path d="M7 17h10"/>',
    bedslinger: '<path d="M6 20V3M6 5h13"/><rect x="12" y="5" width="4" height="4"/><path d="M9 17h11M4 20h16"/>'
  };
  function lineIcon(p, size, cls) {
    var d = FORM_PATHS[p.form] || FORM_PATHS.enclosed;
    return '<svg class="ico ' + cls + '" aria-hidden="true" width="' + size + '" height="' + size + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">' + d + "</svg>";
  }
  // The model image (review 2026-11-25, findings 6 and 20–24). The same route everywhere: an image supplied
  // by the operator (enclosed Bambu models and CORE One) or our own line drawing on the same tinted surface,
  // so the two look alike.
  function modelVisual(p, size, cls) {
    var inner = p.photo ? '<img alt="" loading="lazy" src="' + esc(p.photo) + '">' : lineIcon(p, Math.round(size * 0.7), "mm-line");
    return '<span class="mbadge ' + (cls || "") + '" data-px="' + size + '">' + inner + "</span>";
  }
  // S and full screen (1.0.15): the short model name, "P2S" or "C1L", as small muted text in the top-right
  // corner, with the full model name in its title. M, L and XL show the printer image there instead.
  function modelLabel(p) {
    var short = p.model_short || p.model || "";
    return short ? '<span class="mlabel" title="' + esc(p.model) + '" aria-hidden="true">' + esc(short) + "</span>" : "";
  }

  // Projects (docs/features/projects.md): the badge with the project and its progress, what waits to be
  // cleared, and why a ready printer did not pull a plate.
  function projectLine(p) {
    var pj = p.project;
    if (!pj) return "";
    var out = "";
    if (pj.badge_text) out += '<div class="queue proj-badge"><span class="pbadge">' + esc(pj.badge_text) + "</span></div>";
    if (pj.clear) out += '<div class="queue proj-clear' + (pj.stop_text ? " proj-stopped" : "") + '">' + esc(pj.stop_text ? pj.stop_text
      : pj.clear.auto_rejected ? t("project.tile.failed", { part: pj.clear.part })
      : t("project.tile.to_clear", { part: pj.clear.part, n: pj.clear.parts })) + "</div>";
    else if (pj.ready) out += '<div class="queue proj-ready">' + esc(pj.why || t("project.tile.ready")) + "</div>";
    if (pj.blocked) out += '<div class="queue why">' + esc(t("project.tile.blocked", { part: pj.blocked.part })) + "</div>";
    return out;
  }

  // Control (docs/features/tiles-and-control.md): at most one safe action on the card. Not on S, not in wall view, and
  // only for operators. Cancel is never on the card.
  function cardAction(p) {
    if (size === "S" || selecting) return "";
    if (!canOperate) return "";
    if (p.control_pending) return '<span class="card-act pending" role="status">' + esc(p.control_pending) + "</span>";
    var a = p.card_action;
    if (!a) return "";
    var pj = p.project || {};
    // The printer's name in the accessible name: several cards show the same button (design review M3).
    var cbtn = function (act, cls, text) {
      return '<button type="button" class="btn card-act' + cls + '" data-card-act="' + act + '" data-for="' + esc(p.id) + '" aria-label="' + esc(text + ": " + p.name) + '">' + esc(text) + "</button>";
    };
    if (a === "plate") {  // one tap: the verdict, the release and the next plate (no confirmation; Undo for 10 s)
      if (pj.clear && pj.clear.auto_rejected) return cbtn("cleared", "", t("project.tile.cleared"));
      return cbtn("accept", " card-accept", t("project.tile.accepted")) + cbtn("reject", " card-reject", t("project.tile.rejected"));
    }
    if (a === "projects_ready") return cbtn("projects_ready", "", t("project.tile.ready_btn"));
    if (a === "try_again") return cbtn("try_again", "", t("project.tile.try_again"));
    var label = { pause: t("control.action.pause"), resume: t("control.action.resume"), show_cause: t("detail.details"),
      start: t("control.start"), print: t("requests.submit"), door_undo: t("act.undo") }[a];
    // "…" when the action asks first (a dialog opens), as everywhere in the app (operator 2026-12-09).
    if (p.control_confirm && p.control_confirm[a]) label += "…";
    var html = '<button type="button" class="btn card-act" data-card-act="' + a + '" data-for="' + esc(p.id) + '">' + esc(label) + "</button>";
    // K10 (operator 2026-11-26): on XL Stop is next to Pause and Resume, always with a confirmation.
    if (size === "XL" && (a === "pause" || a === "resume") && (p.control || []).indexOf("stop") >= 0)
      html += '<button type="button" class="btn danger card-act card-stop" data-card-act="stop" data-for="' + esc(p.id) + '">' +
        esc(t("control.action.stop") + "…") + "</button>";
    return html;
  }

  // Review 2026-12-09 (N4): when nothing matches, say which filters are on and offer to clear them, also when a
  // kept value is one no printer reports any longer.
  function noMatchHTML() {
    var on = [];
    if (filter) on.push(t("cls." + filter));
    if (modelFilter) on.push(modelFilter);
    if (rackFilter) {
      var r = racksById()[rackFilter];
      on.push(rackFilter.indexOf("row:") === 0 ? rowName(rackFilter.slice(4)) : r ? rackTitle(r) : rackFilter);
    }
    if (matFilter) { var o = document.querySelector('#matSel option[value="' + CSS.escape(matFilter) + '"]'); on.push(o ? o.textContent : matFilter); }
    if (nozFilter) on.push(t("tile.kit.nozzle", { n: window.pfDec(nozFilter) }));
    if (query) on.push("\u201c" + query + "\u201d");
    return '<p class="empty">' + esc(on.length ? t("wall.no_match_which", { filters: on.join(", ") }) : t("wall.no_match")) +
      (on.length ? ' <button type="button" class="btn link" data-clear-all>' + esc(t("wall.filter_clear")) + "</button>" : "") + "</p>";
  }
  function clearFilters(all) {
    modelFilter = ""; rackFilter = ""; matFilter = ""; nozFilter = ""; store.set("pf-wall-racks", "");
    ["model", "rackSel", "matSel", "nozSel"].forEach(function (id) { document.getElementById(id).value = ""; });
    if (all) { filter = null; query = ""; document.getElementById("q").value = ""; }
    filterLabel(); render();
  }
  function visible(p) {
    if (filter && p.cls !== filter) return false;
    if (modelFilter && p.model !== modelFilter) return false;
    if (matFilter && !(p.materials || []).some(function (m) { return m.toLowerCase() === matFilter; })) return false;
    if (nozFilter && ((p.kit || {}).nozzles || []).indexOf(nozFilter) < 0) return false;  // either nozzle (L2)
    var rf = rackFilter;
    if (rf && (rf.indexOf("row:") === 0 ? (racksById()[p.rack] || {}).row !== rf.slice(4) : (p.rack || "") !== rf)) return false;
    if (query) {
      var q = query.toLowerCase();
      if (![p.name, p.short || "", p.d.job_full || p.d.job || "", p.model, (racksById()[p.rack] || {}).name || ""].some(function (v) { return String(v).toLowerCase().indexOf(q) >= 0; })) return false;
    }
    return true;
  }

  // Even rows: preferably a column count that divides the number (16 → 8×2 or 4×4). "Everything on one
  // screen": each rack gets √(1.5·n) columns with equally wide cards, so the racks can stand side by side.
  function tileMin() { return ({ S: 128, M: 210, L: 250, XL: 440 }[size] || 210); }
  // Rows of racks (optional, Settings › Features): a rack that stands in a row shares the width with its
  // neighbours, so it gets a column count of its own, as in "Everything on one screen".
  function rowOf(rack) { return rows.length && rack && rack.row ? rack.row : ""; }
  // A colour per rack or per row (1.0.14, feedback #34; Settings › Racks, off by default): one of six from a
  // fixed set that keeps clear of the state colours, given in the racks' or rows' order. The printers without
  // a rack, and the racks in no row, get none. The name always stands beside it: the colour is never alone.
  function grpOf(rack) {
    if (!rack || !rack.id) return 0;
    var ids = groupColour === "rack" ? racks.map(function (r) { return r.id; }) : groupColour === "row" ? rows.map(function (x) { return x.id; }) : [];
    var i = ids.indexOf(groupColour === "rack" ? rack.id : rowOf(rack));
    return i < 0 ? 0 : i % 6 + 1;
  }
  function grpAttr(rack) { var n = grpOf(rack); return n ? ' data-grp="' + n + '"' : ""; }
  function rowName(id) {
    var w = rows.filter(function (x) { return x.id === id; })[0], n = String((w && w.name) || "");
    return /^[0-9A-Za-z][0-9A-Za-z-]{0,5}$/.test(n) ? t("wall.row") + " " + n : n;
  }
  // As many columns as the width has room for. In a row: two at the least (the racks then wrap onto a new line
  // instead of becoming one long column). Feedback 8: equally wide cards in all racks, and never so narrow that the
  // name is cut, so all racks get the same count from the width, also those with few printers (they get free space
  // at the end of the row).
  function fitCols(rack, n, width) {
    var fit = Math.floor((width + 6) / (tileMin() + 6));
    return rowOf(rack) && !narrow() ? Math.max(Math.min(2, n), Math.min(n, fit)) : Math.max(1, fit);
  }
  // A page with room for less than two cards side by side (a phone at M and larger): the racks of a row wrap
  // under each other anyway, so each gets the whole width and no row keeps two narrow columns (Kvalitet N1 on F2).
  function narrow() {
    return Math.floor((($racks.clientWidth || window.innerWidth) - 50 + 6) / (tileMin() + 6)) < 2;
  }
  // A rack's own column count, or its levels, is the most it gets: on a narrow screen it follows the width as the
  // other racks do (a phone check on 2026-12-10: four 77 px cards in a row, their text cut).
  function columnsFor(rack, n, width) {
    var fit = fitCols(rack, n, width);
    return rack && rack.cols ? Math.min(rack.cols, n, fit) : fit;
  }
  // A level wider than the room there is wraps onto more lines; each level still begins on a line of its own and
  // its last line is filled out with empty places, so the cards keep one width and one height (feedback 5 and 8).
  function wrapShape(sh, fit) {
    if (!sh || sh.cols <= fit) return sh;
    var cells = [];
    sh.rows.forEach(function (r) {
      var lines = Math.max(1, Math.ceil(r.length / fit));
      for (var i = 0; i < lines * fit; i++) cells.push(i < r.length ? r[i] : null);
    });
    return { rows: sh.rows, cols: fit, cells: cells };
  }

  // A rack with levels (operator 2026-12-07): one row per level, the top level first, as the rack stands in
  // the room. The printers on a level stand close together; a shorter level is filled out with empty places,
  // so the columns line up. Printers without a level come last. null = the rack has no levels and is laid
  // out by its column count.
  function shape(list) {
    if (!list.some(function (p) { return p.level != null; })) return null;
    var by = {}, levels = [];
    list.forEach(function (p) {
      var k = p.level == null ? 0 : p.level;
      if (!by[k]) { by[k] = []; levels.push(k); }
      by[k].push(p);
    });
    levels.sort(function (a, b) { return b - a; });
    var rows = levels.map(function (k) { return by[k]; });
    var cols = Math.max.apply(null, rows.map(function (r) { return r.length; }));
    var cells = [];
    rows.forEach(function (r) {
      for (var i = 0; i < cols; i++) cells.push(i < r.length ? r[i] : null);
    });
    return { rows: rows, cols: cols, cells: cells };
  }
  var EMPTY_TILE = '<div class="tile-empty" aria-hidden="true"></div>';

  function groups() {
    var byRack = {};
    Object.keys(tiles).forEach(function (id) {
      var p = tiles[id];
      var key = p.rack && racksById()[p.rack] ? p.rack : "";
      (byRack[key] = byRack[key] || []).push(p);
    });
    var out = racks.map(function (r) { return { rack: r, list: byRack[r.id] || [] }; });
    if (byRack[""]) out.push({ rack: { id: "", name: t("wall.unassigned"), cols: null }, list: byRack[""] });
    out.forEach(function (g) {
      g.list.sort(function (a, b) {
        var pa = a.pos == null ? 1e6 : a.pos, pb = b.pos == null ? 1e6 : b.pos;
        return pa - pb || a.name.localeCompare(b.name, undefined, { numeric: true });
      });
    });
    return out.filter(function (g) { return g.list.length; });
  }

  // The wall shows only calm numbers. What needs attention is on its own page (Attention in the top menu),
  // and the badge there is kept up to date from here. The tiles still show it with colour and a ring.
  var $navAttn = document.getElementById("navAttn");
  function renderCounts() {
    var all = Object.keys(tiles).map(function (k) { return tiles[k]; });
    if ($navAttn) {
      var na = all.filter(function (p) { return p.attention; }).length;
      $navAttn.textContent = na;
      $navAttn.hidden = !na;
      $navAttn.setAttribute("aria-label", t("nav.attention_count", { n: na }));
    }
    var n = function (f) { return all.filter(f).length; };
    var items = [
      ["print", t("count.print"), n(function (p) { return p.cls === "print"; })],
      ["pause", t("count.pause"), n(function (p) { return p.cls === "pause"; })],
      ["idle", t("count.idle"), n(function (p) { return p.cls === "idle"; })],
    ];
    var no = n(function (p) { return p.cls === "off"; });
    if (no) items.push(["off", t("count.off"), no]);
    var nm = n(function (p) { return p.maintenance; });
    if (nm) items.push(["maint", t("count.maint"), nm]);
    var quiet = '<div class="quiet">' + items.map(function (x) {
      return '<button type="button" class="qcount c-' + x[0] + '" data-filter="' + x[0] + '" aria-pressed="' + (filter === x[0]) + '"><i class="dot"></i><b>' + x[2] + "</b> " + esc(x[1]) + "</button>";
    }).join("") + '<span class="qtotal">' + esc(t("count.total", { n: all.length })) + "</span>" + nextFree(all) + "</div>";
    var sw = shared;
    quiet += Object.keys(sw).sort(function (a, b) { return sw[b].n - sw[a].n; }).map(function (c) {
      var x = sw[c];
      return '<p class="shared-warn" title="' + esc(errFull(x.e)) + '">' + WARN_SVG +
        esc(t("count.shared_warn", { n: x.n, text: errShort(x.e), code: errCode(c) })) + "</p>";
    }).join("");
    if ($counts.innerHTML !== quiet) keepFocus($counts, function () { $counts.innerHTML = quiet; });
  }

  // R1: the printer that becomes idle first (not read-only or in maintenance). Opens the panel on a click.
  function nextFree(all) {
    var cand = all.filter(function (p) { return p.cls === "print" && p.eta_ts && !p.read_only && !p.maintenance; })
      .sort(function (a, b) { return a.eta_ts - b.eta_ts; })[0];
    if (!cand) return "";
    var mins = Math.max(0, Math.round((cand.eta_ts - now()) / 60));
    return '<button type="button" class="next-free" data-next-free="' + esc(cand.id) + '">' +
      esc(t("count.next_free", { name: label(cand), time: hhmm(cand.eta_ts), min: mins })) + "</button>";
  }

  // Which tiles are shown where. If this changes, the wall is redrawn; otherwise only changed tiles are
  // replaced.
  function layout() {
    var gs = groups();
    var width = ($racks.clientWidth || window.innerWidth) - 50;
    var parts = [];
    // How many racks with something to show share each row: they share the width of the page between them
    var inRow = {};
    gs.forEach(function (g) { var w = rowOf(g.rack); if (w && g.list.some(visible)) inRow[w] = (inRow[w] || 0) + 1; });
    gs = gs.map(function (g) {
      var list = g.list.filter(visible), sh = shape(list), w = rowOf(g.rack);
      var share = w && !narrow() ? (($racks.clientWidth || window.innerWidth) - 10 * (inRow[w] - 1)) / inRow[w] - 48 : width;
      if (sh) sh = wrapShape(sh, fitCols(g.rack, sh.cols, share));
      var cols = sh ? sh.cols : list.length ? columnsFor(g.rack, list.length, share) : 0;
      var cells = sh ? sh.cells : list;
      parts.push(g.rack.id + ":" + rowOf(g.rack) + ":" + cols + ":" + cells.map(function (p) { return p ? p.id : "-"; }).join(","));
      return { rack: g.rack, list: list, cols: cols, cells: cells, rows: sh ? sh.rows : null };
    });
    return { gs: gs, key: [size, canOperate, selecting, groupColour,
      rows.map(function (w) { return w.id + "=" + w.name; }).join(",")].concat(parts).join("|") };
  }
  var lastLayout = "", tileCache = {};

  // Feedback 9: short rack names ("1", "2B") are shown with the word for rack in the user's language ("Rack
  // 1", "Reol 1"). Longer names the operator has written themselves are shown as they are.
  function rackTitle(r) {
    var n = String((r && r.name) || "");
    return /^[0-9A-Za-z][0-9A-Za-z-]{0,5}$/.test(n) ? t("wall.rack") + " " + n : n;
  }
  // --- floor plan (operator 2026-12-01, approved sketch) ---------------------------------------
  // "Map" next to S/M/L/XL: the racks as blocks on a grid, as they stand on the floor. The printers are in
  // the racks in the same order and with the same columns as on the wall; if the rack is turned 90°, rows and
  // columns are swapped. The administrator can drag the racks and text labels into place and turn the racks.
  // The map is stored in /api/floor. Walls, pathways and doors (feedback #38) are drawn under the racks.
  var UNIT = 10, CELL_W = 52, CELL_H = 38, GAP = 3, PAD = 6, HEAD = 18, MAXU = 400, DOOR_W = 10;
  var floor = null, floorEdit = false, draft = null, floorLoading = false, drag = null;
  // tool: "wall", "area" or "door" while one is chosen; pend: a wall or pathway being drawn; shapeDrag: a wall,
  // pathway or door being moved, or one of its handles.
  // sel: the wall, pathway or door last tapped ({kind, i}); its handles are shown, and the bar offers to remove
  // it (and to turn a door), which works on a phone, where the map is drawn small.
  var tool = null, pend = null, shapeDrag = null, sel = null, selClear = false;
  var SHAPE_MAX = { walls: 300, areas: 50, doors: 100 };  // as the server keeps (app.py, clean_floor)
  var EMPTY_FLOOR = function () { return { racks: {}, labels: [], walls: [], areas: [], doors: [], can_edit: false }; };
  function loadFloor() {
    if (floorLoading) return;
    floorLoading = true;
    fetch("/api/floor", { headers: { Accept: "application/json" }, cache: "no-store" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) { floorLoading = false; floor = d || EMPTY_FLOOR(); render(); })
      .catch(function () { floorLoading = false; floor = EMPTY_FLOOR(); render(); });
  }
  function rackDims(g, rot) {
    var n = g.list.length, sh = shape(g.list);
    var cols = Math.max(1, g.rack.cols ? Math.min(g.rack.cols, n) : Math.min(n, 8)), rows = Math.max(1, Math.ceil(n / cols));
    if (sh) { cols = sh.cols; rows = sh.rows.length; }
    if (rot === 90) { var tmp = cols; cols = rows; rows = tmp; }
    return { cols: cols, rows: rows, w: PAD * 2 + cols * CELL_W + (cols - 1) * GAP, h: PAD * 2 + HEAD + rows * CELL_H + (rows - 1) * GAP };
  }
  // A rack with levels is drawn from the front, the top level at the top. Turned a quarter, each level is a
  // column instead, the top level to the left, so a printer keeps its neighbours.
  function mapCells(g, rot) {
    var sh = shape(g.list);
    if (!sh) return g.list;
    if (rot !== 90) return sh.cells;
    var out = [], n = sh.rows.length;
    for (var c = 0; c < sh.cols; c++) for (var r = 0; r < n; r++) out.push(sh.cells[r * sh.cols + c]);
    return out;
  }
  function placements(gs) {
    // Racks without a place on the map are put below the others, so the map is usable before anyone has drawn
    // it.
    var src = (floorEdit ? draft : floor) || { racks: {} }, out = {}, maxY = 0;
    gs.forEach(function (g) {
      var p = src.racks[g.rack.id];
      if (p) maxY = Math.max(maxY, p.y + Math.ceil(rackDims(g, p.rot).h / UNIT));
    });
    var y = maxY ? maxY + 2 : 1;
    gs.forEach(function (g) {
      var p = src.racks[g.rack.id];
      if (!p) { p = { x: 1, y: y, rot: 0 }; y += Math.ceil(rackDims(g, 0).h / UNIT) + 2; }
      out[g.rack.id || "_"] = p;
    });
    return out;
  }
  function mapCell(p, fs) {
    var running = (p.cls === "print" || p.cls === "pause") && p.progress_value != null;
    var lbl = tileLabel(p, true);
    return '<button type="button" class="map-p c-' + esc(p.cls) + (fs || visible(p) ? "" : " map-dim") + (p.attention ? " map-attn" : "") +
      '" data-id="' + esc(p.id) + '" title="' + esc(lbl) + '" aria-label="' + esc(lbl) + '"><b>' + esc(label(p)) + "</b>" +
      (running ? '<i><u data-w="' + Math.max(0, Math.min(100, p.progress_value)) + '"></u></i>' : "") + "</button>";
  }
  // Walls, pathways and doors as SVG, in grid units times UNIT. edit adds the handles and what is being drawn.
  function wallKind(w) { return w.y1 === w.y2 ? "h" : w.x1 === w.x2 ? "v" : ""; }
  function doorEnds(d) { return d.rot === 90 ? [d.x, d.y, d.x, d.y + d.w] : [d.x, d.y, d.x + d.w, d.y]; }
  function shapesInner(src, edit) {
    var U = UNIT, out = [];
    var hnd = function (x, y, h) { return '<circle class="map-hnd" data-h="' + h + '" cx="' + x * U + '" cy="' + y * U + '" r="6"/>'; };
    var on = function (kind, i) { return edit && sel && sel.kind === kind && sel.i === i; };
    var cls = function (kind, i) { return on(kind, i) ? " map-sel" : ""; };
    (src.areas || []).forEach(function (a, i) {
      out.push('<g class="map-area' + cls("areas", i) + '" data-shape="areas" data-i="' + i + '"><rect x="' + a.x * U + '" y="' + a.y * U + '" width="' + a.w * U + '" height="' + a.h * U + '" rx="3"/>' +
        (a.text ? '<text x="' + (a.x * U + 8) + '" y="' + (a.y * U + Math.min(a.h * U / 2 + 4, 18)) + '">' + esc(a.text) + "</text>" : "") +
        (on("areas", i) ? hnd(a.x + a.w, a.y + a.h, "2") : "") + "</g>");
    });
    (src.walls || []).forEach(function (w, i) {
      var xy = ' x1="' + w.x1 * U + '" y1="' + w.y1 * U + '" x2="' + w.x2 * U + '" y2="' + w.y2 * U + '"';
      out.push('<g class="map-wall' + cls("walls", i) + '" data-shape="walls" data-i="' + i + '">' + (edit ? '<line class="map-hit"' + xy + "/>" : "") + '<line class="map-ln"' + xy + "/>" +
        (on("walls", i) ? hnd(w.x1, w.y1, "1") + hnd(w.x2, w.y2, "2") : "") + "</g>");
    });
    (src.doors || []).forEach(function (d, i) {
      var e = doorEnds(d), x = d.x * U, y = d.y * U, w = d.w * U;
      // The opening over the wall, the door leaf and its swing: into the room above (or to the right when turned).
      var leaf = d.rot === 90 ? [x + w, y] : [x, y - w], arc = d.rot === 90 ? "M" + x + " " + (y + w) + " A" + w + " " + w + " 0 0 0 " + (x + w) + " " + y
                                                                         : "M" + (x + w) + " " + y + " A" + w + " " + w + " 0 0 0 " + x + " " + (y - w);
      out.push('<g class="map-door' + cls("doors", i) + '" data-shape="doors" data-i="' + i + '">' + (edit ? '<line class="map-hit" x1="' + e[0] * U + '" y1="' + e[1] * U + '" x2="' + e[2] * U + '" y2="' + e[3] * U + '"/>' : "") +
        '<line class="map-gap" x1="' + e[0] * U + '" y1="' + e[1] * U + '" x2="' + e[2] * U + '" y2="' + e[3] * U + '"/>' +
        '<line class="map-leaf" x1="' + x + '" y1="' + y + '" x2="' + leaf[0] + '" y2="' + leaf[1] + '"/><path class="map-swing" d="' + arc + '"/>' +
        (on("doors", i) ? hnd(e[2], e[3], "2") : "") + "</g>");
    });
    if (edit && pend) {
      var s = pend.s, t2 = pend.e;
      if (pend.kind === "wall") out.push('<line class="map-ghost" x1="' + s.x * U + '" y1="' + s.y * U + '" x2="' + t2.x * U + '" y2="' + t2.y * U + '"/>' +
                                          '<circle class="map-hnd" cx="' + s.x * U + '" cy="' + s.y * U + '" r="6"/>');
      else out.push('<rect class="map-ghost-area" x="' + Math.min(s.x, t2.x) * U + '" y="' + Math.min(s.y, t2.y) * U + '" width="' + Math.abs(t2.x - s.x) * U +
                    '" height="' + Math.abs(t2.y - s.y) * U + '"/>');
    }
    return out.join("");
  }
  // The buttons that remove a wall, pathway or door, and turn a door, placed by data-x and data-y as the racks.
  function shapeButtons(src) {
    var out = [];
    var btn = function (kind, i, x, y, act, sym, label) {
      return '<button type="button" class="map-x" data-map="' + act + '" data-kind="' + kind + '" data-i="' + i + '" data-x="' + x + '" data-y="' + y +
        '" aria-label="' + esc(label) + '" title="' + esc(label) + '">' + sym + "</button>";
    };
    (src.walls || []).forEach(function (w, i) { out.push(btn("walls", i, (w.x1 + w.x2) / 2, (w.y1 + w.y2) / 2, "delshape", "×", t("wall.map_del_wall"))); });
    (src.areas || []).forEach(function (a, i) { out.push(btn("areas", i, a.x + a.w, a.y, "delshape", "×", t("wall.map_del_area"))); });
    (src.doors || []).forEach(function (d, i) {
      var e = doorEnds(d), mx = (e[0] + e[2]) / 2, my = (e[1] + e[3]) / 2;
      out.push(btn("doors", i, d.rot === 90 ? mx - 3 : mx, d.rot === 90 ? my : my + 3, "delshape", "×", t("wall.map_del_door")));
      out.push(btn("doors", i, d.rot === 90 ? mx - 3 : mx + 4, d.rot === 90 ? my + 4 : my + 3, "rotdoor", "↻", t("wall.map_rotate_door")));
    });
    return out.join("");
  }
  // How far the drawing reaches, in pixels, so the floor is made large enough for it.
  function shapesExtent(src) {
    var x = 0, y = 0;
    (src.walls || []).forEach(function (w) { x = Math.max(x, w.x1, w.x2); y = Math.max(y, w.y1, w.y2); });
    (src.areas || []).forEach(function (a) { x = Math.max(x, a.x + a.w); y = Math.max(y, a.y + a.h); });
    (src.doors || []).forEach(function (d) { var e = doorEnds(d); x = Math.max(x, e[2] + (d.rot === 90 ? d.w : 0)); y = Math.max(y, e[3]); });
    return [x * UNIT, y * UNIT];
  }
  function drawShapes() {
    var svg = document.querySelector("#floor .map-draw");
    if (svg) svg.innerHTML = shapesInner(draft || {}, true);
  }
  // fs: the copy in a Full screen panel (fullscreen.js): no editing, no filter, and no id (Status keeps #floor).
  function mapHTML(fs) {
    var gs = groups(), pos = placements(gs), src = (floorEdit ? draft : floor) || {}, lbls = src.labels || [];
    var bar = "";
    if (floor && floor.can_edit && !fs) {
      bar = floorEdit
        ? '<button type="button" class="btn primary" data-map="done">' + esc(t("wall.map_done")) + '</button><button type="button" class="btn" data-map="cancel">' +
          esc(t("wall.map_cancel")) + '</button><button type="button" class="btn" data-map="label">' + esc(t("wall.map_add_label")) + "</button>" +
          [["wall", t("wall.map_add_wall")], ["area", t("wall.map_add_area")], ["door", t("wall.map_add_door")]].map(function (k) {
            return '<button type="button" class="btn" data-map="tool" data-tool="' + k[0] + '" aria-pressed="' + String(tool === k[0]) + '">' + esc(k[1]) + "</button>";
          }).join("") +
          (rows.length ? '<button type="button" class="btn" data-map="byrows">' + esc(t("wall.map_by_rows")) + "</button>" : "") +
          (sel ? '<button type="button" class="btn" data-map="delsel">' + esc(sel.kind === "walls" ? t("wall.map_del_wall") : sel.kind === "areas" ? t("wall.map_del_area") : t("wall.map_del_door")) + "</button>" +
                 (sel.kind === "doors" ? '<button type="button" class="btn" data-map="rotsel">' + esc(t("wall.map_rotate_door")) + "</button>" : "") : "") +
          '<span class="muted map-hint" aria-live="polite">' + esc(tool === "wall" ? t("wall.map_help_wall") : tool === "area" ? t("wall.map_help_area") : tool === "door" ? t("wall.map_help_door") : t("wall.map_help")) + "</span>"
        : '<button type="button" class="btn" data-map="edit">' + esc(t("wall.map_edit")) + "</button>";
    }
    var editing = floorEdit && !fs, ext = shapesExtent(src);
    var html = (bar ? '<div class="map-bar">' + bar + "</div>" : "") + '<div class="map-wrap"><div class="floor' + (editing ? " editing" : "") + (editing && tool ? " drawing" : "") + '"' +
      (fs ? "" : ' id="floor"') + ' data-ew="' + ext[0] + '" data-eh="' + ext[1] + '"><svg class="map-draw" aria-hidden="true">' + shapesInner(src, editing) + "</svg>";
    gs.forEach(function (g) {
      var key = g.rack.id || "_", p = pos[key], d = rackDims(g, p.rot);
      html += '<section class="map-rack" data-rack="' + esc(key) + '"' + grpAttr(g.rack) + ' data-x="' + p.x + '" data-y="' + p.y + '" data-wpx="' + d.w + '" data-hpx="' + d.h + '"' +
        (p.rot === 90 ? ' data-rot="90"' : "") + ' aria-label="' + esc(rackTitle(g.rack)) + '"><h3>' + esc(rackTitle(g.rack)) + "</h3>" +
        (floorEdit && !fs && g.rack.id ? '<button type="button" class="map-rot" data-map="rot" data-rack-id="' + esc(g.rack.id) + '" aria-label="' + esc(t("wall.map_rotate")) + '" title="' + esc(t("wall.map_rotate")) + '">↻</button>' : "") +
        '<div class="map-cells" data-cols="' + d.cols + '" data-rows="' + d.rows + '">' +
        mapCells(g, p.rot).map(function (p) { return p ? mapCell(p, fs) : '<span class="map-empty" aria-hidden="true"></span>'; }).join("") + "</div></section>";
    });
    lbls.forEach(function (l, i) {
      html += '<div class="map-lbl" data-label="' + i + '" data-x="' + l.x + '" data-y="' + l.y + '">' + esc(l.text) +
        (floorEdit && !fs ? '<button type="button" data-map="dellabel" data-label-i="' + i + '" aria-label="' + esc(t("wall.map_del_label")) + '">×</button>' : "") + "</div>";
    });
    if (editing) html += shapeButtons(src);
    return html + "</div></div>";
  }
  // How large a map of w × h is drawn. fitH: the height a Full screen panel has for it; it is then scaled to fit, up
  // or down. On Status (room: the height left in the window) a small map grows until it reaches the window's width or
  // height, and never shrinks for the height (feedback #44): a tall map keeps its size and the page scrolls. While
  // editing it is at most 1:1.
  function floorScale(w, h, width, fitH, room, editing) {
    var scale = Math.min(4, width / w);
    if (fitH) return Math.min(scale, Math.max(0.1, fitH / h));
    return Math.min(scale, editing ? 1 : Math.max(1, room / h));
  }
  function placeFloor(fl, fitH) {
    fl = fl || document.getElementById("floor");
    if (!fl) return;
    var maxX = 0, maxY = 0;
    fl.querySelectorAll("[data-x]").forEach(function (el) {
      var x = +el.dataset.x * UNIT, y = +el.dataset.y * UNIT;
      el.style.left = x + "px"; el.style.top = y + "px";
      if (el.dataset.wpx) { el.style.width = el.dataset.wpx + "px"; el.style.height = el.dataset.hpx + "px"; }
      maxX = Math.max(maxX, x + (+el.dataset.wpx || el.offsetWidth));
      maxY = Math.max(maxY, y + (+el.dataset.hpx || el.offsetHeight));
    });
    fl.querySelectorAll(".map-cells").forEach(function (c) {
      c.style.gridTemplateColumns = "repeat(" + c.dataset.cols + ", " + CELL_W + "px)";
      c.style.gridTemplateRows = "repeat(" + c.dataset.rows + ", " + CELL_H + "px)";
      c.style.gridAutoFlow = c.parentNode.dataset.rot === "90" ? "column" : "row";
    });
    maxX = Math.max(maxX, +fl.dataset.ew || 0); maxY = Math.max(maxY, +fl.dataset.eh || 0);
    var w = maxX + 2 * UNIT, h = maxY + 2 * UNIT;
    if (floorEdit && !fitH) { w += 30 * UNIT; h += 20 * UNIT; }  // space to drag the racks out onto
    fl.style.width = w + "px"; fl.style.height = h + "px";
    var svg = fl.querySelector(".map-draw");
    if (svg) { svg.setAttribute("width", w); svg.setAttribute("height", h); svg.setAttribute("viewBox", "0 0 " + w + " " + h); }
    var wrap = fl.parentNode, room = window.innerHeight - wrap.getBoundingClientRect().top - window.scrollY - 42;  // the page's own margin below
    var scale = floorScale(w, h, wrap.clientWidth, fitH, room, floorEdit);
    fl.style.transform = scale !== 1 ? "scale(" + scale + ")" : "";
    wrap.style.height = Math.ceil(h * scale) + "px";
    fl.dataset.scale = String(scale);
    fl.style.setProperty("--inv", String(1 / scale));  // handles keep their size on the screen however small the map
  }
  // Which view and size are pressed. The sizes are hidden on the map, where they do not apply.
  function markViews() {
    document.querySelectorAll("#sizes button").forEach(function (b) { b.setAttribute("aria-pressed", String(b.dataset.size === size)); });
    document.querySelectorAll("#views button").forEach(function (b) { b.setAttribute("aria-pressed", String((b.dataset.view === "map") === (size === "MAP"))); });
    var sz = document.getElementById("sizes");
    if (sz) sz.hidden = size === "MAP";
  }
  function renderMap() {
    if (!floor) {
      loadFloor();
      if (!$racks.querySelector("#floor")) $racks.innerHTML = '<p class="empty">' + esc(t("wall.loading")) + "</p>";
      return;
    }
    keepFocus($racks, function () { $racks.innerHTML = mapHTML(); });
    applyStyles($racks);
    placeFloor();
    lastLayout = "map";
    markViews();
    refreshDrawer();
  }
  function mapAction(b) {
    var a = b.dataset.map;
    if (a === "edit") {
      draft = JSON.parse(JSON.stringify({ racks: floor.racks || {}, labels: floor.labels || [], walls: floor.walls || [],
                                          areas: floor.areas || [], doors: floor.doors || [] }));
      tool = null; pend = null; sel = null;
      var pos = placements(groups());
      Object.keys(pos).forEach(function (k) { if (k !== "_" && !draft.racks[k]) draft.racks[k] = pos[k]; });
      floorEdit = true;
    } else if (a === "cancel") {
      floorEdit = false; draft = null; tool = null; pend = null; sel = null;
    } else if (a === "done") {
      fetch("/api/floor", { method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": body.dataset.csrf || "" },
                            body: JSON.stringify(draft) })
        .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
        .then(function (d) {
          floor = { racks: d.racks, labels: d.labels, walls: d.walls, areas: d.areas, doors: d.doors, can_edit: true };
          floorEdit = false; draft = null; tool = null; pend = null; sel = null; render();
          if (window.pfToast) window.pfToast(t("wall.map_saved"));
        })
        .catch(function () { if (window.pfToast) window.pfToast(t("wall.map_failed"), { need: true }); });
      return;
    } else if (a === "rot") {
      var r = draft.racks[b.dataset.rackId];
      if (r) r.rot = r.rot === 90 ? 0 : 90;
    } else if (a === "label") {
      var text = window.prompt(t("wall.map_label_prompt"));
      if (text && text.trim()) draft.labels.push({ text: text.trim().slice(0, 40), x: 2, y: 2 });
    } else if (a === "dellabel") {
      draft.labels.splice(+b.dataset.labelI, 1);
    } else if (a === "tool") {
      tool = tool === b.dataset.tool ? null : b.dataset.tool; pend = null; sel = null;
      if (tool && atMax(tool + "s")) tool = null;
    } else if (a === "delshape" || a === "delsel") {
      var k = a === "delsel" ? sel && sel.kind : b.dataset.kind, n = a === "delsel" ? sel && sel.i : +b.dataset.i;
      if (k) (draft[k] || []).splice(n, 1);
      sel = null;
    } else if (a === "rotdoor" || a === "rotsel") {
      var dr = draft.doors[a === "rotsel" ? sel && sel.i : +b.dataset.i];
      if (dr) dr.rot = dr.rot === 90 ? 0 : 90;
    } else if (a === "byrows") {
      // A starting point: each row on a line of its own with its racks side by side, and the racks in no row
      // on the last line. Nothing is saved before "Done", and every rack can be dragged afterwards.
      var x = 1, y = 1, tall = 0, cur = null;
      groups().forEach(function (g) {
        if (!g.rack.id) return;
        var w = rowOf(g.rack), d = rackDims(g, 0);
        if (cur !== null && w !== cur) { x = 1; y += tall + 3; tall = 0; }
        cur = w;
        draft.racks[g.rack.id] = { x: x, y: y, rot: 0 };
        x += Math.ceil(d.w / UNIT) + 2;
        tall = Math.max(tall, Math.ceil(d.h / UNIT));
      });
    }
    render();
  }
  // The grid point under the pointer, in grid units, inside the frame the server keeps.
  function gridAt(e) {
    var fl = document.getElementById("floor"), r = fl.getBoundingClientRect(), sc = +fl.dataset.scale || 1;
    var c = function (v) { return Math.max(0, Math.min(MAXU, Math.round(v / sc / UNIT))); };
    return { x: c(e.clientX - r.left), y: c(e.clientY - r.top) };
  }
  // A wall drawn almost straight is made straight.
  function straight(s, p) {
    var dx = Math.abs(p.x - s.x), dy = Math.abs(p.y - s.y);
    if (dy <= dx * 0.2) return { x: p.x, y: s.y };
    if (dx <= dy * 0.2) return { x: s.x, y: p.y };
    return p;
  }
  // A door put near a straight wall goes onto it, along the wall's line; elsewhere it lies flat. "Near" is
  // about a fingertip on the screen, however small the map is drawn.
  function newDoor(p) {
    var best = null, fl = document.getElementById("floor"), sc = +(fl && fl.dataset.scale) || 1;
    var tol = Math.max(3, Math.round(24 / sc / UNIT)), near = function (v, a, b) { return v >= Math.min(a, b) - tol && v <= Math.max(a, b) + tol; };
    draft.walls.forEach(function (w) {
      var k = wallKind(w);
      if (k === "h" && Math.abs(p.y - w.y1) <= tol && near(p.x, w.x1, w.x2)) best = best || { x: p.x, y: w.y1, rot: 0 };
      if (k === "v" && Math.abs(p.x - w.x1) <= tol && near(p.y, w.y1, w.y2)) best = best || { x: w.x1, y: p.y, rot: 90 };
    });
    var d = best || { x: p.x, y: p.y, rot: 0 }, half = Math.floor(DOOR_W / 2);
    if (d.rot === 90) d.y = Math.max(0, d.y - half); else d.x = Math.max(0, d.x - half);
    d.w = DOOR_W;
    return d;
  }
  // The map keeps at most SHAPE_MAX of each; at the limit the tool is put away and the toast says why.
  function atMax(kind) {
    if ((draft[kind] || []).length < SHAPE_MAX[kind]) return false;
    if (window.pfToast) window.pfToast(t("wall.map_limit", { n: SHAPE_MAX[kind] }), { need: true });
    return true;
  }
  function finishPend() {
    var s = pend.s, p = pend.e, kind = pend.kind;
    pend = null;
    if (kind === "wall") {
      if (s.x !== p.x || s.y !== p.y) draft.walls.push({ x1: s.x, y1: s.y, x2: p.x, y2: p.y });
      if (atMax("walls")) tool = null;
    } else if (s.x !== p.x && s.y !== p.y) {
      var name = window.prompt(t("wall.map_area_prompt"), "");
      draft.areas.push({ x: Math.min(s.x, p.x), y: Math.min(s.y, p.y), w: Math.abs(p.x - s.x), h: Math.abs(p.y - s.y), text: (name || "").trim().slice(0, 40) });
      if (atMax("areas")) tool = null;
    }
    render();
  }
  // Drawing with a tool chosen: a wall is dragged from end to end, or tapped at both ends (on a phone); a
  // pathway is dragged from corner to corner; a door is put where it is tapped.
  $racks.addEventListener("pointerdown", function (e) {
    if (!floorEdit || !tool || e.button !== 0 || e.target.closest("button") || !e.target.closest("#floor")) return;
    var p = gridAt(e);
    e.preventDefault();
    if (tool === "door") { draft.doors.push(newDoor(p)); if (atMax("doors")) tool = null; render(); return; }
    if (pend && pend.tap) { pend.e = tool === "wall" ? straight(pend.s, p) : p; finishPend(); return; }
    pend = { kind: tool, s: p, e: p, moved: false };
    document.getElementById("floor").setPointerCapture(e.pointerId);
    drawShapes();
  });
  // Without a tool: a wall, pathway or door is moved by dragging it, or reshaped by dragging a round handle.
  $racks.addEventListener("pointerdown", function (e) {
    if (!floorEdit || tool || e.button !== 0) return;
    var g = e.target.closest("[data-shape]");
    if (!g) {  // a tap on the open floor lets go of the chosen one (drawn again when the pointer is let go)
      if (sel && e.target.closest("#floor") && !e.target.closest("button, .map-rack, .map-lbl")) { sel = null; selClear = true; }
      return;
    }
    var item = (draft[g.dataset.shape] || [])[+g.dataset.i];
    if (!item) return;
    sel = { kind: g.dataset.shape, i: +g.dataset.i };
    shapeDrag = { kind: g.dataset.shape, item: item, h: e.target.dataset.h || "", at: gridAt(e), orig: JSON.parse(JSON.stringify(item)) };
    document.getElementById("floor").setPointerCapture(e.pointerId);
    e.preventDefault();
  });
  $racks.addEventListener("pointermove", function (e) {
    if (pend) {  // also between the two taps of a wall, so a mouse sees where it will go
      var p = gridAt(e);
      pend.e = pend.kind === "wall" ? straight(pend.s, p) : p;
      if (!pend.tap && (pend.e.x !== pend.s.x || pend.e.y !== pend.s.y)) pend.moved = true;
      drawShapes();
    } else if (shapeDrag) {
      var q = gridAt(e), dx = q.x - shapeDrag.at.x, dy = q.y - shapeDrag.at.y, o = shapeDrag.orig, it = shapeDrag.item, h = shapeDrag.h;
      var c = function (v) { return Math.max(0, Math.min(MAXU, v)); };
      if (shapeDrag.kind === "walls") {
        if (h !== "2") { it.x1 = c(o.x1 + dx); it.y1 = c(o.y1 + dy); }
        if (h !== "1") { it.x2 = c(o.x2 + dx); it.y2 = c(o.y2 + dy); }
        if (h) { var fixed = h === "1" ? { x: it.x2, y: it.y2 } : { x: it.x1, y: it.y1 }, m = straight(fixed, h === "1" ? { x: it.x1, y: it.y1 } : { x: it.x2, y: it.y2 });
                 if (h === "1") { it.x1 = m.x; it.y1 = m.y; } else { it.x2 = m.x; it.y2 = m.y; } }
      } else if (shapeDrag.kind === "areas") {
        if (h) { it.w = Math.max(1, o.w + dx); it.h = Math.max(1, o.h + dy); } else { it.x = c(o.x + dx); it.y = c(o.y + dy); }
      } else if (h) {
        it.w = Math.max(2, Math.min(40, o.w + (it.rot === 90 ? dy : dx)));
      } else { it.x = c(o.x + dx); it.y = c(o.y + dy); }
      drawShapes();
    }
  });
  function shapeEnd() {
    if (pend && !pend.tap) {
      if (pend.moved) finishPend();
      else if (pend.kind === "wall") pend.tap = true;  // a tap: the next tap ends the wall
      else pend = null;
      return;
    }
    if (selClear) { selClear = false; render(); return; }
    if (!shapeDrag) return;
    var it = shapeDrag.item;
    shapeDrag = null;
    if (it.x1 != null && it.x1 === it.x2 && it.y1 === it.y2) { draft.walls.splice(draft.walls.indexOf(it), 1); sel = null; }  // no length left
    render();
  }
  $racks.addEventListener("pointerup", shapeEnd);
  $racks.addEventListener("pointercancel", function () { pend = null; shapeDrag = null; selClear = false; if (floorEdit) render(); });
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Escape" || !floorEdit || !(tool || pend || sel)) return;
    if (pend) pend = null; else if (tool) tool = null; else sel = null;
    render();
  });
  // Drag racks and text labels (only when editing). The place snaps to the grid (10 px).
  $racks.addEventListener("pointerdown", function (e) {
    if (!floorEdit || tool || e.button !== 0) return;
    var el = e.target.closest(".map-rack, .map-lbl");
    if (!el || e.target.closest("button")) return;
    var fl = document.getElementById("floor");
    drag = { el: el, sx: e.clientX, sy: e.clientY, x: +el.dataset.x, y: +el.dataset.y, sc: +(fl && fl.dataset.scale) || 1 };
    el.setPointerCapture(e.pointerId);
    e.preventDefault();
  });
  $racks.addEventListener("pointermove", function (e) {
    if (!drag) return;
    var nx = Math.max(0, Math.round(drag.x + (e.clientX - drag.sx) / drag.sc / UNIT));
    var ny = Math.max(0, Math.round(drag.y + (e.clientY - drag.sy) / drag.sc / UNIT));
    drag.el.dataset.x = nx; drag.el.dataset.y = ny;
    drag.el.style.left = nx * UNIT + "px"; drag.el.style.top = ny * UNIT + "px";
  });
  function dragEnd() {
    if (!drag) return;
    var el = drag.el;
    drag = null;
    if (el.dataset.rack && el.dataset.rack !== "_") {
      var cur = draft.racks[el.dataset.rack] || {};
      draft.racks[el.dataset.rack] = { x: +el.dataset.x, y: +el.dataset.y, rot: cur.rot === 90 ? 90 : 0 };
    } else if (el.dataset.label != null) {
      var l = draft.labels[+el.dataset.label];
      if (l) { l.x = +el.dataset.x; l.y = +el.dataset.y; }
    }
    placeFloor();
  }
  $racks.addEventListener("pointerup", dragEnd);
  $racks.addEventListener("pointercancel", dragEnd);

  // Drawing and measuring make the page shorter for a moment, and the browser then moves a page that is
  // scrolled down to the top. The place is put back afterwards.
  function keepScroll(fn) {
    var x = window.scrollX, y = window.scrollY;
    fn();
    if (window.scrollX !== x || window.scrollY !== y) window.scrollTo(x, y);
  }
  function render() { keepScroll(renderNow); }
  function renderNow() {
    refreshShared();
    renderCounts();
    if (fsOn) { fsTell(null, null); return; }
    if (isPressed($racks)) { deferred = true; return; }
    if (size === "MAP") { renderMap(); return; }
    var L = layout();
    tileCache = {};
    var rackHTML = function (g) {
      if (!g.list.length) return "";
      var pick = selecting ? '<label class="rack-sel"><input type="checkbox" data-rack-sel="' + esc(g.rack.id) + '"><span class="visually-hidden">' +
        esc(t("wall.sel_rack", { name: rackTitle(g.rack) })) + "</span></label>" : "";
      return '<section class="rack" data-rack="' + esc(g.rack.id) + '"' + grpAttr(g.rack) + ' data-rw="' + g.cols + '" aria-label="' + esc(rackTitle(g.rack)) + '"><div class="rack-head">' + pick + "<h3>" + esc(rackTitle(g.rack)) + "</h3></div>" +
        '<div class="tiles" data-cols="' + g.cols + '">' + g.cells.map(function (p) { return p ? (tileCache[p.id] = tileHTML(p)) : EMPTY_TILE; }).join("") + "</div></section>";
    };
    // With rows in use: the row's name as a heading and its racks side by side, as they stand in the room
    // (they wrap on a narrow screen). The racks in no row come last, one under the other as before.
    var rowsHTML = function () {
      var out = [], cur = null;
      L.gs.forEach(function (g) {
        if (!g.list.length) return;
        var w = rowOf(g.rack);
        if (!cur || cur.row !== w) out.push(cur = { row: w, html: [] });
        cur.html.push(rackHTML(g));
      });
      return out.map(function (x) {
        var name = x.row ? rowName(x.row) : t("wall.no_row");
        return '<section class="rack-row' + (x.row ? "" : " rack-row-loose") + '" aria-label="' + esc(name) + '"><div class="row-head" role="heading" aria-level="3">' + esc(name) +
          '</div><div class="row-racks" data-tile-min="' + tileMin() + '">' + x.html.join("") + "</div></section>";
      }).join("");
    };
    var html = rows.length ? rowsHTML() : L.gs.map(rackHTML).join("");
    keepFocus($racks, function () {
      $racks.innerHTML = html || (Object.keys(tiles).length ? noMatchHTML() : '<p class="empty">' + esc(t("wall.no_printers")) + "</p>");
    });
    lastLayout = L.key;
    indexTiles();
    applyStyles($racks);
    equalize();
    chartFetch([$racks]);
    markViews();
    syncSelection();
    refreshDrawer();
  }

  // Equal height (operator 2026-11-29, variant A): all cards on the wall get the height of the tallest card,
  // so the grid becomes even. Measured again when cards are replaced; no flicker, because the measurement
  // happens before drawing. Long job names are shortened in the middle, so the end (material, time) shows:
  // "100832_O1-3__pet…PETG_8h9m".
  function fitMiddle(el) {
    var full = el.getAttribute("data-full") || el.textContent;
    el.setAttribute("data-full", full);
    el.textContent = full;
    if (el.scrollWidth <= el.clientWidth || full.length < 8) return;
    var lo = 4, hi = full.length - 1, best = 4;
    var cut = function (n) { var tail = Math.min(11, Math.floor(n / 2)); return full.slice(0, n - tail) + "…" + full.slice(full.length - tail); };
    while (lo <= hi) {
      var mid = (lo + hi) >> 1;
      el.textContent = cut(mid);
      if (el.scrollWidth <= el.clientWidth) { best = mid; lo = mid + 1; } else hi = mid - 1;
    }
    el.textContent = cut(best);
  }
  // Performance step 1 (roadmap, measured 2026-12-06: the wall froze up to 2.6 s): a full measurement of every
  // tile happens only on a full redraw (size, filter, view, window size) and when the browser is idle every
  // 5 minutes. A live update measures only the tiles it replaced, and remembers the natural height of the
  // others in tileH. All writes come before the reads, so the browser lays out the page once.
  var tileH = {}, tileHSet = 0;
  function wrapId(w) { var tl = w.querySelector(".tile"); return tl ? tl.getAttribute("data-id") : null; }
  function setTileH() {
    var max = 0;
    Object.keys(tileH).forEach(function (id) { max = Math.max(max, tileH[id]); });
    if (max === tileHSet) return;
    tileHSet = max;
    if (max) $racks.style.setProperty("--tile-h", max + "px"); else $racks.style.removeProperty("--tile-h");
  }
  function equalize() {
    $racks.querySelectorAll(".tile .job").forEach(function (el) { if (el.offsetParent) fitMiddle(el); });
    $racks.style.removeProperty("--tile-h");
    tileH = {}; tileHSet = 0;
    $racks.querySelectorAll(".tile-wrap").forEach(function (w) { var id = wrapId(w); if (id) tileH[id] = w.offsetHeight; });
    setTileH();
  }
  function equalizeSome(wraps) {
    wraps.forEach(function (w) { var j = w.querySelector(".job"); if (j && j.offsetParent) fitMiddle(j); });
    wraps.forEach(function (w) { w.style.minHeight = "0"; w.style.alignSelf = "start"; });  // natural height, not stretched by the row
    var hs = wraps.map(function (w) { return w.offsetHeight; });
    wraps.forEach(function (w, i) {
      w.style.removeProperty("min-height"); w.style.removeProperty("align-self");
      var id = wrapId(w); if (id) tileH[id] = hs[i];
    });
    setTileH();
  }
  function idleFull() {
    var run = function () { if (size !== "MAP" && !isPressed($racks)) equalize(); idleFull(); };
    setTimeout(function () {
      if (document.hidden) { idleFull(); return; }
      if (window.requestIdleCallback) window.requestIdleCallback(run, { timeout: 10000 }); else run();
    }, 300000);
  }
  idleFull();

  // Performance review 2026-12-09 (L1): a map from printer to its tile, so an update finds it without searching
  // the wall; tiles outside the screen are drawn when they come into view; and the layout and the counts are
  // worked out again only when a field they read has changed.
  var tileEl = {}, onScreen = {}, offStale = {};
  var seer = window.IntersectionObserver ? new IntersectionObserver(function (entries) {
    var due = [];
    entries.forEach(function (e) {
      var id = wrapId(e.target);
      if (!id) return;
      onScreen[id] = e.isIntersecting;
      if (e.isIntersecting && offStale[id]) { delete offStale[id]; due.push(id); }
      else if (e.isIntersecting) chartFetch([e.target]);
    });
    if (due.length) redraw(due);
  }, { rootMargin: "200px" }) : null;
  function indexTiles() {
    tileEl = {}; offStale = {};
    if (seer) seer.disconnect();
    $racks.querySelectorAll(".tile-wrap").forEach(function (w) {
      var id = wrapId(w);
      if (!id) return;
      tileEl[id] = w;
      if (seer) seer.observe(w);
    });
  }
  // What the layout reads (layout(), visible(), groups(), shape()), and what the counts above the wall read.
  var LAYOUT_KEYS = ["rack", "pos", "level", "name"], FILTER_KEYS = ["cls", "model", "materials", "kit", "short", "d"];
  var COUNT_KEYS = ["cls", "attention", "maintenance", "eta_ts", "read_only", "name", "short"];
  function touches(keys, list) {
    if (!keys) return true;  // unknown: assume it does
    for (var i = 0; i < list.length; i++) if (keys[list[i]]) return true;
    return false;
  }
  function filtering() { return !!(filter || modelFilter || matFilter || nozFilter || query || rackFilter); }

  // Live update: replace only the tiles that have changed, and leave the rest (and focus) as they are. ``keys``
  // is the set of fields that changed (from the stream's patches), or null when not known.
  function update(ids, keys) {
    var sharedMoved = touches(keys, ["errors", "cls"]) && refreshShared();  // before any count is drawn (N1)
    if (fsOn) { if (touches(keys, COUNT_KEYS)) renderCounts(); fsTell(ids, keys); return; }
    if (size === "MAP") {  // the map is redrawn (small), but not while someone is editing or dragging
      renderCounts();
      if (!floorEdit && !drag) render();
      return;
    }
    if (touches(keys, LAYOUT_KEYS) || (filtering() && touches(keys, FILTER_KEYS))) {
      var L = layout();
      if (L.key !== lastLayout) { render(); return; }
    }
    if (sharedMoved) { render(); return; }
    if (touches(keys, COUNT_KEYS) || touches(keys, ["errors"])) renderCounts();
    redraw(ids);
    if (openId && ids.indexOf(openId) >= 0) refreshDrawer();  // finding 62: only when the printer in the panel has changed
    if (selecting) syncSelection();
  }
  function redraw(ids, all) {
    var changed = [];
    ids.forEach(function (id) {
      var p = tiles[id], wrap = p && tileEl[id];
      if (!wrap || !wrap.isConnected) return;
      if (!all && seer && onScreen[id] === false) { offStale[id] = true; return; }  // drawn when seen
      var html = tileHTML(p);
      if (html === tileCache[id]) return;
      if (isPressed(wrap)) { deferred = true; return; }
      var tpl = document.createElement("template");
      tpl.innerHTML = html;
      var fresh = tpl.content.firstElementChild;
      keepFocus($racks, function () { wrap.replaceWith(fresh); });
      tileCache[id] = html;
      tileEl[id] = fresh;
      if (seer) { seer.unobserve(wrap); seer.observe(fresh); }
      applyStyles(fresh);
      changed.push(fresh);
    });
    if (changed.length) { equalizeSome(changed); chartFetch(changed); }
  }
  // The tiles outside the screen are brought up to date as well (code review 2026-12-09, L5), so the browser's Find,
  // printing and a screen reader's browse mode read today's text: at once before printing and on Ctrl/Cmd+F, and
  // otherwise when the browser is idle, at most every 30 s, a few at a time.
  function flushStale() {
    var ids = Object.keys(offStale);
    offStale = {};
    if (ids.length) redraw(ids, true);
  }
  function idleStale() {
    var ids = Object.keys(offStale);
    if (!ids.length) return;
    var run = window.requestIdleCallback || function (fn) { return setTimeout(function () { fn({ timeRemaining: function () { return 8; } }); }, 200); };
    run(function step(deadline) {
      while (ids.length && deadline.timeRemaining() > 2) {
        var id = ids.shift();
        if (offStale[id]) { delete offStale[id]; redraw([id], true); }
      }
      if (ids.length) run(step);
    });
  }
  setInterval(idleStale, 30000);
  window.addEventListener("beforeprint", flushStale);
  document.addEventListener("keydown", function (e) {
    if ((e.ctrlKey || e.metaKey) && (e.key === "f" || e.key === "F")) flushStale();
  });
  function refreshDrawer() {
    if (!openId || !tiles[openId] || $drawer.hidden) return;
    if (isPressed($drawer)) { deferred = true; return; }
    keepFocus($drawer, function () { openDrawer(openId); });
  }

  function fillSelects() {
    var models = {}, mats = {}, nozs = {}, twoNoz = false;
    Object.keys(tiles).forEach(function (k) {
      var p = tiles[k];
      models[p.model] = 1;
      // N1: one option per material whatever its case, shown as most printers spell it
      (p.materials || []).forEach(function (m) {
        var key = m.toLowerCase();
        mats[key] = mats[key] || {};
        mats[key][m] = (mats[key][m] || 0) + 1;
      });
      ((p.kit || {}).nozzles || []).forEach(function (n) { nozs[n] = 1; });
      if (((p.kit || {}).nozzles || []).length > 1) twoNoz = true;
    });
    // A chosen value that no printer reports any longer stays in the list, so the filter does not change by itself
    if (matFilter && !mats[matFilter]) { mats[matFilter] = {}; mats[matFilter][matFilter] = 1; }
    if (nozFilter) nozs[nozFilter] = 1;
    document.getElementById("nozHelp").hidden = !twoNoz;  // only when a printer has two nozzle sizes
    var ms = document.getElementById("model"), rs = document.getElementById("rackSel");
    ms.innerHTML = '<option value="">' + esc(t("wall.all_models")) + "</option>" + Object.keys(models).sort().map(function (m) {
      return "<option" + (m === modelFilter ? " selected" : "") + ">" + esc(m) + "</option>";
    }).join("");
    document.getElementById("matSel").innerHTML = '<option value="">' + esc(t("wall.all_materials")) + "</option>" +
      Object.keys(mats).sort(function (a, b) { return a.localeCompare(b); }).map(function (m) {
        var shown = Object.keys(mats[m]).sort(function (a, b) { return mats[m][b] - mats[m][a] || a.localeCompare(b); })[0];
        return '<option value="' + esc(m) + '"' + (m === matFilter ? " selected" : "") + ">" + esc(shown) + "</option>";
      }).join("");
    document.getElementById("nozSel").innerHTML = '<option value="">' + esc(t("wall.all_nozzles")) + "</option>" +
      Object.keys(nozs).sort(function (a, b) { return parseFloat(a) - parseFloat(b); }).map(function (n) {
        return '<option value="' + esc(n) + '"' + (n === nozFilter ? " selected" : "") + ">" + esc(window.pfDec(n)) + " mm</option>";
      }).join("");
    rs.innerHTML = '<option value="">' + esc(t("wall.all_racks")) + "</option>" + rows.map(function (w) {
      return '<option value="row:' + esc(w.id) + '"' + ("row:" + w.id === rackFilter ? " selected" : "") + ">" + esc(rowName(w.id)) + "</option>";
    }).join("") + racks.map(function (r) {
      return '<option value="' + esc(r.id) + '"' + (r.id === rackFilter ? " selected" : "") + ">" + esc(rackTitle(r)) + "</option>";
    }).join("");
    if (rackFilter.indexOf("row:") === 0 && !rows.some(function (w) { return "row:" + w.id === rackFilter; })) rackFilter = "";  // the row is gone
    filterLabel();
  }
  // "Filter (2)" when model and rack are chosen (and material and nozzle, #31)
  function filterLabel() {
    var n = (modelFilter ? 1 : 0) + (rackFilter ? 1 : 0) + (matFilter ? 1 : 0) + (nozFilter ? 1 : 0);
    document.getElementById("filterLabel").textContent = t("wall.filter") + (n ? " (" + n + ")" : "");
    var b = document.getElementById("filterBtn");
    if (n) b.setAttribute("data-active", ""); else b.removeAttribute("data-active");
  }

  // --- detail panel ---------------------------------------------------------------
  // The printer panel (design: status → actions → the printer now → details). Built from the top by what the
  // operator needs. Design review finding 3: when the panel opens, focus moves to the heading, and back to
  // where it came from when it closes. On a narrow screen the panel covers everything and is modal
  // (aria-modal).
  var drawerReturn = null;
  // K11: the files on the printer. Fetched when they are opened (and again with "Refresh"), not on every
  // status update
  var files = { id: null, state: null, data: null };
  // Fetch to the archive in the background (PrusaLink can take many minutes). The panel asks every 1.5 s
  // while it is in progress, and opens the file in the archive with the printer chosen when it has been
  // fetched.
  var fetches = {}, fetchTimer = null;
  function pollFetch(id) {
    clearTimeout(fetchTimer);
    fetch("/api/printers/" + encodeURIComponent(id) + "/files/fetch", { credentials: "same-origin" })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        var fx = d && d.fetch;
        var before = fetches[id];
        fetches[id] = fx || null;
        if (fx && fx.state === "done" && before && before.state === "running") {
          location.href = "/files/" + encodeURIComponent(fx.file_id) + "?printer=" + encodeURIComponent(id);
          return;
        }
        if (openId === id && files.id === id) openDrawer(id);
        if (fx && fx.state === "running") fetchTimer = setTimeout(function () { pollFetch(id); }, 1500);
      })
      .catch(function () { fetchTimer = setTimeout(function () { pollFetch(id); }, 5000); });
  }
  function startFetch(id, name, display, btn) {
    if (btn) btn.disabled = true;
    fetch("/api/printers/" + encodeURIComponent(id) + "/files/fetch", { method: "POST",
      headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: JSON.stringify({ name: name, display: display }) })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return [r.ok, d]; }); })
      .then(function (res) {
        if (!res[0]) { say((res[1] && res[1].message) || t("control.err.network"), true); if (btn) btn.disabled = false; return; }
        fetches[id] = res[1].fetch;
        if (openId === id) openDrawer(id);
        pollFetch(id);
      })
      .catch(function () { say(t("control.err.network"), true); if (btn) btn.disabled = false; });
  }

  function loadFiles(id) {
    pollFetch(id);  // a fetch may already be in progress (also started from another screen)
    files = { id: id, state: "loading", data: null };
    if (openId === id) openDrawer(id);
    fetch("/api/printers/" + encodeURIComponent(id) + "/files", { credentials: "same-origin" })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return [r.ok, d]; }); })
      .then(function (res) { if (files.id !== id) return; files = { id: id, state: res[0] ? "ok" : "err", data: res[1] }; if (openId === id) openDrawer(id); })
      .catch(function () { if (files.id !== id) return; files = { id: id, state: "err", data: {} }; if (openId === id) openDrawer(id); });
  }
  function fileDate(m) {
    if (!m) return "";
    var d = m.slice(0, 10).split("-"), out = Number(d[2]) + "." + Number(d[1]) + "." + d[0];
    return m.length > 10 ? out + " " + m.slice(11, 16) : out;  // 24 timer
  }
  function fileSize(n) {
    if (n == null) return "";
    return n >= 1048576 ? window.pfDec((n / 1048576).toFixed(1)) + " MB" : Math.max(1, Math.round(n / 1024)) + " kB";
  }
  function filesHtml(p) {
    if (files.id !== p.id) return "";
    var body;
    if (files.state === "loading") body = '<p class="muted" role="status">' + esc(t("printer_files.loading")) + "</p>";
    else if (files.state === "err") body = '<p class="err" role="status">' + esc((files.data && files.data.error) || t("printer_files.err.read")) + "</p>";
    else {
      var list = (files.data && files.data.files) || [], canPrint = canOperate && files.data.can_print;
      var fx = fetches[p.id], busy = !!(fx && fx.state === "running");
      body = list.length ? '<ul class="pd-files">' + list.map(function (f) {
        var meta = [fileSize(f.size), fileDate(f.mtime)].filter(Boolean).join(" · ");
        return "<li><div><b>" + esc(f.display || f.name) + "</b>" + (meta ? '<small class="muted">' + esc(meta) + "</small>" : "") + "</div>" +
          (canPrint ? '<button type="button" class="btn small" data-act="file-print" data-name="' + esc(f.name) + '" data-display="' + esc(f.display || f.name) + '"' +
            (busy ? " disabled" : "") + ' aria-label="' + esc(t("printer_files.print_named", { name: f.display || f.name })) + '">' + esc(t("requests.submit")) + "</button>" : "") + "</li>";
      }).join("") + "</ul>" : '<p class="muted">' + esc(t("printer_files.empty")) + "</p>";
      if (files.data.more) body += '<p class="muted">' + esc(t("printer_files.more", { n: files.data.more })) + "</p>";
      if (canPrint && list.length) body += '<p class="muted small">' + esc(t("printer_files.how")) + "</p>";
    }
    var fx2 = fetches[p.id], prog = "";
    if (fx2 && (fx2.state === "running" || fx2.state === "failed")) {
      var amount = fileSize(fx2.got) + (fx2.total ? " " + t("printer_files.of") + " " + fileSize(fx2.total) : "");
      prog = fx2.state === "running"
        ? '<div class="pd-fetch" role="status"><p>' + esc(t("printer_files.fetching", { name: fx2.display })) + " · " + esc(amount) + "</p>" +
          (fx2.pct != null ? '<div class="bar"><i data-w="' + fx2.pct + '"></i></div>' : "") +
          '<p class="muted small">' + esc(t("printer_files.fetch_note")) + "</p></div>"
        : '<p class="err" role="alert">' + esc(fx2.error || t("printer_files.err.download")) + "</p>";
    }
    return '<section class="pd-files-wrap"><h4>' + esc(t("printer_files.title")) +
      ' <button type="button" class="btn link" data-act="files-refresh">' + esc(t("printer_files.refresh")) + "</button></h4>" + prog + body + "</section>";
  }

  // The panel's codes (operator 2026-12-11): the text (Bambu's, or the app's marked so), the code, since when the
  // app has seen it, and how many other printers report it. Notes the app knows are no fault come last, calmly.
  var since = { id: null, key: "", data: {} };
  function loadSince(id, codes) {
    var key = codes.join(",");
    since = { id: id, key: key, data: {} };
    fetch("/api/printers/" + encodeURIComponent(id) + "/codes-since?codes=" + codes.map(encodeURIComponent).join(","),
      { credentials: "same-origin", cache: "no-store" })
      .then(function (r) { return r.ok ? r.json() : {}; })
      .then(function (d) { if (since.id !== id || since.key !== key) return; since.data = d || {}; if (openId === id) openDrawer(id); })
      .catch(function () { /* the panel shows the rest without the time */ });
  }
  function pastTime(ts) {
    var d = new Date(ts * 1000), today = new Date();
    today.setHours(0, 0, 0, 0);
    if (d >= today) return hhmm(ts);
    return String(d.getDate()).padStart(2, "0") + "." + String(d.getMonth() + 1).padStart(2, "0") + " " + hhmm(ts);
  }
  function othersWith(id, code) {
    var n = 0;
    Object.keys(tiles).forEach(function (k) {
      if (k !== id && (tiles[k].errors || []).concat(tiles[k].notes || []).some(function (e) { return e.code === code; })) n++;
    });
    return n;
  }
  function codeItem(id, e) {
    var text = e.text ? esc(e.text)
      : esc(t("tile.no_text", { code: errCode(e.code) })) + (e.hint ? " " + esc(t("tile.no_text_hint", { hint: e.hint })) : "");
    var meta = [];
    if (e.code) meta.push("<code>" + esc(errCode(e.code)) + "</code>");
    if (e.code && since.id === id && since.data[e.code]) meta.push(esc(t("detail.err_since", { time: pastTime(since.data[e.code]) })));
    var n = e.code ? othersWith(id, e.code) : 0;
    if (n) meta.push(esc(n === 1 ? t("detail.err_others_one") : t("detail.err_others", { n: n })));
    if (e.own) meta.push(esc(t("detail.err_own")));
    else if (e.code && !e.text) meta.push(esc(t("tile.no_text_own")));
    return text + (meta.length ? '<span class="pd-meta">' + meta.join(" · ") + "</span>" : "");
  }
  function openDrawer(id) {
    var p = tiles[id];
    if (!p) return;
    var coded = (p.errors || []).concat(p.notes || []).filter(function (e) { return e.code; }).map(function (e) { return e.code; });
    if (coded.length && (since.id !== id || since.key !== coded.join(","))) loadSince(id, coded);
    var fresh = $drawer.hidden || openId !== id;
    if (fresh && $drawer.hidden) {
      var a = document.activeElement;
      drawerReturn = a && a !== document.body && !$drawer.contains(a) ? a : null;
    }
    if (cam.where === "panel" && cam.id !== id) camStop();
    openId = id;
    var d = p.d, r = racksById()[p.rack];
    var row = function (k, v) { return "<dt>" + esc(k) + "</dt><dd>" + v + "</dd>"; };
    var where = r ? esc(rackTitle(r)) + (p.level != null ? " · " + esc(t("detail.level", { n: p.level })) : "") +
      (p.pos != null ? " · " + esc(t("detail.pos", { n: p.pos })) : "") : esc(t("wall.unassigned"));
    var badges = (p.read_only ? '<span class="chip">' + esc(t("detail.read_only")) + "</span>" : "") +
      (p.simulated ? '<span class="chip">' + esc(t("detail.simulated")) + "</span>" : "");

    // 1. Topp
    var head = '<header class="pd-head">' + modelVisual(p, 48, "pd-model") + '<div><h3 id="pdTitle" tabindex="-1">' + esc(p.name) + "</h3>" +
      '<p class="pd-sub">' + esc(d.vendor + " " + p.model) + " · " + where + "</p>" +
      (badges ? '<p class="pd-badges">' + badges + "</p>" : "") + "</div>" +
      // A shortcut to the printer's own settings page, for operators and administrators (operator 2026-12-07).
      (canOperate && !p.simulated ? '<a class="pd-close pd-gear" href="/admin/printers/' + encodeURIComponent(id) + '/edit" aria-label="' + esc(t("detail.settings")) +
        '" title="' + esc(t("detail.settings")) + '">\u2699\uFE0E</a>' : "") +
      '<button type="button" class="pd-close" data-act="close" aria-label="' + esc(t("detail.close")) + '">×</button></header>';

    // 2. Status: state, job, progress, and the cause when something needs a person
    var running = p.cls === "print" || p.cls === "pause";
    var job = p.cls !== "off" && d.job && !p.no_job && (running || p.state_code === "FINISHED") ? '<p class="pd-job">' + esc(d.job_full || d.job) + "</p>" : "";
    var timeParts = [];
    if (p.progress_value != null) timeParts.push(esc(d.progress));
    if (p.remaining_known) timeParts.push(esc(d.remaining) + " " + esc(t("detail.left")));
    if (p.eta_ts) timeParts.push(esc(t("detail.done_at", { time: when(p.eta_ts) })));
    if (d.layers) timeParts.push(esc(t("detail.layer", { layers: d.layers })));
    var progress = running && p.progress_value != null
      ? '<div class="bar"><i data-w="' + Math.max(0, Math.min(100, p.progress_value)) + '"></i></div><p class="pd-time">' + timeParts.join(" · ") + "</p>" : "";
    var cause = "";
    if (p.attention) {
      var lines = (p.attention_text || []).map(function (x) { return "<li><b>" + esc(x) + "</b></li>"; });
      if (p.hold_text) lines.push("<li>" + esc(p.hold_text) + "</li>");
      (p.errors || []).forEach(function (e) { lines.push("<li>" + codeItem(id, e) + "</li>"); });
      if ((p.cls === "off" || p.cls === "access") && d.connection_detail) lines.push("<li>" + esc(d.connection_detail) + "</li>");
      cause = '<ul class="pd-cause">' + lines.join("") + "</ul>";
    } else if (p.errors && p.errors.length && p.cls !== "off" && p.cls !== "access") {
      // A warning while the printer goes on: the tile has a mark or a short line, the panel the whole text and code
      // (operator 2026-12-11)
      cause = '<ul class="pd-warn">' + p.errors.map(function (e) {
        return "<li>" + WARN_SVG + "<span>" + codeItem(id, e) + "</span></li>";
      }).join("") + "</ul>";
    }
    // Notes the app knows are no fault (app/hms.py APP_NOTES): only here, calm, never on the tile
    if (p.notes && p.notes.length && p.cls !== "off" && p.cls !== "access") {
      cause += '<ul class="pd-notes" aria-label="' + esc(t("detail.notes")) + '">' +
        p.notes.map(function (e) { return "<li>" + codeItem(id, e) + "</li>"; }).join("") + "</ul>";
    }
    // The app changed the printer's model in the last day (app/domain/model_fix.py): the app's own line, not the printer's
    if (p.model_note) cause += '<p class="small muted pd-model-note">' + esc(p.model_note) + "</p>";
    // What is waiting for the printer and why. Removing it needs operator access (operator 2026-12-07).
    var next = p.next_request ? '<section class="pd-next"><p><b>' + esc(t("detail.next")) + ':</b> <a href="/jobs?tab=waiting#req-' +
      encodeURIComponent(p.next_request) + '">' + esc(p.next_file || "") + "</a></p>" +
      (p.next_why ? '<p class="small">' + esc(p.next_why) + "</p>" : "") +
      (p.next_any ? '<p class="small muted">' + esc(t("detail.unqueue_any")) + "</p>" : "") +
      (canOperate ? '<button type="button" class="btn" data-act="unqueue" data-rid="' + esc(String(p.next_request)) + '" data-file="' + esc(p.next_file || "") + '">' +
      esc(t("detail.unqueue")) + "…</button>" : "") + "</section>" : "";
    var status = '<section class="pd-status">' +
      (p.thumb && running ? '<span class="jb-img pd-img"><img class="pd-thumb" alt="" src="' + esc(p.thumb) + '">' + modelVisual(p, 28, "jb-model") + "</span>" : "") +
      '<div class="pd-status-main"><p class="pd-state">' + esc(stateText(p)) + stageSpan(p) +
      (p.stale ? ' · <span class="stale" title="' + esc(t("tile.stale_help", { time: seenAt(p) })) + '">' + esc(t("tile.seen_at", { time: seenAt(p) })) + "</span>" : "") + "</p>" + job + progress + "</div></section>" + cause;

    // 3. Actions: the most important one filled, cancel as red text, log as a link
    var acts = [], danger = "";
    if (canOperate) {
      var primary = p.card_action;
      (p.control || []).forEach(function (a) {
        var html = '<button type="button" class="' + (a === "stop" ? "btn danger" : (a === primary ? "btn primary" : "btn")) +
          '" data-act="control" data-action="' + a + '">' +
          esc(t("control.action." + a) + (p.control_confirm && p.control_confirm[a] ? "…" : "")) + "</button>";
        // B4: Cancel is on its own row at the bottom of the panel, with space to Pause and Resume.
        if (a === "stop") danger = '<div class="pd-danger">' + html + "</div>"; else acts.push(html);
      });
      if (p.start_job) acts.unshift('<a class="btn primary" href="/jobs/' + encodeURIComponent(p.start_job) + '">' + esc(t("control.start")) + "</a>");
      if (hasJobs && !p.read_only && p.cls === "idle" && !p.start_job)
        // The main action for an idle printer. The printer follows along to the archive and the file page
        // (A2, 2026-11-24).
        acts.unshift('<a class="btn primary" href="/files?printer=' + encodeURIComponent(p.id) + '">' + esc(t("detail.send_job")) + "</a>");
      if (p.control_pending) acts.push('<span class="muted" role="status">' + esc(p.control_pending) + "</span>");
      if (p.tuning_pending) acts.push('<span class="muted" role="status">' + esc(p.tuning_pending) + "</span>");
    }
    if (p.hold_queue) acts.push('<a class="btn" href="/attention">' + esc(t("attention.open_queue")) + "</a>");
    if (p.camera) acts.push('<button type="button" class="btn" data-act="camera" aria-pressed="' + (cam.id === p.id && cam.where === "panel" ? "true" : "false") + '">' +
      CAM_SVG + " " + esc(t("camera.button")) + "</button>");
    if (p.files) acts.push('<button type="button" class="btn" data-act="files" aria-expanded="' + (files.id === p.id ? "true" : "false") + '">' +
      esc(t("printer_files.button")) + "</button>");
    if (canOperate) acts.push('<button type="button" class="btn" data-act="maintenance" aria-pressed="' + (p.maintenance ? "true" : "false") + '">' +
      esc(p.maintenance ? t("act.maintenance_off") : t("act.maintenance_on")) + "</button>");
    acts.push('<a class="btn link" href="/log?printer=' + encodeURIComponent(p.id) + '">' + esc(t("act.show_log")) + "</a>");
    var actions = '<div class="pd-actions">' + acts.join("") + "</div>";

    // 4. The printer now: temperatures on one row, material and nozzle
    var temps = (p.temps || []).map(function (x) {
      return '<div class="pd-temp"><span>' + esc(x.label) + (x.active ? ' <small>' + esc(t("detail.active")) + "</small>" : "") +
        "</span><b>" + esc(x.value) + "</b></div>";
    });
    if (d.chamber) temps.push('<div class="pd-temp"><span>' + esc(t("tile.chamber")) + "</span><b>" + esc(d.chamber) + "</b></div>");
    var online = !(p.cls === "off" || p.cls === "access");
    // K7: the fans on one row, like the temperatures. Shown only when the printer reports them
    var fans = online && p.fans && p.fans.length ? '<div class="pd-fans" role="group" aria-label="' + esc(t("detail.fans")) + '">' +
      p.fans.map(function (f) { return '<div class="pd-temp"><span>' + esc(f.label) + "</span><b>" + esc(f.value) + "</b></div>"; }).join("") + "</div>" : "";
    // K8: all feeders. The one in use has a frame and the text "in use", so it is not only colour
    var trays = p.trays && p.trays.length > 1 || (p.trays || []).some(function (x) { return x.k; })
      ? '<ul class="pd-trays">' + p.trays.map(function (x) {
        return '<li' + (x.active ? ' class="on"' : "") + ">" + (x.color ? '<i class="swatch" data-color="' + esc(x.color) + '"></i>' : '<i class="swatch none"></i>') +
          '<span class="tl">' + esc(x.label) + "</span><b>" + esc(x.type) + "</b>" +
          (x.k ? '<span class="tk">' + esc(t("detail.k_value", { k: x.k })) + "</span>" : "") +
          (x.active ? '<span class="tin">' + esc(t("detail.in_use")) + "</span>" : "") + "</li>";
      }).join("") + "</ul>" : "";
    var filRow = trays ? row(t("detail.feeders"), trays)
      : row(t("tile.filament"), (p.color ? '<i class="swatch" data-color="' + esc(p.color) + '"></i>' : "") + esc(d.filament));
    if (d.ams) filRow += row(t("detail.ams"), esc(d.ams));  // multi-filament: AMS or not
    // K9: chamber light and speed. The buttons only for operators when the printer can accept them; otherwise
    // only the value
    var tune = "", canTune = canOperate && !p.read_only && !p.control_pending && !p.tuning_pending;
    if (online && p.light_on != null) {
      var lightVal = esc(t(p.light_on ? "tuning.light.on" : "tuning.light.off"));
      tune += row(t("detail.light"), canTune && (p.tuning || []).indexOf("light") >= 0
        ? '<button type="button" class="btn small" data-act="light" aria-pressed="' + (p.light_on ? "true" : "false") + '">' + lightVal + "</button>" : lightVal);
    }
    if (online && p.speed) {
      var speedCtl = "";
      if (canTune && (p.tuning || []).indexOf("speed") >= 0)
        speedCtl = '<div class="seg pd-speed" role="group" aria-label="' + esc(t("detail.speed")) + '">' + [1, 2, 3, 4].map(function (n) {
          return '<button type="button" data-act="speed" data-level="' + n + '" aria-pressed="' + (p.speed_level === n ? "true" : "false") + '">' + esc(t("tuning.speed." + n)) + "</button>";
        }).join("") + "</div>";
      tune += row(t("detail.speed"), speedCtl ? speedCtl + '<small class="muted">' + esc(p.speed) + "</small>" : esc(p.speed));
    }
    var now = '<section class="pd-now"><h4>' + esc(t("detail.now")) + '</h4><div class="pd-temps">' + temps.join("") + "</div>" + fans +
      (online ? '<div class="pd-chart-wrap">' + chartHtml(p.id) + "</div>" : "") +
      '<dl class="kv">' + filRow + row(t("tile.nozzle_size"), esc(window.pfDec(d.nozzle))) + tune +
      (p.hours ? row(t("detail.hours"), esc(p.hours)) : "") + "</dl></section>" + filesHtml(p);

    // 5. Details (collapsed): technical, rarely needed, but always available
    var details = '<details class="pd-details"><summary>' + esc(t("detail.details")) + '</summary><dl class="kv">' +
      row(t("detail.connection"), esc(d.connection + " · " + d.freshness) + (d.connection_detail && !p.attention ? "<br>" + esc(d.connection_detail) : "")) +
      row(t("tile.firmware"), esc(d.firmware)) +
      row(t("detail.wifi"), esc(d.wifi)) +
      row(t("tile.contact"), '<span data-age="' + esc(p.id) + '">' + esc(age(p)) + "</span>" +
        (p.seen_ts && (p.cls === "off" || p.cls === "access") ? ' <span class="muted">(' + esc(fullDate(p.seen_ts)) + ")</span>" : "")) +
      row(t("detail.rack"), where) +
      "</dl></details>";

    var wasOpen = $drawer.querySelector(".pd-details") && $drawer.querySelector(".pd-details").open;
    $drawer.className = "drawer c-" + p.cls;
    $drawer.setAttribute("data-printer", p.id);  // feedback: which printer the panel shows
    var camOpen = cam.id === p.id && cam.where === "panel";
    $drawer.innerHTML = head + status + next + actions + (camOpen ? '<div class="pd-cam-slot"></div>' : "") + now + details + danger;
    if (camOpen) $drawer.querySelector(".pd-cam-slot").appendChild(cam.fig);
    if (wasOpen) $drawer.querySelector(".pd-details").open = true;
    applyStyles($drawer);
    $drawer.hidden = false;
    var modal = matchMedia("(max-width: 480px)").matches;
    if (modal) $drawer.setAttribute("aria-modal", "true"); else $drawer.removeAttribute("aria-modal");
    setBackgroundInert(modal);
    if (fresh) { var h = $drawer.querySelector("#pdTitle"); if (h) h.focus({ preventScroll: true }); }
    fetchTemps(p.id, false);
  }
  // Modal panel (narrow screen): everything behind the panel is inert, so tab and the screen reader stay in
  // the panel (finding 29).
  function setBackgroundInert(on) {
    // Every level from the panel up to the body: the tiles beside the panel too, not only the page head.
    for (var node = $drawer; node.parentElement && node !== document.body; node = node.parentElement) {
      Array.prototype.forEach.call(node.parentElement.children, function (el) {
        if (el === node || el.tagName === "SCRIPT" || el.tagName === "DIALOG") return;
        if (on) el.setAttribute("inert", ""); else el.removeAttribute("inert");
      });
    }
  }
  function closeDrawer() {
    setBackgroundInert(false);
    var id = openId;
    $drawer.hidden = true; openId = null; if (cam.where === "panel") camStop();
    var back = drawerReturn && document.contains(drawerReturn) ? drawerReturn
      : id ? document.querySelector('.tile[data-id="' + (window.CSS && CSS.escape ? CSS.escape(id) : id) + '"]') : null;
    drawerReturn = null;
    if (back) back.focus({ preventScroll: true });
  }

  // --- camera ------------------------------------------------------------------------
  // One image at a time. Fetched every 10 seconds while it is shown, and not when the tab is hidden. The
  // server caches the image, so several screens watching the same printer share one fetch.
  var cam = { id: null, where: null, timer: null, fig: null, img: null, cap: null, dialog: null };
  (function () {
    cam.fig = document.createElement("figure");
    cam.fig.className = "cam";
    cam.img = document.createElement("img");
    cam.img.decoding = "async";
    cam.cap = document.createElement("figcaption");
    cam.cap.setAttribute("aria-live", "polite");
    cam.fig.appendChild(cam.img);
    cam.fig.appendChild(cam.cap);
    cam.img.addEventListener("load", function () {
      cam.fig.classList.remove("cam-err");
      var d = new Date();
      cam.cap.textContent = t("camera.updated", { time: [d.getHours(), d.getMinutes(), d.getSeconds()].map(function (n) { return String(n).padStart(2, "0"); }).join(":") });
    });
    cam.img.addEventListener("error", function () {
      if (!cam.id) return;
      var url = "/api/printers/" + encodeURIComponent(cam.id) + "/camera";
      fetch(url).then(function (r) { return r.json(); })
        .then(function (d) { cam.cap.textContent = d.text || t("camera.err"); })
        .catch(function () { cam.cap.textContent = t("camera.err"); });
      cam.fig.classList.add("cam-err");
    });
  })();
  function camLoad() {
    if (!cam.id || document.hidden) return;
    cam.img.src = "/api/printers/" + encodeURIComponent(cam.id) + "/camera?t=" + Date.now();
  }
  function camStart(id, where) {
    camStop();
    var p = tiles[id];
    cam.id = id; cam.where = where;
    cam.img.alt = t("camera.alt", { name: p ? p.name : id });
    cam.img.removeAttribute("src");
    cam.fig.classList.remove("cam-err");
    cam.cap.textContent = t("camera.loading");
    camLoad();
    cam.timer = setInterval(camLoad, 10000);
  }
  function camStop() {
    clearInterval(cam.timer);
    cam.timer = null; cam.id = null; cam.where = null;
    cam.img.removeAttribute("src");
    if (cam.fig.parentNode) cam.fig.parentNode.removeChild(cam.fig);
  }
  document.addEventListener("visibilitychange", function () { if (!document.hidden) camLoad(); });
  function camDialog(id) {
    var p = tiles[id];
    if (!p) return;
    if (!cam.dialog) {
      cam.dialog = document.createElement("dialog");
      cam.dialog.className = "cam-dialog";
      document.body.appendChild(cam.dialog);
      cam.dialog.addEventListener("close", function () { if (cam.where === "dialog") camStop(); });
      cam.dialog.addEventListener("click", function (e) {
        if (e.target === cam.dialog || e.target.closest("[data-cam-close]")) cam.dialog.close();
      });
    }
    camStart(id, "dialog");
    cam.dialog.innerHTML = '<header class="cam-head"><h3>' + esc(p.name) + '</h3><button type="button" class="pd-close" data-cam-close aria-label="' +
      esc(t("detail.close")) + '">×</button></header>';
    cam.dialog.appendChild(cam.fig);
    cam.dialog.showModal();
  }

  $drawer.addEventListener("pointermove", function (e) {
    if (e.target.closest && e.target.closest(".pd-chart")) { chartHover(e); return; }
    var box = $drawer.querySelector(".pd-chart");
    if (box) chartHover({ type: "pointerleave", target: box });
  });
  $drawer.addEventListener("pointerleave", function () {
    var box = $drawer.querySelector(".pd-chart");
    if (box) chartHover({ type: "pointerleave", target: box });
  });
  $drawer.addEventListener("click", function (e) {
    var b = e.target.closest("[data-act]");
    if (!b) return;
    if (b.dataset.act === "close") closeDrawer();
    if (b.dataset.act === "camera" && openId) {
      if (cam.id === openId && cam.where === "panel") camStop(); else camStart(openId, "panel");
      openDrawer(openId);
    }
    if (b.dataset.act === "control" && openId) runControl(openId, b.dataset.action, b);
    if (b.dataset.act === "light" && openId && tiles[openId])
      post("/api/printers/" + encodeURIComponent(openId) + "/tuning", { kind: "light", value: !tiles[openId].light_on }, b);
    if (b.dataset.act === "speed" && openId)
      post("/api/printers/" + encodeURIComponent(openId) + "/tuning", { kind: "speed", value: Number(b.dataset.level) }, b);
    if (b.dataset.act === "files" && openId) { if (files.id === openId) { files = { id: null }; openDrawer(openId); } else loadFiles(openId); }
    if (b.dataset.act === "files-refresh" && openId) loadFiles(openId);
    if (b.dataset.act === "file-print" && openId) startFetch(openId, b.dataset.name, b.dataset.display, b);
    if (b.dataset.act === "maintenance" && openId && tiles[openId])
      post("/api/printers/" + encodeURIComponent(openId) + "/maintenance", { on: !tiles[openId].maintenance }, b);
    if (b.dataset.act === "unqueue" && openId) {
      var rid = b.dataset.rid;
      window.pfConfirm({ text: t("detail.unqueue_confirm", { file: b.dataset.file || "" }), danger: true }).then(function (yes) {
        if (yes) post("/api/requests/" + encodeURIComponent(rid) + "/cancel", null, b);
      });
    }
  });

  // --- styring ---------------------------------------------------------------------
  function say(text, error) { if (window.pfToast) window.pfToast(text, { error: !!error }); }
  function post(url, body, btn) {
    if (btn) btn.disabled = true;
    return fetch(url, { method: "POST", headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" },
      body: body ? JSON.stringify(body) : null })
      .then(function (r) { return r.json().catch(function () { return {}; }); })
      .then(function (d) { if (d && d.message) say(d.message); })
      .catch(function () { say(t("control.err.network"), true); })
      .then(function () { if (btn) btn.disabled = false; });
  }
  function runControl(id, action, btn) {
    var p = tiles[id];
    if (!p) return;
    var send = function (confirmed) {
      if (action !== "pause") {
        post("/api/printers/" + encodeURIComponent(id) + "/control", { action: action, confirmed: confirmed }, btn);
        return;
      }
      // B4: Pause is sent without a question, but can be undone for 5 seconds (resume, without a new
      // confirmation).
      if (btn) btn.disabled = true;
      fetch("/api/printers/" + encodeURIComponent(id) + "/control", { method: "POST",
        headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: JSON.stringify({ action: "pause", confirmed: false }) })
        .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return [r.ok, d]; }); })
        .then(function (res) {
          if (!res[0]) { say((res[1] && res[1].message) || t("control.err.network"), true); return; }
          if (!window.pfToast) return;
          window.pfToast((res[1] && res[1].message) || t("control.paused_undo", { name: p.name }), {
            ms: 5000, label: t("act.undo"),
            run: function () { post("/api/printers/" + encodeURIComponent(id) + "/control", { action: "resume", confirmed: true }); }
          });
        })
        .catch(function () { say(t("control.err.network"), true); })
        .then(function () { if (btn) btn.disabled = false; });
    };
    if (!(p.control_confirm && p.control_confirm[action])) { send(false); return; }
    var job = p.d.job_full || p.d.job || "";
    var text = action === "stop"
      ? t("control.confirm_stop", { name: p.name, job: job, progress: p.d.progress })
      : t("control.confirm_resume", { name: p.name, cause: (p.errors || []).filter(function (e) { return e.code; }).map(function (e) { return e.text || e.code; }).join("; ") });
    if (action === "stop" && !p.app_job) text += " " + t("control.not_app_job");
    window.pfConfirm({ text: text, ok: t("control.action." + action), cancel: t(action === "stop" ? "control.keep" : "control.not_now"),
      danger: action === "stop" }).then(function (yes) { if (yes) send(true); });
  }

  // --- notifications in the browser ------------------------------------------------------
  // Notifications are turned on under Settings › This device (operator 2026-11-24); the wall only sends them.
  function notifySupported() { return "Notification" in window; }
  function maybeNotify(before, after) {
    var wasRunning = before && (before.cls === "print" || before.cls === "pause");
    var newAttention = after.attention && before && !before.attention;
    var newDone = wasRunning && after.state_code === "FINISHED";
    var newFailed = wasRunning && (after.state_code === "FAILED" || after.state_code === "STOPPED");
    var maintChanged = before && !!before.maintenance !== !!after.maintenance;
    // The tile pulses when it changes to "needs attention".
    if (after.attention && before && !before.attention) {
      var el = $racks.querySelector('[data-id="' + CSS.escape(after.id) + '"]');
      if (el) el.classList.add("pulse");
    }
    if (!notify || !notifySupported() || Notification.permission !== "granted") return;
    var tag = { tag: "pf-" + after.id };
    if (newFailed && notifyEvents.failed)
      new Notification(t("wall.notify_failed", { name: after.name }), Object.assign({ body: after.d.job_full || after.d.job }, tag));
    else if (newAttention && notifyEvents.attention)
      new Notification(t("wall.notify_error", { name: after.name }), Object.assign({ body: (after.attention_text || []).join(" · ") }, tag));
    else if (newDone && notifyEvents.done)
      new Notification(t("wall.notify_done", { name: after.name }), Object.assign({ body: after.d.job_full || after.d.job }, tag));
    if (maintChanged && notifyEvents.maint)
      new Notification(t(after.maintenance ? "flash.maintenance_on" : "flash.maintenance_off", { name: after.name }), tag);
  }

  // --- stream --------------------------------------------------------------------
  // #live is role=status: change the text only on real changes, so the screen reader does not repeat it
  // (finding 31).
  function setLive(state, text) { if ($live.dataset.state === state && $live.textContent === text) return; $live.dataset.state = state; $live.textContent = text; }
  // Watchdog (step 5b): without a sign of life from the server for 45 s (three times the heartbeat) the wall
  // is greyed out with the time of the last contact, so the TV never shows an old status as if it were true.
  // The server also reports itself when the monitoring of the printers has stalled (health.ok = false).
  var OFFLINE_MS = 45000, lastMsg = Date.now(), health = { ok: true, since: null };
  var $watchdog = document.getElementById("watchdog");
  function beat(h, build) { lastMsg = Date.now(); if (h) health = h; watch(); newVersion(build); }
  // A new version on the server (after an update): reload the page, so the TVs show the new code without
  // anyone having to walk over to them. Waits until no dialog or panel is open, so nobody loses what they are
  // doing.
  var myBuild = null, reloadDue = false;
  function newVersion(build) {
    if (!build) return;
    if (myBuild === null) myBuild = build;
    if (build !== myBuild) reloadDue = true;
    if (reloadDue && (!openId || $drawer.hidden) && !document.querySelector("dialog[open]") && !selecting) location.reload();
  }
  function watch() {
    var off = Date.now() - lastMsg > OFFLINE_MS, text = "";
    if (off) text = t("wall.offline", { time: hhmm(lastMsg / 1000) });
    else if (health && health.ok === false) text = health.since ? t("wall.stalled", { time: hhmm(health.since) }) : t("wall.stalled_never");
    if (off) setLive("down", t("wall.reconnecting"));
    body.toggleAttribute("data-offline", !!text);
    if (!$watchdog) return;
    $watchdog.hidden = !text;
    if ($watchdog.textContent !== text) $watchdog.textContent = text;
  }
  setInterval(watch, 5000);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) watch(); });
  function applySnapshot(s) {
    racks = s.racks || [];
    rows = s.rows || [];
    groupColour = s.colour || "off";
    tiles = {};
    received = Date.now();
    (s.tiles || []).forEach(function (p) { p._rx = received; tiles[p.id] = p; });
    serverSkew = (s.now || Date.now() / 1000) - Date.now() / 1000;
    fillSelects();
    render();
    // "/?printer=<id>" opens that printer's panel once, for links from other pages such as Attention
    // (on-screen check 2026-12-08).
    if (!deepOpened) {
      deepOpened = true;
      pickFromProject();
      var want = new URLSearchParams(location.search).get("printer");
      if (want && tiles[want]) openDrawer(want);
    }
  }
  var deepOpened = false;
  function connect() {
    var es = new EventSource("/events");
    es.addEventListener("snapshot", function (ev) { var sn = JSON.parse(ev.data); applySnapshot(sn); setLive("up", t("wall.live")); beat(sn.health, sn.build); });
    es.addEventListener("update", function (ev) {
      var u = JSON.parse(ev.data);
      beat(u.health);
      var changed = [], keys = {}, rx = Date.now();
      // Only the fields that changed come (performance review 2026-12-09, M1); "_del" lists the ones that went.
      (u.patches || u.tiles || []).forEach(function (q) {
        var old = tiles[q.id], p = old ? Object.assign({}, old, q) : q;
        (q._del || []).forEach(function (k) { delete p[k]; keys[k] = true; });
        // "_dm" names fields that came as a patch of their own (the display texts "d", code review N4): merged.
        // A list ("temps") comes as its changed entries by place, and "_len" when its length changed.
        (q._dm || []).forEach(function (k) {
          var was = old && old[k], sub;
          if (Array.isArray(was)) {
            sub = was.slice();
            Object.keys(q[k]).forEach(function (i) { if (i !== "_len") sub[+i] = q[k][i]; });
            if (q[k]._len !== undefined) sub.length = q[k]._len;
          } else {
            sub = Object.assign({}, was || {}, q[k]);
            (q[k]._del || []).forEach(function (dk) { delete sub[dk]; });
            delete sub._del;
          }
          p[k] = sub;
        });
        delete p._del; delete p._dm;
        Object.keys(q).forEach(function (k) { if (k !== "_dm") keys[k] = true; });
        if (!old) keys.rack = true;  // a printer not seen before: its place is worked out
        if (q.age_s !== undefined) p._rx = rx;
        changed.push([old, p]);
        tiles[q.id] = p;
      });
      (u.removed || []).forEach(function (id) { delete tiles[id]; });
      if ((u.removed || []).length) render(); else update(changed.map(function (pair) { return pair[1].id; }), keys);
      changed.forEach(function (pair) { maybeNotify(pair[0], pair[1]); });
    });
    es.addEventListener("tick", function (ev) {
      setLive("up", t("wall.live"));
      var k = {}; try { k = JSON.parse(ev.data); } catch (e) { /* empty heartbeat */ }
      beat(k.health, k.build);
    });
    // The session behind the stream ended (logged out, deleted, another role): reload, which meets the login.
    es.addEventListener("ended", function () { es.close(); location.reload(); });
    es.onopen = function () { setLive("up", t("wall.live")); };
    es.onerror = function () { setLive("down", t("wall.reconnecting")); };
  }

  // The age of "last contact" is counted locally between the updates.
  setInterval(function () {
    document.querySelectorAll("[data-age]").forEach(function (el) {
      var p = tiles[el.getAttribute("data-age")];
      if (p) el.textContent = age(p);
    });
    document.querySelectorAll("[data-dur-from]").forEach(function (el) {
      el.textContent = durText(Date.now() / 1000 + serverSkew - Number(el.getAttribute("data-dur-from")));
    });
  }, 1000);

  // --- betjening ------------------------------------------------------------------
  $counts.addEventListener("click", function (e) {
    var nf = e.target.closest("[data-next-free]");
    if (nf) { openDrawer(nf.dataset.nextFree); return; }
    var b = e.target.closest("[data-filter]");
    if (!b) return;
    filter = filter === b.dataset.filter ? null : b.dataset.filter;
    render();
  });
  document.getElementById("sizes").addEventListener("click", function (e) {
    var b = e.target.closest("[data-size]");
    if (!b) return;
    size = b.dataset.size; body.dataset.size = size; store.set("pf-size", size); render();
  });
  var $views = document.getElementById("views");
  if ($views) $views.addEventListener("click", function (e) {
    var b = e.target.closest("[data-view]");
    if (!b) return;
    store.set("pf-view", b.dataset.view);
    size = b.dataset.view === "map" ? "MAP" : tileSize(); body.dataset.size = size; render();
  });
  document.getElementById("q").addEventListener("input", function (e) { query = e.target.value.trim(); render(); });
  document.getElementById("model").addEventListener("change", function (e) { modelFilter = e.target.value; filterLabel(); render(); });
  document.getElementById("matSel").addEventListener("change", function (e) { matFilter = e.target.value; filterLabel(); render(); });
  document.getElementById("nozSel").addEventListener("change", function (e) { nozFilter = e.target.value; filterLabel(); render(); });
  document.getElementById("rackSel").addEventListener("change", function (e) { rackFilter = e.target.value; store.set("pf-wall-racks", rackFilter); filterLabel(); render(); });
  document.getElementById("filterClear").addEventListener("click", function () { clearFilters(false); });
  $racks.addEventListener("click", function (e) {
    if (e.target.closest("[data-clear-all]")) { clearFilters(true); return; }
    var mb = e.target.closest("[data-map]");
    if (mb) { mapAction(mb); return; }
    var mp = e.target.closest(".map-p");
    if (mp) { if (!floorEdit) openDrawer(mp.dataset.id); return; }
    if (selecting) {
      var st = e.target.closest(".tile");
      if (st) toggleSel([st.dataset.id], !selected[st.dataset.id]);
      return;
    }
    var cb = e.target.closest("[data-cam-for]");
    if (cb) { camDialog(cb.dataset.camFor); return; }
    var ca = e.target.closest("[data-card-act]");
    if (ca) {
      var id = ca.dataset.for, a = ca.dataset.cardAct, p = tiles[id];
      if (!p) return;
      if (a === "show_cause") openDrawer(id);
      else if (a === "start") location.href = "/jobs/" + encodeURIComponent(p.start_job);
      else if (a === "print") location.href = "/files?printer=" + encodeURIComponent(id);  // K13: the printer follows along (A2)
      else if (a === "accept" || a === "reject" || a === "cleared" || a === "projects_ready") clearPlate(id, a, ca);
      else if (a === "try_again") post("/api/projects/try-again", { printer: id, part: (p.project.blocked || {}).part_id }, ca);
      else if (a === "door_undo") post("/api/printers/" + encodeURIComponent(id) + "/door-undo", {}, ca);
      else runControl(id, a, ca);
      return;
    }
    var tile = e.target.closest(".tile");
    if (!tile && e.target.closest(".t-foot")) tile = e.target.closest(".tile-wrap").querySelector(".tile");  // review L3
    if (tile) openDrawer(tile.dataset.id);
  });
  // A plate picture that is gone (the archive prunes old pictures; review L4) is taken away, and the text takes
  // the full width, as on a tile without a picture. CSP allows no onerror attribute, so one listener catches the
  // error (it does not bubble, hence capture).
  $racks.addEventListener("error", function (e) {
    var img = e.target;
    if (!img || img.tagName !== "IMG" || !img.parentNode || !img.parentNode.classList.contains("t-thumb")) return;
    var box = img.parentNode, row = box.closest(".t-job");
    if (row) row.classList.add("no-thumb");
    box.remove();
  }, true);

  // Clear the plate (docs/features/projects.md): one tap, no question; Undo for 10 seconds.
  // A printer that stopped during a print (paused, attention, error) asks first, naming the printer and the reason
  // (operator 2026-12-09); the server refuses without the confirmation.
  function clearPlate(id, a, btn, confirmed) {
    var verdict = a === "accept" ? "accepted" : a === "reject" ? "rejected" : null;
    if (btn) btn.disabled = true;
    fetch("/api/projects/clear", { method: "POST", headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" },
      body: JSON.stringify({ printer: id, verdict: verdict, confirm: confirmed || null }) })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return [r.ok, d]; }); })
      .then(function (res) {
        var d = res[1] || {};
        // The confirmation names the question it answers (d.kind), so a different question is asked again.
        var ask = !res[0] && d.confirm && d.kind && confirmed !== d.kind;
        if (ask && !window.pfConfirm) { say(d.confirm, true); return; }  // never silent
        if (ask) {
          window.pfConfirm({ text: d.confirm, ok: d.confirm_ok, cancel: t("control.not_now"), danger: true }).then(function (yes) {
            if (yes) clearPlate(id, a, btn, d.kind);
          });
          return;
        }
        if (!res[0] || !res[1].ok) { say((res[1] && res[1].message) || t("control.err.network"), true); return; }
        undoToast(res[1].message, [id]);
      })
      .catch(function () { say(t("control.err.network"), true); })
      .then(function () { if (btn) btn.disabled = false; });
  }
  function undoToast(text, ids) {
    if (!window.pfToast) return;
    window.pfToast(text, { ms: 10000, label: t("act.undo"), run: function () { post("/api/projects/undo", { ids: ids }); } });
  }

  // --- actions on selected printers (step 5b) --------------------------------------
  // Each action applies only to printers where it makes sense; the others are skipped (the server checks the
  // same).
  var BULK = [
    ["pause", "control.action.pause", function (p) { return (p.control || []).indexOf("pause") >= 0; }],
    ["resume", "control.action.resume", function (p) { return (p.control || []).indexOf("resume") >= 0 && !(p.control_confirm || {}).resume; }],
    ["maintenance_on", "act.maintenance_on", function (p) { return !p.maintenance; }],
    ["maintenance_off", "act.maintenance_off", function (p) { return !!p.maintenance; }],
    ["release", "wall.sel_release", function (p) { return !!p.hold_queue; }],
    // Projects: clear several plates at once (Accepted or Rejected), no question, one Undo for all.
    // Not a printer that stopped during a print: that one is cleared on its own, with a confirmation.
    ["accept", "project.tile.accepted", function (p) { return !!(p.project && p.project.clear && !p.project.clear.stopped); }],
    ["reject", "project.tile.rejected", function (p) { return !!(p.project && p.project.clear && !p.project.clear.stopped); }],
  ].filter(function (b) {  // Release needs the queue, Accepted and Rejected the Projects feature
    if (b[0] === "release") return hasJobs;
    if (b[0] === "accept" || b[0] === "reject") return body.dataset.projects === "1";
    return true;
  });
  var $selbar = document.getElementById("selbar"), $selectBtn = document.getElementById("selectBtn");
  function selIds() { return Object.keys(selected).filter(function (id) { return tiles[id]; }); }
  function setSelecting(on) {
    if (!$selbar) return;
    selecting = on;
    if (!on) {
      selected = {};
      // Done ends pick mode too: the next Select is the ordinary one, with its actions.
      if (pick) { pick = null; var u = document.getElementById("selUse"); if (u) u.remove(); }
    }
    body.toggleAttribute("data-selecting", on);
    $selbar.hidden = !on;
    $selectBtn.setAttribute("aria-pressed", String(on));
    if (on && openId) closeDrawer();
    render();
    if (on) { renderSelbar(); document.getElementById("selAll").focus(); }  // the bar takes the filter row's place
  }
  function toggleSel(ids, on) {
    ids.forEach(function (id) { if (on) selected[id] = 1; else delete selected[id]; });
    update(ids);
    syncSelection();
  }
  // The rack box: ticked when all visible cards in the rack are selected, partly when some are.
  function syncSelection() {
    if (!selecting) return;
    $racks.querySelectorAll("[data-rack-sel]").forEach(function (cb) {
      var sec = cb.closest(".rack"), ids = Array.prototype.map.call(sec.querySelectorAll(".tile[data-id]"), function (el) { return el.dataset.id; });
      var n = ids.filter(function (id) { return selected[id]; }).length;
      cb.checked = ids.length > 0 && n === ids.length;
      cb.indeterminate = n > 0 && n < ids.length;
    });
    renderSelbar();
  }
  // Item 5 (feedback 2026-12-09): every action is in the bar, with how many of the selected it applies to. One that
  // applies to none is greyed, stays reachable, and says why (on hover, to a screen reader, and when tapped).
  function bulkWhy(action, n) {
    return n ? "" : selIds().length ? t("wall.sel_why." + action) : t("wall.sel_why.none");
  }
  function shownIds() { return Array.prototype.map.call($racks.querySelectorAll(".tile[data-id]"), function (el) { return el.dataset.id; }); }
  function allShownSelected() { var ids = shownIds(); return ids.length > 0 && ids.every(function (id) { return selected[id]; }); }
  function renderSelbar() {
    if (!selecting) return;
    var ids = selIds();
    document.getElementById("selCount").textContent = t("wall.sel_count", { n: ids.length });
    var $all = document.getElementById("selAll"), allLabel = t(allShownSelected() ? "wall.sel_none" : "wall.sel_all");
    if ($all.textContent !== allLabel) $all.textContent = allLabel;
    // Choosing printers for a project (pick mode): only ticking, no actions on the printers (review of part B, M1).
    var html = pick ? "" : BULK.map(function (b) {
      var n = ids.filter(function (id) { return b[2](tiles[id]); }).length, why = bulkWhy(b[0], n);
      return '<button type="button" class="btn" data-bulk="' + b[0] + '"' + (why ? ' aria-disabled="true" title="' + esc(why) + '"' : "") + ">" +
        esc(t(b[1])) + (b[0] === "accept" || b[0] === "reject" ? "" : "…") + ' <span class="sel-n tnum">' + n + "</span>" + (why ? '<span class="visually-hidden">. ' + esc(why) + "</span>" : "") + "</button>";
    }).join("");
    var $acts = document.getElementById("selActs");
    if ($acts.innerHTML !== html) keepFocus($acts, function () { $acts.innerHTML = html; });
  }
  function runBulk(action, btn) {
    if (pick) return;  // no actions while choosing printers for a project
    var b = BULK.filter(function (x) { return x[0] === action; })[0];
    var all = selIds(), ids = all.filter(function (id) { return b[2](tiles[id]); });
    if (!ids.length) { say(bulkWhy(action, 0)); return; }  // a greyed action: tapping it says why
    var label = t(b[1]);
    var text = ids.length === all.length ? t("wall.sel_confirm_all", { action: label, n: ids.length })
      : t("wall.sel_confirm", { action: label, n: ids.length, total: all.length });
    if (action === "accept" || action === "reject") {
      btn.disabled = true;
      fetch("/api/printers/bulk", { method: "POST", headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" },
        body: JSON.stringify({ action: action, ids: ids }) })
        .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return [r.ok, d]; }); })
        .then(function (res) {
          var d = res[1] || {};
          if (res[0] && d.undo && d.undo.length) undoToast(d.message, d.undo);
          else say(d.message || t("control.err.network"), !res[0] || !d.ok);
        })
        .catch(function () { say(t("control.err.network"), true); })
        .then(function () { btn.disabled = false; });
      return;
    }
    if (action === "release") text += " " + t("wall.sel_release_note");
    window.pfConfirm({ text: text, ok: label + " (" + ids.length + ")", cancel: t("control.not_now") }).then(function (yes) {
      if (!yes) return;
      btn.disabled = true;
      fetch("/api/printers/bulk", { method: "POST", headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" },
        body: JSON.stringify({ action: action, ids: ids }) })
        .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return [r.ok, d]; }); })
        .then(function (res) { say((res[1] && res[1].message) || t("control.err.network"), !res[0] || !res[1].ok); })
        .catch(function () { say(t("control.err.network"), true); })
        .then(function () { btn.disabled = false; });
    });
  }
  // "Choose on Status" from a project's Choose printers dialog (docs/features/projects.md): "/?pick=1" opens Select
  // with the dialog's choice ticked, and "Use for …" in the bar takes the ticked printers back to the dialog.
  var pick = null;
  function pickFromProject() {
    if (!$selbar || new URLSearchParams(location.search).get("pick") !== "1") return;
    try { pick = JSON.parse(sessionStorage.getItem("pf-pick") || "null"); } catch (e) { pick = null; }
    if (!pick || typeof pick.back !== "string" || !/^\/[^\/\\]/.test(pick.back)) { pick = null; return; }
    selected = {};
    (pick.chosen || []).forEach(function (id) { if (tiles[id]) selected[id] = 1; });
    setSelecting(true);
    var b = document.createElement("button");
    b.type = "button"; b.className = "btn primary"; b.id = "selUse";
    b.textContent = pick.project ? t("wall.sel_use_for", { name: pick.name || "" }) : t("wall.sel_use_pool");
    b.addEventListener("click", function () {
      if (!pick) return;
      pick.chosen = selIds();
      try { sessionStorage.setItem("pf-pick", JSON.stringify(pick)); } catch (e) { /* no storage: back without */ }
      location.href = pick.back;
    });
    $selbar.insertBefore(b, document.getElementById("selDone"));
  }
  if ($selbar) {
    $selectBtn.addEventListener("click", function () { setSelecting(!selecting); });
    document.getElementById("selDone").addEventListener("click", function () { setSelecting(false); $selectBtn.focus(); });
    // "All shown" ticks every printer the filters show; when they all are, the same button clears the selection.
    document.getElementById("selAll").addEventListener("click", function () {
      if (allShownSelected()) { var ids = selIds(); selected = {}; update(ids); syncSelection(); }
      else toggleSel(shownIds(), true);
    });
    document.getElementById("selActs").addEventListener("click", function (e) {
      var b = e.target.closest("[data-bulk]");
      if (b) runBulk(b.dataset.bulk, b);
    });
    $racks.addEventListener("change", function (e) {
      var cb = e.target.closest("[data-rack-sel]");
      if (!cb) return;
      var sec = cb.closest(".rack");
      toggleSel(Array.prototype.map.call(sec.querySelectorAll(".tile[data-id]"), function (el) { return el.dataset.id; }), cb.checked);
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && selecting && !document.querySelector("dialog[open]")) { setSelecting(false); $selectBtn.focus(); }
    });
  }

  // --- Full screen (Status › Full screen; fullscreen.js, docs/features/tiles-and-control.md) ---------------------
  // fullscreen.js draws Full screen in its own element from the same tiles. While it is on, this page draws no
  // tiles of its own and passes every change on instead. pfStatus is all fullscreen.js gets from here.
  var fsListen = null;
  function fsTell(ids, keys) { if (fsListen) { try { fsListen(ids, keys); } catch (e) { /* Status goes on */ } } }
  // A Full screen tile shows only what is read across a room (operator 2026-12-10): the name and state, the
  // progress, time left and finish clock, the job, the material and its colour, the error, and the model name.
  function fsTile(p) {
    var d = p.d, run = printing(p), k = p.kit || {};
    var job = p.cls !== "off" && p.cls !== "access" && d.job && !p.no_job && (p.cls !== "idle" || p.state_code === "FINISHED") ? d.job : "";
    var nums = [];
    if (run && p.progress_value != null) nums.push('<span class="pct">' + esc(d.progress) + "</span>");
    // The finish time is always whole; where the line is too short, the time left gives way a unit at a time ("12 h 48 min",
    // "12 h", nothing): a number and its unit are one word, and a word that does not fit goes to a second, hidden line.
    if (run && p.remaining_known) nums.push('<span class="left">\u200b' + esc(d.remaining).replace(/ (?=[^\d ])/g, "\u00a0") + "</span>");
    if (run && p.cls !== "pause" && p.eta_ts) nums.push('<span class="eta">' + esc(when(p.eta_ts, true)) + "</span>");
    var err = p.errors && p.errors.length && p.cls !== "off" && p.cls !== "access"
      ? p.errors.map(function (e) { return errShort(e); }).join("; ") : "";
    // Progress and an error together: the error gets one line and the lines stand closer, so every line is whole
    var tight = err && nums.length ? " tight" : "";
    return '<div class="fs-tile c-' + esc(p.cls) + tight + '" role="listitem" data-id="' + esc(p.id) + '"' + (p.attention ? " data-attn" : "") +
      ' aria-label="' + esc(tileLabel(p, !!job)) + '"><div class="fs-head"><span class="fs-name">' + esc(label(p)) + "</span>" +
      '<span class="fs-model">' + esc(p.model_short || p.model || "") + "</span></div>" +
      '<div class="fs-state"><i class="dot"></i><span>' + esc(stateLine(p) || stateText(p)) + "</span></div>" +
      (job ? '<div class="fs-job">' + esc(job) + "</div>" : "") +
      (run && p.progress_value != null ? '<div class="bar"><i data-w="' + Math.max(0, Math.min(100, p.progress_value)) + '"></i></div>' : "") +
      (nums.length ? '<div class="fs-time">' + nums.join("") + "</div>" : "") +
      (err ? '<div class="fs-err">' + esc(err) + "</div>" : "") +
      (k.material ? '<div class="fs-kit">' + kitDot(k.color) + "<span>" + esc(k.material) + "</span></div>" : "") + "</div>";
  }
  window.pfStatus = {
    tiles: function () { return tiles; },
    racks: function () { return racks; },
    rows: function () { return rows; },
    groups: groups, rowOf: rowOf, rowName: rowName, rackTitle: rackTitle, grpAttr: grpAttr,
    tile: fsTile, applyStyles: applyStyles, now: now, hhmm: hhmm, t: t, esc: esc,
    // The floor map in el, scaled to fit fitH pixels. False while the map is still being read (a change follows).
    floor: function (el, fitH) {
      if (!floor) { loadFloor(); return false; }
      el.innerHTML = mapHTML(true);
      applyStyles(el);
      placeFloor(el.querySelector(".floor"), fitH);
      return true;
    },
    enter: function (listen) {
      if (selecting) setSelecting(false);
      if (!$drawer.hidden) closeDrawer();
      fsOn = true; fsListen = listen;
      if (seer) seer.disconnect();
      tileEl = {}; offStale = {}; tileCache = {}; lastLayout = "";
      $racks.innerHTML = "";  // the page's own tiles go while Full screen draws its own
    },
    leave: function () { fsOn = false; fsListen = null; render(); }
  };
  var $filterPop = document.getElementById("filterPop");
  // #31: the materials and nozzles change with live updates, so the lists are built again when the menu opens
  $filterPop.addEventListener("toggle", function () { if ($filterPop.open) fillSelects(); });
  // The filter menu is closed on a click outside and with Esc.
  document.addEventListener("click", function (e) {
    [$filterPop].forEach(function (d) { if (d.open && !d.contains(e.target)) d.open = false; });
  });
  [$filterPop].forEach(function (d) {
    d.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && d.open) { e.stopPropagation(); d.open = false; d.querySelector("summary").focus(); }
    });
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && !$drawer.hidden) closeDrawer();
  });
  var resizeTimer = null;
  window.addEventListener("resize", function () { clearTimeout(resizeTimer); resizeTimer = setTimeout(function () { if (!fsOn) render(); }, 150); });

  body.dataset.size = size;
  connect();
})();
