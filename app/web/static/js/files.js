// File archive: multi-select of files (select all, number selected) and confirmation before files are moved
// to the trash.
(function () {
  "use strict";
  // List or grid in the archive (beta report #11, 2026-11-27): the choice is remembered in the browser.
  // Without an own choice a wide screen gets a list. If the choice is in the address, it applies.
  var views = document.querySelector(".files-views");
  if (views) {
    var KEY = "pf.files.view";
    views.addEventListener("click", function (e) {
      var a = e.target.closest("[data-view]");
      if (a) { try { localStorage.setItem(KEY, a.getAttribute("data-view")); } catch (err) { /* no storage */ } }
    });
    if (views.hasAttribute("data-view-auto")) {
      var want = null;
      try { want = localStorage.getItem(KEY); } catch (err) { want = null; }
      if (want !== "list" && want !== "grid") want = window.innerWidth >= 1400 ? "list" : "grid";
      if (want === "list") {
        var u = new URL(location.href);
        u.searchParams.set("view", "list");
        location.replace(u.toString());
      }
    }
  }
  // Card size in the grid (B6, operator 2026-12-10): S, M or L, remembered on this device as the tile size on Status.
  // M is the card as before; S keeps everything, smaller; L has larger pictures.
  var sizes = document.querySelector(".file-sizes");
  var grid = document.querySelector(".file-grid[data-size]");
  if (sizes && grid) {
    var SIZE = "pf.files.size";
    var setSize = function (z) {
      if (!/^(S|M|L)$/.test(z || "")) z = "M";
      grid.setAttribute("data-size", z);
      sizes.querySelectorAll("[data-fsize]").forEach(function (b) {
        b.setAttribute("aria-pressed", b.getAttribute("data-fsize") === z ? "true" : "false");
      });
    };
    var saved = null;
    try { saved = localStorage.getItem(SIZE); } catch (err) { saved = null; }
    setSize(saved);
    sizes.hidden = false;
    sizes.addEventListener("click", function (e) {
      var b = e.target.closest("[data-fsize]");
      if (!b) return;
      setSize(b.getAttribute("data-fsize"));
      try { localStorage.setItem(SIZE, b.getAttribute("data-fsize")); } catch (err) { /* no storage */ }
    });
  }
  // "Select all" for a group of checkboxes (printer choice for multi-start, plates in an operation, models to
  // slice for). Listens on the document, so it also works in the file panel, which is put in after the page loads.
  document.addEventListener("change", function (e) {
    var all = e.target;
    if (!all || !all.getAttribute || !all.hasAttribute("data-select-all") || !all.form) return;
    var name = all.getAttribute("data-select-all");
    Array.prototype.forEach.call(all.form.querySelectorAll('input[name="' + name + '"]'), function (b) {
      if (!b.disabled && b.checked !== all.checked) {
        b.checked = all.checked;
        b.dispatchEvent(new Event("change", { bubbles: true }));
      }
    });
  });
  // Main buttons that require a choice: disabled with an explanation until the choice is made, and the name
  // follows the choice ("Transfer to CORE One 07", "Start on 3 printers"). The server checks the same.
  Array.prototype.forEach.call(document.querySelectorAll("[data-needs-pick], [data-needs-check]"), function (btn) {
    var f = btn.form;
    if (!f) return;
    var hint = btn.parentNode.querySelector(".pick-hint");
    function sync() {
      var pickName = btn.getAttribute("data-needs-pick");
      var picked = pickName ? Array.prototype.filter.call(f.querySelectorAll('input[name="' + pickName + '"]'), function (b) { return b.checked; }) : null;
      var check = btn.getAttribute("data-needs-check");
      var checked = !check || (f.querySelector('input[name="' + check + '"]') || {}).checked;
      var label = btn.getAttribute("data-label");
      if (picked) {
        if (picked.length === 1) label = btn.getAttribute("data-label-one").replace("§", picked[0].getAttribute("data-name") || "1");
        else if (picked.length > 1) label = btn.getAttribute("data-label-many").replace("§", String(picked.length));
        else label = btn.getAttribute("data-label-none");
      }
      if (label) btn.textContent = label;
      var why = picked && !picked.length ? btn.getAttribute("data-label-none") : (!checked ? btn.getAttribute("data-hint-check") : "");
      btn.disabled = !!why;
      if (hint) hint.textContent = why && why !== label ? why : "";
    }
    f.addEventListener("change", sync);
    sync();
  });
  var form = document.getElementById("bulkForm");
  if (!form) return;
  var picks = Array.prototype.slice.call(form.querySelectorAll("input.file-pick"));
  var all = document.getElementById("selectAll");
  var count = document.getElementById("selCount");
  var buttons = form.querySelectorAll("[data-needs-selection]");
  var print = document.getElementById("bulkPrint");

  function update() {
    var n = picks.filter(function (p) { return p.checked; }).length;
    for (var i = 0; i < buttons.length; i++) buttons[i].disabled = n === 0;
    if (count) count.textContent = n ? count.dataset.template.replace("§", String(n)) : "";
    if (print) {  // the print dialog with the selected ones (and their versions) as alternatives (docs/features/queue-and-start.md)
      var ids = [];
      picks.forEach(function (p) {
        if (!p.checked) return;
        var card = p.closest("[data-versions]");
        ((card && card.dataset.versions) || p.value).split(",").forEach(function (x) { if (ids.indexOf(x) < 0) ids.push(x); });
      });
      print.disabled = n === 0;
      print.setAttribute("data-print-files", ids.join(","));
      print.textContent = ids.length > 1 ? print.dataset.labelMany.replace("§", String(ids.length)) : print.dataset.labelOne;
      print.classList.toggle("primary", n > 0);
    }
    if (all) {
      all.checked = n > 0 && n === picks.length;
      all.indeterminate = n > 0 && n < picks.length;
    }
    var bar = form.querySelector(".bulk-bar");
    if (bar) bar.classList.toggle("has-selection", n > 0);
    picks.forEach(function (p) {
      var card = p.closest(".file-card");
      if (card) card.classList.toggle("selected", p.checked);
    });
  }

  picks.forEach(function (p) { p.addEventListener("change", update); });
  var clear = document.getElementById("selClear");
  if (clear) clear.addEventListener("click", function () {
    picks.forEach(function (p) { p.checked = false; });
    update();
  });
  if (all) all.addEventListener("change", function () {
    picks.forEach(function (p) { p.checked = all.checked; });
    update();
  });
  form.addEventListener("submit", function (ev) {
    var btn = ev.submitter;
    var msg = btn && btn.getAttribute("data-confirm");
    if (msg && !window.confirm(msg)) ev.preventDefault();
  });
  update();
})();

