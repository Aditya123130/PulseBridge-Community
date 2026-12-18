# Branch policy

| Pattern | Purpose | Lifetime |
|---|---|---|
| `main` | The default branch: current published source plus reviewed documentation. Updated only by non-force fast-forward or merge. | Permanent |
| `development/<topic>` | Implementation work for a future version | Kept until its work is merged or abandoned; then owner review |
| `qualification-run/<version>` | The exact source a hosted qualification run was dispatched against | Kept as evidence for the release it qualified |
| `validation/<version>-<tree>` | Historical validation of an exact source tree; the suffix is the tree hash | Kept as historical evidence; never rebased, merged into or force-updated |
| `docs/<topic>` | Documentation-only changes | Kept until merged; afterwards a candidate for owner-approved cleanup |
| `maintenance/<version>` | A future maintenance line for a published version, created only when a confirmed defect needs a fix ([policy](ROADMAP.md#maintenance-policy)) | As needed |

## Rules

- Never force-push, rewrite or move a published tag or a historical branch pointer.
- Do not merge `main` into historical validation branches.
- Before updating `main`, check every open pull request. If its head commit would
  become an ancestor of the new `main`, GitHub would mark that pull request merged.
  Stop when that is not intended.
- Version branches are not created only for visual consistency.
- A branch is deleted only with owner approval, after its commits are confirmed to be
  reachable from `main`, a tag or a retained evidence record.
