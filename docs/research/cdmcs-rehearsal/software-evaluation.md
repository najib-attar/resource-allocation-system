# CDMCS software evaluation

## Scope and environment

This evaluation covers the locally owned fictional faculty profile and the application regression baseline at approved P4 commit `155a328eeec7c72cb51b5a93cf8071c227b5fd9a`. It measures software behavior through reproducible scenarios. It contains no observations about real participants, user satisfaction, scheduling quality in the field, or production capacity.

| Component | Evaluation environment |
| --- | --- |
| Host | Windows 11 build 26300, eight logical processors |
| Python and web | Python 3.12.14, Flask 3.1.3, Werkzeug 3.1.9 |
| Database | PostgreSQL 17.11, SQLAlchemy 2.1.4, psycopg 3.3.6, Alembic 1.20.0 |
| Browser tools | Node.js 26.13.0, Playwright Core 1.62.1 |
| Native CDMCS | Reviewed Windows executable, SHA-256 `3cccc1c373393c8fc4acf0f36d9e80edc787a613b27cf8143bd7a0884be55b5f` |
| Standard scheduler | Verified application executable, SHA-256 `a68cee7eab8cf12833548b64de7c8e290c8eda8688847e6043511864b1918485` |
| Profile | Separately provisioned `p5-evaluation`, 239 fictional identities, 220 sign-ins, official Fall 2026 academic input dates |
| Regression isolation | Three independently owned loopback PostgreSQL instances, per-test schemas, application discovery matching the CI `test_*.py` job |

The faculty profile retains the published period of 28 September to 31 December 2026 in Europe/Istanbul. The actual-profile browser journey needs still-future dates in that period. After the period, use the recorded browser evidence for the actual profile. The standard application regression includes clearly synthetic 2030 fixtures for native workflow and bounded-search reproduction. Published dates are preserved.

## Evidence key

| Code | Evidence |
| --- | --- |
| F | Current authenticated Flask workflow on the owned P5 faculty profile, with PostgreSQL assertions |
| R | Current CI-equivalent application regression. Named tests are in `tests/` |
| B | Current complete real-browser witness on the managed persistent faculty launcher, followed by database assertions |
| P | Current profile restart and reauthentication with persisted records checked |
| O | Current `cdmcs_owned_runtime_acceptance.py` witness on disposable PostgreSQL |
| E | Current `cdmcs_execution_acceptance.py` witness with actual native calls, independent processes and injected failures |
| Prior | Reviewed evidence carried forward from P1–P4 |
| Open | Outside the verified scope |

The prior record includes P1 exact rehearsal parity and bounded search, P2 native response and execution safety, P3 owned-profile persistence and restore, and P4 targeted browser and workspace coverage. These are separate observations from the current runs. [P1 report](../../../build/cdmcs-p1-report.txt) · [P2 report](../../../build/cdmcs-p2-report.txt) · [P3 report](../../../build/cdmcs-p3-report.txt) · [P4 report](../../../build/cdmcs-p4-report.txt).

## Requirements-to-verification matrix

