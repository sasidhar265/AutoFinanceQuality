/* Reviews belong to one test; the server receives its explicit stable ID. */
function caseReviewMarkup(test, index) {
  return `<section class="suite-review case-review" data-review-index="${index}">
    <button class="secondary compact toggle-case-review" type="button" aria-expanded="false" aria-controls="case-review-panel-${index}" aria-label="Review ${esc(test.id)}">Review</button>
    <span class="chip case-approval" hidden>Approved</span>
    <form class="case-review-form hidden" id="case-review-panel-${index}" data-index="${index}">
      <label class="field-label" for="case-review-comments-${index}">Review comments for ${esc(test.id)}</label>
      <textarea id="case-review-comments-${index}" class="case-review-comments" rows="3" minlength="3" maxlength="4000" required placeholder="What should change in this test?" aria-describedby="case-review-status-${index}"></textarea>
      <div class="suite-review-actions"><button class="primary compact save-case-review" type="submit">Save review &amp; regenerate</button><span>Updates only this test. Revised tests need approval.</span></div>
      <p id="case-review-status-${index}" class="case-review-status" role="status" aria-live="polite"></p>
    </form>
  </section>`;
}
// Capture only editable state. Approval evidence must come from the server.
function captureCaseReviews() {
  return [...$("cases").querySelectorAll(".case-check")].map((box) => {
    const index = box.dataset.index;
    return {
      id: suite.test_cases[index].id,
      selected: box.checked,
      comments: $(`case-review-comments-${index}`).value,
      open: !$(`case-review-panel-${index}`).classList.contains("hidden"),
      expanded: Boolean(box.closest(".case").querySelector("details[open]")),
    };
  });
}
function restoreCaseReviews(entries, revisedId) {
  const byId = new Map(entries.map((entry) => [entry.id, entry]));
  $("cases")
    .querySelectorAll(".case-check")
    .forEach((box) => {
      const index = box.dataset.index;
      const entry = byId.get(suite.test_cases[index].id);
      box.checked = Boolean(entry?.selected);
      if (!entry) return;
      if (entry.id !== revisedId) $(`case-review-comments-${index}`).value = entry.comments;
      const card = box.closest(".case");
      const details = card.querySelector("details");
      if (details) details.open = entry.expanded;
      card.querySelector(".toggle-case-review").setAttribute("aria-expanded", String(entry.open));
      $(`case-review-panel-${index}`).classList.toggle("hidden", !entry.open);
    });
  syncCaseList();
}
const approvedCaseIds = new Set();
let approvalPending = false;
function approvalFeedback(message, guidance = false) {
  $("approval-feedback").toggleAttribute("data-guidance", guidance);
  $("approval-feedback").textContent = message;
  $("approval-feedback").hidden = !message;
}
function syncCaseList() {
  if (!suite) return;
  const query = $("case-search").value.trim().toLowerCase();
  const filter = $("case-filter").value;
  const filtered = Boolean(query || filter !== "all");
  let selected = 0,
    visible = 0,
    hiddenSelected = 0;
  const boxes = $("cases").querySelectorAll(".case-check");
  for (const box of boxes) {
    const index = box.dataset.index;
    const test = suite.test_cases[index];
    if (!test) continue;
    const card = box.closest(".case");
    const approved = approvedCaseIds.has(test.id);
    card.querySelector(".case-approval").hidden = !approved;
    const matches = {
      all: true,
      selected: box.checked,
      unselected: !box.checked,
      draft: Boolean($(`case-review-comments-${index}`).value.trim()),
      pending: !approved,
    };
    card.hidden =
      !matches[filter] ||
      ![test.id, test.title, test.scenario_group].some((text) =>
        (text || "").toLowerCase().includes(query),
      );
    if (box.checked) selected++;
    if (!card.hidden) visible++;
    else if (box.checked) hiddenSelected++;
    box.disabled = approvalPending;
  }
  $("cases")
    .querySelectorAll(".scenario-case-group")
    .forEach((group) => {
      const count = group.querySelectorAll(".case:not([hidden])").length;
      group.hidden = count === 0;
      group.querySelector(".scenario-group-heading > span").textContent =
        `${count} test case${count === 1 ? "" : "s"}`;
    });
  $("case-selection-count").textContent =
    `${visible} of ${boxes.length} shown · ${selected} selected` +
    (hiddenSelected ? ` (includes ${hiddenSelected} hidden)` : "");
  $("case-no-match").hidden = visible !== 0;
  $("clear-case-filter").hidden = !filtered;
  $("select-all").textContent = filtered ? "Select shown" : "Select all";
  $("select-none").textContent = filtered ? "Clear shown" : "Clear";
  $("select-all").disabled = $("select-none").disabled = !visible || approvalPending;
  $("accept-selected").disabled =
    approvalPending || Boolean(activeGeneration) || !selected || !validationReport?.passed;
  if (!approvalPending) {
    $("accept-selected").textContent = hiddenSelected
      ? `Review all ${selected} selected`
      : "✓ Approve selected";
    if (!validationReport?.passed)
      approvalFeedback("Pass validation before approving test cases.", true);
    else if (!selected)
      approvalFeedback("Select at least one reviewed test case to approve.", true);
    else if ($("approval-feedback").hasAttribute("data-guidance")) approvalFeedback("");
  }
}
function selectVisibleCases(checked) {
  $("cases")
    .querySelectorAll(".case:not([hidden]) .case-check")
    .forEach((box) => (box.checked = checked));
  approvalFeedback("");
  syncCaseList();
}
function clearCaseFilter() {
  $("case-search").value = "";
  $("case-filter").value = "all";
  syncCaseList();
}
$("clear-case-filter").onclick = () => {
  clearCaseFilter();
  $("case-search").focus();
};
$("case-search").oninput = syncCaseList;
$("case-filter").onchange = syncCaseList;
$("cases").addEventListener("change", (event) => {
  if (event.target.matches(".case-check")) {
    approvalFeedback("");
    syncCaseList();
  }
});
$("cases").addEventListener("input", (event) => {
  if (!event.target.matches(".case-review-comments")) return;
  const form = event.target.form;
  form.querySelector(".save-case-review").textContent =
    form.savedComments === event.target.value.trim()
      ? "Retry regeneration"
      : "Save review & regenerate";
});
$("cases").addEventListener("focusout", (event) => {
  if (event.target.matches("textarea") && $("case-filter").value === "draft") syncCaseList();
});
window.addEventListener("workspace-suite-rendered", () => {
  approvedCaseIds.clear();
  approvalFeedback("");
  clearCaseFilter();
});

