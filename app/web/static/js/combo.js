// The narrowing list for open choice fields (docs/features/stock.md, "Open choices"). It follows the W3C ARIA
// Authoring Practices pattern "Editable combobox with list autocomplete": the field is a combobox, the list a
// listbox, and the option the arrow keys reach is announced through aria-activedescendant while the focus stays in
// the field. Earlier values come first, the most used at the top, and the list narrows while typing. When the text
// is not in the list, the last option is "+ Use «X» as new"; the value is kept when the form is saved.
//
// Use: <input data-combo="field"> and a <script type="application/json" id="stockOptions"> with
// {field: [values]}. The texts come from #comboStatus (data-n, data-none, data-new). Without scripts the field is
// an ordinary text field.
(function () {
  "use strict";
  var MAX = 40;
  var seq = 0;
  var status = document.getElementById("comboStatus");
  var data = {};
  try { data = JSON.parse((document.getElementById("stockOptions") || {}).textContent || "{}"); } catch (e) { data = {}; }

  function text(key, k, v) {
    var t = (status && status.getAttribute("data-" + key)) || "";
    return t.replace("{" + k + "}", v);
  }
  function say(msg) {
    if (!status) return;
    status.textContent = "";
    window.setTimeout(function () { status.textContent = msg; }, 30);  // read again when the text is the same
  }

  function Combo(input, values) {
    var self = this;
    this.input = input;
    this.values = values;
    this.active = -1;
    this.items = [];
    var id = "combo" + (++seq);
    var list = document.createElement("ul");
    list.id = id + "-list";
    list.className = "combo-list";
    list.setAttribute("role", "listbox");
    list.hidden = true;
    var label = input.closest("label");
    var name = (input.getAttribute("aria-label") || (label ? label.firstChild.textContent : "") || "").trim();
    if (name) list.setAttribute("aria-label", name);
    var host = label && label.parentNode ? label : input;
    host.parentNode.insertBefore(list, host.nextSibling);
    host.parentNode.classList.add("combo-anchor");
    this.list = list;
    input.setAttribute("role", "combobox");
    input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-expanded", "false");
    input.setAttribute("aria-controls", list.id);
    input.setAttribute("autocomplete", "off");
    input.removeAttribute("list");

    input.addEventListener("input", function () { if (!self.quiet) self.open(false); });
    input.addEventListener("click", function () { if (list.hidden) self.open(false); else self.close(); });
    input.addEventListener("blur", function () { window.setTimeout(function () { self.close(); }, 120); });
    input.addEventListener("keydown", function (e) { self.key(e); });
    list.addEventListener("mousedown", function (e) { e.preventDefault(); });  // keep the focus in the field
    list.addEventListener("click", function (e) {
      var li = e.target.closest("[role=option]");
      if (li) self.choose(parseInt(li.getAttribute("data-i"), 10));
    });
  }

  Combo.prototype.matches = function () {
    var q = this.input.value.trim().toLowerCase();
    var first = [], rest = [];
    this.values.forEach(function (v) {
      var l = v.toLowerCase();
      if (!q || l.indexOf(q) === 0) first.push(v);
      else if (l.indexOf(q) > 0) rest.push(v);
    });
    var out = first.concat(rest).slice(0, MAX).map(function (v) { return { value: v, isNew: false }; });
    var raw = this.input.value.trim();
    var exact = this.values.some(function (v) { return v.toLowerCase() === raw.toLowerCase(); });
    if (raw && !exact) out.push({ value: raw, isNew: true });
    return out;
  };

  Combo.prototype.place = function () {
    var parent = this.list.offsetParent || this.list.parentNode;
    var pr = parent.getBoundingClientRect(), ir = this.input.getBoundingClientRect();
    this.list.style.left = (ir.left - pr.left + parent.scrollLeft) + "px";
    this.list.style.top = (ir.bottom - pr.top + parent.scrollTop + 2) + "px";
    this.list.style.width = ir.width + "px";
  };

  Combo.prototype.open = function (keepActive) {
    var self = this;
    this.items = this.matches();
    this.list.textContent = "";
    if (!keepActive) this.setActive(-1);
    if (!this.items.length) { this.close(); return; }
    this.items.forEach(function (it, i) {
      var li = document.createElement("li");
      li.id = self.list.id + "-" + i;
      li.setAttribute("role", "option");
      li.setAttribute("data-i", i);
      li.setAttribute("aria-selected", "false");
      if (it.isNew) { li.className = "combo-new"; li.textContent = text("new", "v", it.value); }
      else li.textContent = it.value;
      self.list.appendChild(li);
    });
    this.list.hidden = false;
    this.place();
    this.input.setAttribute("aria-expanded", "true");
    var n = this.items.filter(function (it) { return !it.isNew; }).length;
    say(n ? text("n", "n", n) : text("none", "", ""));
  };

  Combo.prototype.close = function () {
    this.list.hidden = true;
    this.input.setAttribute("aria-expanded", "false");
    this.setActive(-1);
  };

  Combo.prototype.setActive = function (i) {
    var old = this.list.querySelector("[aria-selected=true]");
    if (old) old.setAttribute("aria-selected", "false");
    this.active = i;
    if (i < 0) { this.input.removeAttribute("aria-activedescendant"); return; }
    var li = this.list.children[i];
    li.setAttribute("aria-selected", "true");
    this.input.setAttribute("aria-activedescendant", li.id);
    if (li.scrollIntoView) li.scrollIntoView({ block: "nearest" });
  };

  Combo.prototype.choose = function (i) {
    var it = this.items[i];
    if (!it) return;
    this.input.value = it.value;
    this.close();
    this.input.focus();
    this.quiet = true;  // other scripts hear the change; the list stays closed
    this.input.dispatchEvent(new Event("input", { bubbles: true }));
    this.input.dispatchEvent(new Event("change", { bubbles: true }));
    this.quiet = false;
  };

  Combo.prototype.key = function (e) {
    var open = !this.list.hidden, n = this.items.length;
    switch (e.key) {
      case "ArrowDown":
        e.preventDefault();
        if (!open) { this.open(false); if (!e.altKey && this.items.length) this.setActive(0); }
        else if (n) this.setActive((this.active + 1) % n);
        break;
      case "ArrowUp":
        e.preventDefault();
        if (!open) { this.open(false); if (this.items.length) this.setActive(this.items.length - 1); }
        else if (n) this.setActive(this.active <= 0 ? n - 1 : this.active - 1);
        break;
      case "Enter":
        if (open && this.active >= 0) { e.preventDefault(); this.choose(this.active); }
        else if (open) this.close();
        break;
      case "Escape":
        if (open) { e.preventDefault(); e.stopPropagation(); this.close(); }
        else if (this.input.value) { e.preventDefault(); e.stopPropagation(); this.input.value = ""; this.input.dispatchEvent(new Event("input", { bubbles: true })); this.close(); }
        break;
      case "Tab":
        if (open && this.active >= 0) this.choose(this.active);
        this.close();
        break;
      default:
    }
  };

  window.pfCombo = function (input, values) { if (!input._combo) input._combo = new Combo(input, values || []); return input._combo; };
  document.querySelectorAll("input[data-combo]").forEach(function (input) {
    window.pfCombo(input, data[input.getAttribute("data-combo")] || []);
  });
})();
