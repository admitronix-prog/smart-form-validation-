(function () {
  var form = document.getElementById("final-submit-form");
  var checkbox = document.getElementById("declaration_accepted");
  if (!form || !checkbox) return;

  form.addEventListener("submit", function (e) {
    if (!checkbox.checked) {
      e.preventDefault();
      checkbox.focus();
      var field = checkbox.closest(".field");
      if (field) {
        field.classList.add("has-error");
        if (!document.getElementById("declaration-err")) {
          var p = document.createElement("p");
          p.className = "err";
          p.id = "declaration-err";
          p.textContent = "Please accept the declaration before submitting your application.";
          field.appendChild(p);
        }
      }
      return;
    }
    if (!window.confirm("Once submitted, your application will be locked and cannot be edited. Do you want to submit now?")) {
      e.preventDefault();
    }
  });
})();
