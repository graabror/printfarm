// Status › Full screen (operator 2026-12-10; app/web/full_screen.py, docs/features/tiles-and-control.md).
// Boards: a board has a name and a grid of boxes (4 columns, packed densely). The boards are stored in the app and
// shared by every screen; each screen keeps which boards it shows, their order and the seconds between them (pf-fs).
// The tiles come from wall.js through window.pfStatus (the live stream Status already has); what else a board's boxes
// read comes in one request per board every 30 s (/api/fullscreen/data), never per box or per printer.
//
// A box type is window.pfFsPanels[<id>] = { create: (box) => ({ mount(el, box, S), update(ids, keys), data(d)?,
// resize()?, unmount() }) }, offered when app/web/full_screen.py lists it. Its options come from the same list.
(function () {
  "use strict";
  var S = window.pfStatus, $fs = document.getElementById("fs"), $dlg = document.getElementById("fsDlg");
  if (!S || !$fs || !$dlg) return;
  var t = S.t, esc = S.esc, body = document.body;
  // What Full screen needs (the box types, limits and boards) is read when it is opened, not sent with every Status
  // page (quality review 2026-12-10, P1): /api/fullscreen/config, through withConf().
  var CONF = {}, LIM, TYPES, OFFERED, KNOWN, BOARDS, confHooks = [];
  function useConf(c) {
    CONF = c && typeof c === "object" ? c : {};
    LIM = { scene: CONF.scene || { default: 20, low: 5, high: 3600 }, turn: CONF.turn || { default: 10, low: 5, high: 600 },
      soon: CONF.soon || { default: 30, low: 5, high: 720 } };
    TYPES = {}; OFFERED = [];
    (CONF.panels || []).forEach(function (p) { TYPES[p.id] = p; OFFERED.push(p.id); });
    KNOWN = CONF.known || OFFERED;
    BOARDS = Array.isArray(CONF.boards) ? CONF.boards : [];
    confHooks.forEach(function (f) { f(); });
  }
  useConf({});
  var confAsk = null;
  function withConf(then) {
    if (!confAsk) {
      confAsk = fetch("/api/fullscreen/config", { headers: { Accept: "application/json" }, cache: "no-store" })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (c) { confAsk = null; if (c) useConf(c); return !!c; }, function () { confAsk = null; return false; });
    }
    return confAsk.then(function (ok) { if (ok && then) then(); return ok; });
  }
  var store = {
    get: function (k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set: function (k, v) { try { localStorage.setItem(k, v); } catch (e) { /* no storage: the default */ } },
    del: function (k) { try { localStorage.removeItem(k); } catch (e) { /* no storage */ } }
  };
  function clamp(v, lim) { var n = parseInt(v, 10); return isFinite(n) ? Math.max(lim.low, Math.min(lim.high, n)) : lim.default; }
  function has(o, k) { return Object.prototype.hasOwnProperty.call(o, k); }
  function copy(o) { return JSON.parse(JSON.stringify(o)); }
  function label(id) { return TYPES[id] ? TYPES[id].label : id; }

  // --- boxes and boards: the same rules as full_screen.clean_box on the server ------------------------------------
  // The same rules as full_screen._clean_opt: a state must be one of the four, any other chosen value a short token.
  var WIDTHS = [1, 2, 3, 4], HEIGHTS = ["low", "mid", "high"], ROWS = { low: 1, mid: 3, high: 6 }, MAX_BOXES = 24, ID_RE = /^[a-z0-9]{1,16}$/, LIST_MAX = 100;
  var TOKEN_RE = /^[^\x00-\x1f\x7f<>"'`]{1,40}$/, STATES = ["print", "pause", "idle", "off"];
  function rid() { return (Date.now().toString(36) + Math.random().toString(36).slice(2, 8)).replace(/[^a-z0-9]/g, "").slice(-16); }
  function optDefault(o) {
    var d = has(o, "default") ? o.default : o.kind === "chips" ? [] : o.kind === "toggle" ? false : "";
    return Array.isArray(d) ? d.slice() : d;
  }
  function cleanOpt(o, v) {
    if (v === undefined) return optDefault(o);
    if (o.kind === "seg") return (o.values || []).indexOf(v) >= 0 ? v : optDefault(o);
    if (o.kind === "toggle") return typeof v === "boolean" ? v : !!o.default;
    if (o.kind === "number") return clamp(v, o.limits);
    if (o.kind === "chips") {
      var out = [];
      (Array.isArray(v) ? v : []).forEach(function (x) {
        if (typeof x !== "string" || out.indexOf(x) >= 0) return;
        if (o.source === "states" ? STATES.indexOf(x) >= 0 : TOKEN_RE.test(x)) out.push(x);
      });
      return out.slice(0, LIST_MAX);
    }
    if (o.key === "msg") return typeof v === "string" && ID_RE.test(v) ? v : "";
    return typeof v === "string" && TOKEN_RE.test(v) ? v : "";
  }
  function cleanBox(b) {
    b = b && typeof b === "object" ? b : {};
    var ty = TYPES[b.type];
    if (!ty) return KNOWN.indexOf(b.type) >= 0 ? copy(b) : null;  // a type switched off now: kept as it is
    var out = { type: ty.id, w: WIDTHS.indexOf(+b.w) >= 0 ? +b.w : ty.w, h: HEIGHTS.indexOf(b.h) >= 0 ? b.h : ty.h };
    ty.opts.forEach(function (o) { out[o.key] = cleanOpt(o, b[o.key]); });
    return out;
  }
  // A new Message box takes the latest text whose box was removed (kept on the server until an administrator clears
  // it, quality review N2), else a new id.
  function newBox(type) {
    var b = cleanBox({ type: type });
    if (type !== "message") return b;
    var used = {};
    BOARDS.forEach(function (x) { x.boxes.forEach(function (y) { if (y.type === "message") used[y.msg] = 1; }); });
    var spare = (CONF.spare_msgs || []).filter(function (id) { return !used[id]; });
    b.msg = spare.length ? spare[0] : rid();
    return b;
  }
  // The default board's name is a text key until someone renames it, so it follows the reader's language.
  function boardName(b) { return b && b.name === "fs.board.default" ? (CONF.default_name || b.name) : (b ? b.name : ""); }
  function boardById(id) { for (var i = 0; i < BOARDS.length; i++) if (BOARDS[i].id === id) return BOARDS[i]; return null; }
  // What this screen shows: the boards ticked, in its own order, and the seconds between them.
  function loadPrefs() {
    ["pf-wall", "pf-wall-every", "pf-wall-choice", "pf-wall-zoom", "pf-wall-racks"].forEach(store.del);  // the 1.0.16 betas
    var raw = store.get("pf-fs"), p = null;
    if (raw) { try { p = JSON.parse(raw); } catch (e) { p = null; } }
    if (!p || p.v !== 2) p = {};
    var ids = BOARDS.map(function (b) { return b.id; });
    var order = (Array.isArray(p.order) ? p.order : []).filter(function (x, i, a) { return ids.indexOf(x) >= 0 && a.indexOf(x) === i; });
    ids.forEach(function (x) { if (order.indexOf(x) < 0) order.push(x); });
    var on = (Array.isArray(p.on) ? p.on : []).filter(function (x) { return ids.indexOf(x) >= 0; });
    if (!on.length && order.length) on = [order[0]];
    return { v: 2, order: order, on: on, secs: clamp(p.secs, LIM.scene) };
  }
  function savePrefs(p) { store.set("pf-fs", JSON.stringify(p)); }

  // --- what boxes share -------------------------------------------------------------------------------------------
  function all() { var m = S.tiles(); return Object.keys(m).map(function (k) { return m[k]; }); }
  function racksById() { var m = {}; S.racks().forEach(function (r) { m[r.id] = r; }); return m; }
  function byName(a, b) { return a.name.localeCompare(b.name, undefined, { numeric: true }); }
  function printing(p) { return p.cls === "print" || p.cls === "pause"; }
  function uniq(list) { var out = []; list.forEach(function (x) { if (x && out.indexOf(x) < 0) out.push(x); }); return out.sort(function (a, b) { return String(a).localeCompare(String(b), undefined, { numeric: true }); }); }
  function after(fn, ms) {  // at most one run per ms, the last call wins
    var timer = null;
    var run = function () { timer = null; fn(); };
    return { call: function () { if (!timer) timer = setTimeout(run, ms); }, stop: function () { clearTimeout(timer); timer = null; } };
  }
  function touches(keys, list) {
    if (!keys) return true;
    for (var i = 0; i < list.length; i++) if (keys[list[i]]) return true;
    return false;
  }
  function mins(ts) { return Math.max(0, Math.round((ts - S.now()) / 60)); }
  // The state filter's four groups; an error goes with paused (it waits for a person), maintenance with idle.
  var STATE_OF = { print: "print", pause: "pause", error: "pause", idle: "idle", done: "idle", maint: "idle", off: "off", access: "off" };
  var STATE_ORDER = { error: 0, pause: 1, done: 2, print: 3, idle: 4, maint: 5, off: 6, access: 7 };
  function materialsOf(p) {
    var out = [], k = p.kit || {};
    if (k.material) out.push(k.material);
    (p.materials || []).forEach(function (m) { if (typeof m === "string" && out.indexOf(m) < 0) out.push(m); });
    return out;
  }
  function filterOf(o) {
    var want = {}, byId = racksById();
    var scope = o.scope === "rows" && o.rows && o.rows.length ? "rows" : o.scope === "racks" && o.racks && o.racks.length ? "racks" : "";
    (scope === "rows" ? o.rows : scope === "racks" ? o.racks : []).forEach(function (id) { want[id] = true; });
    var st = o.states || [], mo = o.models || [], ma = o.materials || [], no = o.nozzles || [], pr = o.project || "";
    return function (p) {
      if (scope === "racks" && !want[p.rack || ""]) return false;
      if (scope === "rows") { var r = byId[p.rack]; if (!r || !want[S.rowOf(r)]) return false; }
      if (st.length && st.indexOf(STATE_OF[p.cls] || "off") < 0) return false;
      if (o.attn && !p.attention) return false;
      if (mo.length && mo.indexOf(p.model || "") < 0) return false;
      if (ma.length && !materialsOf(p).some(function (m) { return ma.indexOf(m) >= 0; })) return false;
      if (no.length && !((p.kit && p.kit.nozzles) || []).some(function (n) { return no.indexOf(n) >= 0; })) return false;
      if (pr && !(p.project && p.project.badge && String(p.project.badge.id) === pr)) return false;
      return true;
    };
  }
  // Text sized to its box: the largest that fits, stepping down from what the box's height allows. A list stops at
  // least and is cut at the box's edge (the rest is in the app), so it stays readable across a room.
  function fitText(el, most, least) {
    var box = el.firstElementChild;
    if (!box || !el.clientHeight) return;
    // In a narrow box a list line takes two lines: the name and the time, then what happened, so the word that
    // matters (started, failed, why) is never the part cut off.
    if (least) box.querySelectorAll(".fs-list").forEach(function (l) { l.classList.toggle("two", el.clientWidth < 520); });
    if (box.classList.contains("fs-list")) box.classList.toggle("two", el.clientWidth < 520);
    var f = Math.max(10, Math.min(el.clientWidth / 10, el.clientHeight / 1.4, most || 64));
    box.style.height = "auto";  // measured at its own height, then given the box's again
    for (var i = 0; i < 30; i++) {
      box.style.fontSize = f.toFixed(1) + "px";
      if ((box.offsetHeight <= el.clientHeight + 1 && box.scrollWidth <= el.clientWidth + 1) || f <= (least || 8)) break;
      f *= 0.9;
    }
    box.style.height = "";
  }
  function rowHTML(r) {
    return "<li>" + (r.cls ? '<span class="fs-dot c-' + esc(r.cls) + '"><i class="dot"></i></span>' : '<span class="fs-dot"></span>') +
      '<b class="fs-sname">' + esc(r.name) + '</b><span class="fs-sjob">' + esc(r.text || "") + '</span><span class="fs-swhen">' + esc(r.right || "") + "</span></li>";
  }
  function listHTML(head, rows, empty) {
    return '<div class="fs-list">' + (head ? "<h3>" + esc(head) + "</h3>" : "") +
      (rows.length ? "<ul>" + rows.map(rowHTML).join("") + "</ul>" : '<p class="fs-empty">' + esc(empty) + "</p>") + "</div>";
  }
  function bigHTML(head, figs) {
    return '<div class="fs-big">' + (head ? "<h3>" + esc(head) + "</h3>" : "") + '<div class="fs-bigrow">' + figs.map(function (f) {
      return '<div class="fs-fig' + (f.cls ? " c-" + esc(f.cls) : "") + '"><b>' + esc(f.n) + "</b><span>" + esc(f.label) + "</span></div>";
    }).join("") + "</div></div>";
  }
  function waiting(el) { el.innerHTML = '<div class="fs-list"><p class="fs-empty">' + esc(t("wall.loading")) + "</p></div>"; }
  // A box that only draws from the tiles and the board's data: draw(el, o, d) is called on mount, on every change
  // of the tiles that touches keys (null: none), on new data, on a resize and, with every, on a timer.
  function simple(draw, keys, every) {
    return function (o) {
      var el = null, d = null, later = null, timer = null;
      function run() { if (el) { later.stop(); draw(el, o, d); } }
      return {
        mount: function (host) { el = host; later = after(run, 1000); run(); if (every) timer = setInterval(run, every); },
        update: function (ids, k) { if (keys && touches(k, keys)) later.call(); },
        data: function (x) { d = x; run(); },
        resize: run,
        unmount: function () { clearInterval(timer); timer = null; if (later) later.stop(); if (el) el.innerHTML = ""; el = null; }
      };
    };
  }

  // --- the extra fields a printer tile can show (off by default, on per box) ---------------------------------------
  // One entry each: its HTML. TEXT_FIELDS take a line each; IMAGE_FIELDS share a row of their own.
  var FIELD_HTML = {
    temps: function (p) {
      var ts = (p.temps || []).filter(function (x) { return /\d/.test(x.now || x.value || ""); });
      return ts.length ? '<div class="fs-x">' + ts.map(function (x) { return esc(x.label) + " <b>" + esc(x.now || x.value) + "</b>"; }).join(" · ") + "</div>" : "";
    },
    nozzle: function (p) { var n = p.kit && p.kit.nozzles && p.kit.nozzles.length ? p.kit.nozzles.join(" + ") : ""; return n ? '<div class="fs-x">' + esc(t("fs.f.nozzle", { mm: n })) + "</div>" : ""; },
    wifi: function (p) {
      var w = (p.badges || []).filter(function (b) { return b.kind === "wifi" && b.level; })[0];
      return w ? '<div class="fs-x">' + esc(w.text) + "</div>" : "";
    },
    layer: function (p) { return printing(p) && p.d && p.d.layers ? '<div class="fs-x">' + esc(t("fs.f.layer", { layers: p.d.layers })) + "</div>" : ""; },
    project: function (p) { var b = p.project && p.project.badge_text; return b ? '<div class="fs-x">' + esc(b) + "</div>" : ""; },
    next: function (p) { var n = p.next_text || p.queue_text; return n ? '<div class="fs-x">' + esc(n) + "</div>" : ""; },
    picture: function (p) { return printing(p) && p.thumb ? '<span class="fs-pic"><img alt="" loading="lazy" src="' + esc(p.thumb) + '"></span>' : ""; },
    camera: function (p) { return p.camera ? '<span class="fs-pic fs-campic" data-cam="' + esc(p.id) + '"></span>' : ""; }
  };
  var TEXT_FIELDS = ["temps", "nozzle", "wifi", "layer", "project", "next"], IMAGE_FIELDS = ["picture", "camera"];
  function fieldsOn(o) { return Object.keys(FIELD_HTML).filter(function (f) { return o["f_" + f]; }); }
  function tileHTML(p, on) {
    var html = S.tile(p);
    if (!on.length) return html;
    var text = "", pics = "";
    on.forEach(function (f) { if (TEXT_FIELDS.indexOf(f) >= 0) text += FIELD_HTML[f](p); else pics += FIELD_HTML[f](p); });
    return html.slice(0, -6) + text + (pics ? '<div class="fs-pics">' + pics + "</div>" : "") + "</div>";
  }
  // Camera images in tiles: one timer for the box, every 30 s, at most 12 images (the server keeps each for 10 s).
  function camRefresher(root) {
    var timer = null;
    function load(missing) {
      if (document.hidden) return;
      Array.prototype.slice.call(root.querySelectorAll("[data-cam]"), 0, 12).forEach(function (n) {
        var img = n.querySelector("img");
        if (img && missing) return;
        if (!img) { img = document.createElement("img"); img.alt = ""; img.decoding = "async"; n.appendChild(img); }
        img.src = "/api/printers/" + encodeURIComponent(n.getAttribute("data-cam")) + "/camera?t=" + Date.now();
      });
    }
    return { start: function () { timer = setInterval(function () { load(false); }, 30000); }, fill: function () { load(true); }, stop: function () { clearInterval(timer); timer = null; } };
  }

  // --- box: Printers, and One printer, large -----------------------------------------------------------------------
  // Fit: the largest text with every tile in the box. A tile has a fixed shape in em (app.css, .fs-tile; taller with
  // extra fields), so the racks are laid out here as the browser will wrap them, for each column count, and the best
  // is used; the box is then measured once to be sure. 1000 tiles fit in a few milliseconds.
  var TW = 13, TH = 8.8, G = 0.4, LBL = 1.5, BX = 1, BY = 0.6;
  var SIZE_PX = { S: 11, M: 14, L: 18 };
  function blockSize(n, c, label, th) {
    var cc = Math.min(c, n), r = Math.ceil(n / cc);
    return { w: cc * TW + (cc - 1) * G, h: r * th + (r - 1) * G + (label ? LBL : 0) };
  }
  function packedHeight(bs, c, wEm, th) {
    var x = 0, line = 0, total = 0;
    for (var i = 0; i < bs.length; i++) {
      var b = blockSize(bs[i].list.length, c, bs[i].title, th);
      if (b.w > wEm) return Infinity;
      if (x > 0 && x + BX + b.w > wEm) { total += line + BY; x = 0; line = 0; }
      x += (x > 0 ? BX : 0) + b.w;
      line = Math.max(line, b.h);
    }
    return total + line;
  }
  function bestFit(bs, w, h, th) {
    var most = bs.reduce(function (m, b) { return Math.max(m, b.list.length); }, 1), best = { f: 0, c: 1 };
    for (var c = 1; c <= Math.min(most, 80); c++) {
      var lo = 2, hi = 200;
      for (var i = 0; i < 16; i++) {
        var mid = (lo + hi) / 2;
        if (packedHeight(bs, c, w / mid, th) * mid <= h) lo = mid; else hi = mid;
      }
      if (lo > best.f + 0.01) best = { f: lo, c: c };
    }
    return best;
  }
  // The tiles stretched from that fit until they fill the box (feedback #48): as wide as each line of racks allows and as
  // tall as all the lines allow, at most STRETCH times their own shape. f: the text size. Gives the tile height and,
  // for each rack, the tile width (px).
  var STRETCH = 2;
  function stretch(bs, c, w, h, th, f) {
    var lines = [], x = 0;
    bs.forEach(function (b, i) {
      var s = blockSize(b.list.length, c, b.title, th), cc = Math.min(c, b.list.length);
      if (!lines.length || x + BX + s.w > w / f) { lines.push({ ids: [], cols: 0, rows: 0, label: 0 }); x = s.w; } else x += BX + s.w;
      var l = lines[lines.length - 1];
      l.ids.push(i); l.cols += cc; l.rows = Math.max(l.rows, Math.ceil(b.list.length / cc)); l.label = Math.max(l.label, b.title ? LBL : 0);
    });
    var widths = [], rows = 0, taken = (lines.length - 1) * BY;
    lines.forEach(function (l) {
      var free = w - 2 - ((l.cols - l.ids.length) * G + (l.ids.length - 1) * BX) * f;
      var tw = Math.max(TW * f, Math.min(STRETCH * TW * f, free / l.cols));
      l.ids.forEach(function (i) { widths[i] = tw; });
      rows += l.rows; taken += (l.rows - 1) * G + l.label;
    });
    return { h: Math.max(th * f, Math.min(STRETCH * th * f, (h - 2 - taken * f) / rows)), w: widths };
  }
  function printersPanel(o) {
    var el, $head, $blocks, timer = null, idx = 0, units = [], cache = {}, nodes = {}, lastKey = "", later, on = fieldsOn(o), cams = null;
    var one = o.type === "printer", th = TH + 1.25 * on.filter(function (f) { return TEXT_FIELDS.indexOf(f) >= 0; }).length +
      (on.some(function (f) { return IMAGE_FIELDS.indexOf(f) >= 0; }) ? 6 : 0);
    function pickOne() {
      var m = S.tiles();
      if (o.printer && m[o.printer]) return [m[o.printer]];
      var a = all().sort(byName);
      return a.length ? [a[0]] : [];
    }
    function unitsOf(list) {
      // One row at a time; the racks in no row, and every rack when no rows are used, one at a time.
      var out = [], gs = S.groups(), keep = {};
      list.forEach(function (p) { keep[p.id] = true; });
      gs.forEach(function (g) {
        var mine = g.list.filter(function (p) { return keep[p.id]; });
        if (!mine.length) return;
        var w = S.rowOf(g.rack), last = out[out.length - 1];
        if (w && last && last.row === w) last.list = last.list.concat(mine);
        else out.push({ row: w, name: w ? S.rowName(w) : S.rackTitle(g.rack), list: mine });
      });
      return out;
    }
    function ordered(list) {
      if (o.sort === "state") return list.slice().sort(function (a, b) { return (STATE_ORDER[a.cls] || 9) - (STATE_ORDER[b.cls] || 9) || byName(a, b); });
      if (o.sort === "finish") return list.slice().sort(function (a, b) {
        var ea = printing(a) && a.eta_ts ? a.eta_ts : Infinity, eb = printing(b) && b.eta_ts ? b.eta_ts : Infinity;
        return ea - eb || byName(a, b);
      });
      return null;  // by rack: the racks' own order
    }
    function shown() {
      if (one) return { list: pickOne(), head: "", oneRack: true };
      var list = all().filter(filterOf(o)), head = "", oneRack = false;
      if (o.show === "turn") {
        units = unitsOf(list);
        if (units.length) {
          var u = units[idx % units.length];
          list = u.list;
          oneRack = !u.row;  // the heading names the rack already
          head = units.length > 1 ? t("fs.turn", { name: u.name, i: idx % units.length + 1, n: units.length }) : u.name;
        }
      }
      return { list: list, head: head, oneRack: oneRack };
    }
    function blocks(list, untitled) {
      var sorted = one ? list : ordered(list);
      if (sorted) return [{ title: "", list: sorted }];
      var keep = {};
      list.forEach(function (p) { keep[p.id] = true; });
      return S.groups().map(function (g) {
        return { title: untitled ? "" : S.rackTitle(g.rack), grp: S.grpAttr(g.rack), list: g.list.filter(function (p) { return keep[p.id]; }) };
      }).filter(function (b) { return b.list.length; });
    }
    function draw() {
      later.stop();
      var sh = shown(), bs = blocks(sh.list, sh.oneRack);
      lastKey = keyOf(sh.list);
      var imgs = {};  // the camera images drawn already stay until their next turn
      $blocks.querySelectorAll("[data-cam] img").forEach(function (i) { imgs[i.parentNode.getAttribute("data-cam")] = i; });
      cache = {}; nodes = {};
      $head.hidden = !sh.head;
      $head.textContent = sh.head;
      $blocks.style.setProperty("--fs-th", th + "em");
      $blocks.innerHTML = sh.list.length ? bs.map(function (b) {
        return '<section class="fs-block"' + (b.grp || "") + (b.title ? ' aria-label="' + esc(b.title) + '"' : "") + ">" +
          (b.title ? '<h4 class="fs-label">' + esc(b.title) + "</h4>" : "") + '<div class="fs-grid" role="list" data-n="' + b.list.length + '">' +
          b.list.map(function (p) { return (cache[p.id] = tileHTML(p, on)); }).join("") + "</div></section>";
      }).join("") : '<p class="fs-empty">' + esc(t("fs.empty")) + "</p>";
      $blocks.querySelectorAll(".fs-tile").forEach(function (n) { nodes[n.getAttribute("data-id")] = n; });
      S.applyStyles($blocks);
      $blocks.querySelectorAll("[data-cam]").forEach(function (n) { var i = imgs[n.getAttribute("data-cam")]; if (i) n.appendChild(i); });
      size(bs);
      if (cams) cams.fill();
    }
    function size(bs) {
      if (!one && o.size !== "fit") { $blocks.style.fontSize = SIZE_PX[o.size] + "px"; $blocks.dataset.fixed = ""; return; }
      delete $blocks.dataset.fixed;
      var w = $blocks.clientWidth, h = el.clientHeight - ($head.hidden ? 0 : $head.offsetHeight);
      if (!bs.length || !w || h <= 0) return;
      if (one) {  // one tile: as tall as the box allows, and as wide as the box
        var t1 = $blocks.querySelector(".fs-tile"), th1 = TH + (t1 ? 1.25 * t1.querySelectorAll(".fs-x").length + (t1.querySelector(".fs-pics") ? 6 : 0) : 0);
        $blocks.style.setProperty("--fs-th", th1 + "em");  // only the lines this printer has now
        var f1 = Math.max(2, Math.min(h / th1, w / TW) * 0.97);
        $blocks.dataset.one = "";
        $blocks.style.setProperty("--fs-tw", Math.max(TW, w / f1 - 0.2).toFixed(2) + "em");
        $blocks.style.fontSize = f1.toFixed(2) + "px";
        return;
      }
      var b = bestFit(bs, w, h, th), f = Math.max(2, b.f * 0.98);
      $blocks.querySelectorAll(".fs-grid").forEach(function (g) { g.style.setProperty("--cols", Math.min(b.c, +g.getAttribute("data-n"))); });
      var secs = $blocks.querySelectorAll(".fs-block");
      for (var i = 0; i < 8; i++) {  // the one measurement; fonts and borders round, so step down if it spills over
        var s = stretch(bs, b.c, w, h, th, f);
        $blocks.style.fontSize = f.toFixed(2) + "px";
        $blocks.style.setProperty("--fs-th", s.h.toFixed(2) + "px");
        secs.forEach(function (n, k) { n.style.setProperty("--fs-tw", s.w[k].toFixed(2) + "px"); });
        if ($blocks.scrollHeight <= h + 1 && $blocks.scrollWidth <= w + 1) break;
        f *= 0.95;
      }
    }
    // What decides the order and the scope; a change to it draws the box again, anything else replaces tiles.
    function keyOf(list) {
      return o.sort + "|" + list.map(function (p) {
        return p.id + ":" + p.rack + ":" + (o.sort === "state" ? p.cls : o.sort === "finish" ? (printing(p) ? p.eta_ts : "") : "");
      }).join(",");
    }
    var ORDER_KEYS = ["rack", "pos", "level", "name", "cls", "eta_ts", "attention", "model", "kit", "materials", "project"];
    return {
      mount: function (host) {
        el = host; idx = 0;
        el.innerHTML = '<div class="fs-printers"><h3 class="fs-turn" hidden></h3><div class="fs-blocks"></div></div>';
        $head = el.querySelector(".fs-turn"); $blocks = el.querySelector(".fs-blocks");
        later = after(draw, 1000);
        if (on.indexOf("camera") >= 0) cams = camRefresher($blocks);
        draw();
        if (cams) cams.start();
        if (!one && o.show === "turn") timer = setInterval(function () { idx++; draw(); }, o.every * 1000);
      },
      update: function (ids, keys) {
        if (one) { var mine = pickOne()[0]; if (mine && (!ids || ids.indexOf(mine.id) >= 0)) later.call(); return; }  // drawn again: its lines may change
        if (!ids || touches(keys, ORDER_KEYS)) {
          if (keyOf(shown().list) !== lastKey) { later.call(); return; }
        }
        var tiles = S.tiles();
        (ids || Object.keys(nodes)).forEach(function (id) {
          var p = tiles[id], n = nodes[id];
          if (!p || !n || !n.isConnected) return;
          var html = tileHTML(p, on);
          if (html === cache[id]) return;
          var old = n.querySelector("[data-cam] img");
          var tpl = document.createElement("template");
          tpl.innerHTML = html;
          var fresh = tpl.content.firstElementChild;
          var slot = fresh.querySelector("[data-cam]");
          if (old && slot) slot.appendChild(old);  // the camera image stays until its next turn
          n.replaceWith(fresh);
          S.applyStyles(fresh);
          cache[id] = html; nodes[id] = fresh;
        });
      },
      resize: function () { draw(); },
      unmount: function () { clearInterval(timer); timer = null; if (cams) cams.stop(); if (later) later.stop(); el.innerHTML = ""; cache = {}; nodes = {}; }
    };
  }

  // --- box: Floor map ---------------------------------------------------------------------------------------------
  function mapPanel() {
    var el, later;
    function draw() { if (!S.floor(el, el.clientHeight - 4)) el.innerHTML = '<p class="fs-empty">' + esc(t("wall.loading")) + "</p>"; }
    return {
      mount: function (host) { el = host; later = after(draw, 2000); draw(); },
      update: function () { later.call(); },
      resize: function () { draw(); },
      unmount: function () { later.stop(); el.innerHTML = ""; }
    };
  }

  // --- the boxes that draw lists and figures ----------------------------------------------------------------------
  // Finishing soon: the prints that end within N minutes, the soonest first, and the plates waiting to be taken off.
  var soonPanel = simple(function (el, o) {
    var now = S.now(), list = all();
    var soon = list.filter(function (p) { return p.cls === "print" && p.eta_ts && p.eta_ts - now <= o.minutes * 60; })
      .sort(function (a, b) { return a.eta_ts - b.eta_ts || byName(a, b); });
    var plates = list.filter(function (p) { return p.cls === "done" || (p.project && p.project.clear); }).sort(byName);
    var row = function (p, right) { return { cls: p.cls, name: p.short || p.name, text: (p.d && p.d.job) || "", right: right }; };
    el.innerHTML = '<div class="fs-soon">' + listHTML(t("fs.soon.within", { n: o.minutes }), soon.map(function (p) {
      return row(p, S.hhmm(p.eta_ts) + " · " + t("fs.soon.in", { n: mins(p.eta_ts) }));
    }), t("fs.soon.none", { n: o.minutes })) +
      (o.plates ? listHTML(t("fs.soon.plates"), plates.map(function (p) { return row(p, t("fs.soon.ready")); }), t("fs.soon.no_plates")) : "") + "</div>";
    fitText(el, 34, 14);
  }, ["cls", "eta_ts", "project", "name", "short", "d"], 30000);

  // Attention: what needs a person and why, the same as the Attention page.
  var attentionPanel = simple(function (el) {
    var list = all().filter(function (p) { return p.attention; }).sort(byName);
    el.innerHTML = listHTML(t("fs.attn.head", { n: list.length }), list.map(function (p) {
      return { cls: p.cls, name: p.short || p.name, text: (p.attention_text || [])[0] || t("count.attention") };
    }), t("fs.attn.none"));
    fitText(el, 34, 14);
  }, ["attention", "attention_text", "cls", "name", "short"]);

  // Next free printer: one that is free now, or the one that becomes free first (as on Status).
  var nextFreePanel = simple(function (el) {
    var ok = all().filter(function (p) { return !p.read_only && !p.maintenance; });
    var free = ok.filter(function (p) { return p.cls === "idle"; }).sort(byName);
    var cand = ok.filter(function (p) { return p.cls === "print" && p.eta_ts; }).sort(function (a, b) { return a.eta_ts - b.eta_ts; })[0];
    var main, sub;
    if (free.length) { main = free[0].short || free[0].name; sub = free.length > 1 ? t("fs.next.free_more", { n: free.length - 1 }) : t("fs.next.free_now"); }
    else if (cand) { main = cand.short || cand.name; sub = t("fs.next.at", { time: S.hhmm(cand.eta_ts), min: mins(cand.eta_ts) }); }
    else { main = "–"; sub = t("fs.next.none"); }
    el.innerHTML = '<div class="fs-one"><h3>' + esc(t("fs.box.nextfree")) + "</h3><b>" + esc(main) + "</b><span>" + esc(sub) + "</span></div>";
    fitText(el, 72);
  }, ["cls", "eta_ts", "name", "short", "maintenance"], 30000);

  // Starting soon and Queue: the jobs waiting, from the board's data (one read for the board every 30 s).
  function queueRows(list) {
    return list.map(function (j) {
      return { name: j.file, text: j.printer_name, right: j.eta_s != null ? S.hhmm(S.now() + j.eta_s) : (j.why || "") };
    });
  }
  var startingPanel = simple(function (el, o, d) {
    if (!d || !d.queue) return waiting(el);
    var list = d.queue.list.filter(function (j) { return j.eta_s != null && j.eta_s <= o.minutes * 60; })
      .sort(function (a, b) { return a.eta_s - b.eta_s; });
    el.innerHTML = listHTML(t("fs.start.head", { n: o.minutes }), queueRows(list), t("fs.start.none", { n: o.minutes }));
    fitText(el, 34, 14);
  });
  var queuePanel = simple(function (el, o, d) {
    if (!d || !d.queue) return waiting(el);
    el.innerHTML = listHTML(t("fs.queue.head", { n: d.queue.n }), queueRows(d.queue.list), t("fs.queue.none"));
    fitText(el, 34, 14);
  });

  // Farm figures: what prints, waits and is idle, and the prints finished today (while Statistics is on).
  var figuresPanel = simple(function (el, o, d) {
    var list = all(), n = function (c) { return list.filter(function (p) { return p.cls === c; }).length; };
    el.innerHTML = '<div class="fs-figs">' + [["print", "fs.line.printing"], ["pause", "fs.line.paused"], ["idle", "fs.line.idle"]].map(function (x) {
      return '<span class="fs-count c-' + x[0] + '"><i class="dot"></i>' + esc(t(x[1], { n: n(x[0]) })) + "</span>";
    }).join("") + (d && d.today != null ? '<span class="fs-today">' + esc(t("fs.line.today", { n: d.today })) + "</span>" : "") + "</div>";
    el.firstChild.style.fontSize = Math.max(12, Math.min(el.clientHeight * 0.42, el.clientWidth / 30)).toFixed(1) + "px";
  }, ["cls"]);

  // Statistics: finished, failed and hours printed today, this week or this month.
  var statsPanel = simple(function (el, o, d) {
    var s = d && d.stats && d.stats[o.period];
    if (!s) return waiting(el);
    el.innerHTML = bigHTML(t(o.period === "week" ? "fs.stats.week" : o.period === "month" ? "fs.stats.month" : "fs.stats.today"), [
      { n: s.finished, label: t("fs.stats.finished"), cls: "done" }, { n: s.failed, label: t("fs.stats.failed"), cls: "error" },
      { n: window.pfDec ? window.pfDec(s.hours) : s.hours, label: t("fs.stats.hours") }]);
    fitText(el, 80);
  });

  // Failed today: how many, and which.
  var failedPanel = simple(function (el, o, d) {
    if (!d || !d.failed) return waiting(el);
    el.innerHTML = listHTML(t("fs.failed.head", { n: d.failed.n }), d.failed.list.map(function (e) {
      return { cls: "error", name: e.name, text: e.job, right: S.hhmm(e.at) };
    }), t("fs.failed.none"));
    fitText(el, 34, 14);
  });

  // Latest events: the last ten starts, finishes and failures. The ends come from the board's data, the starts of
  // the prints running now from the tiles.
  var OUTCOME = { FINISHED: "fs.ev.finished", FAILED: "fs.ev.failed", CANCELLED: "fs.ev.stopped" };
  var OUTCOME_CLS = { FINISHED: "done", FAILED: "error", CANCELLED: "off" };
  var eventsPanel = simple(function (el, o, d) {
    if (!d || !d.events) return waiting(el);
    var evs = d.events.map(function (e) { return { at: e.at, cls: OUTCOME_CLS[e.outcome] || "off", name: e.name, text: t(OUTCOME[e.outcome] || "fs.ev.stopped") + (e.job ? " · " + e.job : "") }; });
    all().forEach(function (p) {
      if (printing(p) && p.since_ts) evs.push({ at: p.since_ts, cls: "print", name: p.short || p.name, text: t("fs.ev.started") + (p.d && p.d.job ? " · " + p.d.job : "") });
    });
    evs.sort(function (a, b) { return b.at - a.at; });
    el.innerHTML = listHTML(t("fs.box.events"), evs.slice(0, 10).map(function (e) { return { cls: e.cls, name: e.name, text: e.text, right: S.hhmm(e.at) }; }), t("fs.ev.none"));
    fitText(el, 30, 14);
  }, ["cls", "since_ts"]);

  // Message: a text an administrator writes ("Lunch at 11:30"). Plain text, escaped here.
  var messagePanel = simple(function (el, o, d) {
    var text = o._draft != null ? o._draft : (d && d.messages && d.messages[o.msg]) || "";
    el.innerHTML = text ? '<div class="fs-msg">' + esc(text) + "</div>" : '<div class="fs-msg muted">' + esc(t("fs.msg.empty")) + "</div>";
    fitText(el, 120);
  });

  // Clock: the time, 24 hours, and the date.
  function pad2(n) { return String(n).padStart(2, "0"); }
  var DAYS = ["time.day_0", "time.day_1", "time.day_2", "time.day_3", "time.day_4", "time.day_5", "time.day_6"];
  function clockPanel() {
    var el, timer = null;
    function draw() {
      var d = new Date();
      el.innerHTML = '<div class="fs-clockbox"><b class="fs-clock">' + pad2(d.getHours()) + ":" + pad2(d.getMinutes()) +
        '</b><span class="fs-date">' + esc(t(DAYS[d.getDay()]) + " " + d.getDate() + "." + (d.getMonth() + 1) + ".") + "</span></div>";
      el.firstChild.style.fontSize = Math.max(12, Math.min(el.clientHeight * 0.38, el.clientWidth / 4.2)).toFixed(1) + "px";
    }
    function tick() { draw(); var d = new Date(); timer = setTimeout(tick, 60000 - d.getSeconds() * 1000 - d.getMilliseconds() + 50); }
    return {
      mount: function (host) { el = host; tick(); },
      update: function () {},
      resize: function () { draw(); },
      unmount: function () { clearTimeout(timer); timer = null; el.innerHTML = ""; }
    };
  }

  // Camera: one printer, or a grid of up to 9, as many as are readable in the box (a picture at least CAM_W × CAM_H
  // pixels; the first ones by name, or in the order chosen). The images come from the printer's camera address, the
  // same as the camera button on Status, with its access checks; the server keeps each image 10 s, so screens share
  // them.
  var CAM_W = 240, CAM_H = 150, CAM_GAP = 6;
  function cameraPanel(o) {
    var el, timer = null;
    function list() {
      var m = S.tiles(), cams = all().filter(function (p) { return p.camera; }).sort(byName);
      if (o.mode === "one") return o.printer && m[o.printer] && m[o.printer].camera ? [m[o.printer]] : cams.slice(0, 1);
      var picked = o.cams && o.cams.length ? cams.filter(function (p) { return o.cams.indexOf(p.id) >= 0; }) : cams;
      return picked.slice(0, 9);
    }
    function draw() {
      var ps = list();
      if (!ps.length) { el.innerHTML = '<div class="fs-list"><p class="fs-empty">' + esc(t("fs.cam.none")) + "</p></div>"; return; }
      var maxCols = Math.max(1, Math.floor((el.clientWidth + CAM_GAP) / (CAM_W + CAM_GAP)));
      var maxRows = Math.max(1, Math.floor((el.clientHeight + CAM_GAP) / (CAM_H + CAM_GAP)));
      ps = ps.slice(0, maxCols * maxRows);
      var cols = Math.min(maxCols, Math.max(Math.ceil(Math.sqrt(ps.length)), Math.ceil(ps.length / maxRows)));
      el.innerHTML = '<div class="fs-cams" data-n="' + ps.length + '">' + ps.map(function (p) {
        return '<figure class="fs-cam" data-cam="' + esc(p.id) + '"><img alt="' + esc(t("camera.alt", { name: p.name })) + '" decoding="async"><figcaption>' + esc(p.short || p.name) + "</figcaption></figure>";
      }).join("") + "</div>";
      el.firstChild.style.setProperty("--cols", cols);
      load();
    }
    function load() {
      if (document.hidden || !el) return;
      el.querySelectorAll("[data-cam]").forEach(function (n, i) {
        var img = n.querySelector("img");
        setTimeout(function () { if (img.isConnected) img.src = "/api/printers/" + encodeURIComponent(n.getAttribute("data-cam")) + "/camera?t=" + Date.now(); }, i * 300);
      });
    }
    return {
      mount: function (host) { el = host; draw(); timer = setInterval(load, o.mode === "one" ? 10000 : 30000); },
      update: function (ids, keys) { if (keys && keys.camera) draw(); },
      resize: function () { draw(); },
      unmount: function () { clearInterval(timer); timer = null; el.innerHTML = ""; el = null; }
    };
  }

  var PANELS = window.pfFsPanels = window.pfFsPanels || {};
  var OWN = { printers: printersPanel, printer: printersPanel, map: mapPanel, soon: soonPanel, attention: attentionPanel,
    nextfree: nextFreePanel, starting: startingPanel, queue: queuePanel, figures: figuresPanel, stats: statsPanel,
    failed: failedPanel, events: eventsPanel, message: messagePanel, clock: clockPanel, camera: cameraPanel };
  Object.keys(OWN).forEach(function (k) { if (!has(PANELS, k)) PANELS[k] = { create: OWN[k] }; });
  // Active projects and One project register themselves (projwall.js), as any other part of the app adds a box type.
  function makePanel(box) {
    if (OFFERED.indexOf(box.type) < 0 || !has(PANELS, box.type)) return null;
    var def = PANELS[box.type];
    return typeof def.create === "function" ? def.create(box) : def;  // a box type may also be one object
  }
  // The corner (dots and Exit) lies over the board. A box it would cover gets that much room at its top, so a long
  // message or a heading is never under Exit; every other box keeps its full size.
  function roomForCorner(host) {
    var c = document.querySelector("#fs .fs-corner");
    if (!c || !c.offsetHeight) return;
    var r = c.getBoundingClientRect();
    host.querySelectorAll(".fs-box").forEach(function (b) {
      b.style.paddingTop = "";
      var q = b.getBoundingClientRect();
      var under = q.left < r.right && q.right > r.left && q.top < r.bottom && q.bottom > r.top;
      if (under) b.style.paddingTop = Math.ceil(r.bottom - q.top + 4) + "px";
    });
  }
  // Where each box goes (feedback #48). The boxes are packed in order into 4 columns, each in the first place with
  // room; then the places left empty are filled. Boxes that stand side by side with the same height share the row in
  // proportion to their widths; otherwise a box grows into the empty room beside it, and then under or over it. The
  // answer is in twelfths of the width, so three boxes can share a row: [{ x, y, w, h }].
  function packBoard(boxes) {
    var used = [], out = [], COLS = 12;
    function free(m, x, y, w, h) {
      if (x < 0 || y < 0 || x + w > COLS) return false;
      for (var j = y; j < y + h; j++) for (var i = x; i < x + w; i++) if (m[j] && m[j][i]) return false;
      return true;
    }
    function take(m, p) { for (var j = p.y; j < p.y + p.h; j++) { m[j] = m[j] || []; for (var i = p.x; i < p.x + p.w; i++) m[j][i] = 1; } }
    boxes.forEach(function (b) {
      var p = { x: 0, y: 0, w: b.w * 3, h: ROWS[b.h] };
      while (!free(used, p.x, p.y, p.w, p.h)) { p.x += 3; if (p.x + p.w > COLS) { p.x = 0; p.y++; } }
      take(used, p); out.push(p);
    });
    var end = used.length, from = 0;
    for (var y = 1; y <= end; y++) {  // a band ends where no box goes on into the next line
      if (y < end && out.some(function (p) { return p.y < y && p.y + p.h > y; })) continue;
      var band = out.filter(function (p) { return p.y >= from && p.y < y; });
      if (band.every(function (p) { return p.h === y - from; })) {
        var sum = band.reduce(function (n, p) { return n + p.w; }, 0), x = 0;
        band.sort(function (a, b) { return a.x - b.x; }).forEach(function (p) { p.w = p.w * COLS / sum; p.x = x; x += p.w; });
      }
      from = y;
    }
    used = [];
    out.forEach(function (p) { take(used, p); });
    function grow(side) {
      var grew = false;
      out.forEach(function (p) {
        for (;;) {
          if (side === "right" && free(used, p.x + p.w, p.y, 1, p.h)) p.w++;
          else if (side === "left" && free(used, p.x - 1, p.y, 1, p.h)) { p.x--; p.w++; }
          else if (side === "down" && p.y + p.h < end && free(used, p.x, p.y + p.h, p.w, 1)) p.h++;
          else if (side === "up" && free(used, p.x, p.y - 1, p.w, 1)) { p.y--; p.h++; }
          else break;
          take(used, p); grew = true;
        }
      });
      return grew;
    }
    while (["right", "left", "down", "up"].filter(grow).length) { /* until no box finds more room */ }
    return out;
  }
  // The same places on the screen and in the editor: each box's lines in the grid, read by app.css.
  function layBoard(host) {
    var ns = host.querySelectorAll("[data-bw]");
    packBoard(Array.prototype.map.call(ns, function (n) { return { w: +n.dataset.bw, h: n.dataset.bh }; })).forEach(function (p, i) {
      ns[i].style.setProperty("--gc", (p.x + 1) + " / span " + p.w);
      ns[i].style.setProperty("--gr", (p.y + 1) + " / span " + p.h);
    });
  }
  // What a board's boxes read from the server: one request for all of them, every 30 s.
  function makeFeed(boxes, give) {
    var parts = {}, periods = {};
    boxes.forEach(function (b) {
      ((TYPES[b.type] && TYPES[b.type].needs) || []).forEach(function (n) { parts[n] = 1; });
      if (b.type === "stats") periods[b.period] = 1;
    });
    var keys = Object.keys(parts), timer = null, gone = false;
    if (!keys.length) return { stop: function () {} };
    var url = "/api/fullscreen/data?parts=" + keys.join(",") + (Object.keys(periods).length ? "&periods=" + Object.keys(periods).join(",") : "");
    function load() {
      fetch(url, { headers: { Accept: "application/json" }, cache: "no-store" })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (d) { if (d && !gone) give(d); })
        .catch(function () { /* the boxes keep what they have */ });
    }
    load();
    timer = setInterval(load, 30000);
    return { stop: function () { gone = true; clearInterval(timer); timer = null; } };
  }
  // Mounts the boxes of one board into host; the same for Full screen and the box editor's preview (wrap false:
  // the one box draws straight into host).
  function mountBoxes(host, boxes, wrap) {
    var live = [];
    var made = boxes.map(function (o) { var c = cleanBox(o); if (c && has(o, "_draft")) c._draft = o._draft; return c && { o: c, panel: makePanel(c) }; })
      .filter(function (x) { return x && x.panel; });
    host.innerHTML = wrap ? made.map(function (x) {
      return '<section class="fs-box" data-bw="' + x.o.w + '" data-bh="' + x.o.h + '" aria-label="' + esc(label(x.o.type)) + '"><div class="fs-in"></div></section>';
    }).join("") : "";
    if (wrap) { layBoard(host); roomForCorner(host); }
    var els = wrap ? host.querySelectorAll(".fs-in") : [host];
    made.forEach(function (x, k) {
      try { x.panel.mount(els[k], x.o, S); live.push(x); } catch (e) { /* a box that fails leaves its place empty */ }
    });
    var feed = makeFeed(made.map(function (x) { return x.o; }), function (d) {
      live.forEach(function (x) { if (x.panel.data) { try { x.panel.data(d); } catch (e) { /* the box goes on */ } } });
    });
    return {
      count: live.length,
      update: function (ids, keys) { live.forEach(function (x) { try { x.panel.update(ids, keys); } catch (e) { /* goes on */ } }); },
      resize: function () { live.forEach(function (x) { if (x.panel.resize) { try { x.panel.resize(); } catch (e) { /* goes on */ } } }); },
      stop: function () {
        feed.stop();
        live.forEach(function (x) { try { x.panel.unmount(); } catch (e) { /* the next board goes on */ } });
        live = [];
      }
    };
  }

  // --- running Full screen ----------------------------------------------------------------------------------------
  var $stage = document.getElementById("fsStage"), $btn = document.getElementById("fsBtn"), $pos = document.getElementById("fsPos"), $note = document.getElementById("fsNote"), noteTimer = null;
  var $corner = $fs.querySelector(".fs-corner");
  var on = false, shows = [], secs = LIM.scene.default, at = 0, cur = null, boardTimer = null, resizeTimer = null, weFull = false, quiet = null;
  function showBoard(i) {
    clearTimeout(boardTimer); boardTimer = null;
    if (cur) cur.stop();
    at = (i + shows.length) % shows.length;
    var b = shows[at];
    $stage.setAttribute("aria-label", boardName(b));
    cur = mountBoxes($stage, b.boxes, true);
    if (!cur.count) $stage.innerHTML = '<p class="fs-empty">' + esc(t("fs.ed.empty")) + "</p>";
    $pos.hidden = shows.length < 2;  // a dot per board, the one shown filled
    $pos.setAttribute("aria-label", t("fs.board_of", { i: at + 1, n: shows.length, name: boardName(b) }));
    $pos.innerHTML = shows.map(function (x, k) { return '<i class="fs-dot-s' + (k === at ? " on" : "") + '"></i>'; }).join("");
    if (shows.length > 1) boardTimer = setTimeout(function () { showBoard(at + 1); }, secs * 1000);
  }
  function changed(ids, keys) { if (cur) cur.update(ids, keys); }
  // Headings and the corner follow the screen, so they read across a room (the CSS is in em).
  function baseSize() { $fs.style.fontSize = Math.max(15, Math.min(34, window.innerWidth / 64)).toFixed(1) + "px"; }
  function onResize() {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(function () { baseSize(); roomForCorner($stage); if (cur) cur.resize(); }, 200);
  }
  // The corner (dots and Exit) fades after 3 s without the mouse, and takes no room from the boxes.
  function wake() {
    $corner.classList.remove("dim");
    clearTimeout(quiet);
    quiet = setTimeout(function () { $corner.classList.add("dim"); }, 3000);
  }
  function onKey(e) { if (e.key === "Escape" && !document.querySelector("dialog[open]")) { e.preventDefault(); stop(); } else wake(); }
  function onFullChange() { if (!document.fullscreenElement && weFull) { weFull = false; stop(); } }
  function setInert(yes) {
    Array.prototype.forEach.call(body.children, function (n) {
      if (n === $fs || n.tagName === "SCRIPT" || n.id === "toast") return;
      if (yes) n.setAttribute("inert", ""); else n.removeAttribute("inert");
    });
  }
  function start() {
    if (on) return;
    var p = loadPrefs();
    shows = p.order.filter(function (id) { return p.on.indexOf(id) >= 0; }).map(boardById).filter(Boolean);
    if (!shows.length) return;
    secs = p.secs;
    on = true;
    S.enter(changed);
    body.setAttribute("data-fs", "");
    $fs.hidden = false;
    setInert(true);
    window.addEventListener("resize", onResize);
    document.addEventListener("keydown", onKey);
    document.addEventListener("fullscreenchange", onFullChange);
    $fs.addEventListener("mousemove", wake);
    // The board shows at once; the browser's own full screen may follow (or be refused), and the boxes are then
    // fitted again by the resize it makes.
    if (document.documentElement.requestFullscreen && !document.fullscreenElement) {
      // Exit may come before the browser answers: then its full screen is left again at once (quality review N1).
      document.documentElement.requestFullscreen().then(function () {
        if (on) weFull = true;
        else if (document.fullscreenElement && document.exitFullscreen) document.exitFullscreen().catch(function () {});
      }, function () {
        // The board fills the window anyway; say so, so it is not taken for a fault (feedback farm-48).
        if (!on) return;
        // Text put into a region that is already there, so screen readers announce it (quality review L1).
        $note.textContent = $note.dataset.text;
        clearTimeout(noteTimer);
        noteTimer = setTimeout(function () { $note.textContent = ""; }, 10000);
      });
    }
    baseSize();
    showBoard(0);
    document.getElementById("fsExit").focus({ preventScroll: true });
    wake();
  }
  function stop() {
    if (!on) return;
    on = false;
    clearTimeout(boardTimer); boardTimer = null;
    clearTimeout(resizeTimer); resizeTimer = null;
    clearTimeout(quiet); quiet = null;
    window.removeEventListener("resize", onResize);
    document.removeEventListener("keydown", onKey);
    document.removeEventListener("fullscreenchange", onFullChange);
    $fs.removeEventListener("mousemove", wake);
    if (cur) cur.stop();
    cur = null;
    $stage.innerHTML = "";
    clearTimeout(noteTimer); noteTimer = null;
    $note.textContent = "";
    $fs.hidden = true;
    body.removeAttribute("data-fs");
    setInert(false);
    if (weFull && document.fullscreenElement && document.exitFullscreen) document.exitFullscreen().catch(function () {});
    weFull = false;
    S.leave();
    $btn.focus({ preventScroll: true });
  }
  document.getElementById("fsExit").addEventListener("click", stop);
  // For the tests and the performance check: what is running now.
  window.pfFullScreen = { start: function () { return withConf(start); }, stop: stop, next: function () { if (on) showBoard(at + 1); },
    running: function () { return { on: on, board: at, boxes: cur ? cur.count : 0, timer: !!boardTimer }; } };

  // --- the Full screen dialog: which boards this screen shows -----------------------------------------------------
  var $list = document.getElementById("fsBoards"), $said = document.getElementById("fsSaid"), $every = document.getElementById("fsEvery");
  var prefs = null;
  function say(text) { $said.textContent = ""; setTimeout(function () { $said.textContent = text; }, 50); }
  function drawList(focus) {
    var n = prefs.order.length;
    $list.innerHTML = prefs.order.map(function (id, i) {
      var b = boardById(id), name = boardName(b);
      var btn = function (act, text, lbl, off) {
        return '<button type="button" class="btn icon" data-act="' + act + '" data-i="' + i + '" aria-label="' + esc(lbl) + '" title="' + esc(lbl) + '"' +
          (off ? " disabled" : "") + ">" + text + "</button>";
      };
      return '<li class="fs-dboard" draggable="' + (n > 1) + '" data-i="' + i + '">' + (n > 1 ? '<span class="fs-grip" aria-hidden="true">⋮⋮</span>' : "") +
        '<label class="check"><input type="checkbox" value="' + esc(id) + '"' + (prefs.on.indexOf(id) >= 0 ? " checked" : "") + "> " + esc(name) + "</label>" +
        '<span class="muted small">' + esc(t("fs.d.boxes", { n: b ? b.boxes.length : 0 })) + "</span>" +
        (n > 1 ? '<span class="fs-dacts">' + btn("up", "↑", t("fs.d.up_board", { name: name }), i === 0) + btn("down", "↓", t("fs.d.down_board", { name: name }), i === n - 1) + "</span>" : "") +
        "</li>";
    }).join("");
    document.getElementById("fsEveryRow").hidden = prefs.on.length < 2;
    $every.value = prefs.secs;
    document.getElementById("fsStart").disabled = !prefs.on.length;
    if (focus) { var f = $list.querySelector(focus); if (f) f.focus(); }
  }
  function moveBoard(from, to, how) {
    if (to < 0 || to >= prefs.order.length || from === to) return;
    prefs.order.splice(to, 0, prefs.order.splice(from, 1)[0]);
    savePrefs(prefs);
    drawList(how ? '[data-act="' + how + '"][data-i="' + to + '"]:not([disabled])' : null);
    say(t("fs.d.moved_board", { n: to + 1 }));
  }
  $list.addEventListener("change", function (e) {
    var el = e.target;
    if (el.type !== "checkbox") return;
    prefs.on = prefs.on.filter(function (x) { return x !== el.value; });
    if (el.checked) prefs.on.push(el.value);
    savePrefs(prefs);
    document.getElementById("fsEveryRow").hidden = prefs.on.length < 2;
    document.getElementById("fsStart").disabled = !prefs.on.length;
  });
  $every.addEventListener("change", function () { prefs.secs = clamp($every.value, LIM.scene); $every.value = prefs.secs; savePrefs(prefs); });
  $list.addEventListener("click", function (e) {
    var b = e.target.closest("button[data-act]");
    if (!b) return;
    var i = +b.dataset.i;
    if (b.dataset.act === "up") moveBoard(i, i - 1, i - 1 === 0 ? "down" : "up");
    else if (b.dataset.act === "down") moveBoard(i, i + 1, i + 1 === prefs.order.length - 1 ? "up" : "down");
  });
  var dragFrom = null;
  $list.addEventListener("dragstart", function (e) {
    var li = e.target.closest && e.target.closest("li[data-i]");
    if (!li) return;
    dragFrom = +li.dataset.i;
    li.classList.add("dragging");
    try { e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", String(dragFrom)); } catch (err) { /* old browser */ }
  });
  $list.addEventListener("dragover", function (e) { if (dragFrom != null) e.preventDefault(); });
  $list.addEventListener("drop", function (e) {
    var li = e.target.closest && e.target.closest("li[data-i]");
    if (dragFrom == null || !li) return;
    e.preventDefault();
    var from = dragFrom; dragFrom = null;
    moveBoard(from, +li.dataset.i, null);
  });
  $list.addEventListener("dragend", function () { dragFrom = null; $list.querySelectorAll(".dragging").forEach(function (x) { x.classList.remove("dragging"); }); });
  document.getElementById("fsStart").addEventListener("click", function () { $dlg.close(); start(); });
  function openDialog() {
    prefs = loadPrefs();
    savePrefs(prefs);
    drawList(null);
    if (!$dlg.open) $dlg.showModal();
    document.getElementById("fsStart").focus();
  }
  $btn.addEventListener("click", function () { withConf(openDialog); });

  // --- the board editor (operators and administrators) ------------------------------------------------------------
  // Two levels (operator 2026-12-10). The board: a palette of box types in groups, the board as a grid that packs
  // itself, and a side panel for the box clicked with only its width, height, Edit… and Remove. One box: its own
  // editor with a live preview and its options in folds. Every change to the board is saved in the app at once.
  var $ed = document.getElementById("fsEd");
  if (!$ed) return;
  var $edBoard = document.getElementById("edBoard"), $grid = document.getElementById("edGrid"), $side = document.getElementById("edSide");
  var $pal = document.getElementById("edPalette"), $state = document.getElementById("edState");
  var curB = 0, sel = -1, saveTimer = null, csrf = body.dataset.csrf || "";
  var W_TEXT = { 1: "fs.ed.w1", 2: "fs.ed.w2", 3: "fs.ed.w3", 4: "fs.ed.w4" }, H_TEXT = { low: "fs.ed.h_low", mid: "fs.ed.h_mid", high: "fs.ed.h_high" };
  var ICONS = {};
  function readIcons() {
    ICONS = {};
    var tpl = document.createElement("template");
    tpl.innerHTML = CONF.icons || "";  // the app's own icons, from /api/fullscreen/config
    tpl.content.querySelectorAll("[data-icon]").forEach(function (n) { ICONS[n.getAttribute("data-icon")] = n.innerHTML; });
  }
  function icon(type) { return (TYPES[type] && ICONS[TYPES[type].icon]) || ""; }
  function board() { return BOARDS[curB]; }
  function post(url, data) {
    return fetch(url, { method: "POST", headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: JSON.stringify(data) })
      .then(function (r) { return r.json().catch(function () { return null; }); })
      .then(function (d) { return d || { ok: false }; });
  }
  function saveNow() {
    clearTimeout(saveTimer); saveTimer = null;
    return post("/api/fullscreen/boards", { boards: BOARDS })
      .then(function (d) { $state.textContent = t(d.ok ? "fs.ed.saved" : d.error === "too_large" ? "fs.ed.too_large" : "fs.ed.not_saved"); return d.ok; })
      .catch(function () { $state.textContent = t("fs.ed.not_saved"); return false; });
  }
  function save() {
    clearTimeout(saveTimer);
    $state.textContent = t("fs.ed.saving");
    saveTimer = setTimeout(saveNow, 400);
  }
  function opts(list, curV) {
    return list.map(function (x) { return '<option value="' + esc(x[0]) + '"' + (String(x[0]) === String(curV) ? " selected" : "") + ">" + esc(x[1]) + "</option>"; }).join("");
  }
  function drawBoards() {
    $edBoard.innerHTML = opts(BOARDS.map(function (b, i) { return [i, boardName(b)]; }), curB);
    document.getElementById("edDelete").disabled = BOARDS.length < 2;
  }
  function drawGrid(focusSel) {
    var bs = board().boxes;
    $grid.innerHTML = bs.length ? bs.map(function (b, i) {
      var off = OFFERED.indexOf(b.type) < 0;
      return '<div class="fs-ed-box' + (off ? " off" : "") + '" role="option" tabindex="' + (i === sel || (sel < 0 && i === 0) ? 0 : -1) + '" draggable="true" data-i="' + i + '" data-bw="' + b.w + '" data-bh="' + b.h + '"' +
        ' aria-selected="' + (i === sel) + '" title="' + esc(label(b.type) + " · " + t(W_TEXT[b.w]) + " · " + t(H_TEXT[b.h])) + '">' + icon(b.type) + "<b>" + esc(label(b.type)) + '</b><span class="muted small">' + esc(t(W_TEXT[b.w]) + " · " + t(H_TEXT[b.h])) +
        (off ? " · " + esc(t("fs.ed.off")) : "") + "</span></div>";
    }).join("") : '<p class="fs-empty">' + esc(t("fs.ed.empty")) + "</p>";
    // The board in the shape of this screen, as Full screen shows it; a phone stands for a wide screen.
    $grid.style.setProperty("--ratio", (screen.width >= 768 ? screen.width / screen.height : 16 / 9).toFixed(4));
    layBoard($grid);
    if (focusSel && sel >= 0) { var f = $grid.querySelector('[data-i="' + sel + '"]'); if (f) f.focus(); }
  }
  function seg(name, list, v, legend) {
    return '<fieldset class="fs-seg"><legend>' + esc(legend) + "</legend>" + list.map(function (x) {
      return '<label class="seg-opt"><input type="radio" name="ed-' + name + '" data-k="' + name + '" value="' + x[0] + '"' + (String(x[0]) === String(v) ? " checked" : "") + "> " + esc(x[1]) + "</label>";
    }).join("") + "</fieldset>";
  }
  function editable(b) { return !!(b && TYPES[b.type]); }  // every box offered; one with no options shows its preview
  function drawSide() {
    var p = board().boxes[sel];
    if (!p) { $side.innerHTML = '<p class="note">' + esc(t("fs.ed.pick")) + "</p>"; return; }
    $side.innerHTML = '<h4 class="fs-ed-sidehead">' + icon(p.type) + esc(label(p.type)) + "</h4>" +
      (TYPES[p.type] ? '<p class="note">' + esc(TYPES[p.type].about) + "</p>" : "") +
      seg("w", WIDTHS.map(function (w) { return [w, t(W_TEXT[w])]; }), p.w, t("fs.ed.width")) +
      seg("h", HEIGHTS.map(function (h) { return [h, t(H_TEXT[h])]; }), p.h, t("fs.ed.height")) +
      '<div class="fs-ed-sideacts">' + (editable(p) ? '<button type="button" class="btn" id="edEdit">' + esc(t("fs.ed.edit")) + "</button>" : "") +
      '<button type="button" class="btn danger" id="edRemove">' + esc(t("fs.ed.remove")) + "</button></div>";
  }
  function drawAll(focusSel) { drawBoards(); drawGrid(focusSel); drawSide(); }
  // Selecting a box changes only its marks, so the box under the pointer stays the same element and a double-click
  // reaches it (drawing the grid again between the two clicks lost it).
  function select(i, focus) {
    sel = i;
    var ns = $grid.querySelectorAll(".fs-ed-box");
    if (ns.length !== board().boxes.length) drawGrid(focus);
    else {
      ns.forEach(function (n, k) { n.setAttribute("aria-selected", String(k === i)); n.tabIndex = k === i ? 0 : -1; });
      if (focus && ns[i]) ns[i].focus({ preventScroll: true });  // no scroll between the two clicks of a double-click
    }
    drawSide();
  }
  function addBox(type, at) {
    var bs = board().boxes;
    if (bs.length >= MAX_BOXES) return;
    if (at == null || at > bs.length) at = bs.length;
    bs.splice(at, 0, newBox(type));
    save();
    select(at, true);
    say(t("fs.ed.added", { name: label(type) }));
  }
  // The palette: the types offered, under their headings, each with an icon and a line of what it shows.
  function drawPalette() {
    readIcons();
    $pal.innerHTML = (CONF.groups || []).map(function (g) {
      var ids = OFFERED.filter(function (id) { return TYPES[id].group === g.id; });
      return '<section class="fs-pg"><h5>' + esc(g.label) + "</h5><ul>" + ids.map(function (id) {
        return '<li><button type="button" class="fs-ed-palbox" draggable="true" data-type="' + esc(id) + '" aria-describedby="pal-' + esc(id) + '">' +
          icon(id) + '<span><b>' + esc(label(id)) + '</b><small id="pal-' + esc(id) + '">' + esc(TYPES[id].about) + "</small></span></button></li>";
      }).join("") + "</ul></section>";
    }).join("");
  }
  confHooks.push(drawPalette);
  $pal.addEventListener("click", function (e) { var b = e.target.closest("[data-type]"); if (b) addBox(b.dataset.type); });
  var dragNew = null, dragBox = null;
  $pal.addEventListener("dragstart", function (e) {
    var b = e.target.closest && e.target.closest("[data-type]");
    if (!b) return;
    dragNew = b.dataset.type;
    try { e.dataTransfer.effectAllowed = "copy"; e.dataTransfer.setData("text/plain", dragNew); } catch (err) { /* old browser */ }
  });
  $pal.addEventListener("dragend", function () { dragNew = null; });
  $grid.addEventListener("click", function (e) {
    var b = e.target.closest(".fs-ed-box");
    if (!b) return;
    select(+b.dataset.i, true);
    if (e.detail >= 2 && editable(board().boxes[sel])) openBox(sel);  // a double-click opens the box's editor
  });
  $grid.addEventListener("dblclick", function (e) {
    var b = e.target.closest(".fs-ed-box");
    if (b && editable(board().boxes[+b.dataset.i])) { select(+b.dataset.i, false); openBox(sel); }
  });
  $grid.addEventListener("keydown", function (e) {
    var b = e.target.closest(".fs-ed-box");
    if (!b) return;
    var i = +b.dataset.i, bs = board().boxes, to = i;
    if (e.key === "ArrowLeft") to = i - 1;
    else if (e.key === "ArrowRight") to = i + 1;
    else if (e.key === "Enter" || e.key === " ") { e.preventDefault(); select(i, true); return; }
    else return;
    e.preventDefault();
    if (to < 0 || to >= bs.length) return;
    bs.splice(to, 0, bs.splice(i, 1)[0]);
    save();
    select(to, true);
    say(t("fs.ed.moved", { n: to + 1 }));
  });
  // Dragging a box moves it, and the others make room as it goes (the DOM is moved live; the order is kept on drop).
  // A move lays the board out again, so another box may come under a pointer held still: the next move waits until the
  // pointer has gone DRAG_STEP px (quality review 2026-12-16, L1: two boxes swapped back and forth).
  var DRAG_STEP = 8, movedAt = null;
  function movedEnough(from, x, y) { return !from || Math.abs(x - from.x) >= DRAG_STEP || Math.abs(y - from.y) >= DRAG_STEP; }
  $grid.addEventListener("dragstart", function (e) {
    var b = e.target.closest && e.target.closest(".fs-ed-box");
    if (!b) return;
    dragBox = b; movedAt = null;
    b.classList.add("dragging");
    try { e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", b.dataset.i); } catch (err) { /* old browser */ }
  });
  $grid.addEventListener("dragover", function (e) {
    if (!dragBox && !dragNew) return;
    e.preventDefault();
    var over = e.target.closest && e.target.closest(".fs-ed-box");
    if (!dragBox || !over || over === dragBox || !movedEnough(movedAt, e.clientX, e.clientY)) return;
    movedAt = { x: e.clientX, y: e.clientY };
    var kids = Array.prototype.slice.call($grid.children);
    $grid.insertBefore(dragBox, kids.indexOf(over) < kids.indexOf(dragBox) ? over : over.nextSibling);
    layBoard($grid);
  });
  $grid.addEventListener("drop", function (e) {
    e.preventDefault();
    if (dragNew) {
      var over = e.target.closest && e.target.closest(".fs-ed-box");
      var type = dragNew; dragNew = null;
      addBox(type, over ? +over.dataset.i : null);
      return;
    }
    if (dragBox) finishMove();
  });
  $grid.addEventListener("dragend", function () { if (dragBox) finishMove(); });
  function finishMove() {
    var moved = dragBox, bs = board().boxes;
    dragBox = null;
    moved.classList.remove("dragging");
    var order = Array.prototype.map.call($grid.querySelectorAll(".fs-ed-box"), function (n) { return +n.dataset.i; });
    var was = +moved.dataset.i;
    if (!order.some(function (x, k) { return x !== k; })) return;
    board().boxes = order.map(function (k) { return bs[k]; });
    save();
    select(order.indexOf(was), false);
  }
  $side.addEventListener("change", function (e) {
    var el = e.target, k = el.dataset.k, p = board().boxes[sel];
    if (!k || !p) return;
    if (k === "w") p.w = +el.value;
    else if (k === "h") p.h = el.value;
    save();
    drawGrid(false);
  });
  $side.addEventListener("click", function (e) {
    if (e.target.closest("#edEdit")) { openBox(sel); return; }
    if (!e.target.closest("#edRemove")) return;
    var p = board().boxes.splice(sel, 1)[0];
    if (p.type === "message" && p.msg) CONF.spare_msgs = [p.msg].concat((CONF.spare_msgs || []).filter(function (id) { return id !== p.msg; }));
    save();
    sel = Math.min(sel, board().boxes.length - 1);
    drawGrid(true); drawSide();
    if (sel < 0) $pal.querySelector("button").focus();
    say(t("fs.ed.removed", { name: label(p.type) }));
  });
  $edBoard.addEventListener("change", function () { curB = +$edBoard.value; sel = -1; drawAll(false); });
  // A name, asked in the app's own dialog.
  var $ask = document.getElementById("fsAsk"), $askName = document.getElementById("fsAskName");
  function askName(text, v) {
    return new Promise(function (resolve) {
      document.getElementById("fsAskLabel").textContent = text;
      $askName.value = v || "";
      $ask.returnValue = "";
      var done = function () { $ask.removeEventListener("close", done); resolve($ask.returnValue === "ok" ? $askName.value.replace(/\s+/g, " ").trim().slice(0, 40) : ""); };
      $ask.addEventListener("close", done);
      $ask.showModal();
      $askName.select();
    });
  }
  document.getElementById("edNew").addEventListener("click", function () {
    if (BOARDS.length >= 20) return;
    askName(t("fs.ed.name_q"), t("fs.ed.new_name")).then(function (n) {
      if (!n) return;
      BOARDS.push({ id: rid(), name: n, boxes: [] });
      curB = BOARDS.length - 1; sel = -1;
      save(); drawAll(false);
      $pal.querySelector("button").focus();
    });
  });
  document.getElementById("edRename").addEventListener("click", function () {
    askName(t("fs.ed.name_q"), boardName(board())).then(function (n) {
      if (!n) return;
      board().name = n;
      save(); drawBoards();
    });
  });
  document.getElementById("edDelete").addEventListener("click", function () {
    if (BOARDS.length < 2 || !window.pfConfirm) return;
    window.pfConfirm({ text: t("fs.ed.delete_q", { name: boardName(board()) }), ok: t("fs.ed.delete_ok"), danger: true }).then(function (yes) {
      if (!yes) return;
      BOARDS.splice(curB, 1);
      curB = 0; sel = -1;
      save(); drawAll(false);
    });
  });
  document.getElementById("edDone").addEventListener("click", function () { $ed.close(); openDialog(); });
  var projectList = null;  // the projects a box can show or filter by, read when the editor opens
  document.getElementById("fsEdit").addEventListener("click", function () {
    $dlg.close();
    curB = 0; sel = -1;
    $state.textContent = "";
    drawAll(false);
    $ed.showModal();
    $pal.querySelector("button").focus();
    if (TYPES.project || TYPES.projects) {
      fetch("/api/projects/wall", { headers: { Accept: "application/json" }, cache: "no-store" })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (d) { projectList = d ? (d.projects || []).map(function (p) { return [String(p.id), p.name]; }) : []; })
        .catch(function () { projectList = []; });
    }
  });

  // --- one box's editor (Grafana style): a live preview, and the options in folds with a search --------------------
  var $box = document.getElementById("fsBox"), $prev = document.getElementById("bxPrev"), $opts = document.getElementById("bxOpts");
  var $search = document.getElementById("bxSearch"), draft = null, editing = -1, preview = null, msgText = null, msgWas = null;
  var UNIT = { every: "fs.d.seconds", minutes: "fs.d.minutes" };
  function sourceItems(name) {
    if (name === "rows") return S.rows().map(function (w) { return [w.id, S.rowName(w.id)]; });
    if (name === "racks") return S.racks().map(function (r) { return [r.id, S.rackTitle(r)]; });
    if (name === "states") return (CONF.states || []).map(function (s) { return [s.id, s.label]; });
    if (name === "models") return uniq(all().map(function (p) { return p.model; })).map(function (x) { return [x, x]; });
    if (name === "materials") return uniq([].concat.apply([], all().map(materialsOf))).map(function (x) { return [x, x]; });
    if (name === "nozzles") return uniq([].concat.apply([], all().map(function (p) { return (p.kit && p.kit.nozzles) || []; }))).map(function (x) { return [x, t("fs.f.nozzle", { mm: x })]; });
    if (name === "printers") return all().sort(byName).map(function (p) { return [p.id, p.name]; });
    if (name === "cameras") return all().filter(function (p) { return p.camera; }).sort(byName).map(function (p) { return [p.id, p.name]; });
    if (name === "projects") return projectList || [];
    return [];
  }
  // What applies now: an option bound to another's value, a list with nothing in it, a segment with one value left.
  function segValues(o) {
    return o.values.filter(function (v) {
      if (o.key === "scope" && v === "rows") return S.rows().length > 0;
      if (o.key === "scope" && v === "racks") return S.racks().length > 0;
      return true;
    });
  }
  function applies(o, b) {
    if (o.when && b[o.when[0]] !== o.when[1]) return false;
    if (o.kind === "chips" || o.kind === "pick") return sourceItems(o.source).length > 0;
    if (o.kind === "seg") return segValues(o).length > 1;
    return true;
  }
  function chip(o, x, checked) {
    return '<label class="fs-chip"><input type="checkbox" data-k="' + o.key + '" value="' + esc(x[0]) + '"' + (checked ? " checked" : "") + '><span>' + esc(x[1]) + "</span></label>";
  }
  function chipsHTML(o, b) {
    var items = sourceItems(o.source), vals = b[o.key] || [];
    if (items.length <= 12) {
      return '<fieldset class="fs-chips"><legend>' + esc(o.label) + "</legend><div>" + items.map(function (x) { return chip(o, x, vals.indexOf(x[0]) >= 0); }).join("") + "</div></fieldset>";
    }
    // A long list (racks at 1000 printers): the chosen ones as chips, and a search to find more.
    var chosen = items.filter(function (x) { return vals.indexOf(x[0]) >= 0; });
    var find = t("fs.bx.find", { what: o.label });
    return '<fieldset class="fs-chips fs-chips-long"><legend>' + esc(o.label) + "</legend>" +
      '<div class="fs-chips-on">' + (chosen.length ? chosen.map(function (x) { return chip(o, x, true); }).join("") : '<span class="muted small">' + esc(t("fs.bx.none_chosen")) + "</span>") + "</div>" +
      '<input type="search" class="fs-chipq" data-q="' + o.key + '" placeholder="' + esc(find) + '" aria-label="' + esc(find) + '">' +
      '<div class="fs-chips-found" data-found="' + o.key + '"></div></fieldset>';
  }
  function foundHTML(o, b, q) {
    var vals = b[o.key] || [];
    q = q.trim().toLowerCase();
    if (!q) return "";
    var hits = sourceItems(o.source).filter(function (x) { return String(x[1]).toLowerCase().indexOf(q) >= 0 && vals.indexOf(x[0]) < 0; });
    return hits.slice(0, 40).map(function (x) { return chip(o, x, false); }).join("") +
      (hits.length > 40 ? '<span class="muted small">' + esc(t("fs.bx.more", { n: hits.length - 40 })) + "</span>" : "") +
      (hits.length ? "" : '<span class="muted small">' + esc(t("fs.bx.no_match")) + "</span>");
  }
  function control(o, b) {
    var v = b[o.key];
    if (o.kind === "seg") {
      return '<fieldset class="fs-seg" data-label="' + esc(o.label) + '"><legend>' + esc(o.label) + "</legend>" + segValues(o).map(function (x) {
        return '<label class="seg-opt"><input type="radio" name="bx-' + o.key + '" data-k="' + o.key + '" value="' + esc(x) + '"' + (x === v ? " checked" : "") + "> " + esc(o.labels[x]) + "</label>";
      }).join("") + "</fieldset>";
    }
    if (o.kind === "toggle") {
      return '<label class="fs-tog" data-label="' + esc(o.label) + '"><input type="checkbox" role="switch" data-k="' + o.key + '"' + (v ? " checked" : "") + "><span>" + esc(o.label) + "</span></label>";
    }
    if (o.kind === "number") {
      return '<label class="fs-numrow" data-label="' + esc(o.label) + '">' + esc(o.label) + ' <span><input type="number" inputmode="numeric" data-k="' + o.key + '" min="' + o.limits.low + '" max="' + o.limits.high +
        '" step="1" value="' + v + '"> ' + esc(t(UNIT[o.key] || "fs.d.seconds")) + "</span></label>";
    }
    if (o.kind === "pick") {
      var none = o.key === "project" ? (b.type === "project" ? "fs.o.project.first" : "fs.o.project.any") : o.source === "cameras" ? "fs.o.printer.first_cam" : "fs.o.printer.first";
      return '<label class="fs-pickrow" data-label="' + esc(o.label) + '">' + esc(o.label) + ' <select data-k="' + o.key + '">' +
        opts([["", t(none)]].concat(sourceItems(o.source)), v) + "</select></label>";
    }
    if (o.kind === "chips") return '<div data-label="' + esc(o.label) + '">' + chipsHTML(o, b) + "</div>";
    if (o.kind === "text" && o.key === "msg") {
      var text = msgText || "";
      if (!CONF.can_message) {
        return '<div data-label="' + esc(o.label) + '"><p class="fs-msgshow">' + (text ? esc(text) : '<span class="muted">' + esc(t("fs.msg.empty")) + "</span>") + '</p><p class="note">' + esc(t("fs.msg.admin_only")) + "</p></div>";
      }
      return '<label class="fs-msgrow" data-label="' + esc(o.label) + '">' + esc(o.label) + '<textarea data-k="_msg" rows="3" maxlength="' + (CONF.message_max || 280) + '">' + esc(text) + "</textarea>" +
        '<span class="muted small">' + esc(t("fs.msg.plain", { n: CONF.message_max || 280 })) + "</span></label>";
    }
    return "";
  }
  function drawOpts() {
    var ty = TYPES[draft.type], open = {};
    $opts.querySelectorAll("details[data-g]").forEach(function (d) { open[d.getAttribute("data-g")] = d.open; });
    $opts.innerHTML = (CONF.opt_groups || []).map(function (g) {
      var mine = ty.opts.filter(function (o) { return o.group === g.id && applies(o, draft); });
      if (!mine.length) return "";
      var isOpen = has(open, g.id) ? open[g.id] : g.open;
      return '<details class="fs-og" data-g="' + g.id + '"' + (isOpen ? " open" : "") + "><summary>" + esc(g.label) + '</summary><div class="fs-og-body">' +
        mine.map(function (o) { return control(o, draft); }).join("") + "</div></details>";
    }).join("") || '<p class="note">' + esc(t("fs.bx.nothing")) + "</p>";
    filterOpts();
  }
  // The search: only the options whose name matches, in folds opened while searching.
  function filterOpts() {
    var q = $search.value.trim().toLowerCase();
    $opts.querySelectorAll("details[data-g]").forEach(function (d) {
      var any = false;
      d.querySelectorAll("[data-label]").forEach(function (c) {
        var hit = !q || c.getAttribute("data-label").toLowerCase().indexOf(q) >= 0;
        c.hidden = !hit;
        if (hit) any = true;
      });
      d.hidden = !any;
      if (q && any) d.open = true;
    });
  }
  // The preview: the box itself, at the shape it has on a 16:9 screen, drawn again as the options change.
  var ROWS = { low: 1, mid: 3, high: 6 };
  function drawPreview() {
    if (preview) { preview.stop(); preview = null; }
    if (!draft) return;
    var area = $prev.parentNode, W = Math.max(200, area.clientWidth - 24), H = Math.max(150, area.clientHeight - 24);
    var ratio = (draft.w / 4 * 16) / (ROWS[draft.h] / 7 * 9);
    var w = Math.min(W, H * ratio), h = w / ratio;
    $prev.style.width = w.toFixed(0) + "px";
    $prev.style.height = h.toFixed(0) + "px";
    $prev.style.fontSize = Math.max(8, Math.min(34, w / (draft.w / 4) / 64)).toFixed(1) + "px";
    var b = copy(draft);
    if (b.type === "message" && msgText != null) b._draft = msgText;
    preview = mountBoxes($prev, [b], false);
  }
  var prevLater = after(drawPreview, 150);
  function openBox(i) {
    var b = board().boxes[i];
    if (!editable(b) || $box.open) return;
    editing = i;
    draft = cleanBox(b);
    msgText = null; msgWas = null;
    document.getElementById("fsBoxTitle").innerHTML = icon(b.type) + esc(t("fs.bx.title", { name: label(b.type) }));
    $search.value = "";
    $opts.innerHTML = "";
    $box.showModal();
    if (b.type === "message") {
      fetch("/api/fullscreen/data?parts=messages", { headers: { Accept: "application/json" }, cache: "no-store" })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (d) { msgWas = msgText = (d && d.messages && d.messages[b.msg]) || ""; })
        .catch(function () { msgWas = msgText = ""; })
        .then(function () { if (draft) { drawOpts(); drawPreview(); } });
    }
    drawOpts();
    drawPreview();
    var first = $opts.querySelector("input, select, textarea");
    if (first) first.focus(); else $search.focus();
  }
  function closeBox() {
    prevLater.stop();
    if (preview) { preview.stop(); preview = null; }
    $prev.innerHTML = "";
    draft = null; editing = -1;
    if ($box.open) $box.close();
    drawGrid(true); drawSide();
  }
  $opts.addEventListener("change", function (e) {
    var el = e.target, k = el.dataset.k;
    if (!k || !draft || k === "_msg") return;
    var o = TYPES[draft.type].opts.filter(function (x) { return x.key === k; })[0];
    if (!o) return;
    if (o.kind === "chips") {
      var v = (draft[k] || []).filter(function (x) { return x !== el.value; });
      if (el.checked) v.push(el.value);
      draft[k] = v;
    } else if (o.kind === "toggle") draft[k] = el.checked;
    else if (o.kind === "number") { draft[k] = clamp(el.value, o.limits); el.value = draft[k]; }
    else draft[k] = el.value;
    draft = cleanBox(draft);
    // A choice that shows or hides others draws the options again; the focus stays on the same control.
    if (o.kind === "seg" || o.kind === "chips") {
      drawOpts();
      var f = $opts.querySelector('[data-k="' + k + '"][value="' + el.value.replace(/"/g, '\\"') + '"]');
      if (f) f.focus();
    }
    prevLater.call();
  });
  $opts.addEventListener("input", function (e) {
    var el = e.target;
    if (el.dataset.k === "_msg") { msgText = el.value; prevLater.call(); return; }
    if (el.dataset.q) {
      var o = TYPES[draft.type].opts.filter(function (x) { return x.key === el.dataset.q; })[0];
      var found = $opts.querySelector('[data-found="' + el.dataset.q + '"]');
      if (o && found) found.innerHTML = foundHTML(o, draft, el.value);
    }
  });
  $search.addEventListener("input", filterOpts);
  document.getElementById("bxCancel").addEventListener("click", closeBox);
  $box.addEventListener("cancel", function (e) { e.preventDefault(); closeBox(); });
  document.getElementById("bxDone").addEventListener("click", function () {
    if (editing >= 0 && board().boxes[editing] && draft) {
      board().boxes[editing] = cleanBox(draft);
      var mid = draft.msg, text = msgText, changedText = draft.type === "message" && CONF.can_message && text != null && text !== msgWas;
      $state.textContent = t("fs.ed.saving");
      // The board first (the server takes a text only for a message box it has), then the text
      saveNow().then(function (ok) {
        if (!ok || !changedText) return;
        return post("/api/fullscreen/message", { id: mid, text: text })
          .then(function (d) { $state.textContent = t(d && d.ok ? "fs.ed.saved" : "fs.ed.not_saved"); });
      }).catch(function () { $state.textContent = t("fs.ed.not_saved"); });
    }
    closeBox();
  });
})();
