const root = document.documentElement;
try { root.dataset.theme = localStorage.getItem("af.theme") || "dark"; }
catch { root.dataset.theme = "dark"; }

document.addEventListener("DOMContentLoaded", () => {
  const button = document.querySelector("#theme");
  function label() {
    button.title = root.dataset.theme === "light" ? "Включить тёмную тему" : "Включить светлую тему";
    button.setAttribute("aria-label", button.title);
  }
  label();
  button.onclick = () => {
    root.dataset.theme = root.dataset.theme === "light" ? "dark" : "light";
    try { localStorage.setItem("af.theme", root.dataset.theme); } catch {}
    label();
  };
});
