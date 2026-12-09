// Print quality (docs/features/slicing.md, "Print quality"): shows what the chosen button resolves to per printer
// type, folds the other makers' profiles under "Show all", and on a file asks the app what the ticked models get.
(function () {
  "use strict";

  function scopeOf(el) {
    return el.closest("[data-quality-row]") || el.closest("form") || document;
  }

  function chosen(scope) {
    var r = scope.querySelector("[data-quality-pick] input[type=radio]:checked");
    return r ? r.value : "";
  }

  function exactOf(scope, i) {
    var sels = scope.querySelectorAll("select[data-advanced]");
    var s = sels[i];
    return s && s.value ? s.options[s.selectedIndex].textContent : "";
  }

  function update(scope) {
    var q = chosen(scope);
    scope.querySelectorAll("[data-quality-res] li").forEach(function (li, i) {
      var out = li.querySelector("[data-res-text]");
      if (!out) return;
      var text = exactOf(scope, i) || (q ? li.getAttribute("data-q-" + q) : li.getAttribute("data-default"));
      out.textContent = text || "";
    });
  }

  document.addEventListener("change", function (e) {
    var t = e.target;
    if (!(t instanceof HTMLElement)) return;
    if (t.matches("[data-quality-pick] input[type=radio], select[data-advanced]")) {
      var scope = scopeOf(t);
      update(scope);
      // A chosen quality wins over a 3MF project's own settings: the tick goes, so the form says what happens.
      var keep = scope.querySelector("input[name=keep_project]");
      if (keep && t.matches("input[type=radio]") && t.value) keep.checked = false;
    }
    if (t.matches("input[name=keep_project]") && t.checked) {
      var none = scopeOf(t).querySelector("[data-quality-pick] input[type=radio][value='']");
      if (none) { none.checked = true; update(scopeOf(t)); }
    }
    if (t.matches("[data-show-all]")) {
      scopeOf(t).querySelectorAll("optgroup[data-other]").forEach(function (g) { g.hidden = !t.checked; });
      scopeOf(t).querySelectorAll("[data-show-all]").forEach(function (c) { c.checked = t.checked; });
    }
    // Settings › Slicing: the line "PETG → <filament>" on the card follows its list (operator 2026-12-09)
    if (t.matches("select[data-fil-pick]")) {
      var li = scopeOf(t).querySelector('[data-fil="' + CSS.escape(t.getAttribute("data-fil-pick")) + '"]');
      if (li) {
        li.querySelector("[data-fil-text]").textContent = t.value || li.getAttribute("data-auto");
        var a = li.querySelector("[data-fil-auto]");
        if (a) a.hidden = !!t.value;
      }
    }
    if (t.matches("input[name=targets], [data-select-all]")) preview(scopeOf(t));
  });

  // The slice form on a file: what each ticked model and nozzle gets (GET /slicing/resolve).
  var timer = null;
  function preview(scope) {
    var list = scope.querySelector("[data-quality-preview]");
    if (!list) return;
    clearTimeout(timer);
    timer = setTimeout(function () {
      var keys = Array.prototype.map.call(scope.querySelectorAll("input[name=targets]:checked"),
        function (c) { return c.value; });
      if (!keys.length) { list.replaceChildren(); list.hidden = true; return; }
      fetch("/slicing/resolve?" + keys.map(function (k) { return "t=" + encodeURIComponent(k); }).join("&"),
        { credentials: "same-origin", headers: { "Accept": "application/json" } })
        .then(function (r) { return r.ok ? r.json() : { types: [] }; })
        .then(function (data) {
          list.replaceChildren();
          (data.types || []).forEach(function (x) {
            var li = document.createElement("li");
            li.setAttribute("data-default", x.default_text || "");
            Object.keys(x.res || {}).forEach(function (q) { li.setAttribute("data-q-" + q, x.res[q]); });
            var b = document.createElement("b");
            b.textContent = x.label;
            var span = document.createElement("span");
            span.className = "muted";
            span.setAttribute("data-res-text", "");
            li.append(b, " ", span);
            list.append(li);
          });
          list.hidden = !(data.types || []).length;
          update(scope);
        })
        .catch(function () { list.hidden = true; });
    }, 250);
  }

  document.querySelectorAll("[data-quality-preview]").forEach(function (l) { preview(scopeOf(l)); });
})();
