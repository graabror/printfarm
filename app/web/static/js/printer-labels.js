// Printer labels: a change to a choice is saved and shown at once; "Print" opens the browser's print dialog.
(function () {
  "use strict";
  document.documentElement.classList.add("js");
  var form = document.getElementById("labelForm");
  if (!form) return;
  var custom = document.getElementById("customBox");
  var pick = document.getElementById("pick"), box = document.getElementById("someBox"), touched = false;
  var size = document.getElementById("size");
  function send() { form.submit(); }
  form.querySelectorAll("[data-auto]").forEach(function (el) {
    el.addEventListener("change", function () {
      // A custom size is sent with its own button, once the numbers are typed.
      if (el === size && size.value === "custom") { custom.removeAttribute("data-hide"); return; }
      // "Choose…" opens the list; it is sent once printers are ticked and the list is closed.
      if (el === pick && pick.value === "some") { box.open = true; return; }
      send();
    });
  });
  // Ticking printers by hand switches the choice to "Choose…"; the list is sent when it closes.
  form.querySelectorAll("[data-auto-some]").forEach(function (el) {
    el.addEventListener("change", function () { pick.value = "some"; touched = true; });
  });
  if (box) box.addEventListener("toggle", function () { if (!box.open && touched) send(); });
  var p = document.getElementById("printBtn");
  if (p) p.addEventListener("click", function () { window.print(); });
})();
