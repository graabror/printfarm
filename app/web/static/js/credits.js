// The "created by" screen on Settings › About: a small tune made in the browser (Web Audio, square waves).
// Nothing is downloaded, and the music plays only after a press. The portrait is text in the page itself.
(function () {
  'use strict';
  var root = document.getElementById('credits');
  if (!root) return;
  var playBtn = document.getElementById('creditsPlay');
  var bars = document.getElementById('creditsBars');

  // The scrolling line goes round without a gap: a second copy follows the first.
  var still = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var line = root.querySelector('.credits-scroll p');
  if (line && !still) {
    // Each letter rides a wave and has its own colour.
    var chars = line.textContent.split('');
    line.textContent = '';
    chars.forEach(function (ch, i) {
      var s = document.createElement('span');
      s.textContent = ch;
      s.style.setProperty('--i', i);
      s.style.animationDelay = (-i * 0.07) + 's';
      line.appendChild(s);
    });
  }
  if (line && !still) {
    line.parentNode.appendChild(line.cloneNode(true));
  }

  // --- the tune -------------------------------------------------------------------------------
  // Sixteenth notes at 125 beats a minute. Four bars of four chords, an arpeggio on top, a bass and a
  // lead line, with noise for the drum. Written for this page.
  var STEP = 60 / 125 / 4;
  var CHORDS = [[57, 60, 64], [53, 57, 60], [48, 52, 55], [55, 59, 62]];  // Am F C G
  var LEAD = [76, 0, 72, 0, 69, 0, 72, 76, 0, 77, 0, 76, 72, 0, 69, 0,
              77, 0, 72, 0, 69, 0, 65, 69, 0, 72, 0, 77, 76, 0, 72, 0,
              79, 0, 76, 0, 72, 0, 67, 72, 0, 76, 0, 79, 84, 0, 79, 0,
              83, 0, 79, 0, 74, 0, 71, 74, 0, 79, 0, 83, 86, 0, 83, 79];
  var ctx = null, master = null, analyser = null, timer = null, nextTime = 0, step = 0, noise = null, raf = 0;

  function hz(note) { return 440 * Math.pow(2, (note - 69) / 12); }
  function tone(type, note, at, len, vol) {
    var o = ctx.createOscillator(), g = ctx.createGain();
    o.type = type; o.frequency.value = hz(note);
    g.gain.setValueAtTime(vol, at);
    g.gain.exponentialRampToValueAtTime(0.0008, at + len);
    o.connect(g); g.connect(master);
    o.start(at); o.stop(at + len + 0.02);
  }
  function hit(at, len, vol) {
    var s = ctx.createBufferSource(), g = ctx.createGain();
    s.buffer = noise;
    g.gain.setValueAtTime(vol, at);
    g.gain.exponentialRampToValueAtTime(0.0008, at + len);
    s.connect(g); g.connect(master);
    s.start(at); s.stop(at + len + 0.02);
  }
  function schedule() {
    while (nextTime < ctx.currentTime + 0.25) {
      var bar = Math.floor(step / 16) % 4, pos = step % 16, chord = CHORDS[bar];
      tone('square', chord[step % 3] + 12, nextTime, STEP * 0.9, 0.05);            // arpeggio
      if (pos % 4 === 0 || pos === 6 || pos === 14) tone('triangle', chord[0] - 12, nextTime, STEP * 1.8, 0.22);
      var lead = LEAD[step % 64];
      if (lead) tone('square', lead, nextTime, STEP * 1.6, 0.07);
      if (pos % 8 === 4) hit(nextTime, 0.09, 0.12);                               // snare
      else if (pos % 2 === 0) hit(nextTime, 0.02, 0.04);                          // hat
      nextTime += STEP;
      step++;
    }
  }
  // With no music the bars rest at one step, so the field is never an empty hole.
  function paint(data) {
    var g = bars.getContext('2d'), n = 24;
    g.clearRect(0, 0, bars.width, bars.height);
    var style = getComputedStyle(root);
    for (var i = 0; i < n; i++) {
      var v = data ? data[Math.floor(i * data.length * 0.6 / n)] / 255 : 0, h = Math.max(4, Math.round(v * bars.height / 4) * 4);
      g.fillStyle = style.getPropertyValue(i % 2 ? '--c-fg' : '--c-ice');
      g.fillRect(i * 10, bars.height - h, 8, h);
    }
  }
  function draw() {
    var data = new Uint8Array(analyser.frequencyBinCount);
    analyser.getByteFrequencyData(data);
    paint(data);
    raf = requestAnimationFrame(draw);
  }
  if (bars) paint(null);
  function stop() {
    if (timer) clearInterval(timer);
    timer = null;
    cancelAnimationFrame(raf);
    if (ctx) { ctx.close(); ctx = null; }
    if (bars) paint(null);
    playBtn.textContent = playBtn.dataset.play;
    playBtn.setAttribute('aria-pressed', 'false');
  }
  function play() {
    var AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return;
    ctx = new AC();
    master = ctx.createGain();
    master.gain.value = 0.5;
    analyser = ctx.createAnalyser();
    analyser.fftSize = 128;
    master.connect(analyser);
    analyser.connect(ctx.destination);
    noise = ctx.createBuffer(1, ctx.sampleRate * 0.2, ctx.sampleRate);
    var ch = noise.getChannelData(0);
    for (var i = 0; i < ch.length; i++) ch[i] = Math.random() * 2 - 1;
    step = 0;
    nextTime = ctx.currentTime + 0.05;
    schedule();
    timer = setInterval(schedule, 60);
    if (bars && !(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches)) draw();
    playBtn.textContent = playBtn.dataset.stop;
    playBtn.setAttribute('aria-pressed', 'true');
  }
  if (playBtn) {
    playBtn.addEventListener('click', function () { if (ctx) stop(); else play(); });
    document.addEventListener('visibilitychange', function () { if (document.hidden && ctx) stop(); });
    window.addEventListener('pagehide', function () { if (ctx) stop(); });
  }
})();
