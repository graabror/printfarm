// Statistics period (docs/features/statistics.md, design round 2026-12-09, item 14).
// - The viewer's time zone goes to the server in the cookie pf_tz, so "today" and "this week" are the viewer's.
// - Dates in the period sentence follow the page's language: "Mon 7 Dec".
// - "Custom…": a calendar beside the two date fields. Weeks start on Monday. Keys: arrows a day or a week,
//   Page Up / Page Down a month, Home / End the start or end of the week, Enter or Space chooses, Escape closes.
//   The first choice is the first day, the second the last; the two fields follow, and typing in them moves
//   the calendar. Without scripts the date fields and the links do the same.
(function () {
  "use strict";
  var lang = document.documentElement.lang || undefined;

  // --- time zone -------------------------------------------------------------------------------------------
  var head = document.getElementById("statsHead");
  var zone = "";
  try { zone = Intl.DateTimeFormat().resolvedOptions().timeZone || ""; } catch (e) { zone = ""; }
  if (zone && head) {
    document.cookie = "pf_tz=" + encodeURIComponent(zone) + "; path=/; max-age=31536000; SameSite=Lax";
    // Counted in another zone than the viewer's: show it again once, if the browser kept the cookie.
    // The mark in sessionStorage keeps it to one try, whatever the server makes of the cookie.
    var tried = false;
    try { tried = sessionStorage.getItem("pf_tz_reload") === zone; sessionStorage.setItem("pf_tz_reload", zone); } catch (e) { tried = true; }
    if (head.getAttribute("data-tz") !== zone && !tried && document.cookie.indexOf("pf_tz=" + encodeURIComponent(zone)) !== -1) {
      window.location.reload();
      return;
    }
  }

  // --- dates as text ---------------------------------------------------------------------------------------
  function parse(iso) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || "");
    return m ? new Date(+m[1], +m[2] - 1, +m[3], 12) : null;  // noon: never the day before in any zone
  }
  function iso(d) {
    function p(n) { return (n < 10 ? "0" : "") + n; }
    return d.getFullYear() + "-" + p(d.getMonth() + 1) + "-" + p(d.getDate());
  }
  function addDays(d, n) { var x = new Date(d); x.setDate(x.getDate() + n); return x; }
  var thisYear = new Date().getFullYear();
  document.querySelectorAll("time[data-day]").forEach(function (el) {
    var d = parse(el.getAttribute("datetime"));
    if (!d) return;
    var o = { weekday: "short", day: "numeric", month: "short" };
    if (d.getFullYear() !== thisYear) o.year = "numeric";
    el.textContent = d.toLocaleDateString(lang, o);
  });

  // --- the graph (B5): bar heights from data-h (no inline style), and the times under it in the page's language
  document.querySelectorAll(".stats-chart i[data-h]").forEach(function (i) {
    i.style.height = Math.max(0, Math.min(100, parseFloat(i.getAttribute("data-h")) || 0)) + "%";
  });
  var ticks = document.querySelectorAll("time[data-tick]");
  var many = document.querySelectorAll(".sc-at").length > 8;  // past a week and a day, the day of the month only
  ticks.forEach(function (el) {
    var unit = el.getAttribute("data-tick"), v = el.getAttribute("datetime") || "";
    if (unit === "hour") { el.textContent = v.slice(11, 13); return; }
    var d = parse(v.slice(0, 10));
    if (!d) return;
    var o = unit === "month" ? { month: "short" } : unit === "week" ? { day: "numeric", month: "short" }
      : many ? { day: "numeric" } : { weekday: "short" };
    if (unit === "month" && d.getFullYear() !== thisYear) o.year = "2-digit";
    el.textContent = d.toLocaleDateString(lang, o);
  });

  // --- Custom… ---------------------------------------------------------------------------------------------
  var box = document.getElementById("statsCustom");
  var cal = document.getElementById("statsCal");
  var from = document.getElementById("statsFrom");
  var to = document.getElementById("statsTo");
  if (!box || !cal || !from || !to) return;
  var summary = box.querySelector("summary");
  box.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && box.open) { box.open = false; summary.focus(); e.preventDefault(); }
  });
  document.addEventListener("click", function (e) {
    // The path as it was when clicked: a day redrawn by the click is no longer inside the box.
    if (box.open && e.composedPath().indexOf(box) === -1) box.open = false;
  });

  var today = parse(cal.getAttribute("data-today")) || new Date();
  var earliest = parse(cal.getAttribute("data-min"));  // B4: the first day the statistics keep
  var a = parse(from.value), b = parse(to.value);
  var picking = false;  // the first day is chosen, the last is not yet
  var focus = b || today;
  var shown = new Date(focus.getFullYear(), focus.getMonth(), 1, 12);
  var full = new Intl.DateTimeFormat(lang, { weekday: "long", day: "numeric", month: "long", year: "numeric" });

  cal.hidden = false;
  var help = document.createElement("p");
  help.className = "note stats-cal-help";
  help.id = "statsCalHelp";
  help.textContent = cal.getAttribute("data-help");
  var bar = document.createElement("div");
  bar.className = "stats-cal-bar";
  function arrow(label, txt, step) {
    var x = document.createElement("button");
    x.type = "button";
    x.className = "btn stats-step";
    x.setAttribute("aria-label", label);
    x.title = label;
    x.textContent = txt;
    x.addEventListener("click", function () { move(new Date(shown.getFullYear(), shown.getMonth() + step, 1, 12), false); });
    return x;
  }
  var title = document.createElement("h4");
  title.id = "statsCalTitle";
  title.setAttribute("aria-live", "polite");
  var prevMonth = arrow(cal.getAttribute("data-prev"), "‹", -1);
  bar.appendChild(prevMonth);
  bar.appendChild(title);
  var nextMonth = arrow(cal.getAttribute("data-next"), "›", 1);
  bar.appendChild(nextMonth);
  var grid = document.createElement("table");
  grid.className = "stats-cal-grid";
  grid.setAttribute("role", "grid");
  grid.setAttribute("aria-labelledby", "statsCalTitle");
  grid.setAttribute("aria-describedby", "statsCalHelp");
  cal.appendChild(bar);
  cal.appendChild(grid);
  cal.appendChild(help);

  function weekdays() {
    var tr = document.createElement("tr");
    var mon = new Date(2024, 0, 1, 12);  // a Monday
    for (var i = 0; i < 7; i++) {
      var th = document.createElement("th");
      th.scope = "col";
      var d = addDays(mon, i);
      th.textContent = d.toLocaleDateString(lang, { weekday: "short" });
      th.setAttribute("abbr", d.toLocaleDateString(lang, { weekday: "long" }));
      tr.appendChild(th);
    }
    var thead = document.createElement("thead");
    thead.appendChild(tr);
    return thead;
  }

  function lo() { return a && b ? (a <= b ? a : b) : (a || b); }
  function hi() { return a && b ? (a <= b ? b : a) : (a || b); }

  function draw(moveFocus) {
    title.textContent = shown.toLocaleDateString(lang, { month: "long", year: "numeric" });
    nextMonth.disabled = new Date(shown.getFullYear(), shown.getMonth() + 1, 1, 12) > today;
    prevMonth.disabled = !!earliest && new Date(shown.getFullYear(), shown.getMonth(), 0, 12) < earliest;
    grid.textContent = "";
    grid.appendChild(weekdays());
    var body = document.createElement("tbody");
    var first = new Date(shown.getFullYear(), shown.getMonth(), 1, 12);
    var d = addDays(first, -((first.getDay() + 6) % 7));  // back to Monday
    var s = lo(), e = hi(), target = null;
    for (var w = 0; w < 6; w++) {
      var tr = document.createElement("tr");
      for (var i = 0; i < 7; i++) {
        var td = document.createElement("td");
        var x = document.createElement("button");
        x.type = "button";
        x.textContent = d.getDate();
        x.setAttribute("data-date", iso(d));
        x.setAttribute("aria-label", full.format(d));
        x.tabIndex = -1;
        if (d.getMonth() !== shown.getMonth()) x.className = "other";
        if (d > today || (earliest && d < earliest)) x.setAttribute("aria-disabled", "true");
        var inRange = s && e && d >= s && d <= e;
        if (inRange) { td.className = "in"; td.setAttribute("aria-selected", "true"); }
        if (s && iso(d) === iso(s)) td.className += " start";
        if (e && iso(d) === iso(e)) td.className += " end";
        if (iso(d) === iso(today)) x.setAttribute("aria-current", "date");
        if (iso(d) === iso(focus)) { x.tabIndex = 0; target = x; }
        td.appendChild(x);
        tr.appendChild(td);
        d = addDays(d, 1);
      }
      body.appendChild(tr);
    }
    grid.appendChild(body);
    if (!target) {  // focus outside the month shown: the first day of it takes the tab stop
      target = grid.querySelector('button[data-date="' + iso(first) + '"]');
      if (target) target.tabIndex = 0;
    }
    if (moveFocus && target) target.focus();
  }

  function move(d, moveFocus) {
    if (d > today) d = today;
    if (earliest && d < earliest) d = earliest;
    focus = d;
    if (d.getMonth() !== shown.getMonth() || d.getFullYear() !== shown.getFullYear()) {
      shown = new Date(d.getFullYear(), d.getMonth(), 1, 12);
    }
    draw(moveFocus);
  }

  function choose(d) {
    if (d > today || (earliest && d < earliest)) return;
    if (!picking) { a = d; b = d; picking = true; }
    else { b = d; picking = false; }
    from.value = iso(lo());
    to.value = iso(hi());
    focus = d;
    draw(true);
  }

  grid.addEventListener("click", function (e) {
    var x = e.target.closest("button[data-date]");
    if (x) choose(parse(x.getAttribute("data-date")));
  });
  grid.addEventListener("keydown", function (e) {
    var x = e.target.closest("button[data-date]");
    if (!x) return;
    var d = parse(x.getAttribute("data-date")), n = null;
    switch (e.key) {
      case "ArrowLeft": n = addDays(d, -1); break;
      case "ArrowRight": n = addDays(d, 1); break;
      case "ArrowUp": n = addDays(d, -7); break;
      case "ArrowDown": n = addDays(d, 7); break;
      case "Home": n = addDays(d, -((d.getDay() + 6) % 7)); break;
      case "End": n = addDays(d, 6 - ((d.getDay() + 6) % 7)); break;
      case "PageUp": n = new Date(d.getFullYear(), d.getMonth() - 1, Math.min(d.getDate(), 28), 12); break;
      case "PageDown": n = new Date(d.getFullYear(), d.getMonth() + 1, Math.min(d.getDate(), 28), 12); break;
      default: return;
    }
    e.preventDefault();
    move(n, true);
  });
  function typed() {
    var x = parse(from.value), y = parse(to.value);
    if (x) a = x;
    if (y) b = y;
    picking = false;
    move(y || x || focus, false);
  }
  from.addEventListener("change", typed);
  to.addEventListener("change", typed);
  draw(false);
})();

