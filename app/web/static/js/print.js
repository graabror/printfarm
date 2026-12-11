// The print dialog (docs/features/queue-and-start.md). Opened by buttons with data-print-files="1,2"
// (alternatives) and possibly data-print-printer="<id>" (the printer is chosen in advance). Sends to
// /api/requests; the warning about printers that are not ready is shown in the dialog, and "Send anyway"
// sends with the key for the warning that was shown.
(function () {
  "use strict";
  var dlg = document.getElementById("printDlg");
  var L = function (k, p) {
    var s = dlg.getAttribute("data-l-" + k) || k;
    Object.keys(p || {}).forEach(function (n) { s = s.split("{" + n + "}").join(String(p[n])); });
    return s;
  };
  if (!dlg) return;
  // For text and for attribute values alike, so also the quotes (a printer named 'Rack "A"' stays inside title="…").
  function esc(v) { return String(v == null ? "" : v).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  var data = null, mode = "printers", showAll = false, picked = {}, confirmStep = null, confirmKey = null, anyCount = 1;
  // Multi-filament (docs/features/multi-filament.md): slots the operator has chosen, printer → {filament: slot}
  var chosen = {};
  // Record a timelapse of this send (Bambu). Off each time the dialog opens.
  var timelapse = false;
  // Quality record (qualify this file). Off each time the dialog opens, shown only when the feature is on.
  var record = false;
  // Counter for each time the dialog is opened: answers that arrive after the dialog has been opened again
  // are ignored (ChatGPT review 2026-12-01, item 5).
  var openSeq = 0;
  var body = dlg.querySelector(".print-body"), send = dlg.querySelector("[data-print-send]"),
      anyway = dlg.querySelector("[data-print-anyway]"), err = dlg.querySelector(".print-err");
  // Both buttons are disabled while a send is in progress, so a double click does not give two sends
  function lock(on) { send.disabled = on; anyway.disabled = on; }

  function statusChip(p) {
    var cls = { ready: "ok", warn: "warn", busy: "busy", blocked: "bad", offline: "off", other: "off" }[p.status];
    var label = p.status === "ready" ? L("ready") : p.status === "offline" ? L("offline") : p.state;
    return '<span class="chip ' + cls + '">' + esc(label) + "</span>";
  }
  // The card under the printer's name: model, nozzle and the material in the printer, always; the rack is the
  // heading the card stands under, and the address is not shown (operator 2026-12-09, item 16).
  function sub(p) {
    var parts = [p.model];
    if (p.nozzle) parts.push(window.pfDec(p.nozzle) + " mm");
    if (p.material) parts.push(p.material);
    return parts.map(esc).join(" · ");
  }
  function selectable(p) { return p.status === "ready" || p.status === "warn"; }
  function printerCard(p) {
    var can = selectable(p), on = !!picked[p.id] && can;
    var extra = p.status === "warn" ? '<span class="pc-note">' + esc(p.warnings.join(" ")) + "</span>" :
      (p.reason && p.status !== "busy" ? '<span class="pc-note">' + esc(p.reason) + "</span>" : "");
    if (p.slice) extra = '<span class="pc-note">' + esc(p.slice) + "</span>" + extra;
    var alt = data.files.length > 1 && p.file ? '<span class="pc-note">' + esc(L("gets", { file: p.file })) + "</span>" : "";
    return '<label class="print-card' + (on ? " on" : "") + (can ? "" : " off") + '">' +
      '<span class="pc-icon" aria-hidden="true"><svg class="ico" aria-hidden="true" viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9V3h12v6M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2M6 14h12v7H6z"/></svg></span>' +
      '<span class="pc-text"><b>' + esc(p.name) + "</b><span class=\"muted\">" + sub(p) + "</span>" + alt + extra + "</span>" +
      statusChip(p) +
      '<input type="checkbox" data-pid="' + esc(p.id) + '"' + (on ? " checked" : "") + (can ? "" : " disabled") +
      ' aria-label="' + esc(p.name) + '"></label>';
  }
  // The printers under a heading per rack, in the wall's order of racks. The heading has one box that ticks
  // every printer in the rack that can take the job now (operator 2026-12-07). With no racks at all the list
  // is as before.
  function groupsOf(list) {
    var by = {}, keys = [];
    list.forEach(function (p) {
      var k = p.rack_id || "";
      if (!by[k]) { by[k] = { id: k, name: p.rack, list: [] }; keys.push(k); }
      by[k].list.push(p);
    });
    var order = data.rack_order || [];
    keys.sort(function (a, b) {
      var ia = a ? order.indexOf(a) : 1e6, ib = b ? order.indexOf(b) : 1e6;
      return (ia < 0 ? 1e5 : ia) - (ib < 0 ? 1e5 : ib);
    });
    return keys.map(function (k) { return by[k]; });
  }
  // Rows of racks (optional, Settings › Features): the row a rack stands in, and one box per row above its
  // racks that ticks every printer in the row that can take the job now.
  function rowOfRack(rid) {
    return (data.rows || []).filter(function (w) { return w.racks.indexOf(rid) >= 0; })[0] || null;
  }
  function rowTitle(w) { return /^[0-9A-Za-z][0-9A-Za-z-]{0,5}$/.test(w.name) ? L("row") + " " + w.name : w.name; }
  function rowBox(w, list) {
    var inRow = list.filter(function (p) { return w.racks.indexOf(p.rack_id) >= 0; });
    var can = inRow.filter(selectable), on = can.filter(function (p) { return picked[p.id]; }).length;
    return '<label class="print-rack print-row"><input type="checkbox" data-row-all="' + esc(w.id) + '"' + (can.length && on === can.length ? " checked" : "") +
      (can.length ? "" : " disabled") + (on && on < can.length ? ' data-some="1"' : "") +
      ' aria-label="' + esc(L("row_all", { row: rowTitle(w) })) + '"><b>' + esc(rowTitle(w)) + '</b><span class="muted">' +
      esc(L("rack_can", { n: can.length, m: inRow.length })) + "</span></label>";
  }
  function rackGroups(list) {
    var gs = groupsOf(list);
    if (gs.length < 2 && !(gs[0] && gs[0].id)) return list.map(printerCard).join("");
    var lastRow = null;
    return gs.map(function (g) {
      var can = g.list.filter(selectable), on = can.filter(function (p) { return picked[p.id]; }).length;
      var title = g.id ? L("rack") + " " + g.name : L("no_rack");
      var w = g.id ? rowOfRack(g.id) : null, head = "";
      if (w && w.id !== lastRow) head = rowBox(w, list);
      lastRow = w ? w.id : null;
      return head + '<label class="print-rack"><input type="checkbox" data-rack-all="' + esc(g.id) + '"' + (can.length && on === can.length ? " checked" : "") +
        (can.length ? "" : " disabled") + (on && on < can.length ? ' data-some="1"' : "") +
        ' aria-label="' + esc(L("rack_all", { rack: title })) + '"><b>' + esc(title) + '</b><span class="muted">' +
        esc(L("rack_can", { n: can.length, m: g.list.length })) + "</span></label>" + g.list.map(printerCard).join("");
    }).join("");
  }
  function dot(color) {
    return '<svg class="sw" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">' +
      (color ? '<circle cx="10" cy="10" r="8.6" stroke-opacity="0.3" data-fill="' + esc(color) + '"/>'
             : '<circle cx="10" cy="10" r="8.6" stroke-opacity="0.45" stroke-dasharray="3 2.4"/>') + "</svg>";
  }
  // The colour is set as an attribute after the HTML has been inserted (CSP does not allow inline style)
  function paint(root) {
    Array.prototype.forEach.call(root.querySelectorAll("[data-fill]"), function (c) { c.setAttribute("fill", c.getAttribute("data-fill")); });
  }
  function slotTable(p) {
    var mine = chosen[p.id] || {};
    var taken = {};
    p.slots.forEach(function (r) { var s = mine[r.filament] || r.source; if (s) taken[s] = r.filament; });
    var rows = p.slots.map(function (r) {
      var cur = mine[r.filament] || r.source || "";
      var tray = p.trays.filter(function (t) { return t.source === cur; })[0];
      // Two extruders: only the feeders on the side the file prints this filament with
      var fits = p.trays.filter(function (t) { return !r.side || !t.side || t.side === r.side; });
      var opts = '<option value="">' + esc(L("slot_pick")) + "</option>" + fits.map(function (t) {
        var busy = taken[t.source] && taken[t.source] !== r.filament;
        return '<option value="' + esc(t.source) + '"' + (t.source === cur ? " selected" : "") + (busy ? " disabled" : "") + ">" +
          esc(t.label + " · " + (t.type || L("unknown"))) + "</option>";
      }).join("");
      var why = mine[r.filament] ? "" : (r.match === "exact" ? "" : r.why);
      if (mine[r.filament] && tray && (tray.type || "").toUpperCase() !== r.type) why = r.type + " ≠ " + tray.type;
      return "<tr><td>" + dot(r.color) + " " + esc(L("slot_file", { n: r.filament, material: r.type })) +
        (r.used_g != null ? ' <span class="muted">' + esc(window.pfDec(Math.round(r.used_g * 10) / 10) + " g") + "</span>" : "") + "</td>" +
        "<td>→</td><td>" + dot(tray ? tray.color : null) + ' <select data-slot-pid="' + esc(p.id) + '" data-slot-fil="' + esc(r.filament) +
        '" aria-label="' + esc(p.name + ": " + L("slot_file", { n: r.filament, material: r.type })) + '">' + opts + "</select>" +
        (why ? ' <span class="pc-note">' + esc(why) + "</span>" : "") + "</td></tr>";
    }).join("");
    return '<div class="print-slots"><p><b>' + esc(p.name) + "</b></p><table aria-label=\"" + esc(p.name + ": " + L("slots_title")) + "\">" + rows + "</table></div>";
  }
  function render() {
    if (!data) return;
    err.textContent = "";
    var f = data.files, html = '<p class="muted print-lbl">' + esc(L("job")) + "</p>";
    html += '<ul class="print-files">' + f.map(function (x) {
      return "<li>" + (x.thumb ? '<img src="' + esc(x.thumb) + '" alt="">' : "") + "<span><b>" + esc(x.name) + "</b>" +
        '<span class="muted">' + esc([x.model, x.nozzle ? window.pfDec(x.nozzle) + " mm" : "", x.materials.join(", "), x.time].filter(Boolean).join(" · ")) +
        "</span></span></li>";
    }).join("") + "</ul>";
    if (f.length > 1) html += '<p class="note">' + esc(L("alternatives", { n: f.length })) + "</p>";
    var model = data.models.length === 1 ? data.models[0] : "";
    html += '<div class="seg print-mode" role="group" aria-label="' + esc(L("pick")) + '">' +
      '<button type="button" data-mode="printers" aria-pressed="' + (mode === "printers") + '">' + esc(L("specific")) + "</button>" +
      '<button type="button" data-mode="any" aria-pressed="' + (mode === "any") + '">' + esc(model ? L("any_model", { model: model }) : L("any")) + "</button></div>";
    if (mode === "printers") {
      var fit = data.printers.filter(function (p) { return p.status !== "other"; });
      var other = data.printers.filter(function (p) { return p.status === "other"; });
      html += '<div class="print-row"><span class="muted">' + esc(L("pick")) + "</span>" +
        '<button type="button" class="btn link" data-all>' + esc(L("select_all")) + "</button></div>";
      html += '<div class="print-cards">' + rackGroups(showAll ? fit.concat(other) : fit) + "</div>";
      if (data.timelapse)
        html += '<label class="print-opt"><input type="checkbox" data-timelapse' + (timelapse ? " checked" : "") + "> " + esc(L("timelapse")) + "</label>";
      var withSlots = data.printers.filter(function (p) { return picked[p.id] && selectable(p) && p.slots && p.slots.length; });
      if (withSlots.length)
        html += '<section class="print-slots-sec"><p class="muted print-lbl">' + esc(L("slots_title")) + "</p>" +
          '<p class="note">' + esc(L("slots_help")) + "</p>" + withSlots.map(slotTable).join("") + "</section>";
      if (!fit.length) html += '<p class="empty">' + esc(L("none_fit")) + "</p>";
      if (other.length && !showAll)
        html += '<p class="note">' + esc(L("hidden", { n: other.length })) + ' <button type="button" class="btn link" data-show-all>' + esc(L("show_all")) + "</button></p>";
    } else {
      html += '<label>' + esc(L("model")) + ' <select data-any-model>' + data.models.map(function (m) {
        return '<option value="' + esc(m) + '">' + esc(m) + "</option>"; }).join("") + "</select></label>";
      html += '<label>' + esc(L("rack")) + ' <select data-any-rack><option value="">' + esc(L("any_rack")) + "</option>" +
        (data.rows || []).map(function (w) { return '<option value="row:' + esc(w.id) + '">' + esc(rowTitle(w)) + "</option>"; }).join("") +
        data.racks.map(function (r) { return '<option value="' + esc(r.id) + '">' + esc(r.name) + "</option>"; }).join("") + "</select></label>";
      html += '<p class="note">' + esc(L("any_help")) + "</p>";
      // Quantity (feedback #32): sent now to that many free printers, one part each; at most the printers that fit
      html += '<label class="print-count">' + esc(L("count")) + ' <input type="number" inputmode="numeric" data-any-count min="1" max="' +
        anyMax(true) + '" value="' + (anyCount = Math.min(anyCount, anyMax(true))) + '"></label><p class="note">' + esc(L("count_help")) + "</p>";
    }
    var mats = f[0].materials.length ? f[0].materials : [""];
    // The material choice applies to files with one filament. With several filaments the slot choice does the
    // same job
    if (!((f[0].filaments || []).length > 1)) html += '<details class="print-opts"><summary>' + esc(L("material_title")) + "</summary>" +
      '<p class="note">' + esc(L("material_help")) + "</p>" +
      '<label class="print-mat"><span>' + esc(mats.join(", ") || L("unknown")) + ' →</span><select data-material>' +
      '<option value="">' + esc(L("material_original")) + "</option>" +
      data.materials.map(function (m) { return '<option value="' + esc(m) + '">' + esc(m) + "</option>"; }).join("") +
      "</select></label></details>";
    // Quality record (qualify this file): only when the feature is on
    if (data.record) {
      html += '<div class="print-record"><label class="print-opt"><input type="checkbox" data-record' + (record ? " checked" : "") + "> " +
        esc(data.record.label) + "</label>" + (data.record.lines || []).map(function (l) {
          return '<p class="note">' + esc(l.text) + (l.href ? ' <a href="' + esc(l.href) + '" target="_blank" rel="noopener">' + esc(data.record.report) + "</a>" : "") + "</p>";
        }).join("") + "</div>";
    }
    body.innerHTML = html;
    paint(body);
    // Some of the rack ticked: the box shows a dash (a property, not an attribute)
    Array.prototype.forEach.call(body.querySelectorAll("[data-some]"), function (c) { c.indeterminate = true; });
    count();
  }
  // The racks chosen under "Any free printer": one rack, every rack in a row, or all
  function anyRacks() {
    var r = (body.querySelector("[data-any-rack]") || {}).value;
    if (r && r.indexOf("row:") === 0) {
      var row = (data.rows || []).filter(function (w) { return "row:" + w.id === r; })[0];
      return row ? row.racks.slice() : [];
    }
    return r ? [r] : [];
  }
  // The highest quantity: the printers in the choice that fit the file, free or not (the server says how many went)
  function anyMax(fresh) {
    // fresh: while render() builds the HTML, the choices are at their first values (the first model, all racks)
    var m = (fresh ? "" : (body.querySelector("[data-any-model]") || {}).value) || data.models[0] || "", rs = fresh ? [] : anyRacks();
    var n = data.printers.filter(function (p) {
      return p.status !== "other" && (!m || p.model === m) && (!rs.length || rs.indexOf(p.rack_id) >= 0);
    }).length;
    return Math.max(1, Math.min(n, data.max_count || 99));  // and never above what the server takes
  }
  function count() {
    var n = mode === "any" ? anyCount : Object.keys(picked).filter(function (k) { return picked[k]; }).length;
    send.textContent = mode === "any" ? (n > 1 ? L("send_count", { n: n }) : L("send")) : L("send_n", { n: n });
    send.disabled = mode !== "any" && !n;
  }
  function open(ids, printer) {
    data = null; picked = {}; chosen = {}; timelapse = false; record = false; showAll = false; mode = "printers"; confirmStep = null; confirmKey = null; anyCount = 1;
    var seq = ++openSeq;
    err.textContent = "";
    lock(false);  // a send from an earlier opened dialog may have left the buttons disabled
    if (printer) picked[printer] = true;
    body.innerHTML = '<p class="muted">' + esc(L("loading")) + "</p>";
    dlg.querySelector(".print-confirm").hidden = true;
    body.hidden = false;
    send.hidden = false;
    if (dlg.showModal) dlg.showModal(); else dlg.setAttribute("open", "");
    fetch("/api/print-options?files=" + encodeURIComponent(ids),
      { headers: { Accept: "application/json" }, cache: "no-store" })
      .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
      .then(function (d) {
        if (seq !== openSeq) return;
        data = d;
        var only = d.printers.filter(selectable);
        if (only.length === 1 && !printer) picked[only[0].id] = true;
        render();
      })
      .catch(function () { if (seq === openSeq) body.innerHTML = '<p class="error">' + esc(L("failed")) + "</p>"; });
  }
  function payload() {
    var b = { file_ids: data.files.map(function (x) { return x.id; }),
              material: (body.querySelector("[data-material]") || {}).value || "" };
    if (record && data.record) b.record = true;
    if (mode === "any") {
      b.mode = "any";
      b.model = (body.querySelector("[data-any-model]") || {}).value || "";
      b.racks = anyRacks();  // a row is sent as every rack in it
      b.count = anyCount;
    } else {
      b.printers = Object.keys(picked).filter(function (k) { return picked[k]; });
      if (timelapse) b.timelapse = true;
      var sl = {};
      b.printers.forEach(function (pid) { if (chosen[pid] && Object.keys(chosen[pid]).length) sl[pid] = chosen[pid]; });
      if (Object.keys(sl).length) b.slots = sl;
    }
    return b;
  }
  function submit(confirm) {
    var b = confirmStep && confirm ? confirmStep : payload();
    // "Send anyway" applies to the warning that was shown: the server says no if anything has changed since.
    b.confirm = confirm ? confirmKey : false;
    var seq = openSeq;
    lock(true); err.textContent = "";
    fetch("/api/requests", { method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": data.csrf },
                             body: JSON.stringify(b) })
      .then(function (r) {
        // Rejected before the app answered with JSON (403 from the origin check, 401, 5xx): say what happened
        return r.json().catch(function () {
          var k = r.status === 401 ? "login" : (r.status === 403 || r.status === 400) ? "refused" : "no_answer";
          return { ok: false, message: L(k, { code: r.status }) };
        }).then(function (j) { return { status: r.status, j: j }; });
      })
      .then(function (res) {
        var current = seq === openSeq;  // the dialog has not been opened again since the send started
        if (res.j.ok) {
          // Sent: always say so, also when the dialog has been opened again, so nobody sends the same file
          // twice
          if (current) { lock(false); dlg.close(); }
          // Fewer than the quantity: the server's note says how many went and why the others did not
          if (window.pfToast) window.pfToast(res.j.note || L("sent", { n: res.j.requests.length }));
          if (window.pfActivityNow) window.pfActivityNow();  // follow the send closely (polling 2026-12-01)
          return;
        }
        if (!current) return;
        lock(false);
        if (res.j.confirm) {
          confirmStep = b; confirmKey = res.j.confirm_key;
          if (res.j.changed) err.textContent = L("changed");
          var box = dlg.querySelector(".print-confirm"), names = {};
          data.printers.forEach(function (p) { names[p.id] = p.name; });
          box.querySelector("ul").innerHTML = Object.keys(res.j.warnings || {}).map(function (pid) {
            return "<li><b>" + esc(names[pid] || pid) + "</b>: " + esc(res.j.warnings[pid].join(" ")) + "</li>";
          }).join("") + Object.keys(res.j.blocked || {}).map(function (n) {
            return "<li><b>" + esc(n) + "</b>: " + esc(res.j.blocked[n]) + "</li>";
          }).join("");
          box.hidden = false; body.hidden = true; send.hidden = true;
          return;
        }
        err.textContent = res.j.message || L("failed");
      })
      .catch(function () {
        if (seq !== openSeq) return;
        lock(false); err.textContent = L("no_answer", { code: 0 });
      });
  }
  document.addEventListener("click", function (e) {
    var o = e.target.closest && e.target.closest("[data-print-files]");
    if (o) { e.preventDefault(); open(o.getAttribute("data-print-files"), o.getAttribute("data-print-printer")); }
  });
  dlg.addEventListener("click", function (e) {
    var t = e.target;
    if (t.closest("[data-print-close]")) { dlg.close(); return; }
    var m = t.closest("[data-mode]");
    if (m) { mode = m.getAttribute("data-mode"); render(); return; }
    if (t.closest("[data-all]")) {
      data.printers.forEach(function (p) { if (selectable(p) && (showAll || p.status !== "other")) picked[p.id] = true; });
      render(); return;
    }
    if (t.closest("[data-show-all]")) { showAll = true; render(); return; }
    if (t.closest("[data-print-send]")) { submit(false); return; }
    if (t.closest("[data-print-anyway]")) { submit(true); return; }
    if (t.closest("[data-print-back]")) {
      confirmStep = null; dlg.querySelector(".print-confirm").hidden = true; body.hidden = false; send.hidden = false; return;
    }
  });
  // Quantity: kept between 1 and the printers that fit; a new model or rack can lower the highest
  function syncCount() {
    var c = body.querySelector("[data-any-count]");
    if (!c) return;
    var max = anyMax(), v = parseInt(c.value, 10);
    anyCount = Math.min(max, Math.max(1, isNaN(v) ? 1 : v));
    c.max = String(max);
    if (String(anyCount) !== c.value && c !== document.activeElement) c.value = String(anyCount);
    count();
  }
  dlg.addEventListener("input", function (e) { if (e.target.closest("[data-any-count]")) syncCount(); });
  dlg.addEventListener("change", function (e) {
    if (e.target.closest("[data-any-count], [data-any-model], [data-any-rack]")) {
      var c0 = body.querySelector("[data-any-count]");
      syncCount();
      if (c0) c0.value = String(anyCount);
      return;
    }
    var rc = e.target.closest("input[data-record]");
    if (rc) { record = rc.checked; return; }
    var tl = e.target.closest("input[data-timelapse]");
    if (tl) { timelapse = tl.checked; return; }
    var wa = e.target.closest("input[data-row-all]");
    if (wa) {
      var row = (data.rows || []).filter(function (w) { return w.id === wa.getAttribute("data-row-all"); })[0];
      data.printers.forEach(function (p) {
        if (row && row.racks.indexOf(p.rack_id) >= 0 && selectable(p) && (showAll || p.status !== "other")) picked[p.id] = wa.checked;
      });
      render(); return;
    }
    var ra = e.target.closest("input[data-rack-all]");
    if (ra) {
      var rid = ra.getAttribute("data-rack-all");
      data.printers.forEach(function (p) {
        if ((p.rack_id || "") === rid && selectable(p) && (showAll || p.status !== "other")) picked[p.id] = ra.checked;
      });
      render(); return;
    }
    var c = e.target.closest("input[data-pid]");
    if (c) { picked[c.getAttribute("data-pid")] = c.checked; render(); return; }
    var sel = e.target.closest("select[data-slot-pid]");
    if (sel) {
      var pid = sel.getAttribute("data-slot-pid"), fil = sel.getAttribute("data-slot-fil");
      var p = data.printers.filter(function (x) { return x.id === pid; })[0];
      var auto = p && p.slots.filter(function (r) { return String(r.filament) === fil; })[0];
      chosen[pid] = chosen[pid] || {};
      // The same slot as the suggestion does not count as chosen by hand
      if (auto && auto.source === sel.value) delete chosen[pid][fil]; else chosen[pid][fil] = sel.value;
      render();
    }
  });

})();
