// Stock labels: the format applies at once, and "Print" opens the browser's print dialog.
(function () {
  "use strict";
  document.documentElement.classList.add("js");
  var f = document.getElementById("labelFormat");
  if (f) f.addEventListener("change", function () { f.form.submit(); });
  var p = document.getElementById("printBtn");
  if (p) p.addEventListener("click", function () { window.print(); });
})();
