/* Completion recommendations use saved, versioned execution cycle evidence. */
(() => {
  const picker = $("completion-cycle");
  const status = $("completion-status");
  const evidencePanel = $("completion-evidence");
  const form = $("test-completion-form");
  let evidence = null;
  let loadRevision = 0;

  async function getJson(path) {
    const response = await fetch(path);
    if (!response.ok) throw await responseError(response);
    return response.json();
  }

  function cycleUrl(id) {
    return `/api/stlc/cycles/${encodeURIComponent(id)}/completion`;
  }

  function render(data) {
    evidence = data;
    const { cycle, counts, defects, matrix, completion } = data;
    const requirementsCovered = matrix.filter((row) => row.case_ids.length).length;
    const requirementsPassed = matrix.filter((row) => row.passed).length;
    const openDefects = defects.filter((defect) => defect.status !== "closed");
    const outcomes = Object.entries(counts)
      .map(
        ([name, count]) => `<div><dt>${esc(name.replaceAll("-", " "))}</dt><dd>${count}</dd></div>`,
      )
      .join("");
    const defectList = openDefects
      .map(
        (defect) =>
          `<li><strong>${esc(defect.title)}</strong> · ${esc(defect.severity)} · ${esc(defect.status)}${defect.jira_key ? ` · ${esc(defect.jira_key)}` : ""}</li>`,
      )
      .join("");
    const isStale = completion && completion.evidence_version !== data.evidence_version;
    evidencePanel.innerHTML = `
      <h3>${esc(cycle.name)}</h3>
      <p>Build ${esc(cycle.build)} · Environment ${esc(cycle.environment)}</p>
      <dl class="run-result-metrics">${outcomes}</dl>
      <p>${requirementsCovered} of ${matrix.length} baseline requirements have mapped tests. ${requirementsPassed} have passing evidence for every mapped case.</p>
      <h4>Open defects</h4>${defectList ? `<ul>${defectList}</ul>` : "<p>No open defects recorded for this cycle.</p>"}
      ${
        completion
          ? `<section><h4>Latest recommendation</h4><p><strong>${esc(completion.recommendation)}</strong> · ${esc(completion.created_by)} · ${esc(new Date(completion.created_at).toLocaleString())}</p>
        ${isStale ? "<p>Cycle evidence changed since this recommendation. Review the latest results and defects.</p>" : ""}
        <p>Exit criteria ${completion.criteria_status === "met" ? "met" : "not met"} · ${esc(completion.exit_criteria)}</p>
        <p><strong>Residual risks</strong> ${esc(completion.residual_risks)}</p><p><strong>Rationale</strong> ${esc(completion.rationale)}</p></section>`
          : ""
      }`;
    evidencePanel.hidden = false;
    form.hidden = counts["not-run"] === data.total;
    status.textContent = form.hidden
      ? "Record execution evidence in this cycle before assessing completion."
      : "";
  }

  async function loadEvidence() {
    const revision = ++loadRevision;
    evidence = null;
    $("refresh-completion-evidence").disabled = !picker.value;
    evidencePanel.hidden = true;
    form.hidden = true;
    form.reset();
    status.textContent = "";
    const id = picker.value;
    if (!id) return;
    status.textContent = "Loading cycle evidence…";
    try {
      const data = await getJson(cycleUrl(id));
      if (revision !== loadRevision) return;
      render(data);
      $("completion-criteria").value = data.completion?.exit_criteria || "";
      $("copy-draft-exit-criteria").hidden = !window.workspaceTestExitCriteria?.();
    } catch (error) {
      if (revision === loadRevision) status.textContent = error.message;
    }
  }

  async function loadCycles() {
    const revision = ++loadRevision;
    status.textContent = "Loading saved cycles…";
    try {
      const { cycles } = await getJson("/api/stlc");
      if (revision !== loadRevision) return;
      const selected = picker.value;
      picker.replaceChildren(
        new Option("Select a cycle", ""),
        ...cycles.map(
          (cycle) => new Option(`${cycle.name} · ${cycle.build} · ${cycle.environment}`, cycle.id),
        ),
      );
      picker.value = cycles.some((cycle) => cycle.id === selected) ? selected : "";
      await loadEvidence();
      if (!cycles.length && revision + 1 === loadRevision) {
        status.textContent =
          "No saved lifecycle cycles. Create a cycle for an approved suite and record or import its results to assess completion.";
      }
    } catch (error) {
      if (revision === loadRevision) status.textContent = error.message;
    }
  }

  picker.addEventListener("change", loadEvidence);
  $("refresh-completion-evidence").addEventListener("click", loadEvidence);
  $("copy-draft-exit-criteria").addEventListener("click", () => {
    $("completion-criteria").value = window.workspaceTestExitCriteria?.() || "";
    $("completion-criteria").focus();
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!evidence) return;
    const button = form.querySelector('button[type="submit"]');
    if (button.disabled) return;
    const revision = loadRevision;
    const payload = {
      evidence_version: evidence.evidence_version,
      exit_criteria: $("completion-criteria").value.trim(),
      criteria_status: $("completion-criteria-status").value,
      residual_risks: $("completion-risks").value.trim(),
      recommendation: $("completion-decision").value,
      rationale: $("completion-rationale").value.trim(),
    };
    button.disabled = true;
    try {
      const result = await (
        await api(cycleUrl(evidence.cycle.id), payload, { trackLifecycle: false })
      ).json();
      if (revision !== loadRevision) return;
      render(result);
      status.textContent = "Recommendation recorded against this cycle’s evidence.";
    } catch (error) {
      if (revision === loadRevision) status.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });
  window.addEventListener("workspace-page-changed", (event) => {
    if (event.detail.path === "/" && event.detail.view === "test-completion") loadCycles();
  });
  if (location.pathname === "/" && document.body.dataset.qualityView === "test-completion")
    loadCycles();
})();
