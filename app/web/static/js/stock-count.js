// Counting mode (docs/features/stock.md, "Counting"). What has been typed is kept in this tab (sessionStorage)
// until it is saved, so a label scanned with the phone's camera (which opens the item's page) loses nothing. The
// scan field takes what a hand scanner types (the label's address) or the short code "S123", and jumps to the row.
(function () {
  "use strict";
  var KEY = "pfStockCount";
  function load() { try { return JSON.parse(window.sessionStorage.getItem(KEY) || "null"); } catch (e) { return null; } }
  function store(v) { try { if (v) window.sessionStorage.setItem(KEY, JSON.stringify(v)); else window.sessionStorage.removeItem(KEY); } catch (e) { /* private window */ } }

  var form = document.getElementById("countForm");
  if (form) {
    var draft = load();
    var here = form.getAttribute("data-draft") || "";
    var inputs = form.querySelectorAll("input.count-in");
    if (draft && draft.q === here) {
      inputs.forEach(function (i) { if (draft.v[i.name] !== undefined) i.value = draft.v[i.name]; });
    } else {
      draft = { q: here, v: {} };
    }
    form.addEventListener("input", function (e) {
      if (!e.target.classList.contains("count-in")) return;
      draft.v[e.target.name] = e.target.value;
      store(draft);
    });
    var scanBox = form.querySelector(".count-scan");
    var scan = document.getElementById("countScan");
    var msg = document.getElementById("countScanMsg");
    if (scanBox && scan) {
      scanBox.hidden = false;
      scan.addEventListener("keydown", function (e) {
        if (e.key !== "Enter") return;
        e.preventDefault();
        var v = scan.value.trim();
        var m = v.match(/\/stock\/i\/(\d+)/) || v.match(/^s?(\d+)$/i);
        var target = m && form.querySelector("input.count-in[data-item='" + m[1] + "']");
        if (!target) { msg.textContent = msg.getAttribute("data-miss"); return; }
        msg.textContent = "";
        scan.value = "";
        target.closest("tr").scrollIntoView({ block: "center" });
        target.focus();
        target.select();
      });
    }
  }
  // After saving, the draft is done with.
  var saved = document.getElementById("countSave");
  if (saved) saved.addEventListener("submit", function () { store(null); });
  // On an item's page during a count: a way back to the list.
  var back = document.getElementById("countBack");
  var d = load();
  if (back && d && d.q) {
    back.querySelector("a").href = "/stock/count?" + d.q;
    back.hidden = false;
  }
})();
