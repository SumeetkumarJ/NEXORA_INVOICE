function setNexoraTheme(theme) {
  document.documentElement.dataset.theme = theme;
  const button = document.getElementById("theme-toggle");
  if (button) button.setAttribute("aria-pressed", String(theme === "dark"));
}
try {
  setNexoraTheme(localStorage.getItem("darkMode") === "true" ? "dark" : "light");
} catch {
  setNexoraTheme("light");
}
document.addEventListener("DOMContentLoaded", () => {
  const button = document.getElementById("theme-toggle");
  if (!button) return;
  setNexoraTheme(document.documentElement.dataset.theme);
  button.addEventListener("click", () => {
    const dark = document.documentElement.dataset.theme !== "dark";
    setNexoraTheme(dark ? "dark" : "light");
    try { localStorage.setItem("darkMode", String(dark)); } catch {}
  });
});
