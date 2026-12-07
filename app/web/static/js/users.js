// Settings › Users: "Set a new password" posts to the chosen user's own address.
(function () {
  "use strict";
  var form = document.getElementById("pwForm"), user = document.getElementById("pwUser");
  if (!form || !user) return;
  form.addEventListener("submit", function () {
    form.action = "/admin/users/" + encodeURIComponent(user.value) + "/password";
  });
})();
