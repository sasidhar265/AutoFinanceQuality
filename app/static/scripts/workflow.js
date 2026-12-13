/* Intent-first task input with reviewed handoffs for explicitly requested artifacts. */
(() => {
  const state = {
    request: null,
    stories: null,
    scenarios: null,
    storiesReviewed: false,
    acceptedStories: new Map(),
    jiraStories: new Map(),
    dirtyStories: new Set(),
    scenariosReviewed: false,
    acceptedScenarios: new Map(),
    dirtyScenarios: new Set(),
    busy: false,
    plan: null,
    runReport: null,
    stage: 1,
    testPlan: null,
    testPlanDraft: null,
    readiness: null,
  };
  let savedBaReport = null;
  let savedRequirementsReport = null;
  let cachedIntent = null;
  let websiteSource = null;
  const stages = new Map(window.workflowStages.map(({ id, view }) => [view, id]));
  const tabs = [...document.querySelectorAll("[data-stage]")];
  const workspace = document.querySelector(".stage-workspace");
  workspace.before(document.querySelector('.studio-layout[data-quality-view="requirements"]'));
  $("stage-panel-4").insertBefore($("results"), $("review-cases"));
  const status = (message) => {
    $("stage-status").textContent = message;
    $("status").textContent = message;
  };
  function show(stage, focus = true) {
    const view = window.workflowStages.find(({ id }) => id === stage).view;
    const targetUrl = window.workflowStageUrl(view);
    if (window.roleCanNavigate && !window.roleCanNavigate(targetUrl)) return;
    if (
      window.navigateWorkspace &&
      (location.pathname !== "/" || document.body.dataset.qualityView !== view)
    ) {
      window.navigateWorkspace(targetUrl, focus);
      if (focus) $(`stage-tab-${stage}`).focus({ preventScroll: true });
      return;
    }
    state.stage = stage;
    workspace.hidden = stage === 1 || stage === 6;
    tabs.forEach((tab) => {
      const active = Number(tab.dataset.stage) === stage;
      tab.setAttribute("aria-selected", String(active));
      tab.tabIndex = active ? 0 : -1;
      const panel = $(`stage-panel-${tab.dataset.stage}`);
      if (panel) panel.hidden = !active;
      if (active && focus) tab.focus({ preventScroll: true });
      const strip = tab.parentElement;
      if (active && strip.getClientRects().length && strip.scrollWidth > strip.clientWidth) {
        const left = tab.offsetLeft - strip.offsetLeft;
        if (left < strip.scrollLeft) strip.scrollLeft = left;
        else if (left + tab.offsetWidth > strip.scrollLeft + strip.clientWidth)
          strip.scrollLeft = left + tab.offsetWidth - strip.clientWidth;
      }
    });
    if (stage === 5 && suite) {
      if (!$("stage-manual").children.length) manualMarkup();
      if (canPlanAutomation())
        work("Loading feature execution plan…", refreshExecution, "execution-plan");
      sync();
    }
  }
  // Keep every permitted stage reachable when the tab strip overflows.
  const strip = document.querySelector(".stage-tabs");
  const picker = document.createElement("select");
  picker.id = "stage-picker";
  picker.setAttribute("aria-label", "Jump to workflow stage");
  document.querySelector(".stage-navigation-heading").append(picker);
  function syncStagePicker() {
    const allowed = window.workflowStages.filter(
      ({ id, view }) =>
        !$("stage-tab-" + id).hasAttribute("data-role-hidden") &&
        window.roleCanNavigate?.(window.workflowStageUrl(view)) !== false,
    );
    picker.replaceChildren(
      ...allowed.map(
        (stage, index) =>
          new Option(
            `${index + 1} of ${allowed.length} · ${window.workflowStageTitle(stage)}`,
            stage.view,
          ),
      ),
    );
    picker.value = document.body.dataset.qualityView;
    picker.hidden = allowed.length < 2 || strip.scrollWidth <= strip.clientWidth + 1;
    if (!picker.hidden) {
      const active = strip.querySelector('[aria-selected="true"]');
      if (!active) return;
      const bounds = strip.getBoundingClientRect();
      const tab = active.getBoundingClientRect();
      if (tab.left < bounds.left || tab.right > bounds.right)
        strip.scrollLeft += tab.left - bounds.left;
    }
  }
  picker.addEventListener("change", () => show(stages.get(picker.value)));
  new ResizeObserver(syncStagePicker).observe(strip);
  window.addEventListener("workspace-role-ready", syncStagePicker);
  window.addEventListener("workspace-page-changed", syncStagePicker);
  syncStagePicker();
  tabs.forEach((tab) => {
    tab.onclick = () => show(Number(tab.dataset.stage), false);
    tab.onkeydown = (event) => {
      const available = tabs.filter((item) => !item.hasAttribute("data-role-hidden"));
      const position = available.indexOf(tab);
      const next = {
        ArrowRight: (position + 1) % available.length,
        ArrowLeft: (position + available.length - 1) % available.length,
        Home: 0,
        End: available.length - 1,
      }[event.key];
      if (next !== undefined) {
        event.preventDefault();
        show(Number(available[next].dataset.stage));
      }
    };
  });
  function emptyOutput(title, description, stage, action) {
    return `<div class="stage-empty"><span class="stage-empty-icon" aria-hidden="true">◇</span>
      <h3>${esc(title)}</h3><p>${esc(description)}</p>
      <button class="secondary" type="button" data-open-stage="${stage}">${esc(action)} →</button></div>`;
  }
  workspace.addEventListener("click", (event) => {
    const action = event.target.closest("[data-open-stage]");
    if (action) show(Number(action.dataset.openStage));
  });
  function outcomeClass(value) {
    return (
      {
        passed: "passed",
        failed: "failed",
        error: "failed",
        blocked: "blocked",
        skipped: "skipped",
        notexecuted: "skipped",
        "not-run": "skipped",
      }[String(value).toLowerCase()] || "unknown"
    );
  }
  const canRunAutomation = () => window.workspaceCapabilities?.automation ?? true;
  const hasAutomationCases = () =>
    suite?.test_cases.some((item) => item.execution_mode === "automation");
  const canPlanAutomation = () => canRunAutomation() && hasAutomationCases();
  const needsTestScripts = () =>
    document.body.dataset.role === "non_functional_tester" &&
    ["performance", "database"].includes(reviewSourceRequest?.manual_testing_type);
  const planningDestination = () => (state.storiesReviewed ? 3 : state.stories ? 2 : 1);
  const readinessFields = [
    "execution-build",
    "execution-environment",
    "execution-suite-reviewed",
    "execution-data-ready",
  ];
  const planFields = ["plan-scope", "plan-risks", "plan-exit-criteria"];
  const planBulletPrefix = /^(?:[-*•]|\d+[.)])(?:\s+|$)/;
  function planPoints(value) {
    const lines = value
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean);
    if (lines.length === 1 && !planBulletPrefix.test(lines[0]) && Intl.Segmenter) {
      const sentences = new Intl.Segmenter(undefined, { granularity: "sentence" });
      return Array.from(sentences.segment(lines[0]), ({ segment }) => segment.trim());
    }
    return lines.map((line) => line.replace(planBulletPrefix, "")).filter(Boolean);
  }
  const formatPlanPoints = (value) =>
    planPoints(value)
      .map((point) => `• ${point}`)
      .join("\n");
  function renderPlanPoints(id, value) {
    const list = document.createElement("ul");
    for (const point of planPoints(value)) {
      const item = document.createElement("li");
      item.textContent = point;
      list.append(item);
    }
    $(id).replaceChildren(list);
  }
  const canEvaluatePlan = () => window.workspaceCapabilities?.test_completion === true;
  const hasPlanSource = () =>
    Boolean(state.request || attachedFile || $("description").value.trim().length >= 10);
  const clearPlanApproval = () => {
    $("approve-test-plan").checked = false;
  };
  function clearTestPlan() {
    state.testPlan = null;
    state.testPlanDraft = null;
    planFields.forEach((id) => {
      $(id).value = "";
    });
    $("test-plan-evaluation").value = "";
    $("test-plan-status").textContent = "";
    clearPlanApproval();
  }
  function syncPlanReview() {
    const draft = state.testPlanDraft;
    $("draft-test-plan").disabled = state.busy || Boolean(activeGeneration) || !hasPlanSource();
    $("test-plan-review").hidden = !(draft || state.testPlan?.knowledge);
    $("test-plan-lead-controls").hidden = !canEvaluatePlan();
    $("test-plan-evaluation-label").textContent = canEvaluatePlan()
      ? "Evaluation notes"
      : "Feedback received from your test lead";
    const knowledge = draft || state.testPlan?.knowledge;
    $("test-plan-knowledge").hidden = !knowledge;
    $("test-plan-sources").textContent = knowledge?.knowledge_sources.join(", ") || "";
    $("test-plan-limitations").textContent = knowledge?.knowledge_limitations.join(" ") || "";
  }
  function draftTestPlan() {
    if (!hasPlanSource()) return;
    return work(
      "Drafting scope, risks and exit criteria…",
      async (current) => {
        const options = readTestOptions();
        const source = state.request || (await readRequirementSource(current));
        const draft = await post("test-plan", {
          request: requestOptions(source, options),
          stories: state.storiesReviewed ? state.stories : null,
        });
        current();
        state.testPlanDraft = { ...draft, options };
        [draft.scope, draft.risks, draft.exit_criteria].forEach((value, index) => {
          $(planFields[index]).value = formatPlanPoints(value);
        });
        clearPlanApproval();
        $("test-plan-evaluation").value = "";
        $("test-plan-status").textContent = "AI draft ready for test lead evaluation.";
        status("AI test plan drafted. Ask a test lead to evaluate it.");
        recordOperationResult("test-plan", draft);
        saveWorkspaceDraft();
      },
      "test-plan",
    );
  }
  $("draft-test-plan").onclick = draftTestPlan;
  $("copy-test-plan-review").onclick = async () => {
    const [scope, risks, exitCriteria] = planFields.map((id) => formatPlanPoints($(id).value));
    const { output, type } = readTestOptions();
    const sources = $("test-plan-sources").textContent;
    const limitations = $("test-plan-limitations").textContent;
    try {
      await navigator.clipboard.writeText(
        `Please evaluate this draft test plan. Confirm the scope and exclusions, risk priorities, and the evidence needed for each exit criterion.\n\nTest output: ${output}\nTesting type: ${type}\n\nScope\n${scope}\n\nRisks and priorities\n${risks}\n\nExit criteria\n${exitCriteria}\n\nKnowledge supplied\n${sources}\n${limitations}`,
      );
      $("test-plan-status").textContent =
        "Evaluation request copied. Share it with your test lead.";
    } catch {
      $("test-plan-status").textContent =
        "Clipboard unavailable. Select and copy the draft fields to share them.";
    }
  };
  [...planFields, "output-target", "manual-testing-type", "test-plan-evaluation"].forEach((id) =>
    $(id).addEventListener("input", clearPlanApproval),
  );
  function readReadiness() {
    return {
      build: $("execution-build").value.trim(),
      environment: $("execution-environment").value.trim(),
      reviewed: $("execution-suite-reviewed").checked,
      dataReady: $("execution-data-ready").checked,
    };
  }
  function isExecutionReady() {
    return (
      state.readiness &&
      Object.entries(readReadiness()).every(([key, value]) => state.readiness[key] === value)
    );
  }
  function restoreReadiness() {
    const {
      build = "",
      environment = "",
      reviewed = false,
      dataReady = false,
    } = state.readiness || {};
    $("execution-build").value = build;
    $("execution-environment").value = environment;
    $("execution-suite-reviewed").checked = reviewed;
    $("execution-data-ready").checked = dataReady;
    syncReadiness();
  }
  function syncReadiness() {
    $("execution-readiness-form").hidden = !suite;
    const ready = isExecutionReady();
    $("execution-readiness-status").textContent = ready
      ? `Ready for ${state.readiness.build} in ${state.readiness.environment}.`
      : "Confirm the reviewed suite, target and test data before recording results or running tests.";
    const manual = $("save-stage-manual");
    if (manual) manual.disabled = state.busy || !ready;
    $("stage-run").disabled = state.busy || !ready || !state.plan?.ready || !canRunAutomation();
  }
  readinessFields.forEach((id) => $(id).addEventListener("input", syncReadiness));
  $("execution-readiness-form").addEventListener("submit", (event) => {
    event.preventDefault();
    if (!suite || state.busy) return;
    const readiness = readReadiness();
    if (!readiness.build || !readiness.environment || !readiness.reviewed || !readiness.dataReady) {
      $("execution-readiness-status").textContent =
        "Enter a build and environment and confirm both checks.";
      return;
    }
    if (
      state.readiness &&
      (state.readiness.build !== readiness.build ||
        state.readiness.environment !== readiness.environment)
    ) {
      executionSummary = null;
      state.runReport = null;
      $("stage-execution-results").replaceChildren();
      manualMarkup();
    }
    state.readiness = readiness;
    sync();
    saveWorkspaceDraft();
  });
  $("test-planning-form").addEventListener("submit", (event) => {
    event.preventDefault();
    if (state.busy || activeGeneration) return;
    const values = planFields.map((id) => formatPlanPoints($(id).value));
    const [scope, risks, exitCriteria] = values;
    if (!scope || !risks || !exitCriteria) {
      $("test-plan-status").textContent = "Enter scope, risks and exit criteria.";
      return;
    }
    const previous = state.testPlan;
    const options = readTestOptions();
    const evaluation = $("test-plan-evaluation").value.trim();
    const draftOptions = state.testPlanDraft?.options || (previous?.knowledge && previous.options);
    if (
      draftOptions &&
      (draftOptions.output !== options.output || draftOptions.type !== options.type)
    ) {
      $("test-plan-status").textContent =
        "Test output or type changed. Use Draft with AI to update the plan before review.";
      return;
    }
    const revised =
      state.testPlanDraft ||
      (previous?.knowledge &&
        (scope !== formatPlanPoints(previous.scope) ||
          risks !== formatPlanPoints(previous.risks) ||
          exitCriteria !== formatPlanPoints(previous.exitCriteria) ||
          evaluation !== previous.evaluation));
    if (revised && (!evaluation || (canEvaluatePlan() && !$("approve-test-plan").checked))) {
      $("test-plan-status").textContent = canEvaluatePlan()
        ? "Record your evaluation and approve the AI draft before continuing."
        : "Share the draft with your test lead and record their feedback before continuing.";
      saveWorkspaceDraft();
      return;
    }
    const previousOptions = previous?.options || sourceTestOptions(reviewSourceRequest);
    const changed =
      previousOptions &&
      (previousOptions.output !== options.output || previousOptions.type !== options.type);
    const knowledge = state.testPlanDraft || previous?.knowledge;
    state.testPlan = { scope, risks, exitCriteria, options, evaluation, knowledge };
    values.forEach((value, index) => {
      $(planFields[index]).value = value;
    });
    if (
      (state.scenarios || suite) &&
      (changed ||
        (previous &&
          (formatPlanPoints(previous.scope) !== scope ||
            formatPlanPoints(previous.risks) !== risks)))
    ) {
      revision += 1;
      savedRequirementsReport = null;
      $("requirements-validation-report").hidden = true;
      invalidate(3);
      status("Test plan changed. Regenerate scenario coverage and review the new results.");
    }
    $("test-plan-status").textContent = evaluation
      ? "Test lead evaluation recorded."
      : "Test plan saved for this workspace draft.";
    state.testPlanDraft = null;
    clearPlanApproval();
    saveWorkspaceDraft();
    sync();
    show(planningDestination());
  });
  window.workspaceTestExitCriteria = () => formatPlanPoints(state.testPlan?.exitCriteria || "");
  window.workspacePlannedTestOutput = () => state.testPlan?.options?.output;
  function sync() {
    syncPlanReview();
    document.querySelector(".story-approval-toolbar").hidden = !state.stories;
    document.querySelector(".scenario-approval-toolbar").hidden = !state.scenarios;
    if (!suite && !$("stage-execution-list").children.length) {
      $("stage-execution-list").innerHTML = emptyOutput(
        "Prepare your first test run",
        "Create and review test cases to see the execution plan and available actions.",
        4,
        "Review test cases",
      );
    }
    workspace.hidden = state.stage === 1 || state.stage === 6;
    syncGenerateAvailability();
    $("generate").disabled ||= state.busy;
    $("validate-requirements").disabled = state.busy || Boolean(activeGeneration);
    $("ba-review").disabled = state.busy || Boolean(activeGeneration);
    const hasStorySource =
      state.request || attachedFile || $("description").value.trim().length >= 10;
    $("stage-stories").disabled =
      state.busy || Boolean(activeGeneration) || !hasStorySource || Boolean(state.stories);
    $("stage-stories").textContent = state.stories ? "Stories created ✓" : "Create stories →";
    $("stage-stories").title = state.stories
      ? "Stories are already created. Change the requirements to create new stories."
      : "Create stories from the current requirements";
    $("review-stories").disabled = state.busy || !allStoriesAccepted();
    $("next-story-review").hidden = !state.stories || allStoriesAccepted();
    $("next-story-review").disabled = state.busy;
    $("story-review-progress").textContent = state.dirtyStories.size
      ? "Update or discard unsaved story edits before continuing."
      : allStoriesAccepted()
        ? "All stories accepted."
        : state.stories
          ? `${state.acceptedStories.size} of ${state.stories.stories.length} stories accepted. Review the remaining stories individually or approve a selection.`
          : "Select and accept stories to continue.";
    document.querySelectorAll("[data-story-index]").forEach((card) => {
      const story = state.stories.stories[Number(card.dataset.storyIndex)];
      const accepted = state.acceptedStories.has(story.id);
      const dirty = state.dirtyStories.has(story.id);
      card.querySelector(".story-check").disabled = state.busy || dirty;
      if (dirty) card.querySelector(".story-check").checked = false;
      card.querySelector(".story-accept").disabled = state.busy || accepted || dirty;
      card.querySelector(".story-accept").textContent = accepted ? "Accepted" : "Accept story";
      card.querySelector(".story-review-state").textContent = dirty
        ? "Unsaved edits"
        : accepted
          ? "Accepted"
          : "Review required";
      card
        .querySelectorAll("textarea, .story-save, .story-cancel-edit, .story-open-edit")
        .forEach((control) => (control.disabled = state.busy));
    });
    const available = [...document.querySelectorAll(".story-check:not(:disabled)")];
    const selected = available.filter((checkbox) => checkbox.checked);
    $("select-all-stories").disabled = state.busy || !available.length;
    $("select-all-stories").checked = available.length > 0 && selected.length === available.length;
    $("select-all-stories").indeterminate =
      selected.length > 0 && selected.length < available.length;
    $("story-selection-count").textContent = `${selected.length} selected`;
    $("accept-selected-stories").disabled =
      state.busy ||
      !selected.some(
        (checkbox) =>
          !state.acceptedStories.has(
            state.stories.stories[Number(checkbox.closest("[data-story-index]").dataset.storyIndex)]
              .id,
          ),
      );
    $("story-jira-open").disabled = state.busy || !selectedApprovedStories().length;
    $("stories-accepted-by").disabled = state.busy;
    $("stage-scenarios").disabled =
      state.busy || !state.storiesReviewed || !state.testPlan || Boolean(state.scenarios);
    const planDestination = { 1: "requirements", 2: "stories", 3: "scenarios" }[
      planningDestination()
    ];
    $("save-test-plan").textContent = `Save plan and continue to ${planDestination} →`;
    syncTestOptionsSummary(
      "scenario",
      state.testPlan ? state.testPlan.options || readTestOptions() : null,
    );
    syncTestOptionsSummary(
      "case",
      suite && reviewSourceRequest
        ? sourceTestOptions(reviewSourceRequest)
        : state.testPlan
          ? state.testPlan.options || readTestOptions()
          : null,
    );
    $("scenario-planning-link").hidden = Boolean(state.testPlan);
    $("scenario-test-plan").hidden = !state.testPlan;
    if (state.testPlan) {
      renderPlanPoints("scenario-plan-scope", state.testPlan.scope);
      renderPlanPoints("scenario-plan-risks", state.testPlan.risks);
      renderPlanPoints("scenario-plan-exit-criteria", state.testPlan.exitCriteria);
    }
    $("stage-scenarios").textContent = state.scenarios
      ? "Scenarios created ✓"
      : "Create scenarios →";
    $("review-scenarios").disabled = state.busy || !allScenariosAccepted();
    $("accept-scenarios").disabled =
      state.busy ||
      !state.scenarios ||
      Boolean(state.dirtyScenarios.size) ||
      allScenariosAccepted();
    $("scenario-review-progress").textContent = state.dirtyScenarios.size
      ? "Update or discard unsaved scenario edits before approval."
      : state.scenarios
        ? `${state.acceptedScenarios.size} of ${state.scenarios.scenarios.length} scenarios approved`
        : "";
    $("scenarios-accepted-by").disabled = state.busy;
    $("scenario-cards")
      .querySelectorAll("[data-scenario-index]")
      .forEach((card) => {
        const scenario = state.scenarios.scenarios[Number(card.dataset.scenarioIndex)];
        card.querySelector(".scenario-review-state").textContent = state.dirtyScenarios.has(
          scenario.id,
        )
          ? "Unsaved edits"
          : state.acceptedScenarios.has(scenario.id)
            ? `Approved by ${state.acceptedScenarios.get(scenario.id)}`
            : "Review required";
        card.querySelector(".scenario-open-edit").disabled = state.busy;
      });
    $("stage-cases").disabled = state.busy || !state.scenariosReviewed || Boolean(suite);
    $("stage-cases").textContent = suite ? "Test cases created ✓" : "Create test cases →";
    $("review-cases").disabled = state.busy || !suite;
    $("review-cases").textContent = needsTestScripts()
      ? "Prepare test scripts →"
      : canPlanAutomation()
        ? "Prepare automation pack →"
        : "Continue to execution →";
    document.querySelectorAll("[data-execution-plan]").forEach((element) => {
      element.hidden = Boolean(suite) && !canPlanAutomation();
    });
    $("stage-refresh-execution").disabled = state.busy || !canPlanAutomation();
    syncReadiness();
    const outputCounts = [
      null,
      state.stories?.stories.length,
      state.scenarios?.scenarios.length,
      suite?.test_cases.length,
      null,
    ];
    tabs.forEach((tab) => {
      const i = Number(tab.dataset.stage) - 1;
      const badge = tab.querySelector(".stage-count");
      badge.hidden = outputCounts[i] == null;
      badge.textContent = outputCounts[i] ?? "";
    });
    tabs.forEach((tab) =>
      tab.classList.toggle(
        "complete",
        Boolean(
          [
            state.request,
            state.storiesReviewed,
            state.scenariosReviewed,
            suite,
            executionSummary || state.runReport,
            null,
            savedBaReport || savedRequirementsReport?.status === "aligned",
            state.testPlan,
          ][Number(tab.dataset.stage) - 1],
        ),
      ),
    );
  }
  function invalidate(from) {
    if (from <= 1) state.request = null;
    if (from <= 2) {
      if (state.stories) clearTestPlan();
      state.stories = null;
      state.storiesReviewed = false;
      $("story-cards").innerHTML = emptyOutput(
        "Your stories will appear here",
        "Generate stories from your current requirements.",
        1,
        "Review requirements",
      );
      state.acceptedStories.clear();
      state.jiraStories.clear();
      state.dirtyStories.clear();
      storyReviewerError(false);
    }
    if (from <= 3) {
      state.scenarios = null;
      state.scenariosReviewed = false;
      state.acceptedScenarios.clear();
      state.dirtyScenarios.clear();
      $("scenario-cards").innerHTML = emptyOutput(
        "Build coverage from approved stories",
        "Review and approve stories before creating scenarios.",
        2,
        "Review stories",
      );
    }
    suite = null;
    state.readiness = null;
    restoreReadiness();
    validationReport = null;
    reviewSourceRequest = null;
    executionSummary = null;
    resetSuiteFiles();
    $("results").classList.add("hidden");
    $("stage-case-empty").hidden = false;
    state.plan = null;
    state.runReport = null;
    $("stage-manual").replaceChildren();
    $("stage-execution-list").replaceChildren();
    $("stage-execution-results").replaceChildren();
    $("stage-execution-reason").textContent = "Create test cases first.";
    sync();
  }
  let revision = 0;
  let latestBrdText = null;
  function sourceChanged() {
    cachedIntent = null;
    clearTestPlan();
    if (window.generatedSuitePack) resetSuiteFiles();
    else window.clearWebsiteFramework?.();
    document.getElementById("task-interpretation")?.remove();
    if (websiteSource && !$("description").value.includes(websiteSource.description))
      websiteSource = null;
    savedBaReport = null;
    savedRequirementsReport = null;
    revision += 1;
    syncAgentWorkflow();
    latestBrdText = null;
    $("ba-report").hidden = true;
    $("ba-status").textContent =
      "Select Review BRD when you’re ready to evaluate the current source.";
    $("requirements-validation-report").hidden = true;
    if (!state.request && !suite) {
      sync();
      return;
    }
    invalidate(1);
    status("Input changed. Select Run task to start again with the current task.");
  }
  ["description", "business-rules", "requirement-file", "business-rules-file"].forEach((id) =>
    $(id).addEventListener("input", sourceChanged),
  );
  ["file-remove", "rule-file-remove", "load-jira", "clear-business-rules"].forEach((id) =>
    $(id).addEventListener("click", sourceChanged),
  );
  window.addEventListener("workspace-source-replaced", sourceChanged);
  ["finance-domain-product", "finance-domain-journey"].forEach((id) =>
    $(id)?.addEventListener("change", sourceChanged),
  );
  $("llm-model").addEventListener("change", () => {
    revision += 1;
    invalidate(4);
  });
  async function work(message, task, kind = null) {
    if (state.busy || activeGeneration) return;
    const operation = kind
      ? {
          requestId: crypto.randomUUID(),
          controller: new AbortController(),
          cancelled: false,
          background: false,
          kind,
          initiator: document.activeElement,
        }
      : null;
    if (operation) {
      activeGeneration = operation;
      operation.cancel = async () => {
        if (operation.cancelled) return;
        operation.cancelled = true;
        operation.controller.abort();
        hideGenerationOverlay();
        status(`${generationStages[kind].label} cancelled.`);
        if (kind === "execution" && state.plan) {
          state.plan.runStatus = "Run cancelled · partial results unavailable";
          renderPlan();
        }
        try {
          const response = await fetch(
            `/api/generation/${encodeURIComponent(operation.requestId)}/cancel`,
            { method: "POST" },
          );
          if (!response.ok) throw await responseError(response);
        } catch {
          addNotification(
            "Cancellation could not be confirmed",
            "The local request was stopped, but the server could not confirm cancellation.",
            "error",
          );
        }
      };
      $("stop-generation").classList.remove("hidden");
      startLifecycleFeed(operation.requestId);
      showGenerationOverlay(kind);
    }
    state.busy = true;
    sync();
    status(message);
    const version = revision;
    const current = () => {
      if (operation?.cancelled)
        throw new DOMException(`${generationStages[kind].label} cancelled.`, "AbortError");
      if (version !== revision)
        throw new Error(
          "Inputs changed during this operation. Retry using the current requirements.",
        );
    };
    let outcome = "Completed";
    try {
      await task(current);
    } catch (error) {
      outcome = operation?.cancelled ? "Cancelled" : "Failed";
      generationFailureMessage = operation?.cancelled ? null : error.message;
      status(operation?.cancelled ? `${generationStages[kind].label} cancelled.` : error.message);
      if (kind === "ba-review")
        $("ba-status").textContent = operation?.cancelled ? "BA review cancelled." : error.message;
    } finally {
      if (operation) {
        await stopLifecycleFeed(operation.requestId);
        finishAgentWorkflow(outcome);
        activeGeneration = null;
        $("stop-generation").classList.add("hidden");
        hideGenerationOverlay();
      }
      state.busy = false;
      sync();
      if (operation && !operation.background) operation.initiator?.focus();
    }
  }
  const transportOptions = () =>
    activeGeneration?.kind
      ? { requestId: activeGeneration.requestId, signal: activeGeneration.controller.signal }
      : {};
  const post = async (path, body) => {
    const result = await (await api(`/api/workflow/${path}`, body, transportOptions())).json();
    if (["ba-review", "stories", "scenarios", "test-cases"].includes(path))
      recordOperationResult(path, result);
    if (path === "execution-plan") recordOperationResult(path, result);
    if (path === "execute") recordOperationResult("execution", result);
    if (path === "test-cases") recordSuiteValidation(result.validation, result.suite);
    return result;
  };
  function readTestOptions() {
    return { output: $("output-target").value, type: $("manual-testing-type").value };
  }
  function sourceTestOptions(source) {
    if (!source) return null;
    const type = source.manual_testing_type;
    const output = ["performance", "database"].includes(type)
      ? "non_functional"
      : source.generation_target;
    return { output, type };
  }
  function prefillTestOptions(intent) {
    const { output, type } = sourceTestOptions({
      generation_target: intent.generation_target,
      manual_testing_type: intent.testing_type,
    });
    const outputControl = $("output-target");
    if (intent.workflow === "clarify" && output === "auto" && type) outputControl.value = "";
    if ([...outputControl.options].some((option) => option.value === output)) {
      outputControl.value = output;
      syncManualTestingType();
    }
    const typeControl = $("manual-testing-type");
    if ([...typeControl.options].some((option) => option.value === type)) typeControl.value = type;
    else if (intent.workflow === "clarify" && output !== "auto") typeControl.value = "";
    saveWorkspaceDraft();
  }
  function requestOptions(
    source = state.request,
    options = state.testPlan?.options || readTestOptions(),
  ) {
    const target = options.output === "non_functional" ? "manual" : options.output || "auto";
    return {
      ...source,
      ...sourceFinanceContext(),
      generation_target: target,
      output_format: target === "manual" ? "normal" : "bdd",
      manual_testing_type: options.type || "api",
      llm_model: $("llm-model").value || "auto-fallback",
    };
  }
  function plannedRequest() {
    const request = requestOptions();
    const { scope, risks, exitCriteria } = state.testPlan;
    return {
      ...request,
      additional_context: [
        request.additional_context,
        "REVIEWED TEST PLAN",
        `Scope: ${scope}`,
        `Risks and priorities: ${risks}`,
        `Exit criteria: ${exitCriteria}`,
      ]
        .filter(Boolean)
        .join("\n"),
    };
  }
  function syncTestOptionsSummary(id, options) {
    $(`${id}-test-options`).hidden = !options;
    if (!options) return;
    const output = [...$("output-target").options].find(
      (option) => option.value === options.output,
    )?.text;
    const testing = {
      api: "API testing",
      ui: "UI testing",
      performance: "Performance testing",
      database: "Database testing",
    };
    $(`${id}-test-options-label`).textContent = [output, testing[options.type]]
      .filter(Boolean)
      .join(" · ");
  }
  function sourceFinanceContext() {
    if (websiteSource || window.workspaceDomain?.finance === false)
      return { finance_calculation: null, finance_product_id: null, finance_journey_ids: [] };
    return {
      finance_calculation: window.financeCalculationContext?.() || null,
      finance_product_id: $("finance-domain-product")?.value || null,
      finance_journey_ids: $("finance-domain-journey")?.value
        ? [$("finance-domain-journey").value]
        : [],
    };
  }
  async function readRequirementSource(current) {
    await window.workspaceDomainReady;
    current();
    let description = $("description").value.trim();
    let uploadedBrdText = null;
    let uploadedBrdReceipt = null;
    const selected = attachedFile;
    if (selected) {
      const form = new FormData();
      form.append("file", selected);
      const result = await (
        await upload("/api/workflow/requirements/document", form, transportOptions())
      ).json();
      current();
      description = [description, result.description].filter(Boolean).join("\n\n");
      uploadedBrdText = result.description;
      uploadedBrdReceipt = result.uploaded_brd_receipt;
      latestBrdText = uploadedBrdText;
    }
    if (description.length < 10)
      throw new Error("Enter at least 10 characters or attach a readable BRD.");
    if (description.length > 30000)
      throw new Error("Split the requirements into batches of at most 30,000 characters.");
    current();
    let businessRules;
    try {
      await resolveBusinessRules(transportOptions());
      current();
      businessRules = parseBusinessRules();
    } catch (error) {
      current();
      $("rule-control").open = true;
      $("rule-save-state").textContent = error.message;
      show(stages.get("brd-validation"), false);
      throw error;
    }
    return {
      description,
      generation_target: selectedGenerationTarget(),
      manual_testing_type: $("manual-testing-type").value || "api",
      business_rules: businessRules,
      llm_model: $("llm-model").value || "auto-fallback",
      additional_context: "",
      ...sourceFinanceContext(),
      uploaded_brd_text: uploadedBrdText,
      uploaded_brd_receipt: uploadedBrdReceipt,
      website_source_text: websiteSource?.description || null,
      website_source_receipt: websiteSource?.website_source_receipt || null,
    };
  }
  function renderRequirementsValidation(report) {
    savedRequirementsReport = report;
    recordReturnedEvidence(
      "Requirements Validation Agent",
      report.status,
      `Returned alignment report: ${report.message} Regulatory compliance: ${report.regulatory_compliance || "not assessed"}.`,
      (report.sources || []).map(
        (s) => `${s.title || s.id} · ${s.id} · v${s.version || "not supplied"}`,
      ),
    );
    const panel = $("requirements-validation-report");
    panel.closest("details").open = true;
    panel.hidden = false;
    panel.dataset.status = report.status;
    const brdText =
      latestBrdText || (attachedFile ? Object.values(report.requirements || {}).join("\n") : "");
    const findings = (report.findings || []).filter((finding) => finding.status !== "aligned");
    const suggestions = findings
      .map(
        (finding) =>
          `<li><b>${esc(finding.requirement_id)} · ${esc(finding.status)}</b><p>${esc(finding.reason)}</p><p><strong>Suggested fix:</strong> ${esc(finding.suggested_change || "Review this requirement with the business owner and clarify the expected behavior.")}</p>${(finding.evidence || []).map((source) => `<blockquote>${esc(source.source_id)}: ${esc(source.quote)}</blockquote>`).join("")}</li>`,
      )
      .join("");
    const uploadHelp = report.message.includes("verification failed")
      ? "The uploaded document could not be verified. Re-upload the BRD and validate again."
      : "Review the suggested changes with the business owner, update the BRD, then upload it and validate again.";
    const showDraft = report.status === "blocked" && Boolean(brdText);
    panel.innerHTML = `<strong>${esc(report.message)}</strong>${report.status === "blocked" ? `<div class="requirements-fix-guidance"><h4>How to fix the BRD</h4><p>${esc(uploadHelp)}</p>${suggestions ? `<ul>${suggestions}</ul>` : ""}</div>` : ""}${showDraft ? `<div class="requirements-draft-actions"><button type="button" class="secondary" id="preview-brd-draft" aria-expanded="false" aria-controls="brd-draft-preview">Preview proposed BRD</button><button type="button" class="secondary" id="download-brd-draft">Download proposed BRD</button></div><div id="brd-draft-preview" hidden><label for="brd-draft-text">Proposed BRD draft · review and edit before download</label><textarea id="brd-draft-text" spellcheck="true"></textarea><small>Suggestions are review notes. The extracted requirement text is preserved until you edit this draft.</small></div>` : ""}<small>Business alignment assessment · Regulatory compliance not assessed.</small>`;
    if (showDraft) {
      const notes = findings
        .map(
          (finding) =>
            `### ${finding.requirement_id} · ${finding.status}\nCurrent requirement: ${report.requirements?.[finding.requirement_id] || "See the original BRD"}\nReason: ${finding.reason}\nSuggested fix: ${finding.suggested_change || "Clarify the expected behavior with the business owner."}`,
        )
        .join("\n\n");
      const draft = `# Proposed BRD revision\n\n## Extracted requirements\n\n${brdText}\n\n## Validation review notes\n\n${notes || uploadHelp}\n`;
      const preview = panel.querySelector("#brd-draft-preview");
      panel.querySelector("#brd-draft-text").value = draft;
      panel.querySelector("#preview-brd-draft").onclick = (event) => {
        preview.hidden = !preview.hidden;
        event.currentTarget.setAttribute("aria-expanded", String(!preview.hidden));
        if (!preview.hidden) panel.querySelector("#brd-draft-text").focus();
      };
      panel.querySelector("#download-brd-draft").onclick = () => {
        const draftText = panel.querySelector("#brd-draft-text").value;
        if (!draftText.trim() || draftText.length > 50000) {
          status("The proposed BRD must contain 1 to 50,000 characters before download.");
          return;
        }
        try {
          BrdPdf.download(
            draftText,
            `${(attachedFile?.name || "requirements").replace(/\.[^.]+$/, "")}-proposed-brd.pdf`,
          );
        } catch {
          status("The PDF could not be created. Try a shorter BRD draft.");
        }
      };
    }
    if (report.status !== "aligned") state.plan = null;
    sync();
  }
  window.addEventListener("requirements-validation", (event) => {
    renderRequirementsValidation(event.detail);
    if (event.detail.status === "blocked") {
      show(stages.get("brd-validation"), false);
    }
  });
  function renderBaReport(report) {
    savedBaReport = report;
    recordReturnedEvidence(
      "BA Agent review",
      "reported",
      `Returned BA review outcome: ${report.outcome}. Business approval: ${report.business_approval}; regulatory compliance: ${report.regulatory_compliance}. Detailed check events were not received; this displays the final response.`,
      [
        `Document: ${report.document_fingerprint}. Knowledge: ${report.knowledge_fingerprint}.`,
        ...(report.knowledge_sources || []).map(
          (s) =>
            `${s.title} · ${s.id} · v${s.version} · ${s.authority} (available source; citation not inferred)`,
        ),
      ],
    );
    const list = (items) => `<ul>${items.map((item) => `<li>${esc(item)}</li>`).join("")}</ul>`;
    const label = (value) => String(value).replaceAll("_", " ");
    const sourceMap = new Map(report.knowledge_sources.map((source) => [source.id, source]));
    const domain = report.domain_validation;
    const domainChecks = report.domain_checks || [];
    if (domain)
      recordReturnedEvidence(
        "BA domain validation",
        domain.status === "needs_clarification"
          ? "failed"
          : domain.status === "covered"
            ? "passed"
            : "reported",
        `UK guide domain review: ${domain.topics_reviewed} topics reviewed; ${domain.covered} covered, ${domain.gaps} gaps, ${domain.conflicts} potential conflicts, ${domain.not_applicable} outside scope. This is reference guidance, not business approval.`,
        domainChecks.flatMap((check) =>
          check.evidence.map((item) => `${item.source_id}: ${item.quote}`),
        ),
        true,
      );
    const blockers = report.findings.filter((finding) => finding.severity === "blocker").length;
    const majors = report.findings.filter((finding) => finding.severity === "major").length;
    const knowledgeIncomplete =
      (domain?.alignment_unassessable || 0) > 0 || report.knowledge_limitations.length > 0;
    const businessFit =
      report.outcome === "blocked" || blockers
        ? "Blocked for business review"
        : report.outcome !== "ready_for_business_review" ||
            majors ||
            domain?.gaps ||
            domain?.conflicts ||
            report.areas.some((area) => area.status === "gap") ||
            report.open_questions.length
          ? "Needs refinement"
          : knowledgeIncomplete
            ? "Provisional fit — knowledge incomplete"
            : "Ready for business review";
    const alignmentHtml = `<section class="ba-alignment-summary" aria-label="BRD alignment and business fit">
      <div class="ba-summary-grid"><article><span class="section-kicker">Domain alignment</span>
      <h3>${domain?.alignment_percent == null ? "Not assessable" : `${esc(domain.alignment_percent)}%`}</h3>
      <p>${esc(domain?.covered || 0)} covered / ${esc(domain?.alignment_assessable || 0)} assessable in-scope topics.</p>
      <p class="field-help">${esc(domain?.alignment_method || "Alignment score was not reported. Rerun BA review.")} Outside-scope topics are excluded. Missing knowledge is unassessable, rather than a BRD failure.</p>
      <p>${esc(domain?.alignment_unassessable || 0)} topics cannot be assessed because domain knowledge is missing.</p></article>
      <article><span class="section-kicker">Business fit</span><h3>${esc(businessFit)}</h3>
      <p>${esc(blockers)} blockers · ${esc(majors)} major findings · ${esc(report.open_questions.length)} open questions.</p>
      <p class="field-help">Based on the scoped BA outcome, review-area gaps and findings. This assesses requirements readiness, not commercial suitability or business approval.</p>
      ${knowledgeIncomplete ? "<p class='field-help'>Knowledge limitations remain; even 100% alignment is limited to the available references.</p>" : ""}</article></div></section>`;
    const financeReview =
      !report.domain_profile || report.domain_profile === "auto-finance-quotation";
    const domainTitle = financeReview ? "Auto-finance domain validation" : "Domain review";
    const domainHtml = `<section class="ba-domain-validation" aria-label="${domainTitle}">
      <div class="panel-head"><h3>${domainTitle}</h3><div class="story-review-actions"><button type="button" class="secondary" id="open-ba-validation-report">Open report ↗</button><button type="button" class="secondary" id="download-ba-validation-report">Download HTML report</button></div></div>
      ${
        domain
          ? `<p><strong>${esc(label(domain.status))}</strong> · ${esc(domain.topics_reviewed)} relevant ${financeReview ? "guide topics" : "domain topics"} assessed.</p>
      <div class="ba-domain-metrics"><span>${esc(domain.covered)} covered</span><span>${esc(domain.gaps)} gaps</span><span>${esc(domain.conflicts)} potential conflicts</span><span>${esc(domain.not_applicable)} outside scope</span></div>`
          : "<p>No domain validation summary was returned. Run BA review again for topic-level validation.</p>"
      }
      ${
        financeReview
          ? `<p class="field-help">Uses the same reference content as the UK finance guide. Public guidance identifies review questions; approved business policies retain their separate authority.</p>
      <p class="field-help">Review product: ${esc(report.domain_scope?.product || "Unspecified")} · Vehicle: ${esc(report.domain_scope?.vehicle_condition || "Unspecified")} · Functionality: ${esc(report.domain_scope?.journeys?.join(", ") || "Unspecified")}</p>`
          : ""
      }
      <details class="ba-scope-summary"><summary>Scope used for this review</summary>${list(report.domain_scope?.scope_basis || [])}<p>Excluded functionality is not reported as missing.</p>${list(report.domain_scope?.excluded_journeys || [])}</details>
      ${domainChecks
        .map(
          (
            check,
          ) => `<details class="ba-domain-check" data-domain-topic="${esc(check.topic_id)}"><summary><span class="chip">${esc(label(check.status))}</span> ${esc(sourceMap.get(check.topic_id)?.title || check.topic_id)}</summary>
        <p><strong>Points considered:</strong> ${esc(check.reason)}</p><p><strong>Recommendation:</strong> ${esc(check.recommendation)}</p>
        ${check.status === "gap" ? `<p><strong>Gap in:</strong> ${esc(label(check.gap_origin || "brd"))}</p>` : ""}
        ${check.document_quote ? `<blockquote><strong>BRD excerpt:</strong> ${esc(check.document_quote)}</blockquote>` : "<p class='field-help'>No BRD excerpt was reported for this check.</p>"}
        ${check.evidence.map((item) => `<blockquote><strong>${esc(item.source_id)}</strong>: ${esc(item.quote)}</blockquote>`).join("")}
        <p class="field-help">Topic: <code>${esc(check.topic_id)}</code> · Source: <code>${esc(sourceMap.get(check.topic_id)?.path || "Not reported")}</code> · Reference only</p>
      </details>`,
        )
        .join("")}</section>`;
    const findingBody = (finding) => `<p>${esc(finding.reason)}</p>
      <p><strong>Recommendation:</strong> ${esc(finding.recommendation)}</p>
      ${finding.document_quote ? `<blockquote>${esc(finding.document_quote)}</blockquote>` : ""}
      ${finding.evidence.map((source) => `<blockquote><strong>${esc(source.source_id)}</strong>: ${esc(source.quote)}</blockquote>`).join("")}`;
    const noFindings = "<p>No document-specific findings returned.</p>";
    $("ba-report").hidden = false;
    $("ba-report").innerHTML =
      `<div class="ba-outcome"><span class="section-kicker">Review outcome</span><h3>${esc(label(report.outcome))}</h3><time>${esc(new Date(report.assessed_at).toLocaleString())}</time></div>
      <h3>BRD summary</h3><p>${esc(report.summary)}</p>
      ${alignmentHtml}
      ${domainHtml}
      <div class="ba-summary-grid"><div><h3>Business objectives</h3>${list(report.objectives)}</div><div><h3>Document scope</h3>${list(report.scope)}</div></div>
      <h3>BRD review areas</h3><div class="ba-area-grid">${report.areas.map((area) => `<article><span class="chip">${esc(label(area.status))}</span><h4>${esc(label(area.area))}</h4><p>${esc(area.reason)}</p>${area.document_quote ? `<blockquote>${esc(area.document_quote)}</blockquote>` : ""}</article>`).join("")}</div>
      <section class="ba-findings"><h3>Findings &amp; recommendations</h3>
      ${report.findings.length ? report.findings.map((finding) => `<article class="ba-finding"><span class="chip">${esc(finding.severity)}</span><h4>${esc(finding.title)}</h4>${findingBody(finding)}</article>`).join("") : noFindings}</section>
      <div class="ba-summary-grid"><div><h3>Questions for the business owner</h3>${list(report.open_questions)}</div><div><h3>Next steps</h3>${list(report.next_steps)}</div></div>
      <details><summary>Knowledge considered &amp; review traceability</summary>${report.knowledge_sources.map((source) => `<p><strong>${esc(source.title)}</strong> · ${esc(source.id)} · ${esc(source.version)} · ${esc(label(source.authority))} · ${esc(source.owner)}</p>`).join("")}${list(report.knowledge_limitations)}<p>Document: <code>${esc(report.document_fingerprint)}</code></p><p>Knowledge: <code>${esc(report.knowledge_fingerprint)}</code></p></details>
      <p class="field-help">BA review supports business decisions. Business approval has not been granted; regulatory compliance has not been assessed.</p>`;
    $("ba-status").textContent = `BA review complete: ${label(report.outcome)}.`;
    const exportReport = (openInTab) => {
      const content = $("ba-report").cloneNode(true);
      content.querySelectorAll("button").forEach((button) => button.remove());
      content.querySelectorAll("details").forEach((details) => {
        details.open = true;
      });
      const severities = ["blocker", "major", "minor", "info"];
      const severityCounts = new Map(
        severities.map((severity) => [
          severity,
          report.findings.filter((finding) => finding.severity === severity).length,
        ]),
      );
      const metrics = [
        ["Blockers", blockers],
        ["Major findings", majors],
        ["Owner questions", report.open_questions.length],
        [
          "Domain alignment",
          domain?.alignment_percent == null ? "Unassessed" : `${domain.alignment_percent}%`,
        ],
      ];
      const findings = report.findings;
      const findingsSection = content.querySelector(".ba-findings");
      findingsSection.id = "report-findings";
      const filters = findings.length
        ? `<fieldset class="filters"><legend>Filter by severity</legend>
        ${[["all", findings.length], ...severityCounts]
          .filter(([, count]) => count > 0)
          .map(
            ([severity, count]) =>
              `<label><input type="radio" name="severity" value="${severity}" ${severity === "all" ? "checked" : ""}><span>${severity === "all" ? "All findings" : severity} · ${count}</span></label>`,
          )
          .join("")}
        </fieldset>`
        : "";
      findingsSection.innerHTML = `<h3>Findings &amp; recommendations</h3>${filters}
        ${
          findings.length
            ? `<div class="findings-list">${findings
                .map(
                  (finding) => `
          <details class="finding" data-severity="${esc(finding.severity)}" open>
            <summary><span class="chip">${esc(finding.severity)}</span><h4>${esc(finding.title)}</h4></summary>
            ${findingBody(finding)}
          </details>`,
                )
                .join("")}</div>`
            : noFindings
        }`;
      const domainSection = content.querySelector(".ba-domain-validation");
      domainSection.id = "report-domain";
      domainSection.before(findingsSection);
      const questions = [...content.querySelectorAll("h3")].find(
        (heading) => heading.textContent === "Questions for the business owner",
      );
      questions.id = "report-decisions";
      const traceability = [...content.querySelectorAll("summary")].find((summary) =>
        summary.textContent.startsWith("Knowledge considered"),
      );
      traceability.parentElement.id = "report-sources";
      content.querySelector(".ba-outcome").remove();
      const filterStyles = severities
        .map(
          (severity) =>
            `.filters:has(input[value="${severity}"]:checked)~.findings-list .finding:not([data-severity="${severity}"]){display:none}`,
        )
        .join("");
      const html = `<!doctype html><html lang="en"><head><meta charset="utf-8">
        <meta name="viewport" content="width=device-width,initial-scale=1">
        <title>BRD validation report</title><style>
        :root{color-scheme:light;--ink:#15233d;--muted:#51617a;--line:#dce4ee;--surface:#fff;--accent:#3156a3}
        *{box-sizing:border-box}body{margin:0;background:#f4f7fb;color:var(--ink);font:15px/1.65 system-ui,sans-serif}
        main{max-width:1200px;margin:auto;padding:36px clamp(16px,4vw,48px) 56px}
        header{background:linear-gradient(115deg,#142548,#294778);color:#fff;border-radius:20px;padding:clamp(24px,5vw,48px)}
        h1{margin:14px 0 18px;font-size:clamp(28px,5vw,48px);line-height:1.08;letter-spacing:-.035em}
        h3{margin:28px 0 12px;font-size:20px;letter-spacing:-.015em}h4{margin:8px 0}
        header p{margin:0;color:#e0e9fa}
        .report-outcome{display:inline-block;padding:4px 12px;border-radius:99px;background:#fff0cf;color:#633d00;font-weight:650;text-transform:capitalize}
        .report-outcome[data-outcome="blocked"]{background:#ffe2e4;color:#841e26}
        .report-outcome[data-outcome="ready_for_business_review"]{background:#dcf9e8;color:#17513a}
        .report-meta{display:flex;flex-wrap:wrap;gap:6px 24px;font-size:14px}
        .metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:18px 0}
        .metrics div{background:var(--surface);border:1px solid var(--line);border-radius:14px;padding:16px;box-shadow:0 2px 4px #15233d08}
        .metrics dt{color:var(--muted)}.metrics dd{margin:2px 0 0;font-size:clamp(18px,3vw,30px);font-variant-numeric:tabular-nums;font-weight:720;overflow-wrap:anywhere}
        meter{display:block;width:100%;height:8px;accent-color:var(--accent);margin:5px 0 0}
        nav{display:flex;flex-wrap:wrap;gap:8px 22px;margin:22px 0;padding:12px 0;border-block:1px solid var(--line)}
        nav a{color:var(--accent);font-weight:650;text-underline-offset:3px}
        .field-help,time{color:var(--muted);font-size:13px}header time{color:inherit}
        .section-kicker{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.08em}
        .ba-summary-grid,.ba-area-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}
        article,details,.ba-domain-validation{background:var(--surface);border:1px solid var(--line);border-radius:12px;padding:16px;margin:8px 0}
        article h3,.panel-head h3{margin-top:0}
        summary{font-weight:650;cursor:pointer}summary h4{display:inline}
        .chip,.ba-domain-metrics span{display:inline-block;background:#eaf3f4;border-radius:6px;padding:3px 8px;font-size:12px;margin:3px 8px 3px 0}
        [data-severity="blocker"] .chip{background:#fce6e5;color:#841e26}
        [data-severity="major"] .chip{background:#fff0d1;color:#704900}
        .filters{border:0;margin:0 0 12px;padding:0;display:flex;flex-wrap:wrap;gap:8px}
        .filters legend{margin-bottom:6px;font-weight:650}
        .filters label{display:inline-flex;gap:6px;align-items:center;padding:4px 9px;border:1px solid var(--line);border-radius:8px;background:var(--surface);cursor:pointer}
        .filters label:has(input:checked){background:#e9efff;border-color:#96aae1;color:#233c78}
        .filters input{accent-color:var(--accent)}.filters span,.finding .chip{text-transform:capitalize}
        .finding{border-inline-start:4px solid #9baac0;padding:12px 16px}
        .finding[data-severity="blocker"]{border-inline-start-color:#c04752}
        .finding[data-severity="major"]{border-inline-start-color:#bb801b}
        .finding summary{padding:4px 0}.finding summary:focus-visible,nav a:focus-visible{outline:2px solid var(--accent);outline-offset:4px}
        @media screen{${filterStyles}}
        blockquote{margin:12px 0;padding:10px 14px;border-left:3px solid #899ec1;background:#f2f5fb;white-space:pre-wrap}
        code{font-size:12px}code,p,li{overflow-wrap:anywhere}
        @media(max-width:640px){main{padding-top:16px}.metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.ba-summary-grid,.ba-area-grid{grid-template-columns:1fr}}
        @media print{
          @page{size:A4;margin:15mm}
          body,header,article,details,.ba-domain-validation{background:white;color:#111}
          main{padding:0;max-width:none}header{padding:0;border-radius:0}header p,.report-outcome{color:#111}
          nav,.filters{display:none}.metrics{grid-template-columns:repeat(4,minmax(0,1fr))}
          h1,h3,h4,summary{break-after:avoid}blockquote,.metrics div{break-inside:avoid}
          details::details-content{content-visibility:visible}
        }
        </style></head><body><main><header>
        <span class="report-outcome" data-outcome="${esc(report.outcome)}">${esc(label(report.outcome))}</span>
        <h1>Business analysis review report</h1>
        <p class="report-meta"><span>Reviewed <time datetime="${esc(report.assessed_at)}">${esc(new Date(report.assessed_at).toLocaleString())}</time></span>
        <span>Document <code>${esc(report.document_fingerprint.slice(0, 12))}</code></span></p>
        </header><dl class="metrics">${metrics
          .map(
            ([name, value]) =>
              `<div><dt>${name}</dt><dd>${esc(value)}</dd>${
                name === "Domain alignment" && domain?.alignment_percent != null
                  ? `<meter aria-label="Domain alignment" min="0" max="100" value="${esc(domain.alignment_percent)}"></meter>`
                  : ""
              }</div>`,
          )
          .join("")}</dl>
        <nav aria-label="Report sections"><a href="#report-findings">Findings</a><a href="#report-domain">Domain review</a><a href="#report-decisions">Owner questions</a><a href="#report-sources">Sources and traceability</a></nav>
        ${content.innerHTML}</main></body></html>`;
      const url = URL.createObjectURL(new Blob([html], { type: "text/html;charset=utf-8" }));
      const link = document.createElement("a");
      link.href = url;
      if (openInTab) {
        link.target = "_blank";
        link.rel = "noopener";
      } else link.download = "BA-validation-report.html";
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), openInTab ? 60000 : 1000);
    };
    $("download-ba-validation-report").onclick = () => exportReport(false);
    $("open-ba-validation-report").onclick = () => exportReport(true);
  }
  function reviewBrd() {
    return work(
      "BA Agent is reviewing the BRD…",
      async (current) => {
        $("ba-report").hidden = true;
        $("ba-status").textContent =
          "BA Agent is reviewing scope, domain knowledge and testability…";
        const source = await readRequirementSource(current);
        const report = await post("ba-review", source);
        current();
        renderBaReport(report);
        status($("ba-status").textContent);
      },
      "ba-review",
    );
  }

  $("ba-review").onclick = () => reviewBrd();
  $("brd-workflow-actions").addEventListener("click", (event) => {
    const shortcut = event.target.closest('a[href^="#"]');
    if (!shortcut) return;
    event.preventDefault();
    const control = $(shortcut.hash.slice(1));
    if (control.matches("summary")) control.parentElement.open = true;
    control.focus();
    control.scrollIntoView({ block: "nearest" });
  });
  function reviewAttachedBrdTask() {
    if (
      $("review-brd-task").disabled ||
      state.busy ||
      activeGeneration ||
      !window.roleCanNavigate("/?view=brd-validation")
    )
      return;
    show(stages.get("brd-validation"));
    return reviewBrd();
  }
  $("review-brd-task").onclick = reviewAttachedBrdTask;
  $("validate-requirements").onclick = () =>
    work("Validating business alignment…", async (current) => {
      $("requirements-validation-report").hidden = true;
      const source = await readRequirementSource(current);
      const report = await post("validate-requirements", {
        ...source,
        generation_target: selectedGenerationTarget(),
      });
      current();
      renderRequirementsValidation(report);
      status(report.message);
    });
  function renderIntent(intent) {
    document.getElementById("task-interpretation")?.remove();
    const panel = document.createElement("section");
    panel.id = "task-interpretation";
    panel.className = "panel";
    const heading = document.createElement("h3");
    heading.textContent = "How I understood your request";
    const summary = document.createElement("p");
    summary.textContent = intent.summary;
    panel.append(heading, summary);
    for (const question of intent.questions || []) {
      const item = document.createElement("p");
      item.textContent = question;
      panel.append(item);
    }
    if (intent.questions?.length && window.roleCanNavigate?.("/?view=test-planning") !== false) {
      const link = document.createElement("a");
      link.href = "/?view=test-planning";
      link.textContent = "Open test planning";
      panel.append(link);
    }
    $("generate-form").after(panel);
  }
  window.handlePromptOutcome = (outcome) => {
    state.request = outcome.source_request;
    renderIntent(outcome.intent);
    if (outcome.intent.workflow === "clarify") {
      status(outcome.intent.questions.join(" "));
    } else if (outcome.intent.workflow === "website-framework") {
      window.renderWebsiteFramework(outcome.result);
    } else if (outcome.intent.workflow === "business-analysis") {
      renderBaReport(outcome.result);
      show(stages.get("brd-validation"), false);
      status("Requirements review ready.");
    } else if (outcome.intent.workflow === "stories") {
      state.request = outcome.source_request;
      state.stories = outcome.result;
      renderStories();
      show(2);
      status("Stories ready. Review them to continue.");
    } else {
      reviewSourceRequest = outcome.source_request;
      validationReport = outcome.result.validation;
      render(outcome.result.suite);
      recordSuiteValidation(validationReport, suite);
      show(4);
      status("Requested test cases ready for review.");
    }
  };
  $("generate-form").addEventListener(
    "submit",
    (event) => {
      event.preventDefault();
      event.stopImmediatePropagation();
      if (attachedFile && document.body.dataset.role === "admin") return reviewAttachedBrdTask();
      work(
        "Reading source requirements…",
        async (current) => {
          const source = await readRequirementSource(current);
          status("Orchestrator is understanding the requested outcome…");
          const intentSource = state.testPlan?.options
            ? requestOptions(source)
            : { ...source, generation_target: "auto" };
          const intentKey = JSON.stringify(intentSource);
          const intent =
            cachedIntent?.key === intentKey
              ? cachedIntent.intent
              : await post("intent", intentSource);
          current();
          cachedIntent = { key: intentKey, intent };
          renderIntent(intent);
          if (intent.workflow === "test-cases" || intent.workflow === "clarify")
            prefillTestOptions(intent);
          if (intent.workflow === "clarify" || intent.questions.length) {
            status(intent.questions.join(" ") || intent.summary);
            return;
          }
          if (intent.generation_target && intent.generation_target !== "auto")
            source.generation_target = intent.generation_target;
          if (intent.testing_type) source.manual_testing_type = intent.testing_type;
          if (intent.workflow !== "stories") {
            invalidate(1);
            if (intent.workflow === "business-analysis") {
              const report = await post("ba-review", source);
              current();
              renderBaReport(report);
              if (!activeGeneration?.background) show(stages.get("brd-validation"), false);
              status("Requirements review ready.");
            } else {
              const result = await (
                await api(
                  "/api/agent/run",
                  {
                    ...source,
                    interpret_prompt: true,
                    requested_workflow: intent.workflow,
                  },
                  transportOptions(),
                )
              ).json();
              current();
              result.intent = intent;
              window.handlePromptOutcome(result);
            }
            return;
          }
          invalidate(2);
          state.request = source;
          status("Story Agent is converting requirements into stories…");
          const result = await post("stories", requestOptions());
          current();
          state.stories = result;
          if (result.generation_source === "organizational-memory") {
            showKnowledgeNotice({ ...result, knowledge_stage: "stories" });
          }
          renderStories();
          status("Stories ready. Review, edit and accept each story to continue.");
          show(2, !activeGeneration?.background);
          if (!activeGeneration?.background)
            workspace.scrollIntoView({ behavior: "smooth", block: "start" });
        },
        "orchestrate",
      );
    },
    true,
  );
  const questions = (items) =>
    items?.length
      ? `<div class="stage-card"><h3>Open questions</h3><ul>${items.map((item) => `<li>${esc(item)}</li>`).join("")}</ul></div>`
      : "";
  function editField(name, label, value) {
    return `<label class="stage-edit-field">${esc(label)}<textarea data-field="${name}">${esc(value)}</textarea></label>`;
  }
  function editedItems(selector, originals) {
    return [...document.querySelectorAll(selector)].map((card, index) => {
      const item = { ...originals[index] };
      card.querySelectorAll("[data-field]").forEach((field) => {
        item[field.dataset.field] = Array.isArray(item[field.dataset.field])
          ? field.value
              .split("\n")
              .map((line) => line.trim())
              .filter(Boolean)
          : field.value.trim();
      });
      return item;
    });
  }
  function allStoriesAccepted() {
    return (
      Boolean(state.stories?.stories.length) &&
      !state.dirtyStories.size &&
      state.stories.stories.every((story) => state.acceptedStories.has(story.id))
    );
  }
  function storyMarkup(story, index) {
    return `<article class="stage-card" data-story-index="${index}">
      <div class="story-review-heading"><label><input class="story-check" type="checkbox" checked aria-label="Select ${esc(story.id)} for acceptance" /> <span class="chip">${esc(story.id)}</span></label><span class="story-review-state">Review required</span></div>
      <h3>${esc(story.title)}</h3><p>${esc(story.narrative)}</p>
      <blockquote><span class="output-field-label">Source requirement</span>${esc(story.source_excerpt)}</blockquote><strong class="output-field-label">Acceptance criteria</strong>
      <ul>${story.acceptance_criteria.map((ac) => `<li>${esc(ac)}</li>`).join("")}</ul>
      <button class="secondary story-open-edit" type="button" aria-haspopup="dialog">Edit ${esc(story.id)}</button>
      <dialog class="story-edit story-edit-dialog" aria-labelledby="story-edit-title-${index}">
        <h2 id="story-edit-title-${index}">Edit ${esc(story.id)}</h2>
        <p>Update the story details, or discard to keep the current story.</p>
        ${editField("title", "Title", story.title)}
        ${editField("narrative", "Story", story.narrative)}
        ${editField("source_excerpt", "Source excerpt (exact words from requirements)", story.source_excerpt)}
        ${editField("acceptance_criteria", "Acceptance criteria (one per line)", story.acceptance_criteria.join("\n"))}
        <div class="story-review-actions"><button class="secondary story-save" type="button">Update</button>
        <button class="secondary story-cancel-edit" type="button">Discard</button></div>
        <p class="story-dialog-status" role="alert"></p>
      </dialog>
      <p class="story-edit-status" role="status"></p>
      <button class="primary story-accept" type="button" aria-label="Accept ${esc(story.id)}">Accept story</button>
    </article>`;
  }
  function renderStories() {
    $("story-cards").innerHTML =
      state.stories.stories.map(storyMarkup).join("") + questions(state.stories.open_questions);
  }
  function selectedApprovedStories() {
    return [...document.querySelectorAll(".story-check:checked:not(:disabled)")]
      .map(
        (checkbox) =>
          state.stories.stories[Number(checkbox.closest("[data-story-index]").dataset.storyIndex)],
      )
      .filter((story) => state.acceptedStories.has(story.id) && !state.jiraStories.has(story.id));
  }
  $("story-jira-open").onclick = () => {
    $("story-jira-selection").textContent =
      `${selectedApprovedStories().length} selected approved stories to create.`;
    $("story-jira-create").disabled = false;
    $("story-jira-dialog").showModal();
  };
  $("story-jira-close").onclick = () => $("story-jira-dialog").close();
  $("story-jira-dialog").addEventListener("cancel", (event) => {
    if (state.busy) event.preventDefault();
  });
  $("story-jira-create").onclick = async () => {
    const selected = selectedApprovedStories();
    const project = $("story-jira-project").value.trim().toUpperCase();
    const issueType = $("story-jira-type").value.trim();
    if (!selected.length || !/^[A-Z][A-Z0-9_]*$/.test(project) || !issueType) {
      $("story-jira-status").textContent =
        "Select approved stories and enter a valid project key and issue type.";
      return;
    }
    $("story-jira-create").disabled = true;
    $("story-jira-close").disabled = true;
    await work("Creating selected Jira stories…", async () => {
      try {
        const response = await post("jira-stories", {
          request: requestOptions(),
          stories: state.stories,
          project_key: project,
          issue_type: issueType,
          selected_story_ids: selected.map((story) => story.id),
          approved_by: Object.fromEntries(
            selected.map((story) => [story.id, state.acceptedStories.get(story.id).reviewer]),
          ),
        });
        response.results.forEach((result) => state.jiraStories.set(result.story_id, result));
        $("story-jira-status").textContent = response.results.some(
          (result) => result.status !== "created",
        )
          ? "Some creation results are unconfirmed. Check Jira before retrying. Remaining stories were not sent."
          : "Selected approved stories created in Jira.";
      } catch (error) {
        selected.forEach((story) =>
          state.jiraStories.set(story.id, { story_id: story.id, status: "unconfirmed" }),
        );
        $("story-jira-status").textContent = `${error.message} Check Jira before retrying.`;
      }
      $("story-jira-results").replaceChildren();
      state.jiraStories.forEach((result) => {
        const line = document.createElement("p");
        line.textContent = `${result.story_id}: ${result.issue_key || "creation unconfirmed"}`;
        if (result.url && /^https?:\/\//.test(result.url)) {
          const link = document.createElement("a");
          link.href = result.url;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          link.textContent = " Open in Jira";
          line.append(link);
        }
        $("story-jira-results").append(line);
      });
    });
    $("story-jira-create").disabled = !selectedApprovedStories().length;
    $("story-jira-close").disabled = false;
  };
  function storyReviewerError(show) {
    $("stories-accepted-by").classList.toggle("invalid", show);
    $("stories-accepted-by").setAttribute("aria-invalid", String(show));
    $("story-reviewer-error").classList.toggle("hidden", !show);
  }
  $("stories-accepted-by").addEventListener("input", () => storyReviewerError(false));
  $("next-story-review").onclick = () => {
    const index = state.stories.stories.findIndex(
      ({ id }) => state.dirtyStories.has(id) || !state.acceptedStories.has(id),
    );
    const card = document.querySelector(`[data-story-index="${index}"]`);
    if (!card) return;
    card.tabIndex = -1;
    card.focus({ preventScroll: true });
    card.scrollIntoView({ block: "start" });
  };
  $("select-all-stories").addEventListener("change", (event) => {
    document.querySelectorAll(".story-check:not(:disabled)").forEach((checkbox) => {
      checkbox.checked = event.target.checked;
    });
    sync();
  });
  function acceptStories(cards) {
    if (state.busy || activeGeneration || !cards.length) return;
    const reviewer = $("stories-accepted-by").value.trim();
    if (reviewer.length < 2 || reviewer.length > 100) {
      storyReviewerError(true);
      $("stories-accepted-by").focus();
      return;
    }
    storyReviewerError(false);
    cards.forEach((card) => {
      const story = state.stories.stories[Number(card.dataset.storyIndex)];
      if (state.dirtyStories.has(story.id) || state.acceptedStories.has(story.id)) return;
      state.acceptedStories.set(story.id, { reviewer, acceptedAt: new Date().toISOString() });
      card.querySelector(".story-edit-status").textContent = `${story.id} accepted by ${reviewer}.`;
    });
    sync();
    status(
      allStoriesAccepted()
        ? `All stories accepted by reviewers.`
        : "Selected stories accepted. Review the remaining stories.",
    );
  }
  $("accept-selected-stories").onclick = () =>
    acceptStories(
      [...document.querySelectorAll(".story-check:checked:not(:disabled)")].map((checkbox) =>
        checkbox.closest("[data-story-index]"),
      ),
    );
  function discardStoryEdits(card) {
    if (state.busy) return;
    const story = state.stories.stories[Number(card.dataset.storyIndex)];
    card.querySelectorAll("[data-field]").forEach((field) => {
      const value = story[field.dataset.field];
      field.value = Array.isArray(value) ? value.join("\n") : value;
    });
    state.dirtyStories.delete(story.id);
    card.querySelector(".story-dialog-status").textContent = "";
    card.querySelector(".story-edit").close();
    sync();
    card.querySelector(".story-open-edit").focus();
  }
  $("story-cards").addEventListener(
    "cancel",
    (event) => {
      if (!event.target.matches(".story-edit")) return;
      event.preventDefault();
      discardStoryEdits(event.target.closest("[data-story-index]"));
    },
    true,
  );
  $("story-cards").addEventListener("input", (event) => {
    if (event.target.matches(".story-check")) {
      sync();
      return;
    }
    const card = event.target.closest("[data-story-index]");
    if (!card || state.busy) return;
    const story = state.stories.stories[Number(card.dataset.storyIndex)];
    state.dirtyStories.add(story.id);
    card.querySelector(".story-dialog-status").textContent = "Update to save your changes.";
    sync();
  });
  $("story-cards").addEventListener("click", (event) => {
    const card = event.target.closest("[data-story-index]");
    if (!card || state.busy || activeGeneration) return;
    const index = Number(card.dataset.storyIndex);
    const story = state.stories.stories[index];
    if (event.target.closest(".story-accept")) {
      acceptStories([card]);
    }
    if (event.target.closest(".story-open-edit")) {
      card.querySelector(".story-edit").showModal();
    }
    if (event.target.closest(".story-cancel-edit")) discardStoryEdits(card);

    if (event.target.closest(".story-save")) {
      work(`Validating ${story.id} edits…`, async (current) => {
        const edited = editedItems(`[data-story-index="${index}"]`, [story])[0];
        const result = {
          ...state.stories,
          stories: state.stories.stories.map((item, i) => (i === index ? edited : item)),
        };
        try {
          await post("validate-stories", { request: requestOptions(), stories: result });
          current();
        } catch (error) {
          card.querySelector(".story-dialog-status").textContent = error.message;
          throw error;
        }
        card.querySelector(".story-edit").close();
        revision += 1;
        state.stories = result;
        state.acceptedStories.delete(story.id);
        state.dirtyStories.delete(story.id);
        state.storiesReviewed = false;
        clearTestPlan();
        invalidate(3);
        card.outerHTML = storyMarkup(edited, index);
        document.querySelector(`[data-story-index="${index}"] .story-open-edit`).focus();
        status(`${story.id} changes saved. Review and accept this story.`);
      });
    }
  });
  function renderScenarios() {
    $("scenario-cards").innerHTML =
      state.scenarios.scenarios
        .map(
          (scenario, index) =>
            `<article class="stage-card" data-scenario-index="${index}">
        <div class="story-review-heading"><span class="chip">${esc(scenario.id)} → ${esc(scenario.story_id)}</span><span class="scenario-review-state">Review required</span></div>
        <h3>${esc(scenario.title)}</h3>
        <dl class="scenario-facts">
          <div><dt>Preconditions</dt><dd>${esc(scenario.preconditions.join("; ") || "None specified")}</dd></div>
          <div><dt>Action</dt><dd>${esc(scenario.action)}</dd></div>
          <div class="scenario-expected"><dt>Expected result</dt><dd>${esc(scenario.expected_result)}</dd></div>
        </dl><strong class="output-field-label">Acceptance criteria covered</strong>
        <ul>${scenario.acceptance_criteria.map((ac) => `<li>${esc(ac)}</li>`).join("")}</ul>
        <button class="secondary scenario-open-edit" type="button" aria-haspopup="dialog">Edit ${esc(scenario.id)}</button>
        <dialog class="story-edit-dialog scenario-edit-dialog" aria-labelledby="scenario-edit-title-${index}">
          <h2 id="scenario-edit-title-${index}">Edit ${esc(scenario.id)}</h2><p>Update the scenario details, or discard to keep the current scenario.</p>
          ${editField("title", "Title", scenario.title)}
          ${editField("preconditions", "Preconditions (one per line)", scenario.preconditions.join("\n"))}
          ${editField("action", "Action", scenario.action)}
          ${editField("expected_result", "Expected result", scenario.expected_result)}
          ${editField("acceptance_criteria", "Covered story acceptance criteria (one per line)", scenario.acceptance_criteria.join("\n"))}
          <div class="story-review-actions"><button class="primary scenario-update" type="button">Update</button><button class="secondary scenario-discard" type="button">Discard</button></div>
          <p class="scenario-dialog-status" role="alert"></p>
        </dialog>
      </article>`,
        )
        .join("") + questions(state.scenarios.open_questions);
    sync();
  }
  function allScenariosAccepted() {
    return (
      Boolean(state.scenarios?.scenarios.length) &&
      !state.dirtyScenarios.size &&
      state.scenarios.scenarios.every((item) => state.acceptedScenarios.has(item.id))
    );
  }
  function scenarioReviewerError(show) {
    $("scenarios-accepted-by").classList.toggle("invalid", show);
    $("scenarios-accepted-by").setAttribute("aria-invalid", String(show));
    $("scenario-reviewer-error").classList.toggle("hidden", !show);
  }
  $("scenarios-accepted-by").addEventListener("input", () => scenarioReviewerError(false));
  $("accept-scenarios").onclick = () => {
    if (state.busy || !state.scenarios || state.dirtyScenarios.size) return;
    const reviewer = $("scenarios-accepted-by").value.trim();
    if (reviewer.length < 2 || reviewer.length > 100) {
      scenarioReviewerError(true);
      $("scenarios-accepted-by").focus();
      return;
    }
    scenarioReviewerError(false);
    state.scenarios.scenarios.forEach((item) => state.acceptedScenarios.set(item.id, reviewer));
    state.scenariosReviewed = false;
    sync();
    status(`All scenarios approved by ${reviewer}. Continue to test cases.`);
  };
  $("review-scenarios").onclick = () => {
    if (state.busy || !allScenariosAccepted()) return;
    state.scenariosReviewed = true;
    sync();
    show(4);
    status("Scenarios reviewed. Create test cases using the saved test plan.");
  };
  function discardScenarioEdits(card) {
    if (state.busy) return;
    const scenario = state.scenarios.scenarios[Number(card.dataset.scenarioIndex)];
    card.querySelectorAll("[data-field]").forEach((field) => {
      const value = scenario[field.dataset.field];
      field.value = Array.isArray(value) ? value.join("\n") : value;
    });
    state.dirtyScenarios.delete(scenario.id);
    card.querySelector(".scenario-dialog-status").textContent = "";
    card.querySelector("dialog").close();
    sync();
    card.querySelector(".scenario-open-edit").focus();
  }
  $("scenario-cards").addEventListener("input", (event) => {
    const card = event.target.closest("[data-scenario-index]");
    if (!card || !event.target.matches("[data-field]")) return;
    const scenario = state.scenarios.scenarios[Number(card.dataset.scenarioIndex)];
    state.dirtyScenarios.add(scenario.id);
    state.scenariosReviewed = false;
    card.querySelector(".scenario-dialog-status").textContent = "Update to save your changes.";
    sync();
  });
  $("scenario-cards").addEventListener(
    "cancel",
    (event) => {
      if (!event.target.matches(".scenario-edit-dialog")) return;
      event.preventDefault();
      discardScenarioEdits(event.target.closest("[data-scenario-index]"));
    },
    true,
  );
  $("scenario-cards").addEventListener("click", (event) => {
    const card = event.target.closest("[data-scenario-index]");
    if (!card || state.busy || activeGeneration) return;
    if (event.target.closest(".scenario-open-edit")) card.querySelector("dialog").showModal();
    if (event.target.closest(".scenario-discard")) discardScenarioEdits(card);
    if (event.target.closest(".scenario-update")) {
      const index = Number(card.dataset.scenarioIndex);
      work("Validating scenario edits…", async (current) => {
        const edited = editedItems(`[data-scenario-index="${index}"]`, [
          state.scenarios.scenarios[index],
        ])[0];
        const result = {
          ...state.scenarios,
          scenarios: state.scenarios.scenarios.map((item, i) => (i === index ? edited : item)),
        };
        try {
          await post("validate-scenarios", {
            request: requestOptions(),
            stories: state.stories,
            scenarios: result,
          });
          current();
        } catch (error) {
          card.querySelector(".scenario-dialog-status").textContent = error.message;
          throw error;
        }
        revision += 1;
        card.querySelector("dialog").close();
        state.scenarios = result;
        state.acceptedScenarios.clear();
        state.dirtyScenarios.clear();
        state.scenariosReviewed = false;
        invalidate(4);
        renderScenarios();
        status("Scenario updated. Review and approve all scenarios again.");
      });
    }
  });
  $("stage-stories").onclick = () => {
    if (state.busy || activeGeneration || state.stories) return;
    return work(
      "Story Agent is converting requirements into stories…",
      async (current) => {
        const source = state.request || (await readRequirementSource(current));
        const result = await post("stories", requestOptions(source));
        current();
        invalidate(2);
        state.request = source;
        state.stories = result;
        if (result.generation_source === "organizational-memory") {
          showKnowledgeNotice({ ...result, knowledge_stage: "stories" });
        }
        renderStories();
        status("Stories ready. Review, edit and accept each story to continue.");
      },
      "stories",
    );
  };
  $("review-stories").onclick = () => {
    if (state.busy || !allStoriesAccepted()) return;
    state.storiesReviewed = true;
    sync();
    show(8);
    status("Stories reviewed. Set the testing scope, risks and exit criteria.");
    if (!state.testPlan && !state.testPlanDraft && planFields.every((id) => !$(id).value.trim()))
      return draftTestPlan();
  };
  $("stage-scenarios").onclick = () =>
    work(
      "Scenario Agent is designing story coverage…",
      async (current) => {
        if (!state.testPlan || !state.storiesReviewed) return;
        const result = await post("scenarios", {
          request: plannedRequest(),
          stories: state.stories,
        });
        current();
        invalidate(3);
        state.scenarios = result;
        if (result.generation_source === "organizational-memory") {
          showKnowledgeNotice({ ...result, knowledge_stage: "scenarios" });
        }
        renderScenarios();
        status("Scenarios ready. Review or edit them before creating test cases.");
      },
      "scenarios",
    );
  $("stage-cases").onclick = () =>
    work(
      "Test Case Agent is generating and validating cases…",
      async (current) => {
        const result = await post("test-cases", {
          request: plannedRequest(),
          stories: state.stories,
          scenarios: state.scenarios,
        });
        current();
        invalidate(4);
        validationReport = result.validation;
        reviewSourceRequest = result.source_request;
        render(result.suite);
        $("stage-case-empty").hidden = true;
        status(
          `Created ${suite.test_cases.length} cases. Quality Gate: ${validationReport.passed ? "passed" : "needs review"}.`,
        );
      },
      "test-cases",
    );
  function manualMarkup() {
    const manual = suite.test_cases.filter((item) => item.execution_mode === "manual");
    if (!manual.length) {
      $("stage-manual").replaceChildren();
      return;
    }
    const previous = new Map(
      (executionSummary?.results || []).map((result) => [result.case_id, result]),
    );
    $("stage-manual").innerHTML =
      "<h3>Manual execution</h3><p>Follow each case’s steps in Test cases, then record the observed result here.</p>" +
      manual
        .map(
          (item) =>
            `<div class="stage-manual-row" data-case-id="${esc(item.id)}"><strong>${esc(item.id)} · ${esc(item.title)}</strong><select aria-label="Outcome for ${esc(item.id)}">${["not-run", "passed", "failed", "blocked"].map((value) => `<option value="${value}" ${previous.get(item.id)?.status === value ? "selected" : ""}>${value}</option>`).join("")}</select><textarea aria-label="Actual result for ${esc(item.id)}" placeholder="Actual result and evidence reference">${esc(previous.get(item.id)?.actual_result || "")}</textarea></div>`,
        )
        .join("") +
      '<button type="button" class="secondary" id="save-stage-manual">Save manual results</button>';
    $("save-stage-manual").onclick = () =>
      work("Recording manual execution…", async (current) => {
        if (!isExecutionReady())
          throw new Error("Confirm execution readiness before recording results.");
        const results = [...document.querySelectorAll(".stage-manual-row")].map((row) => ({
          case_id: row.dataset.caseId,
          status: row.querySelector("select").value,
          actual_result: row.querySelector("textarea").value,
        }));
        if (results.some((item) => item.status !== "not-run" && !item.actual_result.trim()))
          throw new Error("Add an actual result for each executed or blocked manual case.");
        const result = await (await api("/api/execution", { suite, results })).json();
        current();
        executionSummary = result;
        status(
          `Manual results saved: ${result.passed} passed, ${result.failed} failed, ${result.blocked} blocked.`,
        );
      });
  }
  function renderPlan(running = false) {
    $("stage-execution-list").innerHTML =
      (state.plan?.cases || [])
        .map(
          (item) =>
            `<article class="stage-card"><span class="chip">${esc(item.feature_file)}</span><h3>${esc(item.scenario)}</h3><p>${running ? "Submitted to runner · individual progress unavailable until results return" : esc(state.plan?.runStatus || (state.plan?.ready ? "Listed in configured project · not run" : "Not run · target configuration required"))}</p></article>`,
        )
        .join("") ||
      emptyOutput(
        "No automation cases listed",
        "Review the execution plan above for configuration or coverage details.",
        4,
        "Review test cases",
      );
  }
  async function refreshExecution(current) {
    state.plan = null;
    $("stage-execution-list").replaceChildren();
    $("stage-execution-reason").textContent = "Loading the execution plan…";
    if (!canRunAutomation() || !hasAutomationCases()) {
      state.plan = null;
      state.runReport = null;
      $("stage-execution-list").replaceChildren();
      $("stage-execution-reason").textContent = "This suite contains manual cases only.";
      return;
    }
    let result;
    try {
      result = await post("execution-plan", { suite, request: reviewSourceRequest });
    } catch (error) {
      current();
      $("stage-execution-reason").textContent =
        "The execution plan could not be loaded. Re-enter this stage or use Refresh execution plan to retry.";
      throw error;
    }
    current();
    state.plan = result;
    $("stage-execution-reason").textContent = result.reason;
    renderPlan();
    status(
      result.ready
        ? "Execution plan ready. Review the feature list before running."
        : result.reason,
    );
  }
  $("review-cases").onclick = () => {
    if (!suite || state.busy) return;
    show(needsTestScripts() || canPlanAutomation() ? 6 : 5);
  };
  $("stage-refresh-execution").onclick = () =>
    work("Refreshing feature execution plan…", refreshExecution, "execution-plan");
  $("stage-run").onclick = () =>
    work(
      "ReqnRoll run in progress. Waiting for actual case results…",
      async (current) => {
        if (!isExecutionReady() || !canRunAutomation())
          throw new Error("Confirm execution readiness before running tests.");
        state.runReport = null;
        renderPlan(true);
        $("stage-execution-results").replaceChildren();
        try {
          const report = await post("execute", { suite, request: reviewSourceRequest });
          current();
          $("stage-execution-results").innerHTML =
            `<div class="run-result-heading"><div><span class="section-kicker">LATEST RUN</span><h3>Execution results</h3></div><span class="outcome-badge ${outcomeClass(report.status)}">${esc(report.status)}</span></div>
            <dl class="run-result-metrics"><div><dt>Passed</dt><dd>${esc(report.passed ?? "—")}</dd></div><div><dt>Failed</dt><dd>${esc(report.failed ?? "—")}</dd></div><div><dt>Skipped</dt><dd>${esc(report.skipped ?? "—")}</dd></div></dl>` +
            (report.test_results || [])
              .map(
                (item) =>
                  `<div class="stage-result"><div><span>${esc(item.name)}</span>${item.error ? `<details class="result-failure"><summary>Failure details</summary><pre>${esc(item.error)}</pre></details>` : ""}</div><strong class="outcome-badge ${outcomeClass(item.status)}">${esc(item.status)}</strong></div>`,
              )
              .join("") +
            (report.error ? `<p class="run-result-error">${esc(report.error)}</p>` : "");
          state.runReport = report;
          $("stage-execution-results").insertAdjacentHTML(
            "beforeend",
            `<details><summary>Runner output</summary><pre class="stage-run-output">${esc(report.output || "No additional output")}</pre></details>`,
          );
          state.plan.runStatus = `Run ${report.status} · see runner-reported case results below`;
          status(
            `ReqnRoll run ${report.status}. Results below are reported by the configured project.`,
          );
        } finally {
          if (state.plan) renderPlan();
        }
      },
      "execution",
    );
  window.addEventListener("workspace-suite-rendered", () => {
    state.readiness = null;
    executionSummary = null;
    restoreReadiness();
    state.plan = null;
    state.runReport = null;
    $("stage-execution-results").replaceChildren();
    $("stage-execution-list").replaceChildren();
    $("stage-manual").replaceChildren();
    $("stage-execution-reason").textContent =
      "The execution plan loads automatically when you enter this stage.";
    $("stage-case-empty").hidden = true;
    if (!restoringDraft) show(4, false);
    sync();
  });
  window.addEventListener("workspace-page-changed", (event) => {
    if (event.detail.path === "/") show(stages.get(event.detail.view) || 1, false);
  });
  window.workflowApprovalContext = () =>
    state.request && state.stories
      ? {
          request: state.request,
          stories: state.stories,
          ...(state.scenarios ? { scenarios: state.scenarios } : {}),
          story_approvals: Object.fromEntries(
            [...state.acceptedStories].map(([id, value]) => [id, value.reviewer]),
          ),
          scenario_approvals: Object.fromEntries(state.acceptedScenarios),
          ...(savedBaReport ? { ba_report: savedBaReport } : {}),
          ...(savedRequirementsReport ? { requirements_report: savedRequirementsReport } : {}),
        }
      : null;
  // Tab-scoped, account-scoped recovery for links that load another document.
  let draftKey = null;
  let restoringDraft = false;
  const draftControls = [
    "description",
    "business-rules",
    "finance-domain-product",
    "finance-domain-journey",
    "output-target",
    "manual-testing-type",
    "llm-model",
    ...planFields,
    "test-plan-evaluation",
  ];
  function saveWorkspaceDraft() {
    if (!draftKey || restoringDraft) return;
    try {
      const controls = Object.fromEntries(
        draftControls.filter((id) => $(id)).map((id) => [id, $(id).value]),
      );
      const data = {
        version: 1,
        controls,
        state: {
          ...state,
          busy: false,
          acceptedStories: [...state.acceptedStories],
          jiraStories: [...state.jiraStories],
          dirtyStories: undefined,
          acceptedScenarios: [...state.acceptedScenarios],
          dirtyScenarios: undefined,
        },
        suite,
        validationReport,
        reviewSourceRequest,
        executionSummary,
        stepDefinitionArtifact,
        savedBaReport,
        savedRequirementsReport,
        latestBrdText,
        websiteSource,
        generatedFramework: window.generatedWebsiteFramework,
        generatedSuitePack: window.generatedSuitePack,
        caseReviews: suite ? captureCaseReviews() : [],
        reviewEdits: [
          ...workspace.querySelectorAll("[data-story-index], [data-scenario-index]"),
        ].flatMap((card) => {
          const story = card.hasAttribute("data-story-index");
          const item = story
            ? state.stories.stories[card.dataset.storyIndex]
            : state.scenarios.scenarios[card.dataset.scenarioIndex];
          if (!(story ? state.dirtyStories : state.dirtyScenarios).has(item.id)) return [];
          const fields = Object.fromEntries(
            [...card.querySelectorAll("[data-field]")].map((field) => [
              field.dataset.field,
              field.value,
            ]),
          );
          return [{ story, id: item.id, fields }];
        }),
        feedback: Object.fromEntries(
          ["stage-execution-results"].map((id) => [id, $(id).innerHTML]),
        ),
      };
      sessionStorage.setItem(draftKey, JSON.stringify(data));
    } catch {
      /* Storage may be unavailable or full; current-page work remains usable. */
    }
  }
  document.addEventListener("change", (event) => {
    if (draftControls.includes(event.target.id)) saveWorkspaceDraft();
  });
  window.addEventListener("generated-pack-changed", saveWorkspaceDraft);
  window.addEventListener("workspace-role-ready", sync);
  window.addEventListener("pagehide", saveWorkspaceDraft);
  window.addEventListener("workspace-page-changed", saveWorkspaceDraft);
  document.addEventListener("click", (event) => {
    if (event.target.closest("a[href]")) saveWorkspaceDraft();
  });
  Promise.all([window.loadWorkspaceProfile(), window.workspaceDomainReady])
    .then(([profile, domain]) => {
      if (!profile.username || profile.is_guest) return;
      const legacyAutoFinance =
        domain?.id === "auto-finance-quotation" && domain.revision === "0:0";
      const scope = domain && !legacyAutoFinance ? `:${domain.id}:${domain.revision}` : "";
      draftKey = `quality-workspace-draft:v1:${profile.username}${scope}`;
      const stored = sessionStorage.getItem(draftKey);
      if (!stored || state.busy || activeGeneration || state.request || savedBaReport) return;
      restoringDraft = true;
      try {
        const draft = JSON.parse(stored);
        if (draft.version !== 1) return;
        if (
          draft.controls?.["output-target"] &&
          [...$("output-target").options].some(
            (option) => option.value === draft.controls["output-target"],
          )
        ) {
          $("output-target").value = draft.controls["output-target"];
          syncManualTestingType();
        }
        for (const [id, value] of Object.entries(draft.controls || {})) {
          const control = $(id);
          if (id === "output-target" || !control) continue;
          if (
            control.tagName === "SELECT" &&
            (!value || ![...control.options].some((option) => option.value === value))
          )
            continue;
          control.value = value;
        }
        if (draft.suite) render(draft.suite);
        Object.assign(state, draft.state, { busy: false });
        if (state.testPlan && !state.testPlan.options) state.testPlan.options = readTestOptions();
        if (!draft.controls || !("plan-scope" in draft.controls)) {
          const { scope = "", risks = "", exitCriteria = "" } = state.testPlan || {};
          [$("plan-scope").value, $("plan-risks").value, $("plan-exit-criteria").value] = [
            scope,
            risks,
            exitCriteria,
          ];
        }
        planFields.forEach((id) => {
          $(id).value = formatPlanPoints($(id).value);
        });
        restoreReadiness();
        for (const name of ["acceptedStories", "jiraStories", "acceptedScenarios"])
          state[name] = new Map(draft.state[name]);
        // Restore a dirty flag only when the corresponding editor values are available.
        state.dirtyStories = new Set();
        state.dirtyScenarios = new Set();
        if (suite && draft.caseReviews) restoreCaseReviews(draft.caseReviews);
        else if (draft.caseSelections) {
          // Older drafts stored these in grouped display order.
          groupRenderedCases();
          document.querySelectorAll("#cases .case-check").forEach((control, index) => {
            if (draft.caseSelections[index] !== undefined)
              control.checked = draft.caseSelections[index];
          });
        }
        validationReport = draft.validationReport;
        reviewSourceRequest = draft.reviewSourceRequest;
        executionSummary = draft.executionSummary;
        latestBrdText = draft.latestBrdText;
        websiteSource = draft.websiteSource || null;
        if (state.stories) renderStories();
        if (state.scenarios) renderScenarios();
        for (const { story, id, fields } of draft.reviewEdits || []) {
          const items = story ? state.stories?.stories : state.scenarios?.scenarios;
          const index = items?.findIndex((item) => item.id === id);
          const card = workspace.querySelector(
            `[data-${story ? "story" : "scenario"}-index="${index}"]`,
          );
          if (!card) continue;
          for (const field of card.querySelectorAll("[data-field]")) {
            if (typeof fields[field.dataset.field] === "string")
              field.value = fields[field.dataset.field];
          }
          (story ? state.dirtyStories : state.dirtyScenarios).add(id);
        }
        if (draft.savedBaReport) renderBaReport(draft.savedBaReport);
        if (draft.savedRequirementsReport)
          renderRequirementsValidation(draft.savedRequirementsReport);
        if (draft.generatedSuitePack) window.mapGeneratedSuitePack(draft.generatedSuitePack, false);
        else if (draft.stepDefinitionArtifact) renderStepDefinitions(draft.stepDefinitionArtifact);
        if (draft.generatedFramework)
          window.renderWebsiteFramework(
            draft.generatedFramework,
            false,
            draft.generatedFramework.automation_tool === "Playwright",
          );
        if (state.plan) renderPlan();
        for (const [id, html] of Object.entries(draft.feedback || {}))
          if ($(id)) $(id).innerHTML = html;
        if (suite) manualMarkup();
        if (location.pathname === "/")
          show(stages.get(document.body.dataset.qualityView) || 1, false);
        sync();
      } catch {
        sessionStorage.removeItem(draftKey);
      } finally {
        restoringDraft = false;
      }
    })
    .catch(() => {});
  if (location.pathname === "/") show(stages.get(document.body.dataset.qualityView) || 1, false);
  sync();
})();
