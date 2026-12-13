/* Shared stage order, labels and browser navigation permissions. */
window.workflowStages = [
  {
    id: 1,
    view: "requirements",
    title: "Requirements",
    description: "Source & context",
    permission: "business_analysis",
  },
  { id: 7, view: "brd-validation", title: "BRD validation", permission: "business_analysis" },
  {
    id: 2,
    view: "stories",
    title: "Stories",
    description: "Review & approve",
    permission: "stories",
  },
  {
    id: 8,
    view: "test-planning",
    title: "Test planning",
    description: "Scope & exit criteria",
    permission: "test_cases",
  },
  {
    id: 3,
    view: "scenarios",
    title: "Scenarios",
    description: "Coverage & risks",
    permission: "test_cases",
  },
  {
    id: 4,
    view: "test-cases",
    title: "Test cases",
    description: "Steps & expectations",
    permission: "test_cases",
  },
  {
    id: 6,
    view: "automation",
    title: "Automation packs",
    description: "Build & download",
    permission: "automation_workspace",
  },
  {
    id: 5,
    view: "execution",
    title: "Execution",
    description: "Runs & results",
    permission: "test_cases",
  },
  {
    id: 9,
    view: "test-completion",
    title: "Test completion",
    description: "Evidence & recommendation",
    permission: "test_completion",
  },
];
window.workflowStageUrl = (view) =>
  view === "requirements" && document.body.dataset.role !== "ba" ? "/" : `/?view=${view}`;
window.workflowStageTitle = (stage) =>
  stage.view === "automation" && document.body.dataset.role === "non_functional_tester"
    ? "Test scripts"
    : stage.title;