| ID | Requirement and outcome observed | Evidence |
| --- | --- | --- |
| F01 | Confirm all four shapes. Required guests and cohosts participate in approval; an optional invitee receives a separate decision. | F, B, R `test_group_meeting_workflow` |
| F02 | Published hard availability gates eligibility. Applicable soft preferences affect ranking and saved edits invalidate stale recommendations; missing availability fails closed. | F, P, R `test_group_meeting_preferences`, `test_cdmcs_transparency_recovery`, `test_cdmcs_bounded_search` |
| F03 | Generate direct recommendations, choose one, and confirm it after the required approval. | F, B, R `test_group_meeting_workflow` |
| F04 | Affected participants may refuse one-move relocation while the original time remains. Required approval alone leaves the original in place. The final required consent applies both arrangements. | F, B, R `test_group_meeting_workflow` |
| F05 | Final approval rechecks transactional conflicts. A newly introduced block rolls back relocation and keeps the original commitments. | R `test_block_added_before_last_move_consent_rolls_back_every_change`, `test_new_calendar_conflict_rolls_back_final_vote_and_keeps_published_reservations` |
| F06 | Faculty review reserves a physical room. A separate replacement request resumes after faculty approval. Required votes apply the new room and atomically release the superseded reservation. | F, B, R `test_group_meeting_replacement_rooms`, `test_group_meeting_reschedule` |
| F07 | Teaching, ordinary appointments and reserved rooms constrain suggestions. An imported teaching interval also appears in the owned profile's participant and room projections. | F, P, R `test_group_meeting_rooms`, `test_standard_scheduler_and_personal_blocks_respect_group_confirmation`, `test_teaching_publication_and_group_confirmation_protect_each_other` |
| F08 | Cancellation releases meeting commitments. Revision clears approvals. Confirmed meeting replacement retains prior decision history. | F, P, R `test_revision_clears_approvals_and_cancellation_releases_commitments`, `test_group_meeting_reschedule` |
| F09 | Workspace actions, committed Calendar entries and Inbox links stay aligned with participant roles and decisions. | F, B, R `test_group_meeting_projection` |
| F10 | Saved preferences and availability, meeting and proposal history, room commitments, ordinary appointments and notifications survive a managed restart and reauthentication. | P, Prior P3 isolated backup/restore |
| F11 | Eight participants including the organizer, three consecutive search dates, and a 256-candidate bound. The late feasible room survives complete batching; over-budget requests fail explicitly. | B, O, R `test_cdmcs_bounded_search`, `test_group_meeting_search_batches`, `test_cdmcs_rehearsal` |
| S01 | Meeting details, replacement proposals, Inbox and Calendar are participant scoped. The Administrator receives no implicit access, and the five roles can open their own authorized workspace. | F, B, R `test_group_meeting_projection`, `test_group_meeting_replacement_rooms`, `test_group_meeting_reschedule` |
| S02 | Cross-user, stale or mismatched recommendation and room submissions are rejected. A replacement room cannot be attached to a different or new meeting. | F, R `test_scope_is_private_and_rejected_for_a_different_or_new_meeting`, `test_cdmcs_transparency_recovery` |
| S03 | CSRF rejection, durable revoked-session rejection, and disabled accounts. | F, O, R `test_logout_sessions`, `test_group_meeting_preferences`, `test_group_meeting_replacement_rooms` |
| S04 | Preference state stays owner scoped. Results omit individual fallback identity and private calendar block details. | R `test_cdmcs_transparency_recovery`, `test_group_meeting_projection`; Prior P3 persistent private-block witness |
| S05 | Ordinary startup leaves the pilot disabled. Wrong ownership evidence, schema, roster, database and executable digest block activation. | F, O, R `test_cdmcs_faculty_profile`, `test_cdmcs_rehearsal`, `test_postgres_runtime_independence` |
| S06 | The same runtime rejects a competing process. Other owned runtimes remain independent. A terminated worker releases admission; invalidated lease prevents result publication. | E, F; Prior P2 Windows execution safety |
| S07 | Native execution failures and malformed responses fail closed. A failed later batch produces no partial tickets. | E, R `test_cdmcs_response`, `test_cdmcs_rehearsal`; Prior P2 real transport and native hardening suite |
| S08 | Concurrent approval has one winner. Failed final validation rolls back changes and prevents a duplicate reservation. | F, B, R `test_group_meeting_workflow`, `test_group_meeting_reschedule`, `test_room_requests` |
| B01 | Faculty-scale filtering, keyboard selection/removal and focus restoration, and no horizontal overflow at 320, 390 and 768 pixels. | B; Prior P4 desktop and mobile evidence |
| P01 | Backup and restore across 78 public tables and 44 sequences. | Prior P3 isolated restore, reused |
| A01 | Exact native scores and order compared with the independent V15 oracle for bounded application cases. | R includes existing application oracle cases; Prior P1 and P2 numerical evidence. Comprehensive evaluation is reserved for P6. |
| L01 | Screen-reader output, touch-device usability, Firefox and Safari. | Open |
| L02 | Abrupt Linux active-native-child cleanup, Linux deployment admission and resource-limit behavior, cloud database/transaction compatibility, HTTPS and production security. | Open deployment blockers |

