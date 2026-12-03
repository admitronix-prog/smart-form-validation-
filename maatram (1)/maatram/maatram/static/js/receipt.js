(function () {
  var btn = document.getElementById("print-receipt-btn");
  if (btn) {
    btn.addEventListener("click", function () {
      window.print();
    });
  }
})();