// Error types in categories (operator 2026-12-21): each category's fold is remembered on this device, in a small
// cookie the server reads, so the page is drawn with it. A category seen for the first time keeps the state the
// page gave it (the faults open, the routine prompts folded). Only the categories' keys: "routine:c/ams:o".
(function () {
  "use strict";
  var KEY = "pf-stats-fold", OK_KEY = /^[a-z]{2,20}$/;
  var folds = {};
  (document.cookie.split("; ").filter(function (c) { return c.indexOf(KEY + "=") === 0; })[0] || "")
    .slice(KEY.length + 1).split("/").forEach(function (part) {
      var i = part.lastIndexOf(":"), k = part.slice(0, i), v = part.slice(i + 1);
      if (OK_KEY.test(k) && (v === "o" || v === "c")) folds[k] = v;
    });
  function save() {
    var v = Object.keys(folds).slice(0, 20).map(function (k) { return k + ":" + folds[k]; }).join("/");
    document.cookie = KEY + "=" + v + "; path=/stats; max-age=31536000; samesite=lax";
  }
  document.querySelectorAll("details.err-cat[data-fold]").forEach(function (d) {
    var k = d.getAttribute("data-fold");
    if (!OK_KEY.test(k)) return;
    d.addEventListener("toggle", function () { folds[k] = d.open ? "o" : "c"; save(); });
  });
})();
