# CDMCS final local acceptance and integration readiness

The accepted scope is a functioning Windows loopback demonstration using an owned fictional faculty profile and a verified native executable. The P8 worktree adds acceptance documentation, portable evidence and a post-hoc analysis. It makes no application, database schema or optimizer change.

## Requirements to evidence

| Stage | State | Requirement and evidence |
| --- | --- | --- |
| C1 | Previously verified | The read-only recovery/audit identified the consent and booking baseline. Original integration tip `a773d4c5c79a23bedd62343d74cea5e3740d49f1`. |
| C2.1 | Previously verified | Complete joint room/time search, including shared delay anchor across batches. Approved commit `3ab99ae`. [P5 traceability](software-evaluation.md) |
| C2.2 | Previously verified | Replacement requests bind the intended meeting and source revision. Faculty approval resumes the same meeting. Participant votes and a final transaction apply the replacement and release the old scoped hold. Historical schema/trigger consistency corrections are included in `7764c33`. [Architecture](group-meeting-architecture.md) |
| C2.3 | Previously verified | Explain applicable, missing and inapplicable preferences without leaking other participants' records. Recover workspace errors without relaxing CSRF or authorization. Approved commit `d1fdb3e`. [P5 traceability](software-evaluation.md) |
| C3.1–C3.2 / P1 | Previously verified | Separate runtime registration, fictional activation and bounded calendar context. The later exact P1 replay matched 74 direct and 24 conditional recommendation rows. [Runtime architecture](group-meeting-architecture.md#owned-runtime-and-search-context) |
| C3.3 / P2 | Previously verified on Windows | Per-database admission, bounded native process, validated direct and relocation replies, and stale-result recovery. P5 reused the independent-process and malformed-response witnesses. Linux deployment gates remain open. [Software witnesses](evidence/software/acceptance-witnesses.json) |
| C4.1–C4.3 / P3 | Previously verified | Persistent owned profile, approved public academic imports with fictional accounts, stable restart and isolation. The independent logical restore matched 78 tables and 44 sequence states. [Portable witness](evidence/software/acceptance-witnesses.json) |
| C5.1–C5.3 / P4 | Previously verified | Participant selection across roles, native recommendations and private preference explanations, actionable consent and physical replacement guidance, responsive keyboard-operable pages at sampled widths. The P5 browser records preserve this scope. [Browser and screenshot evidence](evidence/README.md) |
| C6.1–C6.2 / P5 | Previously verified, unchanged | 923 executed, 922 passed, zero failures, zero errors and one expected Windows platform skip in one full run. Edge and Chrome each passed the authenticated journey. [Regression summary](evidence/software/regression-summary.json) |
| C7.1–C7.2 / P6 | Previously verified, unchanged | Independent 192-request standalone experiment and 64 scalability configurations. [Thesis analysis](scientific-evaluation.md) · [Original archive](evidence/scientific/p6-evidence.zip) |
| C7 human research / P7 | Deferred by owner | Human preference calibration, empirical usability/accessibility work and willingness to consent remain open. Browser automation establishes observed software behavior. |
| C8 / P8 | Implemented locally, pending independent review | Restricted comparison, final documentation, reproducible evidence, [walkthrough](../../demo-walkthrough.md#persistent-fictional-faculty-meetings) and proposed integration sequence. [Post-hoc results](scientific-evaluation.md#post-hoc-application-scope-check) |

Ordinary application coverage remains separate. Continue to use the standard scheduler for appointments and follow [Professor Services requirements](../../srs/professor-workflows.md#existing-workflows-and-remaining-scope) for deferred allocation notifications, cancellation and versioned published replacements. The [requirements index](../../README.md) governs the other ordinary workflows. CDMCS acceptance grants no new access to real calendars or ordinary request data.

## Verified ancestry and integration plan

At the December 8, 2026 read-only check, the live remote integration branch `codex/cdmcs-application-integration` and PR #30 head both resolved to `a773d4c5c79a23bedd62343d74cea5e3740d49f1`. Live `main` matched `6ee8cf6a34970c843df19d087c621a5f9cbc166a`. Both are ancestors of approved P6 commit `c92481c3fd4bcf2f183b01dc8cf098e6547507a9`, the P8 baseline. The recorded branch comparison was 0 remote-only and 9 P6-only commits versus the original integration tip, and 0 main-only and 20 P6-only versus main. Against the original integration tip the approved P6 baseline changes 73 files, with 5,464 insertions and 2,783 deletions. Against main it changes 125 files, with 15,828 insertions and 3,442 deletions. [Full approved ancestry](evidence/historical/integration-ancestry.txt)

Both observed comparisons admit a fast-forward from the observed ancestor tips. Remote changes after the check, future conflicts and hosted checks on the completed branch are still open. Schema `0051j` must be present where the current launcher serves; do not rely on the former `0051h` compatibility exception. Keep artifacts free of private profile data, and use an owned disposable database for integration verification.

1. Obtain independent review of the P8 patch, evidence checksums and scope claims. Record its approved local commit before preparing a remote update.
2. Recheck live main and integration ancestry. If unchanged, propose advancing the head of PR #30 to the approved stack through a normal fast-forward update after authorization. If either ref diverges, review the new differences and any conflicts before choosing an integration strategy.
3. On the final PR head, require the [Linux backend/PostgreSQL regression](../../../.github/workflows/backend-postgresql-regression.yml), including migration and model consistency on disposable PostgreSQL. Run or dispatch the [isolated research workflow](../../../.github/workflows/cdmcs-research-verification.yml) if path filters omit it. Run the P6/P8 unittest modules and restricted replay explicitly. The existing workflow paths and application discovery do not automatically run those documentary research checks.
4. Review CI outcomes, migration ordering, private artifact handling and local demo readiness before seeking merge approval. Record the final test commit and evidence links. Keep this acceptance scoped to the fictional local profile.

## Outstanding deployment and demonstration requirements

| Open item | Status |
| --- | --- |
| Active native-child cleanup after abrupt Linux worker termination | Verify child cleanup and resource recovery when the worker dies during an invocation. |
| Linux resource limits and cross-process admission | Verify production-platform limits, timeout cleanup and multiple workers against isolated PostgreSQL. A hosted application test pass alone does not establish deployment behavior. |
| Database lease connection loss | A dropped connection can release admission while the previous invocation runs within its remaining budget. Stale output is rejected when loss is detected. Production acceptance requires explicit loss behavior and recovery verification. |
| Managed PostgreSQL | Verify transaction advisory-lock lifetime, driver and provider timeout behavior, migrations, backups and restore on the intended service. |
| Production WSGI and HTTPS | Configure and verify the serving stack, HTTPS termination, proxy settings and applicable session/cookie behavior. |
| Production secrets and deployment security | Establish operator-controlled secret provisioning, rotation, least-privilege credentials, monitoring and release security review. |
| Final demonstration period | The verified Fall 2026 profile ends on December 31, 2026. For later live dates, use a separately approved explicitly fictional future fixture or approved later academic inputs. Preserve the official dates and existing profiles. |

The P5 application/browser counts and P6 science and timing counts above are carried forward. P8 verification covers the new restricted analysis, artifact checks and read-only launcher syntax. It does not certify unrestricted public deployment.
