/* Tile fit check: are the lines of every status tile whole, at every size, with a mouse and on touch?
   Run it in the browser on the status wall of the simulator (./scripts/start-sim.sh), for example by pasting this
   file into the console, then:  await tileFit.sweep()  -> {ok, failed, results}. Nothing is sent anywhere and
   nothing is stored; the page's rules, size and widths are restored afterwards. Light and dark: run it in each.

   - Touch: the app's CSP refuses an inserted <style>, so the rules inside @media (pointer: coarse) and
     (hover: none) are copied to the end of app.css's sheet with insertRule, and removed after.
   - Width: #racks gets a width from 1000 px down to 360 px, so each size reaches its narrowest tile
     (wall.js tileMin: S 128, M 210, L 250, XL 440).
   - A long material name ("PETG-CF Translucent") is put into the tiles for the measurement.
   - A tile fails when:
     footer    the bottom line (.t-foot) runs over;
     material  the material shows fewer than its first four characters (a long name may end in "…": 12em cap);
     nozzle    the nozzle runs past the line it stands in (.t-kit under the name, or the bottom line);
     overlap   the kit's line overlaps the state chip or the buttons;
     no kit    a size shows no nozzle or material on any tile (a layout change that hides the kit is not a pass). */
(function () {
  "use strict";
  var sleep = function (ms) { return new Promise(function (r) { setTimeout(r, ms); }); };
  var added = [];

  function sheet() {
    return Array.prototype.find.call(document.styleSheets, function (s) { return /app\.css/.test(s.href || ""); });
  }

  function touch(on) {
    var sh = sheet();
    while (added.length) sh.deleteRule(added.pop());
    if (!on) return 0;
    var txt = [];
    (function walk(rules) {
      Array.prototype.forEach.call(rules, function (r) {
        if (r instanceof CSSMediaRule) {
          if (/pointer:\s*coarse|hover:\s*none/.test(r.conditionText)) {
            Array.prototype.forEach.call(r.cssRules, function (x) { txt.push(x.cssText); });
          } else walk(r.cssRules);
        }
      });
    })(sh.cssRules);
    txt.forEach(function (t) { var i = sh.cssRules.length; try { sh.insertRule(t, i); added.push(i); } catch (e) { /* skip */ } });
    added.sort(function (a, b) { return a - b; });
    return added.length;
  }

  function longNames(name) {
    document.querySelectorAll("#racks .kit-mt").forEach(function (m) { m.textContent = name; });
  }

  function seen(el) { return !!(el && el.offsetParent && el.getClientRects().length); }

  function overlaps(a, b) {
    return a.left < b.right - 0.5 && b.left < a.right - 0.5 && a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5;
  }

  function measure() {
    var out = { tiles: 0, kits: 0, cut: 0, minFoot: Infinity, examples: [] };
    document.querySelectorAll("#racks .tile-wrap").forEach(function (w) {
      var f = w.querySelector(".t-foot");
      if (!seen(f)) return;
      out.tiles++;
      var why = [];
      if (f.scrollWidth > f.clientWidth + 1) why.push("footer");
      out.minFoot = Math.min(out.minFoot, f.clientWidth);
      // The kit wherever it stands: its own line under the name (.t-kit) or the bottom line
      var kit = w.querySelector(".kit"), line = kit && (kit.closest(".t-kit") || kit.closest(".t-foot"));
      if (seen(kit)) {
        out.kits++;
        var lr = line.getBoundingClientRect();
        // The material may end in "…", but its first four characters must show
        var mt = null;  // the first material the size shows (S/M and L/XL each hide one form)
        Array.prototype.some.call(kit.querySelectorAll(".kit-mt"), function (m) { if (seen(m)) { mt = m; return true; } return false; });
        if (seen(mt) && mt.firstChild) {
          var rg = document.createRange();
          rg.setStart(mt.firstChild, 0);
          rg.setEnd(mt.firstChild, Math.min(4, mt.firstChild.length));
          var need = Math.min(rg.getBoundingClientRect().width, mt.scrollWidth);
          if (mt.clientWidth + 1 < need || mt.getBoundingClientRect().left + 4 > lr.right) why.push("material");
        }
        var nz = kit.querySelector(".kit-noz");
        if (seen(nz) && nz.getBoundingClientRect().right > lr.right + 0.5) why.push("nozzle");
        var kr = kit.getBoundingClientRect();
        var others = Array.prototype.slice.call(w.querySelectorAll(".st-chip, .t-acts > *"));
        if (others.some(function (o) { return seen(o) && overlaps(kr, o.getBoundingClientRect()); })) why.push("overlap");
      }
      if (why.length) {
        out.cut++;
        if (out.examples.length < 3) out.examples.push({ tile: w.clientWidth, footer: f.clientWidth,
          buttons: w.querySelectorAll(".t-acts > *").length, cut: why.join("+"),
          text: ((line && line.innerText) || f.innerText).replace(/\s+/g, " ").trim() });
      }
    });
    return out;
  }

  async function sweep(opts) {
    opts = opts || {};
    var sizes = opts.sizes || ["S", "M", "L", "XL"];
    var widths = opts.widths || [1000, 900, 800, 700, 600, 500, 420, 360];
    var name = opts.material || "PETG-CF Translucent";
    var racks = document.querySelector("#racks");
    var sizeBtn = function (s) {
      return Array.prototype.find.call(document.querySelectorAll("button"), function (b) {
        return b.textContent.trim() === s && b.closest("[role=group], .seg");
      });
    };
    var before = document.body.dataset.size, results = [], ok = true;
    try {
      for (var i = 0; i < sizes.length; i++) {
        sizeBtn(sizes[i]).click(); await sleep(500);
        for (var t = 0; t < 2; t++) {
          touch(t === 1); await sleep(250);
          for (var j = 0; j < widths.length; j++) {
            racks.style.width = widths[j] + "px"; window.dispatchEvent(new Event("resize")); await sleep(450);
            longNames(name); await sleep(50);
            var m = measure(), noKit = m.tiles > 0 && m.kits === 0;
            if (m.cut || noKit) ok = false;
            results.push({ size: sizes[i], input: t ? "touch" : "mouse", width: widths[j], tiles: m.tiles, kits: m.kits,
                           cut: m.cut, noKit: noKit, minFoot: m.minFoot, examples: noKit ? [{ cut: "no kit found" }] : m.examples });
          }
        }
      }
    } finally {
      touch(false);
      racks.style.width = "";
      if (before && sizeBtn(before)) sizeBtn(before).click();
      window.dispatchEvent(new Event("resize"));
    }
    return { ok: ok, failed: results.filter(function (r) { return r.cut || r.noKit; }), results: results };
  }

  window.tileFit = { sweep: sweep, measure: measure, touch: touch };
})();
