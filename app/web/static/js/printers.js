// Settings › Printers: how many printers are ticked for the export, also those in the folded archived part.
// Without scripts the server's count from the last page load stands.
(function () {
  "use strict";
  var out = document.getElementById("exportCount");
  if (!out) return;
  var boxes = document.querySelectorAll('input[name="pid"][form="export-printers"]');
  function update() {
    var n = 0;
    for (var i = 0; i < boxes.length; i++) if (boxes[i].checked) n++;
    out.textContent = (out.getAttribute("data-l") || "").replace("{n}", n);
  }
  for (var i = 0; i < boxes.length; i++) boxes[i].addEventListener("change", update);
  update();
})();
