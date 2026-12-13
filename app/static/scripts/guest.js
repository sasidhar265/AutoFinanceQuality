(() => {
  if (document.body.dataset.guest !== "true") return;
  const workspace = document.querySelector('[data-workspace-page="/"]');
  const form = document.getElementById("generate-form");
  const status = document.getElementById("status");
  const fileInput = document.getElementById("requirement-file");
  const generate = document.getElementById("generate");
  const addSource = document.getElementById("add-requirement-source");
  const removeSource = document.getElementById("file-remove");
  let attachedFile = null;
  let generationLocked = false;
  const storiesPanel = document.getElementById("guest-stories");
  const casesPanel = document.getElementById("guest-cases");
  storiesPanel.hidden = false;
  casesPanel.hidden = false;
  fileInput.accept = ".pdf,.docx";
  addSource.setAttribute("aria-label", "Add requirements document");
  document.getElementById("description").placeholder = "Use + to attach a requirements document.";
  document.getElementById("description-help").textContent =
    "Upload one PDF or Word document (up to 5 MB). Run task sends the document text to GitHub Copilot to generate up to 5 stories and 10 manual test cases. Only upload material you have permission to share.";
  document.querySelector("#upload-copy small").textContent = "PDF or Word · up to 5 MB";
  document.querySelector(".source-menu-head small").textContent =
    "Attach a document for the guest preview";
  document.getElementById("llm-model").replaceChildren(new Option("GitHub Copilot", "copilot"));
  document.getElementById("llm-model-status").textContent = "Provider for guest generation";

  const attachmentControls = [fileInput, addSource, removeSource];
  const guestControls = new Set([
    ...attachmentControls,
    generate,
    document.getElementById("close-requirement-source"),
  ]);
  const blockedControl = "input, textarea, select, button:not([data-stage])";
  const isBlockedControl = (control) =>
    control.matches(blockedControl) && !guestControls.has(control);

  function updateControls() {
    attachmentControls.forEach((control) => {
      control.disabled = generationLocked;
    });
    generate.disabled = generationLocked || !attachedFile;
  }

  window.addEventListener("guest-requirement-file", ({ detail }) => {
    if (generationLocked) return;
    attachedFile = detail;
    status.textContent = attachedFile ? `${attachedFile.name} attached.` : "";
    updateControls();
  });

  function item(tag, value) {
    const element = document.createElement(tag);
    element.textContent = value;
    return element;
  }

  function renderStories(stories) {
    storiesPanel.replaceChildren(item("h2", "Stories"));
    for (const story of stories) {
      const criteria = document.createElement("ul");
      criteria.append(...story.acceptance_criteria.map((text) => item("li", text)));
      storiesPanel.append(
        item("h3", `${story.id} · ${story.title}`),
        item("p", story.narrative),
        criteria,
      );
    }
  }

  function renderCases(cases) {
    casesPanel.replaceChildren(item("h2", "Manual test cases"));
    for (const [index, testCase] of cases.entries()) {
      const steps = document.createElement("ol");
      for (const step of testCase.steps) {
        const entry = item("li", step.action);
        entry.append(item("p", `Expected result: ${step.expected_result}`));
        steps.append(entry);
      }
      casesPanel.append(
        item("h3", `${index + 1}. ${testCase.title}`),
        item("p", `Story ${testCase.story_id}`),
        steps,
      );
    }
  }

  form.addEventListener(
    "submit",
    async (event) => {
      event.preventDefault();
      event.stopImmediatePropagation();
      if (!attachedFile || generationLocked) return;
      const data = new FormData();
      data.append("file", attachedFile);
      generationLocked = true;
      updateControls();
      status.textContent = "Generating stories and test cases…";
      try {
        const response = await fetch("/api/workflow/guest-generation", {
          method: "POST",
          body: data,
        });
        const result = await response.json();
        if (!response.ok) {
          status.textContent =
            typeof result.detail === "string" ? result.detail : "Guest generation failed.";
          generationLocked = response.status === 429;
          updateControls();
          return;
        }
        renderStories(result.stories);
        renderCases(result.test_cases);
        status.textContent = `Generated ${result.stories.length} stories and ${result.test_cases.length} manual test cases.`;
        window.navigateWorkspace("/?view=stories");
      } catch {
        status.textContent = "Guest generation is unavailable. Please try again.";
        generationLocked = false;
        updateControls();
      }
    },
    true,
  );

  function restrictControls() {
    workspace.querySelectorAll(blockedControl).forEach((control) => {
      if (!isBlockedControl(control)) return;
      if (!control.disabled) control.disabled = true;
      control.title = "Sign in to use this workspace control.";
    });
    document.querySelectorAll("a[href]").forEach((link) => {
      if (link.origin !== location.origin || ["/", "/login"].includes(link.pathname)) return;
      link.hidden = true;
      link.style.display = "none";
    });
  }
  restrictControls();
  new MutationObserver(restrictControls).observe(workspace, {
    childList: true,
    subtree: true,
    attributes: true,
    attributeFilter: ["disabled"],
  });
  document.addEventListener(
    "submit",
    (event) => {
      if (event.target === form) return;
      event.preventDefault();
      event.stopImmediatePropagation();
    },
    true,
  );
  document.addEventListener(
    "click",
    (event) => {
      const control = event.target.closest("button, a");
      if (!control) return;
      const forbiddenAction = workspace.contains(control) && isBlockedControl(control);
      const forbiddenLink =
        control.matches("a[href]") &&
        control.origin === location.origin &&
        !["/", "/login"].includes(control.pathname);
      if (forbiddenAction || forbiddenLink) {
        event.preventDefault();
        event.stopImmediatePropagation();
      }
    },
    true,
  );
})();
