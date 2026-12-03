(function () {
  var wrap = document.getElementById("siblings");
  if (!wrap) return;
  var roles = JSON.parse(wrap.dataset.roles);

  function refreshSiblingNumbers() {
    var rows = wrap.querySelectorAll(".sibling");
    rows.forEach(function (row, idx) {
      var title = row.querySelector(".sib-title");
      if (title) title.textContent = "Sibling #" + (idx + 1);
    });
    var empty = document.getElementById("no-siblings-msg");
    if (empty) empty.hidden = rows.length > 0;
  }

  function sync(row) {
    var role = row.querySelector(".sib-role").value;
    row.querySelectorAll(".role-fields").forEach(function (g) {
      g.classList.toggle("on", g.dataset.for === role);
    });
  }

  function bind(row) {
    row.querySelector(".sib-role").addEventListener("change", function () { sync(row); });
    row.querySelector(".remove-sibling").addEventListener("click", function () {
      row.remove();
      refreshSiblingNumbers();
    });
    sync(row);
  }

  wrap.querySelectorAll(".sibling").forEach(bind);
  refreshSiblingNumbers();

  document.getElementById("add-sibling").addEventListener("click", function () {
    var d = document.createElement("div");
    d.className = "sibling";
    var opts = Object.keys(roles).map(function (k) {
      return '<option value="' + k + '">' + roles[k] + "</option>";
    }).join("");
    d.innerHTML =
      '<div class="sibling-head"><strong class="sib-title">Sibling</strong><button type="button" class="link remove-sibling">Remove sibling</button></div>' +
      '<div class="grid three">' +
      '<div class="field"><label>Name</label><input name="sib_name" maxlength="120"></div>' +
      '<div class="field"><label>Phone number</label><input name="sib_phone" inputmode="numeric" maxlength="10"></div>' +
      '<div class="field"><label>Role</label><select name="sib_role" class="sib-role"><option value="">Select</option>' + opts + "</select></div>" +
      "</div>" +
      '<div class="role-fields" data-for="school"><div class="field"><label>School name</label><input name="sib_school_name"></div><div class="field"><label>Class / Standard</label><input name="sib_class_standard"></div></div>' +
      '<div class="role-fields" data-for="college"><div class="field"><label>College name</label><input name="sib_college_name"></div><div class="field"><label>Course / Degree</label><input name="sib_course"></div><div class="field"><label>Year of study</label><input name="sib_year_of_study"></div></div>' +
      '<div class="role-fields" data-for="job"><div class="field"><label>Company / Organization</label><input name="sib_organization"></div><div class="field"><label>Designation</label><input name="sib_designation"></div><div class="field"><label>Monthly income (₹)</label><input name="sib_monthly_income" inputmode="decimal"></div></div>';
    wrap.appendChild(d);
    bind(d);
    refreshSiblingNumbers();
    var firstInput = d.querySelector('input[name="sib_name"]');
    if (firstInput) firstInput.focus();
  });

  // Same as permanent address
  var same = document.getElementById("same-as-permanent");
  var box = document.getElementById("current-fields");
  function toggleAddr() {
    box.hidden = same.checked;
    box.classList.toggle("muted-fields", same.checked);
    box.querySelectorAll("input").forEach(function (i) { i.disabled = same.checked; });
  }
  same.addEventListener("change", toggleAddr);
  toggleAddr();
})();
