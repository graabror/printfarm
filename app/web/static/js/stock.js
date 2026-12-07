// Stock (docs/features/stock.md, L1): filters that apply at once, the forms for adding and editing, colour
// choice and "now 2 → 6" when the same filament exists already.
(function () {
  "use strict";
  var facets = document.getElementById("facetForm");
  if (facets) {
    var btn = facets.querySelector("[data-autofilter-btn]");
    if (btn) btn.hidden = true;  // with scripts the filter applies at once
    facets.addEventListener("change", function () { facets.submit(); });
  }
  var fbtn = document.querySelector(".stock-filter-btn");
  var aside = document.getElementById("stockFacets");
  if (fbtn && aside) fbtn.addEventListener("click", function () {
    var open = !aside.classList.contains("open");
    aside.classList.toggle("open", open);
    fbtn.setAttribute("aria-expanded", open ? "true" : "false");
  });

  // --- colour and spool in a form ---------------------------------------------------------------
  function wire(form) {
    if (!form) return;
    if (form.querySelector("[name=kind][value=part]")) return wirePart(form);
    var hex = form.querySelector("input[name=color_hex]");
    var name = form.querySelector("input[name=color_name]");
    var unknown = form.querySelector("input[name=color_unknown]");
    var picks = form.querySelectorAll(".swatch-pick");
    var lastAuto = "";
    function mark(value) {
      picks.forEach(function (b) { b.setAttribute("aria-pressed", b.getAttribute("data-hex") === value ? "true" : "false"); });
    }
    picks.forEach(function (b) {
      b.addEventListener("click", function () {
        hex.value = b.getAttribute("data-hex");
        if (!name.value || name.value === lastAuto) { name.value = b.getAttribute("data-name"); lastAuto = name.value; }
        unknown.checked = false;
        mark(hex.value);
        form.dispatchEvent(new Event("input"));
      });
    });
    hex.addEventListener("input", function () { unknown.checked = false; mark(hex.value); });
    unknown.addEventListener("change", function () { if (unknown.checked) mark(""); });
    var other = form.querySelector(".spool-other");
    form.querySelectorAll("input[name=spool_g]").forEach(function (r) {
      r.addEventListener("change", function () {
        other.hidden = r.value !== "other" || !r.checked;
        other.querySelector("input").required = !other.hidden;
      });
    });
    form._set = function (d) {
      ["maker", "material", "color_name", "qty", "low_below", "item", "loc"].forEach(function (k) {
        var el = form.querySelector("[name=" + k + "]");
        if (el && d[k] !== undefined) el.value = d[k];
      });
      unknown.checked = !d.color_hex;
      hex.value = d.color_hex || "#888888";
      mark(d.color_hex || "");
      lastAuto = "";
      var found = false;
      form.querySelectorAll("input[name=spool_g]").forEach(function (r) {
        r.checked = r.value === String(d.spool_g); if (r.checked) found = true;
      });
      var o = form.querySelector("input[name=spool_g][value=other]");
      if (!found) { o.checked = true; other.querySelector("input").value = d.spool_g; }
      o.dispatchEvent(new Event("change"));
    };
  }

  // Spare parts (L2): name, part number, "fits" and note.
  function wirePart(form) {
    form._set = function (d) {
      ["name", "part_no", "note", "qty", "low_below", "item", "loc"].forEach(function (k) {
        var el = form.querySelector("[name=" + k + "]");
        if (el && d[k] !== undefined) el.value = d[k];
      });
      var fits = (d.fits || "").split("|").filter(Boolean);
      form.querySelectorAll("input[name=fits]").forEach(function (c) { c.checked = fits.indexOf(c.value) >= 0; });
    };
  }

  var add = document.getElementById("addForm");
  wire(add);
  var edit = document.getElementById("editForm");
  wire(edit);

  // "Exists already: 2 → 6" in Add.
  var note = document.getElementById("mergeNote");
  var existing = {};
  try { existing = JSON.parse((document.getElementById("stockExisting") || {}).textContent || "{}"); } catch (e) { existing = {}; }
  function spoolOf(form) {
    var r = form.querySelector("input[name=spool_g]:checked");
    if (!r) return "";
    return r.value === "other" ? form.querySelector("input[name=spool_other]").value.trim() : r.value;
  }
  function merge() {
    if (!add || !note) return;
    if (add.querySelector("[name=kind][value=part]")) {
      var norm = function (n) { return (add.querySelector("[name=" + n + "]").value || "").trim().replace(/\s+/g, " ").toLowerCase(); };
      var pk = [norm("name"), norm("part_no")].join("|");
      var ph = (existing[pk] || {})[add.querySelector("[name=loc_id]").value];
      var pn = parseInt(add.querySelector("[name=qty]").value, 10) || 0;
      note.hidden = ph === undefined;
      if (!note.hidden) note.textContent = note.getAttribute("data-text").replace("{b}", ph).replace("{a}", ph + pn);
      return;
    }
    var v = function (n) { return (add.querySelector("[name=" + n + "]").value || "").trim().replace(/\s+/g, " ").toLowerCase(); };
    var cname = add.querySelector("[name=color_name]").value.trim().replace(/\s+/g, " ").toLowerCase();
    var key = [v("maker"), v("material"), cname, spoolOf(add)].join("|");
    var have = (existing[key] || {})[add.querySelector("[name=loc_id]").value];
    var n = parseInt(add.querySelector("[name=qty]").value, 10) || 0;
    note.hidden = have === undefined;
    if (!note.hidden) note.textContent = note.getAttribute("data-text").replace("{b}", have).replace("{a}", have + n);
  }
  if (add) { add.addEventListener("input", merge); add.addEventListener("change", merge); }

  var addDlg = document.getElementById("addDlg");
  if (addDlg && addDlg.hasAttribute("data-open-now") && addDlg.showModal) {
    addDlg.showModal();
    var c = add.querySelector("[name=color_name]") || add.querySelector("[name=name]"); if (c) c.focus();
    merge();
  }

  // "Edit" in a row: the same dialog for all rows, filled from the row's data.
  var editDlg = document.getElementById("editDlg");
  document.addEventListener("click", function (e) {
    var b = e.target.closest && e.target.closest(".stock-edit");
    if (!b || !editDlg) return;
    var tr = b.closest("tr"), d = tr.dataset;
    var data = d.name !== undefined
      ? { item: d.item, loc: d.loc, name: d.name, part_no: d.partNo, fits: d.fits, note: d.note, low_below: d.low, qty: d.qty }
      : { item: d.item, loc: d.loc, maker: d.maker, material: d.material, color_name: d.colorName,
          color_hex: d.colorHex, spool_g: d.spool, low_below: d.low, qty: d.qty };
    edit._set(data);
    ["moveForm", "outForm", "removeForm"].forEach(function (id) {
      var f = document.getElementById(id);
      f.querySelector("[name=item]").value = d.item;
      f.querySelector("[name=loc]").value = d.loc;
    });
    var to = document.querySelector("#moveForm select[name=to]");
    Array.prototype.forEach.call(to.options, function (o) { o.disabled = o.value === d.loc; });
    var firstOther = Array.prototype.find.call(to.options, function (o) { return !o.disabled; });
    if (firstOther) to.value = firstOther.value;
    document.getElementById("moveForm").hidden = !firstOther || d.qty === "0";
    document.getElementById("outForm").hidden = d.qty === "0";
    document.getElementById("removeForm").hidden = d.qty !== "0";
    document.getElementById("editWhere").textContent = "· " + d.locName;
    editDlg.showModal();
  });
})();
