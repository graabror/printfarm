// Who gets in: Settings › Remote access and the setup, step 2 (_access_form.html). The server checks everything; this
// only shows the password when it is needed, asks before a person shuts themselves out, and fills in the VPN's range.
(function () {
  "use strict";
  var form = document.getElementById("accessForm");
  if (!form) return;
  var outside = form.elements.outside, local = form.elements.local, vpn = form.elements.vpn;
  var pw = document.getElementById("accessPw"), here = document.getElementById("vpnHere");
  function parts(s) { return s.split(/[\s,;]+/).filter(Boolean); }
  function update() {
    if (pw) {
      var now = vpn ? parts(vpn.value) : [];
      var forgets = !!vpn && parts(form.dataset.vpn).some(function (n) { return now.indexOf(n) < 0; });
      pw.hidden = !((form.hasAttribute("data-local") && !local.checked) || forgets);
    }
    if (form.dataset.shutOut) {  // common.js asks when the form has data-confirm
      if (outside.checked) form.removeAttribute("data-confirm");
      else {
        form.setAttribute("data-confirm", form.dataset.shutOut);
        form.setAttribute("data-confirm-ok", form.dataset.shutOutOk);
        form.setAttribute("data-confirm-danger", "");
      }
    }
  }
  if (here) {
    here.hidden = false;
    here.addEventListener("click", function () {
      var now = parts(vpn.value);
      if (now.indexOf(here.dataset.net) < 0) now.push(here.dataset.net);
      vpn.value = now.join(", ");
      vpn.focus();
      update();
    });
  }
  form.addEventListener("input", update);
  form.addEventListener("change", update);
  window.addEventListener("pageshow", update);  // the browser may put back what was ticked
  update();
})();
