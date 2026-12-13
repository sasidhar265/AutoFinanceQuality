(() => {
  if (window.self !== window.top || new URLSearchParams(location.search).has("appearance-preview"))
    return;

  const questions = [
    {
      question: "How do I start a test design?",
      answer:
        "Open Requirements and paste a requirement, upload a BRD, or import a Jira story. Include the expected behavior and approved source material. Review any gaps before generating stories, scenarios, or tests.",
      href: "#requirements",
      link: "Prepare requirements",
    },
    {
      question: "Where can I find agents and guardrails?",
      answer:
        "Agents in the sidebar lists agent roles. Open Knowledge and look under Agent behavior for Skills, Prompts and Guardrails. The guardrails cover source trust, approvals, provider and tool limits, and execution evidence.",
      href: "#agent-behavior",
      link: "Find agent and policy sources",
    },
    {
      question: "How do I prepare API or UI automation?",
      answer:
        "Select automated tests and choose API or UI testing. For API tests, supply the approved request contract and expected responses. For UI tests, describe the user actions and expected screen behavior. Review the generated cases before downloading a complete pack.",
      href: "#cases",
      link: "Generate and review test cases",
    },
    {
      question: "How do I run a generated pack?",
      answer:
        "Install the reviewed pack in its configured test project and set its target and test data. In the ReqnRoll workflow, refresh the execution plan and check its scope before running. Performance, database, and other language packs use their own runners.",
      href: "#execution",
      link: "Execute and inspect results",
    },
    {
      question: "Where do I find test results?",
      answer:
        "Open Execution reports from Delivery & Operations. Check the run scope and individual scenario outcomes. A repository BDD run tests the application. Generated-suite results come from executing that specific pack against its configured target.",
      href: "#reports",
      link: "Find reports and track progress",
    },
    {
      question: "Why is a model or action unavailable?",
      answer:
        "Model access depends on the configured provider. Actions can also require a role, approval, a Jira connection, or a configured test runner. Check the status on the page and ask your administrator about missing access or configuration.",
      href: "#troubleshooting",
      link: "Troubleshoot workspace actions",
    },
  ];

  const launcher = document.createElement("button");
  launcher.type = "button";
  launcher.className = "help-chat-launcher";
  launcher.innerHTML = `<svg width="25" height="25" viewBox="0 0 24 24"
    fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"
    stroke-linejoin="round" aria-hidden="true" focusable="false">
    <path d="M12 4v3M3 12h2m14 0h2"/>
    <rect x="5" y="7" width="14" height="12" rx="4"/>
    <path d="M9 12h.01m5.99 0h.01M10 16h4"/>
    <circle cx="12" cy="3" r="1"/>
  </svg>`;
  launcher.title = "Help chatbot";
  launcher.setAttribute("aria-label", "Help chatbot");
  launcher.setAttribute("aria-haspopup", "dialog");
  launcher.setAttribute("aria-controls", "help-chat-dialog");

  const dialog = document.createElement("dialog");
  dialog.id = "help-chat-dialog";
  dialog.className = "help-chat-dialog";
  dialog.setAttribute("aria-labelledby", "help-chat-title");
  dialog.innerHTML = `
    <header class="help-chat-header">
      <h2 id="help-chat-title">Help chatbot</h2>
      <form method="dialog"><button type="submit" autofocus aria-label="Close help chatbot">Close</button></form>
    </header>
    <p>Choose a preset question about using AutoFinanceQuality.</p>
    <div class="help-chat-exchange" aria-live="polite" aria-atomic="true"></div>
    <div class="help-chat-questions" role="group" aria-label="Preset questions"></div>
  `;

  const choices = dialog.querySelector(".help-chat-questions");
  const exchange = dialog.querySelector(".help-chat-exchange");
  for (const { question, answer, href, link } of questions) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = question;
    button.addEventListener("click", () => {
      const userMessage = document.createElement("p");
      userMessage.className = "help-chat-question";
      userMessage.textContent = question;
      const helpMessage = document.createElement("p");
      helpMessage.textContent = answer;
      const guideLink = document.createElement("a");
      guideLink.href = "/static/user-guide.html" + href;
      guideLink.textContent = link;
      guideLink.addEventListener("click", () => dialog.close());
      exchange.replaceChildren(userMessage, helpMessage, guideLink);
      exchange.scrollIntoView({ block: "nearest" });
    });
    choices.append(button);
  }

  function open() {
    if (!dialog.open) dialog.showModal();
  }

  document.body.append(launcher, dialog);
  const progressBanners = [...document.querySelectorAll(".background-run-tray")];
  if (progressBanners.length) {
    const positionAboveProgress = () => {
      let clearance = 0;
      for (const banner of progressBanners) {
        if (banner.hidden || banner.dataset.compact !== "true" || !banner.getClientRects().length)
          continue;
        clearance = Math.max(
          clearance,
          window.innerHeight - banner.getBoundingClientRect().top + 12,
        );
      }
      document.documentElement.style.setProperty("--help-chat-banner-clearance", `${clearance}px`);
    };
    const resizeObserver = new ResizeObserver(positionAboveProgress);
    const visibilityObserver = new MutationObserver(positionAboveProgress);
    for (const banner of progressBanners) {
      resizeObserver.observe(banner);
      visibilityObserver.observe(banner, { attributeFilter: ["hidden", "data-compact"] });
    }
    window.addEventListener("resize", positionAboveProgress);
    positionAboveProgress();
  }
  launcher.addEventListener("click", open);
  document.querySelectorAll("[data-open-help-chat]").forEach((button) => {
    button.addEventListener("click", open);
  });
  if (location.hash === "#help-chat") open();
})();
