// Who gets in: Settings › Remote access and the setup, step 2 (_access_form.html). The server checks everything; this
// only shows what the choice gives as it is made, shows the password when it is needed, and asks before a person
// shuts themselves out.
(function () {
  "use strict";
  var form = document.getElementById("accessForm");
  if (!form) return;
  var pw = document.getElementById("accessPw");
  var resLocal = document.getElementById("accessResultLocal"), resOut = document.getElementById("accessResultOutside");
  function val(name) {
    var on = form.querySelector('input[name="' + name + '"]:checked');
    return on ? on.value : "";
  }
  function show(el, text, kind) {
    if (!el) return;
    el.textContent = text;
    el.className = "chip " + kind;
  }
  function update() {
    var outside = val("outside"), local = val("local");
    if (local) show(resLocal, local === "login" ? resLocal.dataset.login : resLocal.dataset.open, local === "login" ? "ok" : "busy");
    if (outside) show(resOut, outside === "1" ? resOut.dataset.on : resOut.dataset.off, outside === "1" ? "ok" : "bad");
    if (pw) pw.hidden = !(form.hasAttribute("data-local") && local === "open");
    if (form.dataset.shutOut) {  // common.js asks when the form has data-confirm
      if (outside !== "0") form.removeAttribute("data-confirm");
      else {
        form.setAttribute("data-confirm", form.dataset.shutOut);
        form.setAttribute("data-confirm-ok", form.dataset.shutOutOk);
        form.setAttribute("data-confirm-danger", "");
      }
    }
  }
  form.addEventListener("change", update);
  window.addEventListener("pageshow", update);  // the browser may put back what was chosen
  update();
})();