## Scenario results and evidence

| Witness | Result | Evidence |
| --- | --- | --- |
| P5 provisioning and signed-in functional workflows | 1 profile provisioned and 1 scenario sequence passed, with all four shapes and five roles, declined and unanimously approved moves, and a confirmed physical replacement. | `build/cdmcs-p5-initialize.log`, `build/cdmcs-p5-functional.log` |
| Managed restart | 1 passed. Session reauthentication, academic counts and published teaching occupancy, meeting state, votes, reservations, revisions and notifications were checked. | `build/cdmcs-p5-restart.log` |
| Edge 158.0.4370.61 | 1 full journey and its database checks passed. Zero uncaught page JavaScript errors. | `build/cdmcs-p5-edge.log`, `build/cdmcs-p5-browser/edge/summary.json` |
| Chrome 158.0.8127.108 | 1 full journey and its database checks passed. Zero uncaught page JavaScript errors. | `build/cdmcs-p5-chrome.log`, `build/cdmcs-p5-browser/chrome/summary.json` |
| Owned runtime isolation and account checks | 1 passed, zero failures, errors or skips. | `build/cdmcs-p5-owned-runtime.log` |
| Cross-process native execution safety | 1 passed, zero failures, errors or skips. Independent workers ran and recovered admission after termination. The test injected malformed transport or protocol outcomes, exhausted search time, stale calendars and preference revisions, and an unexpected exception as controlled negative cases. | `build/cdmcs-p5-execution.log` |

The reported browser roles are Student, Instructor, Research Assistant, Staff and Administrator. A Student organized the browser journeys and other Students made required and optional decisions. Four unrelated signed-in roles were denied the organizer's detail route. The application suite also checks unrelated Student access and private Calendar and Inbox scope.

### Selected screenshots

| Figure | Evidence |
| --- | --- |
| Participant filtering and selection | [Edge picker](../../../build/cdmcs-p5-browser/edge/01-participant-picker.png) |
| Native options on a 390 px viewport | [Chrome direct recommendations](../../../build/cdmcs-p5-browser/chrome/02-direct-mobile.png) |
| Decision still pending after required approval | [Edge relocation awaiting last consent](../../../build/cdmcs-p5-browser/edge/06-relocation-awaiting-consent.png) |
| Faculty-approved physical replacement applied | [Edge meeting replacement history](../../../build/cdmcs-p5-browser/edge/07-physical-replacement-confirmed.png) |

### Full application regression

One complete run executed all 923 discovered test methods in 81 modules on the P5 worktree. All three shards exited successfully. The one expected Windows skip was the Linux executable-permission test. There were no retries or unexpected failures in this run.

| Owned shard | Executed | Passed | Failed | Errors | Skipped |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 275 | 274 | 0 | 0 | 1 |
| 2 | 323 | 323 | 0 | 0 | 0 |
| 3 | 325 | 325 | 0 | 0 | 0 |
| **Total** | **923** | **922** | **0** | **0** | **1** |

The run took about 42 minutes including shard startup and shutdown. This is elapsed test wall time. No new implementation defect was reproduced. [Machine-readable regression summary](../../../build/cdmcs-p5-regression/summary.json).

The browser witness uses actual sign-in, CSRF-protected browser forms and the pinned native planner. It checks the original time immediately after refusal and again before final consent. The physical workflow verifies the current arrangement before application, resumes through the approved room link, applies the replacement after the participant decision, and observes cancellation of the superseded booking. Its read-only PostgreSQL checks verify final meeting states, affected consent and reschedule votes, exact commitment starts, absence of commitments for the refused proposal, and a single surviving room reservation. Browser report JSON records only tool metadata and outcome counts. Screenshots depict the fictional application with rendered UI only.

