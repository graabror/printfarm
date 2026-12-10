// "Choose from the archive" on a project's parts (feedback #36, operator 2026-12-10): a search in the archive for
// one part. The list comes from /api/projects/<id>/archive; a click sends the files form with action "archive".
(function () {
  "use strict";
  var dlg = document.getElementById("archDlg");
  if (!dlg || typeof dlg.showModal !== "function") return;
  var form = document.getElementById("archForm"), list = document.getElementById("archList");
  var q = document.getElementById("archQ"), mat = document.getElementById("archMat");
  var part = "", timer = 0, seq = 0;

  function L(k) { return dlg.getAttribute("data-l-" + k) || ""; }
  function line(text) { list.textContent = ""; var li = document.createElement("li"); li.className = "muted"; li.textContent = text; list.appendChild(li); }

  function row(f) {
    var li = document.createElement("li");
    var main = document.createElement("div"); main.className = "arch-main";
    var name = document.createElement("strong"); name.textContent = f.name; main.appendChild(name);
    var meta = document.createElement("span"); meta.className = "muted";
    meta.textContent = [f.source ? L("source") : f.type, f.folder, f.date].filter(Boolean).join(" · ");
    main.appendChild(meta);
    if (f.why) { var why = document.createElement("span"); why.className = "muted"; why.textContent = f.why; main.appendChild(why); }
    li.appendChild(main);
    var b = document.createElement("button"); b.type = "button"; b.className = "btn"; b.textContent = L("use");
    b.setAttribute("aria-label", L("use") + ": " + f.name);
    if (f.why) b.disabled = true;
    b.addEventListener("click", function () {
      form.elements.file_id.value = f.id;
      b.disabled = true;
      form.submit();
    });
    li.appendChild(b);
    return li;
  }

  function load() {
    var mine = ++seq;
    line(L("loading"));
    fetch("/api/projects/" + dlg.getAttribute("data-project") + "/archive?part=" + encodeURIComponent(part) +
          "&q=" + encodeURIComponent(q.value.trim()), { credentials: "same-origin" })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (d) {
        if (mine !== seq) return;
        list.textContent = "";
        if (!d.files.length) { line(L("none")); return; }
        d.files.forEach(function (f) { list.appendChild(row(f)); });
      })
      .catch(function () { if (mine === seq) line(L("network")); });
  }

  q.addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(load, 250); });
  q.addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); clearTimeout(timer); load(); } });

  Array.prototype.forEach.call(document.querySelectorAll("[data-archive-pick]"), function (b) {
    b.hidden = false;
    b.addEventListener("click", function () {
      part = b.getAttribute("data-archive-pick");
      form.elements.part.value = part;
      document.getElementById("archPart").textContent = "· " + b.getAttribute("data-part-name");
      if (mat) mat.value = b.getAttribute("data-material") || mat.value;
      q.value = "";
      dlg.showModal();
      q.focus();
      load();
    });
  });
})();