// Operation page: update while transfers and the start queue are in progress, but not while the operator
// fills in the form.
(function () {
  "use strict";
  // The plate confirmation and the slicing on the file page: reload while something is in progress in the
  // background.
  var op = document.getElementById("op") || document.getElementById("slicePanel");
  if (!op || !op.hasAttribute("data-busy")) return;
  setInterval(function () {
    var touched = document.querySelector("form input:checked, form input:focus");
    if (!touched) window.location.reload();
  }, 5000);
})();

// Send to printer (the background queue): show only the fields for the chosen target ("specific printers" or
// "any").
(function () {
  "use strict";
  var form = document.getElementById("reqForm");
  if (!form) return;
  function sync() {
    var checked = form.querySelector('input[name="mode"]:checked');
    var mode = checked ? checked.value : "printers";
    Array.prototype.forEach.call(form.querySelectorAll("[data-mode]"), function (el) {
      el.hidden = el.getAttribute("data-mode") !== mode;
      Array.prototype.forEach.call(el.querySelectorAll("input, select"), function (i) { i.disabled = el.hidden; });
    });
  }
  form.addEventListener("change", function (e) { if (e.target.name === "mode") sync(); });
  sync();
})();

// Jobs › Waiting updates itself (operator 2026-11-25): fetches the page every 5 seconds and replaces the
// table and the tab count when they have changed. No swap while a dialog is open, a form is being sent or
// focus is in the table, and no fetch while the tab is hidden. Without scripts the page works as before.
(function () {
  "use strict";
  var box = document.getElementById("waiting");
  if (!box || !box.hasAttribute("data-live")) return;
  var busy = false;
  document.addEventListener("submit", function (e) {  // a cancelled confirmation (data-confirm) does not count
    setTimeout(function () { if (!e.defaultPrevented) busy = true; }, 0);
  });
  function blocked() {
    if (busy || document.hidden || document.querySelector("dialog[open]")) return true;
    var a = document.activeElement;
    return !!(a && a !== document.body && box.contains(a) && a.matches("input, select, textarea"));
  }
  function swap(cur, next) {
    if (cur && next && cur.innerHTML !== next.innerHTML) {
      var a = document.activeElement, focusKey = null;
      if (a && cur.contains(a) && a.closest("form")) focusKey = a.closest("form").getAttribute("action") + "|" + (a.getAttribute("aria-label") || a.textContent);
      cur.innerHTML = next.innerHTML;
      if (focusKey) {  // focus on a button in the table follows along to the new table
        Array.prototype.some.call(cur.querySelectorAll("form button"), function (b) {
          if (b.closest("form").getAttribute("action") + "|" + (b.getAttribute("aria-label") || b.textContent) !== focusKey) return false;
          b.focus(); return true;
        });
      }
    }
  }
  function refresh() {
    if (blocked()) return;
    fetch(location.href, { credentials: "same-origin", headers: { "Accept": "text/html" } })
      .then(function (r) { return r.ok && !r.redirected ? r.text() : null; })
      .then(function (html) {
        if (!html || blocked()) return;
        var doc = new DOMParser().parseFromString(html, "text/html");
        swap(box, doc.getElementById("waiting"));
        swap(document.getElementById("jobTabs"), doc.getElementById("jobTabs"));
      })
      .catch(function () { /* without contact: try again next round */ });
  }
  setInterval(refresh, 5000);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) refresh(); });
})();

