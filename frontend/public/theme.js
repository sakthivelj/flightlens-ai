// Runs before first paint so the saved theme does not flash. Dark unless the user chose light.
(function () {
  var saved = null;
  try { saved = localStorage.getItem("theme"); } catch (e) {}
  document.documentElement.classList.toggle("dark", saved !== "light");
})();
