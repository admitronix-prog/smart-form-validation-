(function () {
  function num(v) { var n = parseFloat(v); return isNaN(n) ? 0 : n; }

  function checkMarkInput(input) {
    var field = input.closest(".field");
    if (!field) return;
    var raw = input.value.trim();
    if (!raw) {
      if (!field.querySelector(".err")) field.classList.remove("has-error");
      return;
    }
    var val = parseFloat(raw);
    var mx = parseFloat(input.dataset.max);
    if (isNaN(val) || val < 0 || (!isNaN(mx) && val > mx)) {
      field.classList.add("has-error");
    } else if (!field.querySelector(".err")) {
      field.classList.remove("has-error");
    }
  }

  function updateCutoff(scope, box) {
    var cutoffWrap = box.querySelector(".cutoff-wrap");
    var cutoffVal = box.querySelector(".t-cutoff");
    if (!cutoffWrap || !cutoffVal) return;

    var bySubject = {};
    scope.querySelectorAll("input.mark").forEach(function (i) {
      if (i.dataset.subject) bySubject[i.dataset.subject.toLowerCase().trim()] = num(i.value);
    });
    var math = bySubject.mathematics !== undefined ? bySubject.mathematics : (bySubject.maths !== undefined ? bySubject.maths : bySubject.math);
    var phy = bySubject.physics;
    var che = bySubject.chemistry;

    if (math !== undefined && phy !== undefined && che !== undefined) {
      var cutoff = math + phy / 2 + che / 2;
      cutoffVal.textContent = cutoff.toFixed(1) + " / 200";
      cutoffWrap.classList.remove("hidden");
    } else {
      cutoffWrap.classList.add("hidden");
    }
  }

  function updateTotals(scope, prefix) {
    var obt = 0, max = 0;
    scope.querySelectorAll("input.mark").forEach(function (i) {
      obt += num(i.value);
      max += num(i.dataset.max);
      checkMarkInput(i);
    });
    var box = scope.querySelector('.totals[data-prefix="' + prefix + '"]');
    if (!box) return;
    box.querySelector(".t-obt").textContent = Number.isInteger(obt) ? obt : obt.toFixed(2);
    box.querySelector(".t-max").textContent = max;
    box.querySelector(".t-pct").textContent = max ? (obt / max * 100).toFixed(2) : "0.00";
    if (prefix === "c12") updateCutoff(scope, box);
  }

  document.querySelectorAll("form.academic").forEach(function (form) {
    var prefix = form.id === "class12" ? "c12" : "c10";
    form.addEventListener("input", function (e) {
      if (e.target.classList.contains("mark")) updateTotals(form, prefix);
    });
    updateTotals(form, prefix);
  });

  // Class 12: build subject fields from the configured group.
  var sel = document.getElementById("c12_group");
  if (!sel) return;
  var groups = JSON.parse(sel.dataset.groups);
  var saved = JSON.parse(sel.dataset.saved || "{}");
  var errors = JSON.parse(sel.dataset.errors || "{}");
  var holder = document.getElementById("c12-marks");
  var form = document.getElementById("class12");

  function render() {
    holder.textContent = "";
    var subs = groups[sel.value] || [];
    subs.forEach(function (s, i) {
      var key = "c12_marks_" + i;
      var wrap = document.createElement("div");
      wrap.className = "field" + (errors[key] ? " has-error" : "");
      var label = document.createElement("label");
      label.htmlFor = key;
      label.textContent = s.name + " (out of " + s.max + ") *";
      var input = document.createElement("input");
      input.id = key;
      input.name = key;
      input.className = "mark";
      input.inputMode = "decimal";
      input.dataset.max = s.max;
      input.dataset.subject = s.name;
      input.placeholder = "0–" + s.max;
      input.value = saved[key] || "";
      wrap.appendChild(label);
      wrap.appendChild(input);
      if (errors[key]) {
        var p = document.createElement("p");
        p.className = "err";
        p.textContent = errors[key];
        wrap.appendChild(p);
      }
      holder.appendChild(wrap);
    });
    updateTotals(form, "c12");
  }
  sel.addEventListener("change", function () { saved = {}; errors = {}; render(); });
  render();
})();