The stored P3 backup evidence compared a logical restore in separately created infrastructure to the owned source across 78 tables and 44 sequences. P5 reused that evidence and repeated restart and record checks. It did not read or mutate the original ITU database, the reviewed P3 profile, or the P4 verification profile.

## Reproduce

Use the Windows application checkout, the existing Python environment, PostgreSQL tools including matching dump and restore binaries, an approved local academic-input directory, and the two verified native executables. The application executable defaults to the build under `build/backend` in the current checkout. The PowerShell variables below refer to those local paths.

```powershell
$py = 'C:\path\to\python.exe'
$pg = 'C:\path\to\pgsql\bin'
$native = 'C:\path\to\cdmcs_i1.exe'
$src = 'C:\path\to\approved\data\itu_demo'
$sha = '3cccc1c373393c8fc4acf0f36d9e80edc787a613b27cf8143bd7a0884be55b5f'
$env:PYTHONTZPATH = ''
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:CDMCS_REHEARSAL_TEST_ENGINE = $native
$env:PLAYWRIGHT_NODE_MODULE = 'C:\path\to\playwright-core'
& $py -B -u scripts/run_cdmcs_faculty.py --profile p5-evaluation --postgres-bin $pg initialize --academic-inputs $src --engine $native --engine-sha256 $sha
& $py -B -u tests/cdmcs_faculty_acceptance.py --profile p5-evaluation --postgres-bin $pg --engine $native --engine-sha256 $sha
& $py -B -u tests/cdmcs_faculty_acceptance.py --profile p5-evaluation --postgres-bin $pg --engine $native --engine-sha256 $sha --restart
& $py -B -u tests/cdmcs_owned_runtime_acceptance.py --postgres-bin $pg --engine $native --engine-sha256 $sha
& $py -B -u tests/cdmcs_execution_acceptance.py --postgres-bin $pg --backend build/backend/allocation_system.exe --engine $native --engine-sha256 $sha
& $py -B -u tests/cdmcs_application_regression.py --postgres-bin $pg --engine $native --engine-sha256 $sha --output build/cdmcs-p5-regression --jobs 3
```

Run the following browser commands in order against that evaluation profile after the authenticated workflow and restart. The launcher and browser must share the same loopback context. Use a fresh P5 profile and new evidence directory for repeated evaluation runs. The exact dates below are the historical observations. When reproducing during the official period, use available future weekdays for both dates and a distinct date pair per browser.

```powershell
& $py -B -u tests/cdmcs_faculty_browser.py --profile p5-evaluation --postgres-bin $pg --backend build/backend/allocation_system.exe --engine $native --engine-sha256 $sha --search-date 2026-12-16 --replacement-date 2026-12-18 --channel msedge --p5-evidence build/cdmcs-p5-browser/edge
& $py -B -u tests/cdmcs_faculty_browser.py --profile p5-evaluation --postgres-bin $pg --backend build/backend/allocation_system.exe --engine $native --engine-sha256 $sha --search-date 2026-12-17 --replacement-date 2026-12-21 --channel chrome --p5-evidence build/cdmcs-p5-browser/chrome
```

The regression runner rejects externally configured database URLs, uses owned disposable instances, and writes per-shard logs and counted results under its output directory. Browser runs generate `summary.json` and PNG screenshots under the selected evidence directories. Keep evaluation profiles, raw diagnostics, credentials, signed tickets and other generated private files out of version control.

## Interpretation

These are application-level functional and security checks on synthetic data. Production penetration testing, independent security certification and accessibility conformance remain outside scope. The Linux active-native-child termination and cloud database lifetime concerns remain deployment blockers. Defined keyboard interactions were tested in the installed Chromium browsers. Screen-reader behavior was not evaluated. No usability study, scientific performance claims or aggregate preference estimates are represented by this evidence.
