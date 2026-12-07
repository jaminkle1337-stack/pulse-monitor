/* Applies the saved colour scheme before first paint to avoid a flash. */
(function () {
  "use strict";
  var THEMES = ["dark", "light", "auto"];
  var stored = null;
  try {
    stored = window.localStorage.getItem("pulse-theme");
  } catch (error) {
    stored = null;
  }
  var theme = THEMES.indexOf(stored) >= 0 ? stored : "dark";
  var prefersLight =
    window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches;
  var resolved = theme === "auto" ? (prefersLight ? "light" : "dark") : theme;
  var root = document.documentElement;
  root.setAttribute("data-theme", resolved);
  root.setAttribute("data-theme-choice", theme);
  window.__PULSE_THEME__ = theme;
})();
