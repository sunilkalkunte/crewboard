// Loaded before the page is drawn, so that a saved dark theme does not show light first.
// The browser may refuse storage. The page is then light, and the button still works.
try {
  if (localStorage.getItem("cb-theme") === "dark") document.documentElement.dataset.theme = "dark";
} catch {}

document.addEventListener("click", (event) => {
  if (!event.target.closest("#theme")) return;
  const root = document.documentElement;
  root.dataset.theme = root.dataset.theme === "dark" ? "light" : "dark";
  try {
    localStorage.setItem("cb-theme", root.dataset.theme);
  } catch {}
});