function syncReviewControls() {
  syncCaseList();
  const disabled =
    approvalPending ||
    !suite?.test_cases.length ||
    !reviewSourceRequest ||
    Boolean(activeGeneration);
  document
    .querySelectorAll(".toggle-case-review, .save-case-review, .case-review-comments")
    .forEach((control) => (control.disabled = disabled));
}
$("cases").addEventListener("click", (event) => {
  const button = event.target.closest(".toggle-case-review");
  if (!button) return;
  const panel = $(button.getAttribute("aria-controls"));
  const open = button.getAttribute("aria-expanded") !== "true";
  button.setAttribute("aria-expanded", String(open));
  panel.classList.toggle("hidden", !open);
  if (open) panel.querySelector("textarea").focus();
});

$("cases").addEventListener("submit", async (event) => {
  const form = event.target.closest(".case-review-form");
  if (!form) return;
  const index = Number(form.dataset.index);
  const field = form.querySelector("textarea");
  const submit = form.querySelector(".save-case-review");
  let status = form.querySelector(".case-review-status");
  event.preventDefault();
  if (!suite || !reviewSourceRequest || activeGeneration || approvalPending) return;
  const comments = field.value.trim();
  if (comments.length < 3) {
    status.textContent = "Enter at least 3 characters of review comments.";
    field.focus();
    return;
  }
  if (stepDefinitionTask) {
    status.textContent =
      "Wait for C# pack generation to finish or cancel it before revising the suite.";
    return;
  }
  const snapshot = suite,
    source = reviewSourceRequest;
  const testCaseId = snapshot.test_cases[index].id;
  const requestId = crypto.randomUUID(),
    controller = new AbortController();
  const options = { requestId, signal: controller.signal };
  activeGeneration = { requestId, controller, cancelled: false };
  let saved = false;
  let outcome = "Completed";
  startLifecycleFeed(requestId);
  syncGenerateAvailability();
  $("accept-selected").disabled = true;
  $("stop-generation").classList.remove("hidden");
  submit.textContent = "Saving review…";
  status.textContent = "Saving your comments to agent knowledge…";
  showGenerationOverlay(source.generation_target);
  $("generation-overlay-title").textContent = "Revising tests from your review";
  $("generation-overlay-message").textContent =
    "Saving your feedback and revising the requested tests with the original requirements and testing mode. Tests outside a specific review stay unchanged.";
  const started = performance.now();
  $("timer").classList.remove("hidden");
  const ticker = setInterval(
    () => ($("timer").textContent = elapsed(performance.now() - started)),
    250,
  );
  try {
    if (form.savedComments !== comments) {
      await api(
        "/api/reviews",
        { request: source, suite: snapshot, comments, test_case_id: testCaseId },
        options,
      );
      form.savedComments = comments;
    }
    saved = true;
    if (activeGeneration.cancelled) throw new DOMException("Generation cancelled", "AbortError");
    status.textContent = "Review saved to knowledge. Regenerating tests…";
    submit.textContent = "Regenerating…";
    const response = await api("/api/agent/run", source, options);
    const result = await response.json();
    if (suite !== snapshot || activeGeneration.cancelled)
      throw new Error("The suite changed or regeneration was cancelled. Your review is saved.");
    const revisedIndex = result.suite.test_cases.findIndex((test) => test.id === testCaseId);
    if (revisedIndex < 0) throw new Error("The response did not include the reviewed test.");
    const reviews = captureCaseReviews();
    validationReport = result.validation;
    recordOperationResult("test-cases", result);
    recordSuiteValidation(result.validation, result.suite);
    reviewSourceRequest = result.source_request || source;
    render(result.suite);
    resetAcceptance();
    restoreCaseReviews(reviews, testCaseId);
    status = $(`case-review-status-${revisedIndex}`);
    const panel = $(`case-review-panel-${revisedIndex}`);
    panel.classList.remove("hidden");
    panel
      .closest(".case-review")
      .querySelector(".toggle-case-review")
      .setAttribute("aria-expanded", "true");
    panel.scrollIntoView({ block: "center" });
    const changed = result.suite.test_cases.filter(
      (test) =>
        JSON.stringify(test) !==
        JSON.stringify(snapshot.test_cases.find((previous) => previous.id === test.id)),
    ).length;
    const message = `Review saved. Updated ${changed} test cases. ${result.validation?.passed ? "Validation passed; review and approve the revised tests." : "Validation needs attention; review the revised tests before approval."}`;
    status.textContent = message;
    $("status").textContent = message;
    $("timer").textContent = `COMPLETE · ${elapsed(performance.now() - started)}`;
  } catch (error) {
    outcome = activeGeneration?.cancelled ? "Cancelled" : "Failed";
    runFailed = true;
    const message = `${saved ? "Review saved to knowledge. " : ""}${activeGeneration?.cancelled ? "Regeneration cancelled." : error.message} Your previous suite is still available.`;
    status.textContent = message;
    $("status").textContent = message;
    $("timer").textContent = `STOPPED · ${elapsed(performance.now() - started)}`;
  } finally {
    clearInterval(ticker);
    await stopLifecycleFeed(requestId);
    finishAgentWorkflow(outcome);
    activeGeneration = null;
    $("stop-generation").classList.add("hidden");
    submit.textContent = saved ? "Retry regeneration" : "Save review & regenerate";
    hideGenerationOverlay();
    syncGenerateAvailability();
    syncReviewControls();
  }
});
new MutationObserver(syncReviewControls).observe($("cases"), { childList: true });
syncReviewControls();
