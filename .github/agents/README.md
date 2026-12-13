# Editing agent rules and training guidance

Maintain agent behavior in the owning `*.agent.md` file. Changes are read on the next request;
no Python edit, JSON rule file, or server restart is needed. Agent and profile Markdown changes
also invalidate generated-suite reuse while preserving saved review feedback.

| Guidance                                                   | Owning file                                                            |
| ---------------------------------------------------------- | ---------------------------------------------------------------------- |
| Approved shared business rules                             | `business-rules.agent.md`, between the shared-business-rules markers   |
| Routing and test-design decisions                          | `reqforge.agent.md`                                                    |
| Coordination and lifecycle workflow                        | `autofinancequality-coordinator.agent.md`                              |
| Manual test design and discipline-specific conditions      | `manual-test-generator.agent.md`, `manual-testing-specialist.agent.md` |
| Automation generation, layout and implementation repair    | `automation-test-generator.agent.md`                                   |
| C# binding implementation, coverage and reuse              | `reqnroll-step-definition-generator.agent.md`                          |
| Other supported languages                                  | `multi-language.agent.md`                                              |
| Design validation and implementation approval guidance     | `quality-gate.agent.md`                                                |
| Approved quotation contract guidance                       | `test-data.agent.md`                                                   |
| Response recovery and schema repair                        | `output.agent.md`                                                      |
| Review-feedback precedence and reusable knowledge guidance | `knowledge.agent.md`                                                   |

Write rules and conditions as ordinary Markdown prose or lists. Add training examples to the
relevant agent or to the selected project's `.github/agent-profiles/<profile>/knowledge/*.md`.
Project-specific conditions belong in the profile's `profile.md` or existing per-agent override.
These files provide prompt context and examples; editing them does not fine-tune model weights.

Keep operational flags in `workspace/runtime-config.toml`, resolved through `app.core.config.Settings`.
Agent and skill instructions define responsibilities and policies, rather than duplicating flag
values. See the root README's runtime-configuration section for precedence and supported options.

The shared business-rule section uses `- BR-ID: description` bullets. Indent continuation lines
by two spaces. Put explanations and examples outside the markers so they are not treated as
approved rules. The UI editor preserves all content outside the markers.

Keep the named `##` policy headings used by the runtime: their content is editable, but removing
or renaming a required heading produces an explicit error. Shared coding and Gherkin standards
remain in `workspace/automation-standards.md` and `workspace/feature-standards.md`.

Python remains the execution engine: it parses and validates data, enforces executable safety
and structural checks, routes requests, and runs tools. Markdown defines agent instructions;
it does not execute arbitrary code or replace those checks. JSON remains appropriate for API
transport, generated artifacts, runtime configuration, and the approved quotation input payload;
none of these is the editable shared business-rule store.

## Application skills and shared guardrails

Reusable procedures live in `.github/skills/<name>/SKILL.md`. The allowlisted `AGENT_SKILLS`
registry in `app/agents/agent_instructions.py` attaches relevant skills to canonical agents and aliases.
`workspace-customization` is available for UI maintenance; it is not injected into test generation.

Shared guardrails live in `.github/guardrails/`: source trust, workflow/approval boundaries,
provider/tool policy and execution evidence. The provider boundaries append these policies after
other instruction context, including retry and schema-repair calls. Direct suite generation uses
the same policy. Copilot automatic skill discovery stays disabled; no file grants new tools.

Skills and guardrails supplement executable checks and the mandatory model policy. Editing these
Markdown files refreshes the next invocation and the generated-artifact reuse fingerprint;
review-feedback records retain their existing separate identity. Keep business rules in their
existing marked section, rather than declaring them in a skill or guardrail.

Knowledge → Skills and Knowledge → Guardrails catalogue the files and their enforcement owners.
