/* Theme preferences are managed in Settings and applied across the workspace. */
(() => {
  const storageKey = "autofinancequality-theme";
  const legacyStorageKeys = ["quality-lifecycle-studio-theme", "testpilot-theme"];
  const allowedThemes = new Set(["light", "dark", "system"]);
  const systemTheme = matchMedia("(prefers-color-scheme: dark)");
  function readPreference() {
    try {
      const saved =
        localStorage.getItem(storageKey) ||
        legacyStorageKeys.map((key) => localStorage.getItem(key)).find((value) => value);
      return allowedThemes.has(saved) ? saved : "system";
    } catch {
      return "system";
    }
  }
  let preferredTheme = readPreference();
  function apply(value = preferredTheme) {
    const resolved = value === "system" ? (systemTheme.matches ? "dark" : "light") : value;
    document.documentElement.dataset.theme = resolved;
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.content = resolved === "dark" ? "#10121a" : "#f5f6fa";
    document.querySelectorAll("[data-theme-option]").forEach((button) => {
      const active = button.dataset.themeOption === value;
      button.classList.toggle("active", active);
      button.setAttribute("aria-pressed", String(active));
    });
  }
  window.workspaceTheme = {
    get: () => preferredTheme,
    preview: (value) => {
      if (allowedThemes.has(value)) apply(value);
    },
    save: (value) => {
      if (!allowedThemes.has(value)) return false;
      try {
        localStorage.setItem(storageKey, value);
        legacyStorageKeys.forEach((key) => localStorage.removeItem(key));
      } catch {
        return false;
      }
      preferredTheme = value;
      apply();
      return true;
    },
  };
  systemTheme.addEventListener("change", () => {
    if (preferredTheme === "system") apply();
  });
  window.addEventListener("storage", (event) => {
    if (event.key === storageKey || legacyStorageKeys.includes(event.key) || event.key === null) {
      preferredTheme = readPreference();
      apply();
    }
  });
  apply();
})();
