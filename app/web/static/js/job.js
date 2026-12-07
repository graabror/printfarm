// Job page: follow transition states and changes in the feeder and start blocks (for example an AMS slot
// being changed). Only the job's two parts are replaced (status and start). The page is not reloaded, so a
// ticked plate confirmation and keyboard focus are kept. Nothing is replaced while a form is being sent.
(function () {
  "use strict";
  var box = document.getElementById("job");
  if (!box || !box.hasAttribute("data-poll")) return;
  var id = box.dataset.jobId;

  function current() {
    var b = document.getElementById("job");
    return { state: b.dataset.state, sig: b.dataset.sig || "", poll: b.hasAttribute("data-poll") };
  }

  function swap(html) {
    var doc = new DOMParser().parseFromString(html, "text/html");
    var plate = document.querySelector('input[name="plate_confirmed"]');
    var keepPlate = plate && plate.checked;
    var focusName = document.activeElement && document.activeElement.name;
    ["job", "job-actions"].forEach(function (sid) {
      var old = document.getElementById(sid), fresh = doc.getElementById(sid);
      if (old && fresh) old.replaceWith(fresh);
    });
    var p2 = document.querySelector('input[name="plate_confirmed"]');
    if (p2 && keepPlate) p2.checked = true;
    if (focusName) {
      var f = document.querySelector('[name="' + focusName + '"]');
      if (f) f.focus();
    }
    if (window.pfLocalize) window.pfLocalize(document.getElementById("job"));
  }

  function poll() {
    if (document.querySelector("form[data-sent]")) { setTimeout(poll, 2000); return; }
    var was = current();
    fetch("/api/jobs/" + encodeURIComponent(id), { headers: { Accept: "application/json" }, cache: "no-store" })
      .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
      .then(function (j) {
        if (j.state === was.state && (j.sig || "") === was.sig) return null;
        return fetch(location.pathname, { cache: "no-store" }).then(function (r) { return r.text(); });
      })
      .then(function (html) {
        if (html) swap(html);
        if (current().poll) setTimeout(poll, 2000);
      })
      .catch(function () { setTimeout(poll, 5000); });
  }
  setTimeout(poll, 1500);
})();
