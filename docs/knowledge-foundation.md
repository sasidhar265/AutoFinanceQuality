# File-backed knowledge for generation

Set the following in the application environment and restart the application and workers.

```dotenv
KNOWLEDGE_DIRECTORY=workspace/knowledge-base
```

Relative directories resolve under PERSISTENCE_ROOT when configured. On deployments use a private, durable directory shared by the local processes. Restrict filesystem access to trusted operators. The registry contains plaintext drafts, reviewed content and actor names. Keep credentials and personal data out of entries.

## Add approved references

1. Open **Knowledge Agents** at `/knowledge-agents` with administrator access.
2. Create an entry or use **Import JSON** with an exported knowledge contributor. Supply the source reference, domain, profile, workflow stages, purpose, instructions and knowledge text. Put the relevant business terms and identifiers in the name and knowledge text.
3. Save the draft, review the source, record the review note and publish. Only the active publication is searchable. A newer draft leaves the published revision active.
4. Generate from a requirement containing the reference terms in the same profile and stage. The generation instructions identify the selected sources by ID and revision. Withdraw a publication to remove it from subsequent retrieval, or roll back to a previously published version.

## Storage and switching

Leaving KNOWLEDGE_DIRECTORY unset keeps the existing SQLite contributor store and its existing context behavior. The two stores are independent. Before switching, export entries you need from Knowledge Agents. Check each export because it includes the latest draft, which can differ from the published revision. Import, review and publish in the destination. Existing history stays in the original store. Unset the variable and restart to switch back.

Back up the entire directory separately. The versioned registry.json holds revisions, publication pointers and audit events. Local writers use a file lock and atomic replacement. A missing registry starts empty. The application still uses its existing persistence for accounts, suites and other workflows.

## Keyword retrieval

The file path uses the existing publication limits of 20 entries and 48,000 combined knowledge and instruction characters per profile and stage. It builds term counts in memory for each query, so withdrawals require no index maintenance. An exact SHA-256 match on trimmed name, source reference or knowledge text ranks first. BM25 ranks keyword matches across those fields, purpose and domain. Up to five matching entries are supplied as reference material. No matching terms means no additional reference context.

Queries use requirement descriptions for analysis, stories, scenarios and test cases, and selected case titles for ReqnRoll bindings. Other structured generation routes can use the provider prompt. The administrative inventory remains complete. Historical test suites are not automatically indexed.

## Enable hybrid retrieval

Install the semantic extra in the application environment. Provision the pinned model once under the same account and Hugging Face cache used by the application and workers. The second command needs network access only when the snapshot is missing. For offline deployments, prepare the cache on a connected machine and transfer it with its directory structure intact.

```sh
python -m pip install -e '.[semantic]'
python -c 'from app.services.semantic_knowledge import MODEL, REVISION; from huggingface_hub import snapshot_download; snapshot_download(MODEL, revision=REVISION, allow_patterns=["*.json", "*.txt", "model.safetensors"])'
python -c 'from app.services.semantic_knowledge import encoder; print(encoder().encode(["Local model check"]).shape)'
```

The check should print `(1, 384)`. Set both variables and restart the application and workers.

```dotenv
KNOWLEDGE_DIRECTORY=workspace/knowledge-base
KNOWLEDGE_SEMANTIC_ENABLED=true
```

The application loads the pinned all-MiniLM-L6-v2 snapshot locally on CPU. Each process loads the model on first use. A missing dependency, missing snapshot or inaccessible index raises a retrieval error. Set KNOWLEDGE_SEMANTIC_ENABLED to false and restart to resume keyword retrieval with the same files.

### Ranking and review

The model embeds the knowledge field of each approved publication in overlapping passages of up to 240 tokens. The highest cosine similarity between a query passage and a document passage determines its semantic rank. Scores below 0.45 are excluded from the semantic channel. Exact matches take priority. Reciprocal rank fusion adds 1 / (60 + rank) for each matching channel, using one-based ranks for BM25 and semantic search. The top five references are eligible for generation.

In **Knowledge Agents**, open **Review** on a draft to check similar publications in the same profile and overlapping stages. The check excludes other revisions of the same entry. It takes the best match for each passage in both directions and flags entries when both averages reach 0.85. These thresholds are initial defaults. Similarity does not establish that two business rules are equivalent. Reviewers decide whether to publish.

The local index under `indexes/` holds content hashes and normalized vectors in NumPy archives by model version, profile and stage. Each search reads the current publication list and reuses unchanged passages. It never selects content from the index alone. Withdrawn entries are immediately ineligible. Old vectors can remain until the next index refresh for that scope. Stop workers before clearing derived indexes for data removal. They rebuild automatically. Protect these files like the registry. Queries and draft embeddings stay in memory.

Run the optional model-backed test from the development environment with the snapshot provisioned.

```sh
RUN_LOCAL_MINILM=1 python -m pytest -q tests/integration/test_semantic_knowledge.py tests/unit/test_knowledge_retrieval.py
```

## Learn from accepted tests and automation

The workflow is available to administrators when KNOWLEDGE_DIRECTORY is set. It works with keyword retrieval alone or with hybrid retrieval. Automatic organizational memory is independent. An accepted case becomes a candidate for review. Only an explicit knowledge publication makes the example available to generation.

1. In **Test cases**, select the passing cases to retain. Enter the reviewer and click **Approve selected**.
2. Open **Saved knowledge → Manage knowledge → Learn from accepted tests**. Choose a case. The list checks the latest 500 acceptance receipts. New receipts identify the active profile and hash the exact selected suite snapshot.
3. Leave **Include the case’s test data** unchecked unless those values are suitable for reuse. Review the steps, preconditions and Gherkin for sensitive values even when the checkbox is off.
4. For an automation example, choose an accepted automation case with Gherkin and attach relevant C# bindings, services, request builders or JSON fixtures from an extracted pack. Files are read locally into the editable preview. The browser accepts up to eight files of at most 64 KB each. The final reference must fit within 16,000 characters. Keep only relevant excerpts or prepare multiple references.
5. Choose **Preview draft**, remove secrets and personal data, and verify the active profile, usage guidance and stages. Save, review and publish. Drafts can be read by workspace members with knowledge access. Published material can enter the selected provider's generation prompt.
6. For later revisions, edit the existing entry, review and publish again. **Withdraw** stops future retrieval. **Rollback** restores a previously published revision while its evidence is still valid.

Manual cases can inform scenarios and test cases. Accepted automation cases with Gherkin can also inform automation. Attached code examples are scoped to automation alone. A case receipt verifies the case and its exported artifacts. It does not certify later attachments. Reviewers must check those separately. Generation uses the published text as a reference. It never installs or runs an attached file automatically. Current contracts, approved inputs, code validation and execution requirements still apply. No model weights are updated.

The original receipt, selected snapshot and exported artifacts must remain intact in the accepted output directory. Subsequent retrieval checks this evidence and excludes a broken link from the generation cache fingerprint. Restore the original files or accept and review a new reference to replace it. Keep the accepted outputs with the registry when backing up or migrating.

Older receipts without profile metadata are marked in the preview workflow. Verify their scope manually. Older receipts with only a full-suite hash are eligible only when that hash verifies the saved snapshot. Reapprove a partial selection if its old receipt cannot verify it.
