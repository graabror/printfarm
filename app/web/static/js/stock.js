// Stock (docs/features/stock.md): filters that apply at once, the forms for adding and editing (Kind switches
// between the filament and the part fields), colour choice and "now 2 → 6" when the same item exists already.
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
  // The fields every item has, and those of a part, filled from a row's data (the edit dialog).
  var PLAIN = ["name", "part_no", "note", "qty", "low_below", "item", "loc", "supplier", "price", "order_up_to",
               "kind", "type", "unit", "maker", "material", "color_name"];
  function setPlain(form, d) {
    PLAIN.forEach(function (k) {
      var el = form.querySelector("[name=" + k + "]");
      if (el && d[k] !== undefined) el.value = d[k];
    });
    var fits = (d.fits || "").split("|").filter(Boolean);
    form.querySelectorAll("input[name=fits]").forEach(function (c) { c.checked = fits.indexOf(c.value) >= 0; });
  }

  function wire(form) {
    if (!form) return;
    var hex = form.querySelector("input[name=color_hex]");
    if (!hex) { form._set = function (d) { setPlain(form, d); }; return; }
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
      setPlain(form, d);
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

  var add = document.getElementById("addForm");
  wire(add);

  // Kind in the add form: Filament shows the filament fields, anything else the part fields. A hidden group is
  // disabled, so its required fields do not stop the form and its values are not sent.
  function isFilament() {
    var k = add && add.querySelector("[name=kind]");
    return !!k && k.value.trim().toLowerCase() === (add.getAttribute("data-filament") || "").toLowerCase();
  }
  function showKind() {
    if (!add) return;
    var fil = isFilament();
    add.querySelectorAll(".grp-filament").forEach(function (g) { g.hidden = !fil; g.disabled = !fil; });
    add.querySelectorAll(".grp-part").forEach(function (g) { g.hidden = fil; g.disabled = fil; });
  }
  if (add) {
    var kindIn = add.querySelector("[name=kind]");
    if (kindIn) { kindIn.addEventListener("input", showKind); kindIn.addEventListener("change", showKind); }
    showKind();
  }
  var edit = document.getElementById("editForm");
  wire(edit);

  // "Exists already: 2 → 6" in Add.
  var note = document.getElementById("mergeNote");
  var existingAll = {}, locs = {};
  try { existingAll = JSON.parse((document.getElementById("stockExisting") || {}).textContent || "{}"); } catch (e) { existingAll = {}; }
  try { locs = JSON.parse((document.getElementById("stockLocs") || {}).textContent || "{}"); } catch (e) { locs = {}; }
  function locId() {
    var w = add.querySelector("[name=where]");
    return w ? locs[w.value.trim().toLowerCase()] : (add.querySelector("[name=loc_id]") || {}).value;
  }
  function spoolOf(form) {
    var r = form.querySelector("input[name=spool_g]:checked");
    if (!r) return "";
    return r.value === "other" ? form.querySelector("input[name=spool_other]").value.trim() : r.value;
  }
  // The CLDR plural category of a count, as app/i18n.py plural_category: uk one / few / many / other, en one / other
  function pluralCat(n) {
    if (!isFinite(n)) return "other";
    var whole = n === Math.floor(n), i = Math.abs(Math.trunc(n));
    if ((document.documentElement.lang || "en") === "uk") {
      if (!whole) return "other";
      if (i % 10 === 1 && i % 100 !== 11) return "one";
      if (i % 10 >= 2 && i % 10 <= 4 && !(i % 100 >= 12 && i % 100 <= 14)) return "few";
      return "many";
    }
    return whole && i === 1 ? "one" : "other";
  }
  function merge() {
    if (!add || !note) return;
    if (!isFilament()) {
      var norm = function (n) { return (add.querySelector("[name=" + n + "]").value || "").trim().replace(/\s+/g, " ").toLowerCase(); };
      var pk = [norm("name"), norm("part_no")].join("|");
      var ph = ((existingAll.parts || {})[pk] || {})[locId()];
      var pn = parseInt(add.querySelector("[name=qty]").value, 10) || 0;
      note.hidden = ph === undefined;
      if (!note.hidden) {
        // "2 metres → 6 metres": the unit of the part that is there already ("" = pcs), as the list shows it
        var u = (existingAll.part_units || {})[pk] || "";
        // A fixed unit takes the form that fits the count ("2 метри → 5 метрів"); a unit typed freely stays as typed
        var forms = (existingAll.unit_forms || {})[u.toLowerCase()];
        var word = function (n) { return forms ? (forms[pluralCat(n)] || forms.other) : u; };
        // Function replacements throughout: a unit such as "US$&" is text, never a replacement code
        var put = function (v) { return function () { return String(v); }; };
        var withUnit = function (n) {
          return u ? note.getAttribute("data-unit").replace("{n}", put(n)).replace("{u}", put(word(n))) : note.getAttribute("data-pcs").replace("{n}", put(n));
        };
        // "2 шт. → 5 шт.": an abbreviation's point also ends the sentence, never two
        note.textContent = note.getAttribute("data-text").replace("{b}", put(withUnit(ph))).replace("{a}", put(withUnit(ph + pn))).replace(/\.\.$/, ".");
      }
      return;
    }
    var v = function (n) { return (add.querySelector("[name=" + n + "]").value || "").trim().replace(/\s+/g, " ").toLowerCase(); };
    var cname = add.querySelector("[name=color_name]").value.trim().replace(/\s+/g, " ").toLowerCase();
    var key = [v("maker"), v("material"), cname, spoolOf(add)].join("|");
    var have = ((existingAll.filament || {})[key] || {})[locId()];
    var n = parseInt(add.querySelector("[name=qty]").value, 10) || 0;
    note.hidden = have === undefined;
    if (!note.hidden) note.textContent = note.getAttribute("data-text").replace("{b}", have).replace("{a}", have + n);
  }
  if (add) { add.addEventListener("input", merge); add.addEventListener("change", merge); }

  var addDlg = document.getElementById("addDlg");
  if (addDlg && addDlg.hasAttribute("data-open-now") && addDlg.showModal) {
    addDlg.showModal();
    var c = isFilament() ? add.querySelector("[name=color_name]") : add.querySelector("[name=name]"); if (c) c.focus();
    merge();
  }

  // "Edit" in a row: the same dialog for all rows, filled from the row's data.
  var editDlg = document.getElementById("editDlg");
  document.addEventListener("click", function (e) {
    var b = e.target.closest && e.target.closest(".stock-edit");
    if (!b || !editDlg) return;
    var tr = b.closest("tr"), d = tr.dataset;
    var common = { item: d.item, loc: d.loc, low_below: d.low, qty: d.qty, supplier: d.supplier || "",
                   part_no: d.partNo || "", price: d.price || "", order_up_to: d.top || "", note: d.note || "" };
    var data = d.name !== undefined
      ? Object.assign(common, { name: d.name, fits: d.fits, kind: d.kind, type: d.type || "", unit: d.unit || "" })
      : Object.assign(common, { maker: d.maker, material: d.material, color_name: d.colorName,
          color_hex: d.colorHex, spool_g: d.spool });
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

  // --- "Remove selected…" (feedback farm-50): the count beside the button and in the confirmation --------------
  var sel = document.getElementById("removeSelForm");
  if (sel) {
    var boxes = document.querySelectorAll("input[name=row][form=removeSelForm]");
    var all = sel.querySelector(".stock-pick-all"), max = parseInt(sel.dataset.max || "500", 10);
    var out = document.getElementById("stockSelN"), btn2 = sel.querySelector("button[type=submit]");
    var none = out.textContent;
    var update = function () {
      // Rows that still have stock are counted, never summed: parts come in different units
      var n = 0, stocked = 0;
      boxes.forEach(function (b) {
        if (b.checked) { n += 1; if ((parseInt(b.closest("tr").dataset.qty || "0", 10) || 0) > 0) stocked += 1; }
      });
      out.textContent = n > max ? sel.dataset.tooMany : (n ? sel.dataset.count.replace("{n}", n) : none);
      btn2.disabled = !n || n > max;
      sel.setAttribute("data-confirm", (stocked ? sel.dataset.text : sel.dataset.empty)
        .replace("{n}", n).replace("{stocked}", stocked));
      if (all) { all.checked = n > 0 && n === boxes.length; all.indeterminate = n > 0 && n < boxes.length; }
    };
    if (all) {
      all.closest("label").hidden = false;
      all.addEventListener("change", function () {
        boxes.forEach(function (b) { b.checked = all.checked; });
        update();
      });
    }
    boxes.forEach(function (b) { b.addEventListener("change", update); });
    update();
  }
})();
