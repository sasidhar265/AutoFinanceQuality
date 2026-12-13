/* Present the active workspace profile and its optional domain tools. */
window.workspaceDomainReady = fetch("/api/domain-profiles/active", { cache: "no-store" })
  .then((response) => (response.ok ? response.json() : null))
  .then((context) => {
    if (!context?.id) return null;
    window.workspaceDomain = context;
    for (const badge of document.querySelectorAll("[data-active-domain]")) {
      badge.textContent = context.name;
      badge.hidden = false;
    }
    document.body.classList.toggle("without-finance-domain", !context.finance);
    if (!context.finance) {
      document.getElementById("workspace-hero-eyebrow").textContent =
        "QUALITY ENGINEERING WORKSPACE";
      document.getElementById("workspace-hero-description").textContent =
        "Turn approved requirements into traceable coverage, execution evidence, and test completion reports.";
    }
    return context;
  })
  .catch(() => null);