// The archive's Filter menu (operator review 2026-12-09): the choices are sent with Apply only, so the menu stays
// open while several are changed and the keyboard can move through them. It closes on a click outside and with
// Escape, as on Settings › Printers and Status (Kvalitet L1).
(function () {
  "use strict";
  var pop = document.querySelector("details.files-filter");
  if (!pop) return;
  document.addEventListener("click", function (e) { if (pop.open && !pop.contains(e.target)) pop.open = false; });
  pop.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && pop.open) { e.stopPropagation(); pop.open = false; pop.querySelector("summary").focus(); }
  });
})();

// The folder tree (docs/features/queue-and-start.md): subfolders collapse (remembered in the browser), and the tree can be
// sorted by name or number of files. The sorting keeps the hierarchy: siblings are sorted under their parent.
(function () {
  "use strict";
  var tree = document.getElementById("folderTree");
  if (!tree) return;
  var KEY = "pf.files.collapsed", SORT = "pf.files.treeSort";
  var closed = {};
  try { closed = JSON.parse(localStorage.getItem(KEY) || "{}"); } catch (e) { closed = {}; }
  var items = Array.prototype.slice.call(tree.querySelectorAll("li[data-id]"));
  function save() { try { localStorage.setItem(KEY, JSON.stringify(closed)); } catch (e) { /* private mode */ } }
  function apply() {
    var hideBelow = null;
    items.forEach(function (li) {
      var d = +li.dataset.depth;
      if (hideBelow !== null && d > hideBelow) { li.hidden = true; return; }
      hideBelow = null;
      li.hidden = false;
      var tog = li.querySelector(".tree-tog");
      if (tog) {
        var c = !!closed[li.dataset.id];
        tog.setAttribute("aria-expanded", String(!c));
        tog.textContent = c ? "▸" : "▾";
        if (c) hideBelow = d;
      }
    });
  }
  function sort(by) {
    var kids = {};
    items.forEach(function (li) { (kids[li.dataset.parent] = kids[li.dataset.parent] || []).push(li); });
    Object.keys(kids).forEach(function (k) {
      kids[k].sort(function (a, b) {
        return by === "count" ? (+b.dataset.count - +a.dataset.count) || a.dataset.name.localeCompare(b.dataset.name)
          : a.dataset.name.localeCompare(b.dataset.name);
      });
    });
    var out = [];
    (function walk(p) { (kids[p] || []).forEach(function (li) { out.push(li); walk(li.dataset.id); }); })("");
    var root = tree.querySelector("li:not([data-id])");
    out.forEach(function (li) { tree.appendChild(li); });
    if (root) tree.insertBefore(root, tree.firstChild);
    items = out;
    apply();
  }
  tree.addEventListener("click", function (e) {
    var tog = e.target.closest(".tree-tog");
    if (!tog) return;
    var id = tog.closest("li").dataset.id;
    if (closed[id]) delete closed[id]; else closed[id] = true;
    save(); apply();
  });
  var col = document.getElementById("treeCollapse");
  if (col) col.addEventListener("click", function () {
    var any = items.some(function (li) { return li.querySelector(".tree-tog") && !closed[li.dataset.id]; });
    items.forEach(function (li) { if (li.querySelector(".tree-tog")) { if (any) closed[li.dataset.id] = true; else delete closed[li.dataset.id]; } });
    save(); apply();
  });
  var sel = document.getElementById("treeSort");
  var by = "name";
  try { by = localStorage.getItem(SORT) || "name"; } catch (e) { /* private mode */ }
  if (sel) {
    sel.value = by;
    sel.addEventListener("change", function () {
      try { localStorage.setItem(SORT, sel.value); } catch (e) { /* private mode */ }
      sort(sel.value);
    });
  }
  sort(by);
})();

