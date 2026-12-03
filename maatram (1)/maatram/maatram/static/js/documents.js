(function () {
  function fmtSize(bytes) {
    if (bytes >= 1048576) return (bytes / 1048576).toFixed(2) + " MB";
    return Math.max(1, Math.round(bytes / 1024)) + " KB";
  }

  document.querySelectorAll(".upload-form").forEach(function (form) {
    var input = form.querySelector('input[type="file"]');
    var out = form.querySelector(".chosen");
    var zone = form.closest(".upload");
    var max = parseInt(form.dataset.max, 10);

    function handleSelection() {
      var f = input.files && input.files[0];
      if (!f) {
        out.textContent = "";
        out.className = "status chosen";
        return;
      }
      if (f.size > max) {
        out.textContent = "✕ " + f.name + " exceeds " + Math.round(max / 1048576) + " MB. Choose another file.";
        out.className = "status chosen bad";
        input.value = "";
        return;
      }
      if (f.type && f.type.indexOf("image/") === 0 && typeof FileReader !== "undefined") {
        var reader = new FileReader();
        reader.onload = function (ev) {
          var img = new Image();
          img.onload = function () {
            out.textContent = "Selected: " + f.name + " · " + img.width + " × " + img.height + " px · " + fmtSize(f.size);
            out.className = "status chosen ok";
          };
          img.onerror = function () {
            out.textContent = "✕ Could not read image preview.";
            out.className = "status chosen bad";
          };
          img.src = ev.target.result;
        };
        reader.readAsDataURL(f);
      } else {
        out.className = "status chosen ok";
        out.textContent = "Selected: " + f.name + " (" + fmtSize(f.size) + ")";
      }
    }

    input.addEventListener("change", handleSelection);

    if (zone) {
      ["dragenter", "dragover"].forEach(function (ev) {
        zone.addEventListener(ev, function (e) {
          e.preventDefault();
          zone.classList.add("dragover");
        });
      });
      ["dragleave", "drop"].forEach(function (ev) {
        zone.addEventListener(ev, function (e) {
          e.preventDefault();
          zone.classList.remove("dragover");
        });
      });
      zone.addEventListener("drop", function (e) {
        if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {
          input.files = e.dataTransfer.files;
          handleSelection();
        }
      });
    }
  });
})();
