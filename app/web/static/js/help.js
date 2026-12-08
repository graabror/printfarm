// Help: open at the section about the page the person came from, and filter the sections by a word.
(function () {
  "use strict";
  var root = document.getElementById("help"), search = document.getElementById("helpSearch");
  if (!root || !search) return;
  var sections = Array.prototype.slice.call(root.querySelectorAll(".help-section"));
  var links = Array.prototype.slice.call(root.querySelectorAll(".help-toc li"));
  var none = document.getElementById("helpNone");

  // Where to open: the section about the page the person pressed Help on, which the server has worked out.
  var start = root.dataset.start;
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
