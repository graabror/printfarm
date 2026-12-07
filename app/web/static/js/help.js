// Settings › Help: open at the section about the page the person came from, and filter the sections by a word.
(function () {
  "use strict";
  var root = document.getElementById("help"), search = document.getElementById("helpSearch");
  if (!root || !search) return;
  var sections = Array.prototype.slice.call(root.querySelectorAll(".help-section"));
  var links = Array.prototype.slice.call(root.querySelectorAll(".help-toc li"));
  var none = document.getElementById("helpNone");

  // Where to open: the page before, unless that was only a stop on the way through Settings. Then the last
  // page outside Settings, which common.js remembers for this tab.
  function sectionFor(path) {
    var map = JSON.parse(root.dataset.sections || "{}"), best = "";
    Object.keys(map).forEach(function (prefix) {
      var hit = path === prefix || (prefix !== "/" && path.indexOf(prefix) === 0);
      if (hit && prefix.length > best.length) best = prefix;
    });
    return best ? map[best] : "";
  }
  var start = root.dataset.start, generic = ["", "language-and-theme", "keeping-printfarm-running"], last = "";
  try { last = sessionStorage.getItem("pfLastPage") || ""; } catch (e) { last = ""; }
  if (generic.indexOf(start) !== -1 && last) start = sectionFor(last) || start;
  if (!location.hash && start) {
    var el = document.getElementById(start);
    if (el) el.scrollIntoView();
  }

  search.addEventListener("input", function () {
    var q = search.value.trim().toLowerCase(), shown = 0;
    sections.forEach(function (sec, i) {
      var hit = !q || sec.textContent.toLowerCase().indexOf(q) !== -1;
      sec.hidden = !hit;
      if (links[i]) links[i].hidden = !hit;
      if (hit) shown += 1;
    });
    none.hidden = shown > 0;
    none.textContent = shown > 0 ? "" : root.dataset.lNone;
  });
})();
