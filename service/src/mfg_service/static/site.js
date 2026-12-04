// Refresh marked regions from the server every few seconds, without a library.
// Paused while the user is typing in a form inside the region, so input is never lost.
(function () {
  document.querySelectorAll("[data-refresh]").forEach(function (el) {
    var url = el.getAttribute("data-refresh");
    var every = parseFloat(el.getAttribute("data-every") || "10") * 1000;
    setInterval(function () {
      var active = document.activeElement;
      if (active && el.contains(active) && active.form) return;
      fetch(url, { credentials: "same-origin" }).then(function (r) {
        if (r.redirected || !r.ok) return null;
        return r.text();
      }).then(function (html) {
        if (html !== null) el.innerHTML = html;
      }).catch(function () {});
    }, every);
  });
})();
