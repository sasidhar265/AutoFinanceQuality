/* Switch focused views without replacing the shared workflow or its drafts. */
(() => {
  const titles = {
    "/project-dashboard": "Project dashboard",
    "/": "Requirements",
    "/progress": "Execution reports",
    "/quality-lifecycle": "Coverage & traceability",
    "/products": "Products",
    "/auto-finance-guide": "UK finance guide",
    "/usage": "AI usage",
  };
  const views = Object.fromEntries(window.workflowStages.map((stage) => [stage.view, stage]));
  const financeContext = document.querySelector(".finance-context-settings");
  const brdContext = document.getElementById("brd-validation-stage-context");
  brdContext.append(financeContext);
  brdContext.hidden = false;
  const stageNavigation = document.createElement("section");
  stageNavigation.className = "workflow-navigation";
  stageNavigation.setAttribute("aria-label", "Quality workflow navigation");
  stageNavigation.append(
    document.querySelector(".stage-navigation-heading"),
    document.querySelector(".stage-tabs"),
  );
  const activity = document.querySelector(".agent-workflow-sidebar");
  const activityHome = activity.parentElement;
  const brdPanel = document.getElementById("stage-panel-7");
  function showPage(focus = false) {
    if (location.pathname === "/products")
      history.replaceState(null, "", "/auto-finance-guide?section=products");
    if (
      location.pathname === "/" &&
      new URLSearchParams(location.search).get("view") === "ba-agent"
    )
      history.replaceState(null, "", "/?view=brd-validation");
    if (document.body.dataset.guest === "true" && location.pathname !== "/")
      history.replaceState(null, "", "/");
    const path = location.pathname;
    document.body.dataset.workspacePath = path;
    const requested = new URLSearchParams(location.search).get("view") || "requirements";
    const view = Object.hasOwn(views, requested) ? requested : "requirements";
    document.body.dataset.qualityView = view;
    if (view === "brd-validation" && activity.parentElement !== brdPanel) {
      brdPanel.append(activity);
    } else if (view !== "brd-validation" && activity.parentElement !== activityHome) {
      activityHome.append(activity);
    }
    const pagePath =
      path === "/products" ? "/" : path === "/" && view === "automation" ? `/${view}` : path;
    document.querySelectorAll("[data-workspace-page]").forEach((page) => {
      page.hidden = page.dataset.workspacePage !== pagePath;
    });
    if (path === "/auto-finance-guide") {
      const frame = document.getElementById("auto-finance-guide-frame");
      if (new URLSearchParams(location.search).get("section") === "products") {
        const revealProducts = () =>
          requestAnimationFrame(() => {
            const target = frame.contentDocument?.getElementById("products");
            if (target)
              window.scrollTo({
                top:
                  window.scrollY +
                  frame.getBoundingClientRect().top +
                  target.getBoundingClientRect().top,
                behavior: "smooth",
              });
          });
        if (frame.contentDocument?.getElementById("products")) revealProducts();
        else frame.addEventListener("load", revealProducts, { once: true });
      }
      if (!frame.getAttribute("src")) frame.src = "/static/auto-finance-uk.html?embedded=1";
    }
    const navigationHost = document.querySelector(`[data-workspace-page="${pagePath}"]`);
    stageNavigation.hidden = path !== "/";
    if (path !== "/")
      stageNavigation.querySelectorAll('[role="tab"]').forEach((tab, index) => {
        tab.setAttribute("aria-selected", "false");
        tab.tabIndex = index === 0 ? 0 : -1;
      });
    if (navigationHost) {
      if (path !== "/") {
        navigationHost.append(stageNavigation);
      } else {
        const hero = navigationHost.querySelector(".finance-hero");
        if (view === "requirements" && hero) hero.after(stageNavigation);
        else navigationHost.prepend(stageNavigation);
      }
    }
    document.querySelectorAll("[data-quality-view]").forEach((section) => {
      if (section !== document.body) section.hidden = section.dataset.qualityView !== view;
    });
    document.querySelectorAll(".primary-nav a").forEach((link) => {
      const active =
        link.pathname === path &&
        (path !== "/" || (new URL(link.href).searchParams.get("view") || "requirements") === view);
      link.classList.toggle("active", active);
      if (active) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    });
    document.querySelectorAll(".nav-parent").forEach((parent) => {
      const children = document.getElementById(parent.getAttribute("aria-controls"));
      const active = Boolean(children.querySelector('[aria-current="page"]'));
      parent.classList.toggle("active", active);
      if (active) {
        children.hidden = false;
        parent.setAttribute("aria-expanded", "true");
      }
    });
    const title = path === "/" ? window.workflowStageTitle(views[view]) : titles[path];
    const heading = document.querySelector(".topbar h1");
    heading.textContent = title;
    document.title = `${title} — AutoFinanceQuality`;
    document.querySelector(".topbar .eyebrow").textContent =
      path === "/"
        ? `Quality workspace / ${title}`
        : `${["/products", "/auto-finance-guide"].includes(path) ? "Auto finance" : "Workspace"} / ${title}`;
    window.renderAgentWorkflow?.();
    window.dispatchEvent(new CustomEvent("workspace-page-changed", { detail: { path, view } }));
    if (focus) {
      if (path === "/auto-finance-guide")
        document.getElementById("auto-finance-guide-frame").focus();
      else {
        heading.tabIndex = -1;
        heading.focus();
      }
      window.scrollTo(0, 0);
    }
  }
  window.navigateWorkspace = (url, focus = true) => {
    if (url === "/products") url = "/auto-finance-guide?section=products";
    if (url === "/" && window.roleHomePath) url = window.roleHomePath;
    if (window.roleCanNavigate && !window.roleCanNavigate(url)) return;
    if (location.pathname + location.search !== url) history.pushState(null, "", url);
    showPage(focus);
  };
  document.addEventListener("click", (event) => {
    const link = event.target.closest("a");
    if (
      !link ||
      event.defaultPrevented ||
      event.button !== 0 ||
      event.metaKey ||
      event.ctrlKey ||
      event.shiftKey ||
      event.altKey ||
      link.target ||
      link.origin !== location.origin ||
      !(link.pathname in titles) ||
      link.hash
    )
      return;
    event.preventDefault();
    window.navigateWorkspace(link.pathname + link.search);
  });
  window.addEventListener("popstate", () => showPage(true));
  document
    .querySelector(".topbar .top-actions")
    .prepend(document.getElementById("stop-generation"));
  const automation = document.getElementById("automation-workspace");
  ["feature-file-view", "step-definitions"].forEach((id) =>
    automation.append(document.getElementById(id)),
  );
  document
    .getElementById("automation-workspace-actions")
    .prepend(document.querySelector(".automation-language-control"));
  const syncAutomation = () => {
    const generated = window.generatedWebsiteFramework;
    const playwright =
      !generated &&
      !window.generatedSuitePack &&
      document.getElementById("automation-language").value.startsWith("playwright-");
    const available = !document.getElementById("results").classList.contains("hidden");
    const scriptsOnly = document.body.dataset.role === "non_functional_tester";
    document.getElementById("automation-workspace-status").textContent = scriptsOnly
      ? available
        ? "Review the selected cases before building performance or database scripts."
        : "Create performance or database test cases to build a script pack."
      : playwright
        ? "Choose View automation pack to build Playwright from approved scenarios."
        : generated
          ? `Generated pack for ${generated.target_url || "the supplied website"}. Settings are locked to its generated configuration. Execution: not run.`
          : window.generatedSuitePack
            ? "Generated automation pack ready. Settings match the generated files and are locked."
            : available
              ? `Active suite: ${document.getElementById("feature").textContent}. Review the selected test cases before building or downloading scripts.`
              : "Create test cases or request a website framework to inspect and download automation files.";
    document.querySelectorAll("[data-suite-action]").forEach((button) => {
      const action = button.dataset.suiteAction;
      const original = document.getElementById(action);
      button.disabled = generated
        ? action === "open-script-pack" ||
          (action !== "download-csharp-pack" && !generated.files?.length)
        : !available || original.disabled || original.getAttribute("aria-disabled") === "true";
      if (action === "generate-step-definitions")
        button.textContent =
          generated?.automation_tool === "Playwright"
            ? "View runner"
            : generated
              ? "View bindings"
              : "Generate bindings";
    });
    if (generated || window.generatedSuitePack) window.syncGeneratedPackSettings?.();
  };
  document.querySelectorAll("[data-suite-action]").forEach((button) => {
    button.addEventListener("click", () => {
      if (window.generatedWebsiteFramework)
        window.handleGeneratedFrameworkAction(button.dataset.suiteAction);
      else document.getElementById(button.dataset.suiteAction).click();
    });
  });
  window.addEventListener("generated-pack-changed", syncAutomation);
  ["view-feature", "generate-step-definitions", "view-csharp-pack"].forEach((id) => {
    document.getElementById(id).addEventListener(
      "click",
      () => {
        if (document.body.dataset.qualityView !== "automation")
          window.navigateWorkspace("/?view=automation", false);
      },
      { capture: true },
    );
  });
  const observer = new MutationObserver(syncAutomation);
  observer.observe(document.getElementById("results"), {
    attributes: true,
    subtree: true,
    attributeFilter: ["disabled", "aria-disabled", "class"],
  });
  window.addEventListener("workspace-suite-rendered", syncAutomation);
  window.addEventListener("workspace-role-ready", syncAutomation);
  syncAutomation();
  showPage();
})();
