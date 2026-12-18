// A hidden game: a snake game on a green LCD. common.js loads this file, with the window from /snake, on the seventh
// quick click on the version on About or on a code typed on the keyboard; nothing of it is on a page before that. It touches nothing about
// printers, prints or the queue, and sends nothing anywhere: the best scores stay in this browser (localStorage).
// While it is open it keeps the keys to itself, and when it is closed the page's own keys work as before.
(function () {
  "use strict";
  var W = 20, H = 15;                    // the board in cells
  var START_SPEED = 7, MAX_SPEED = 15;   // steps per second
  var PER_LEVEL = 5;                     // food eaten per level; a bonus comes after each such group
  var BONUS_MS = 5000, TOP = 5;
  var K_SCORES = "pf-snake-scores", K_INIT = "pf-snake-initials", K_SOUND = "pf-snake-sound";

  function get(store, k) { try { return window[store].getItem(k); } catch (e) { return null; } }
  function put(store, k, v) { try { window[store].setItem(k, v); } catch (e) { /* no storage: the game still works */ } }

  var back = null;  // what had the focus when the game opened; it gets it back when the game closes
  if (!document.getElementById("snakeTpl")) return;
  window.pfSnake = { open: open };

  // --- a 5×7 pixel font for figures and the letters of the initials ---------------------------------------------------
  var FONT = {
    "0": [14, 17, 19, 21, 25, 17, 14], "1": [4, 12, 4, 4, 4, 4, 14], "2": [14, 17, 1, 2, 4, 8, 31],
    "3": [31, 2, 4, 2, 1, 17, 14], "4": [2, 6, 10, 18, 31, 2, 2], "5": [31, 16, 30, 1, 1, 17, 14],
    "6": [6, 8, 16, 30, 17, 17, 14], "7": [31, 1, 2, 4, 8, 8, 8], "8": [14, 17, 17, 14, 17, 17, 14],
    "9": [14, 17, 17, 15, 1, 2, 12],
    A: [14, 17, 17, 31, 17, 17, 17], B: [30, 17, 17, 30, 17, 17, 30], C: [14, 17, 16, 16, 16, 17, 14],
    D: [28, 18, 17, 17, 17, 18, 28], E: [31, 16, 16, 30, 16, 16, 31], F: [31, 16, 16, 30, 16, 16, 16],
    G: [14, 17, 16, 23, 17, 17, 15], H: [17, 17, 17, 31, 17, 17, 17], I: [14, 4, 4, 4, 4, 4, 14],
    J: [7, 2, 2, 2, 2, 18, 12], K: [17, 18, 20, 24, 20, 18, 17], L: [16, 16, 16, 16, 16, 16, 31],
    M: [17, 27, 21, 21, 17, 17, 17], N: [17, 17, 25, 21, 19, 17, 17], O: [14, 17, 17, 17, 17, 17, 14],
    P: [30, 17, 17, 30, 16, 16, 16], Q: [14, 17, 17, 17, 21, 18, 13], R: [30, 17, 17, 30, 20, 18, 17],
    S: [15, 16, 16, 14, 1, 1, 30], T: [31, 4, 4, 4, 4, 4, 4], U: [17, 17, 17, 17, 17, 17, 14],
    V: [17, 17, 17, 17, 17, 10, 4], W: [17, 17, 17, 21, 21, 21, 10], X: [17, 17, 10, 4, 10, 17, 17],
    Y: [17, 17, 10, 4, 4, 4, 4], Z: [31, 1, 2, 4, 8, 16, 31]
  };
  var LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ";
  function pixText(ctx, text, x, y, p, color) {
    ctx.fillStyle = color;
    for (var i = 0; i < text.length; i++) {
      var g = FONT[text.charAt(i)];
      if (g) for (var r = 0; r < 7; r++) for (var c = 0; c < 5; c++) {
        if (g[r] & (16 >> c)) ctx.fillRect(x + c * p, y + r * p, p, p);
      }
      x += 6 * p;
    }
  }
  function pad4(n) { var s = String(Math.min(n, 9999)); return "0000".slice(s.length) + s; }

  // --- the window ------------------------------------------------------------------------------------------------
  var dlg, board, ctx, live, colors, cs = 16, dpr = 1, screen = "start";
  var mode = "walls", scores = loadScores(), initials = "AAA", slotAt = 0, newRow = -1;
  var sound = get("localStorage", K_SOUND) === "on", audio = null;

  function $(sel) { return dlg.querySelector(sel); }
  function $$(sel) { return Array.prototype.slice.call(dlg.querySelectorAll(sel)); }

  function build() {
    var tpl = document.getElementById("snakeTpl");
    document.body.appendChild(tpl.content.cloneNode(true));
    dlg = document.body.lastElementChild;
    if (!(dlg instanceof HTMLDialogElement)) dlg = document.querySelector(".snake-dlg");
    board = $(".snake-board");
    ctx = board.getContext("2d");
    live = $("[data-live]");
    var css = getComputedStyle(dlg);
    colors = { bg: css.getPropertyValue("--lcd-bg").trim(), ink: css.getPropertyValue("--lcd-ink").trim(),
               dim: css.getPropertyValue("--lcd-dim").trim() };
    var saved = get("localStorage", K_INIT);
    if (saved && /^[A-Z]{3}$/.test(saved)) initials = saved;

    dlg.addEventListener("keydown", onKey);
    dlg.addEventListener("close", function () { stop(); show("start"); if (back && back.focus && document.contains(back)) back.focus(); });
    dlg.addEventListener("click", function (e) {
      if (e.target === dlg) {  // a click on the dark area around the window
        var r = dlg.getBoundingClientRect();
        if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) dlg.close();
        return;
      }
      var b = e.target.closest("button");
      if (!b) return;
      var act = b.getAttribute("data-act");
      if (act === "close") dlg.close();
      else if (act === "start") begin();
      else if (act === "pause") { if (screen === "play") pause(); else if (screen === "pause") resume(); }
      else if (act === "resume") resume();
      else if (act === "menu") show("start");
      else if (act === "save") saveScore();
      else if (act === "sound") setSound(!sound);
      else if (b.hasAttribute("data-mode")) setMode(b.getAttribute("data-mode"));
      else if (b.hasAttribute("data-letter")) {
        slotAt = +b.getAttribute("data-letter");
        stepLetter(+b.getAttribute("data-step"));
      } else if (b.hasAttribute("data-dir") && e.detail === 0) turn(b.getAttribute("data-dir"));  // keyboard on a pad key
    });
    // The pad answers on touch-down, not on release, so a turn is not late.
    $$(".snake-pad [data-dir]").forEach(function (b) {
      b.addEventListener("pointerdown", function (e) { e.preventDefault(); turn(b.getAttribute("data-dir")); });
    });
    // A swipe on the board.
    var sx = 0, sy = 0, down = false;
    board.addEventListener("pointerdown", function (e) {
      down = true; sx = e.clientX; sy = e.clientY;
      // A swipe that ends outside the board still counts (Kvalitet L2).
      try { board.setPointerCapture(e.pointerId); } catch (err) { /* an old browser: the swipe must end on the board */ }
    });
    board.addEventListener("pointerup", function (e) {
      if (!down) return;
      down = false;
      var dx = e.clientX - sx, dy = e.clientY - sy;
      if (Math.max(Math.abs(dx), Math.abs(dy)) < 20) return;
      turn(Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? "right" : "left") : (dy > 0 ? "down" : "up"));
    });
    board.addEventListener("pointercancel", function () { down = false; });
    $$(".snake-slot").forEach(function (c) {
      c.addEventListener("focus", function () { slotAt = +c.getAttribute("data-slot"); });
    });
    document.addEventListener("visibilitychange", function () { if (document.hidden && screen === "play") pause(); });
    window.addEventListener("resize", function () { if (dlg.open) { size(); draw(); } });
    setSound(sound);
    setMode(mode);
  }

  function open() {
    if (!dlg) build();
    if (dlg.open) return;
    back = document.activeElement;
    dlg.showModal();
    show("start");
    size();
    reset();
    draw();
  }

  function show(name) {
    screen = name;
    $$(".snake-screen").forEach(function (s) { s.hidden = s.getAttribute("data-screen") !== name; });
    var p = $('[data-act="pause"]');
    p.hidden = name !== "play" && name !== "pause";
    p.setAttribute("aria-pressed", String(name === "pause"));
    if (name === "start" || name === "over") listScores();
    var focus = { start: ".snake-screen[data-screen=start] .snake-go", pause: '[data-act="resume"]',
                  over: ".snake-screen[data-screen=over] .snake-go", initials: '.snake-slot[data-slot="0"]' }[name];
    if (focus) $(focus).focus();
    else dlg.focus();
  }

  // The cell size follows the room there is: the window's width, and on a phone also the height left for the board.
  function size() {
    var stage = $(".snake-stage");
    var w = stage.clientWidth || 320;
    var chrome = $(".snake-top").offsetHeight + $(".snake-pad").offsetHeight + 48;
    var h = (window.innerHeight || 600) - chrome;
    var byW = Math.floor((w - 8) / W), byH = Math.floor((h - 8) / (H + 2));
    cs = Math.max(10, Math.min(24, byW, Math.max(byH, 10)));
    dpr = window.devicePixelRatio || 1;
    var cw = W * cs + 8, ch = (H + 2) * cs + 8;
    board.style.width = cw + "px";
    board.style.height = ch + "px";
    board.width = Math.round(cw * dpr);
    board.height = Math.round(ch * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    var p = Math.max(3, Math.round(cs / 3)), sw = 5 * p + 4, sh = 7 * p + 4;
    $$(".snake-slot").forEach(function (c) {
      c.style.width = sw + "px"; c.style.height = sh + "px";
      c.width = Math.round(sw * dpr); c.height = Math.round(sh * dpr);
    });
  }

  // --- the game ----------------------------------------------------------------------------------------------------
  var DIRS = { up: [0, -1], down: [0, 1], left: [-1, 0], right: [1, 0] };
  var OPP = { up: "down", down: "up", left: "right", right: "left" };
  var snake, dir, queue, food, bonus, eaten, score, clock, acc, last, raf = 0;

  function level() { return 1 + Math.floor(eaten / PER_LEVEL); }
  // A device that asks for less motion keeps the start speed all game (Kvalitet L1; the start screen says so).
  var calm = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  function speed() { return calm && calm.matches ? START_SPEED : Math.min(MAX_SPEED, START_SPEED + level() - 1); }

  function reset() {
    var y = Math.floor(H / 2);
    snake = [{ x: 7, y: y }, { x: 6, y: y }, { x: 5, y: y }, { x: 4, y: y }];  // the head first
    dir = "right"; queue = []; bonus = null; food = null; eaten = 0; score = 0; clock = 0; acc = 0;
    food = freeCell();
  }

  function freeCell() {
    var free = [];
    for (var x = 0; x < W; x++) for (var y = 0; y < H; y++) {
      if (!onSnake(x, y, 0) && !(food && food.x === x && food.y === y) && !(bonus && bonus.x === x && bonus.y === y)) free.push({ x: x, y: y });
    }
    return free.length ? free[Math.floor(Math.random() * free.length)] : null;
  }
  function onSnake(x, y, skipTail) {
    for (var i = 0; i < snake.length - skipTail; i++) if (snake[i].x === x && snake[i].y === y) return true;
    return false;
  }

  function begin() {
    reset();
    newRow = -1;
    show("play");
    dlg.focus();
    run();
  }
  function run() { last = 0; cancelAnimationFrame(raf); raf = requestAnimationFrame(frame); }
  function stop() { cancelAnimationFrame(raf); raf = 0; }
  function pause() { stop(); show("pause"); draw(); }
  function resume() { show("play"); dlg.focus(); run(); }

  function turn(d) {
    if (screen !== "play" || !DIRS[d]) return;
    var lastDir = queue.length ? queue[queue.length - 1] : dir;
    if (d === lastDir || d === OPP[lastDir] || queue.length >= 2) return;
    queue.push(d);
  }

  function frame(t) {
    if (screen !== "play") return;
    var dt = last ? Math.min(t - last, 250) : 0;
    last = t;
    acc += dt;
    var interval = 1000 / speed();
    while (acc >= interval && screen === "play") {
      acc -= interval;
      clock += interval;
      tick();
      interval = 1000 / speed();
    }
    if (bonus && clock >= bonus.until) bonus = null;
    draw();
    if (screen === "play") raf = requestAnimationFrame(frame);
  }

  function tick() {
    if (queue.length) dir = queue.shift();
    var head = snake[0], v = DIRS[dir], x = head.x + v[0], y = head.y + v[1];
    if (mode === "wrap") { x = (x + W) % W; y = (y + H) % H; }
    else if (x < 0 || y < 0 || x >= W || y >= H) { die(); return; }
    var eats = food && food.x === x && food.y === y;
    if (onSnake(x, y, eats ? 0 : 1)) { die(); return; }
    snake.unshift({ x: x, y: y });
    if (eats) {
      score += level();
      eaten++;
      beep(880, 40);
      if (eaten % PER_LEVEL === 0) { bonus = null; var b = freeCell(); if (b) { b.until = clock + BONUS_MS; bonus = b; } }
      food = freeCell();
      if (!food) { die(); return; }  // the board is full
    } else {
      snake.pop();
    }
    if (bonus && bonus.x === x && bonus.y === y) {
      // More the sooner it is taken: up to ten times the level.
      score += level() * Math.max(1, Math.ceil((bonus.until - clock) / (BONUS_MS / 10)));
      bonus = null;
      beep(1320, 80);
    }
  }

  function die() {
    stop();
    beep(160, 300);
    draw();
    var list = scores[mode];
    var qualifies = score > 0 && (list.length < TOP || score > list[list.length - 1].s);
    $$("[data-score]").forEach(function (b) { b.textContent = String(score); });
    live.textContent = dlg.getAttribute("data-l-over") + ". " + dlg.getAttribute("data-l-score") + " " + score + ".";
    if (qualifies) { slotAt = 0; show("initials"); drawSlots(); }
    else show("over");
  }

  // --- the best scores ---------------------------------------------------------------------------------------------
  function loadScores() {
    var out = { walls: [], wrap: [] };
    try {
      var d = JSON.parse(get("localStorage", K_SCORES) || "{}");
      ["walls", "wrap"].forEach(function (m) {
        if (Array.isArray(d[m])) out[m] = d[m].filter(function (r) {
          return r && /^[A-Z]{3}$/.test(r.n) && typeof r.s === "number" && r.s > 0;
        }).slice(0, TOP);
      });
    } catch (e) { /* a broken entry starts a fresh list */ }
    return out;
  }

  function saveScore() {
    if (screen !== "initials") return;
    var list = scores[mode], at = list.length;
    for (var i = 0; i < list.length; i++) if (score > list[i].s) { at = i; break; }
    list.splice(at, 0, { n: initials, s: score });
    scores[mode] = list.slice(0, TOP);
    newRow = at;
    put("localStorage", K_SCORES, JSON.stringify(scores));
    put("localStorage", K_INIT, initials);
    show("over");
  }

  function listScores() {
    $$(".snake-scores").forEach(function (ol) {
      ol.textContent = "";
      var list = scores[mode];
      if (!list.length) {
        var e = document.createElement("li");
        e.className = "snake-empty";
        e.textContent = ol.getAttribute("data-l-none");
        ol.appendChild(e);
        return;
      }
      list.forEach(function (r, i) {
        var li = document.createElement("li");
        li.textContent = r.n + " " + pad4(r.s);
        if (i === newRow && screen === "over") li.className = "snake-new";
        ol.appendChild(li);
      });
    });
  }

  function setMode(m) {
    mode = m === "wrap" ? "wrap" : "walls";
    $$("[data-mode]").forEach(function (b) { b.setAttribute("aria-pressed", String(b.getAttribute("data-mode") === mode)); });
    newRow = -1;
    if (screen === "start") listScores();
    if (snake && screen === "start") draw();
  }

  // --- the initials ------------------------------------------------------------------------------------------------
  function setLetter(i, ch) {
    initials = initials.slice(0, i) + ch + initials.slice(i + 1);
    drawSlots();
  }
  function stepLetter(n) {
    var k = (LETTERS.indexOf(initials.charAt(slotAt)) + n + LETTERS.length) % LETTERS.length;
    setLetter(slotAt, LETTERS.charAt(k));
  }
  function drawSlots() {
    var label = dlg.getAttribute("data-l-letter");
    $$(".snake-slot").forEach(function (c) {
      var i = +c.getAttribute("data-slot"), ch = initials.charAt(i), g = c.getContext("2d");
      g.setTransform(dpr, 0, 0, dpr, 0, 0);
      var w = c.width / dpr, h = c.height / dpr, p = (w - 4) / 5;
      g.fillStyle = colors.bg;
      g.fillRect(0, 0, w, h);
      pixText(g, ch, 2, 2, p, colors.ink);
      c.setAttribute("aria-label", label.replace("{n}", String(i + 1)));
      c.setAttribute("aria-valuetext", ch);
    });
  }

  // --- keys --------------------------------------------------------------------------------------------------------
  var KEYDIR = { ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right",
                 w: "up", s: "down", a: "left", d: "right", W: "up", S: "down", A: "left", D: "right" };

  function onKey(e) {
    // The page's own keys (full screen, the lists) do not see a key pressed in the game. Escape still closes the
    // window: that is the dialog's own default action, which stopping the key here does not prevent.
    e.stopPropagation();
    var k = e.key;
    if (screen === "play") {
      if (KEYDIR[k]) { e.preventDefault(); turn(KEYDIR[k]); }
      else if (k === " " || k === "p" || k === "P") { e.preventDefault(); pause(); }
    } else if (screen === "pause") {
      if (k === " " || k === "p" || k === "P") { e.preventDefault(); resume(); }
    } else if (screen === "initials") {
      var onSlot = e.target.classList && e.target.classList.contains("snake-slot");
      if (k === "Enter" && !(e.target.closest && e.target.closest("button"))) { e.preventDefault(); saveScore(); }
      else if (!onSlot) return;
      else if (k === "ArrowUp") { e.preventDefault(); stepLetter(1); }
      else if (k === "ArrowDown") { e.preventDefault(); stepLetter(-1); }
      else if (k === "ArrowLeft" || k === "Backspace") { e.preventDefault(); moveSlot(-1); }
      else if (k === "ArrowRight") { e.preventDefault(); moveSlot(1); }
      else if (/^[a-zA-Z]$/.test(k) && !e.ctrlKey && !e.metaKey && !e.altKey) {
        e.preventDefault();
        setLetter(slotAt, k.toUpperCase());
        if (slotAt < 2) moveSlot(1); else $('[data-act="save"]').focus();
      }
    }
  }
  function moveSlot(n) {
    slotAt = Math.max(0, Math.min(2, slotAt + n));
    $('.snake-slot[data-slot="' + slotAt + '"]').focus();
  }

  // --- sound: short beeps made in the browser, off until it is turned on ---------------------------------------------
  function setSound(on) {
    sound = !!on;
    put("localStorage", K_SOUND, sound ? "on" : "off");
    if (dlg) $('[data-act="sound"]').setAttribute("aria-pressed", String(sound));
    if (sound && !audio) {
      try { audio = new (window.AudioContext || window.webkitAudioContext)(); } catch (e) { audio = null; }
    }
  }
  function beep(freq, ms) {
    if (!sound || !audio) return;
    try {
      if (audio.state === "suspended") audio.resume();
      var o = audio.createOscillator(), g = audio.createGain(), t = audio.currentTime;
      o.type = "square";
      o.frequency.value = freq;
      g.gain.setValueAtTime(0.04, t);
      g.gain.setValueAtTime(0, t + ms / 1000);
      o.connect(g); g.connect(audio.destination);
      o.start(t); o.stop(t + ms / 1000 + 0.02);
    } catch (e) { /* no sound */ }
  }

  // --- drawing -----------------------------------------------------------------------------------------------------
  function draw() {
    var cw = W * cs + 8, ch = (H + 2) * cs + 8, ox = 4, oy = 2 * cs + 4;
    var gap = Math.max(1, Math.round(cs / 8));
    ctx.fillStyle = colors.bg;
    ctx.fillRect(0, 0, cw, ch);
    // The score on the left and the bonus's seconds on the right, in the pixel font.
    var p = Math.max(1, Math.floor(cs / 7)), ty = Math.round((2 * cs - 7 * p) / 2);
    pixText(ctx, pad4(score), ox + 2, ty, p, colors.ink);
    if (bonus) {
      var left = String(Math.max(0, Math.ceil((bonus.until - clock) / 1000)));
      drawBonus(ox + W * cs - 6 * p * left.length - cs - 4, Math.round(cs / 2), cs);
      pixText(ctx, left, ox + W * cs - 6 * p * left.length, ty, p, colors.ink);
    }
    // The frame: solid where the walls kill, dotted where the snake goes through.
    ctx.fillStyle = colors.ink;
    var x0 = ox - 3, y0 = oy - 3, x1 = ox + W * cs + 1, y1 = oy + H * cs + 1;
    if (mode === "walls") {
      ctx.fillRect(x0, y0, x1 - x0 + 2, 2); ctx.fillRect(x0, y1, x1 - x0 + 2, 2);
      ctx.fillRect(x0, y0, 2, y1 - y0 + 2); ctx.fillRect(x1, y0, 2, y1 - y0 + 2);
    } else {
      for (var i = 0; i <= W; i++) { ctx.fillRect(ox + i * cs - 1, y0, 2, 2); ctx.fillRect(ox + i * cs - 1, y1, 2, 2); }
      for (var j = 0; j <= H; j++) { ctx.fillRect(x0, oy + j * cs - 1, 2, 2); ctx.fillRect(x1, oy + j * cs - 1, 2, 2); }
    }
    // The faint cells of an LCD.
    ctx.fillStyle = colors.dim;
    for (var cx = 0; cx < W; cx++) for (var cy = 0; cy < H; cy++) {
      ctx.fillRect(ox + cx * cs + gap, oy + cy * cs + gap, cs - 2 * gap, cs - 2 * gap);
    }
    if (!snake) return;
    if (food) drawFood(ox + food.x * cs, oy + food.y * cs, cs);
    if (bonus) drawBonus(ox + bonus.x * cs, oy + bonus.y * cs, cs);
    ctx.fillStyle = colors.ink;
    snake.forEach(function (c) { ctx.fillRect(ox + c.x * cs + gap / 2, oy + c.y * cs + gap / 2, cs - gap, cs - gap); });
    // An eye on the head, toward where it is going.
    var hd = snake[0], v = DIRS[dir], e = Math.max(2, Math.round(cs / 6));
    var ex = ox + hd.x * cs + cs / 2 - e / 2 + v[0] * cs / 4 + (v[1] ? cs / 6 : 0);
    var ey = oy + hd.y * cs + cs / 2 - e / 2 + v[1] * cs / 4 - (v[0] ? cs / 6 : 0);
    ctx.fillStyle = colors.bg;
    ctx.fillRect(Math.round(ex), Math.round(ey), e, e);
  }
  function drawFood(x, y, s) {
    var q = Math.max(2, Math.round(s / 4)), m = Math.round((s - q) / 2);
    ctx.fillStyle = colors.ink;
    ctx.fillRect(x + m, y + m - q, q, q); ctx.fillRect(x + m - q, y + m, q, q);
    ctx.fillRect(x + m + q, y + m, q, q); ctx.fillRect(x + m, y + m + q, q, q);
  }
  function drawBonus(x, y, s) {
    var t = Math.max(2, Math.round(s / 7)), g = Math.max(1, Math.round(s / 8));
    ctx.fillStyle = colors.ink;
    ctx.fillRect(x + g, y + g, s - 2 * g, t); ctx.fillRect(x + g, y + s - g - t, s - 2 * g, t);
    ctx.fillRect(x + g, y + g, t, s - 2 * g); ctx.fillRect(x + s - g - t, y + g, t, s - 2 * g);
    var c = Math.max(2, Math.round(s / 5));
    ctx.fillRect(x + (s - c) / 2, y + (s - c) / 2, c, c);
  }
})();