// The file panel (operator 2026-12-01): a click on a file in the archive opens the panel on the right instead
// of the file page, like the printer panel on the status wall. The address becomes /files?file=10, so Back
// closes the panel and the link can be shared. A new tab (Ctrl/Cmd-click) and "Open the full page" still go
// to the file page.
(function () {
  "use strict";
  var drawer = document.getElementById("fileDrawer");
  if (!drawer) return;
  var opener = null, loading = 0;
  // On a narrow screen the panel covers the page and is modal: everything behind it is inert, so Tab and a
  // screen reader stay in the panel (as the printer panel on the status wall does).
  function setModal(on) {
    if (on) drawer.setAttribute("aria-modal", "true"); else drawer.removeAttribute("aria-modal");
    // Every level from the panel up to the body: the file list beside the panel too, not only the page head.
    for (var node = drawer; node.parentElement && node !== document.body; node = node.parentElement) {
      Array.prototype.forEach.call(node.parentElement.children, function (el) {
        if (el === node || el.tagName === "SCRIPT" || el.tagName === "DIALOG") return;
        if (on) el.setAttribute("inert", ""); else el.removeAttribute("inert");
      });
    }
  }
  function extra() {
    var p = new URL(location.href).searchParams.get("printer");
    return p ? "?printer=" + encodeURIComponent(p) : "";
  }
  function mark(id) {
    document.querySelectorAll(".file-card[data-open], .files-table tr[data-open]").forEach(function (el) { el.removeAttribute("data-open"); });
    if (!id) return;
    document.querySelectorAll('.file-card a[href^="/files/' + id + '"], .files-table a[href^="/files/' + id + '"]').forEach(function (a) {
      var m = a.getAttribute("href").match(/^\/files\/(\d+)/);
      var box = m && m[1] === String(id) && a.closest(".file-card, tr");
      if (box) box.setAttribute("data-open", "");
    });
  }
  function setUrl(id, push) {
    var u = new URL(location.href);
    if (id) u.searchParams.set("file", id); else u.searchParams.delete("file");
    if (u.toString() === location.href) return;
    if (push) history.pushState({ file: id || null }, "", u); else history.replaceState({ file: id || null }, "", u);
  }
  function open(id, push) {
    var ticket = ++loading;
    fetch("/files/" + id + "/panel" + extra(), { headers: { Accept: "text/html" }, cache: "no-store" })
      .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.text(); })
      .then(function (html) {
        if (ticket !== loading) return;  // a newer file has been clicked
        drawer.innerHTML = html;
        drawer.hidden = false;
        drawer.scrollTop = 0;
        setModal(matchMedia("(max-width: 480px)").matches);
        if (window.pfLocalize) window.pfLocalize(drawer);
        mark(id);
        setUrl(id, push);
        var c = drawer.querySelector("[data-fp-close]");
        if (c) c.focus({ preventScroll: true });
      })
      .catch(function () { if (push) location.href = "/files/" + id; else setUrl(null, false); });
  }
  function close(push) {
    if (drawer.hidden) return;
    loading++;
    setModal(false);
    drawer.hidden = true;
    drawer.innerHTML = "";
    mark(null);
    setUrl(null, push);
    if (opener && document.contains(opener)) opener.focus({ preventScroll: true });
  }
  document.addEventListener("click", function (e) {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    var a = e.target.closest && e.target.closest('a[href^="/files/"]');
    if (!a) return;
    var m = a.getAttribute("href").match(/^\/files\/(\d+)(?:[?#]|$)/);
    if (!m) return;
    var inPanel = drawer.contains(a);
    if (inPanel ? !a.hasAttribute("data-fp-open") : !a.closest(".file-card, .files-table")) return;
    e.preventDefault();
    if (!inPanel) opener = a;
    open(m[1], true);
  });
  drawer.addEventListener("click", function (e) {
    if (e.target.closest("[data-fp-close]")) close(true);
  });
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Escape" || drawer.hidden || document.querySelector("dialog[open]")) return;
    close(true);
  });
  window.addEventListener("popstate", function () {
    var id = new URL(location.href).searchParams.get("file");
    if (id && /^\d+$/.test(id)) open(id, false); else close(false);
  });
  var first = new URL(location.href).searchParams.get("file");
  if (first && /^\d+$/.test(first)) open(first, false);
})();


// Ready printers per file (measured 2026-12-06): the numbers are updated while the archive is open, so the
// operator sees where something can be sent without opening the print dialog for each file.
(function () {
  "use strict";
  var form = document.getElementById("bulkForm");
  if (!form) return;
  function chips() { return Array.prototype.slice.call(document.querySelectorAll("[data-ready-for]")); }
  function refresh() {
    if (document.hidden) return;
    var list = chips();
    if (!list.length) return;
    var ids = list.map(function (c) { return c.getAttribute("data-ready-for"); });
    fetch("/api/files/ready?ids=" + ids.join(","), { credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (!d) return;
        list.forEach(function (c) {
          var n = d[c.getAttribute("data-ready-for")];
          if (n === undefined) return;
          c.textContent = n ? form.getAttribute("data-l-ready-n").split("{n}").join(String(n)) : form.getAttribute("data-l-ready-none");
          c.classList.toggle("ok", n > 0);
          c.classList.toggle("off", n === 0);
        });
      })
      .catch(function () { /* without contact: try again next round */ });
  }
  setInterval(refresh, 15000);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) refresh(); });
})();
