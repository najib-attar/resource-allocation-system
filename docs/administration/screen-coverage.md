# Administration screens and control contracts

Design: reuse Campus Space `base.html`, `service_base.html`, `components/ui.html`,
`components/services.html`, tokens, shell, calendar, Inbox and native POST forms.
No framework, duplicate scheduling logic or administrative super-permission.

## Implemented delivery after backend acceptance

| Phase / screen | Controls → authoritative destination | Visible state / privacy |
| --- | --- | --- |
| UI-01 Home | Queue filter → `/administration/?queue=…`; item links → existing detail; service cards → room/equipment/waiting/managed-feedback; inventory links → own faculty desk | Bounded scoped pending counts, genuine empty state; no private appointments; GET never allocates |
| UI-02 Academic review | Queue/detail; approve/reject native POST with CSRF, reason, request and review revisions → EligibilityService.decide | Eligibility separate from allocation; self-review unavailable; preserved reservation warning |
| UI-02 Allocation | Strategy POST → Repository.set_strategy; run → execute_allocation → C++ JSON → atomic publication; results/schedules and new persisted run history | Explicit eligible-only processing, outstanding legacy barrier, invalid/stale errors; calendar dates remain separate |
| UI-03 Rooms | Existing room decision, selected occurrences, cancellation → RoomRequestService; configuration/closure native forms → existing policy methods | Designated current approver only; no new blanket faculty approval |
| UI-03 Equipment | Own inventory/type/unit/condition/policy; custodian designation; approve/reject/collect/return/extend → EquipmentService | Reservation ≠ physical possession; due date ≠ return; existing scoped rights |
| UI-03 Directory | Existing `/users` role filter, `/spaces`; approved configuration links | Read-only identities/resources; arbitrary edits and browser accounts deferred |
| UI-04 Calendar | Existing month/week/day/date/filter controls; calendar setup and publication native POSTs | Explicit applicability and optional attribution; no inferred faculty/course commitment |
| UI-04 Waiting | Existing queue/detail/review/refresh/priority/configuration/semester/bind-series POSTs | Preapproval reserves nothing; current faculty/custodian scope and consent retained |
| UI-04 Feedback | Existing managed/private scope and status/category/resource filters; report update POST with revision/action key | Only responsible staff; escaped private text; history and recipient notifications retained |
| UI-05 Reports | Domain + inclusive dates GET → AdminDashboardService.report | Maximum 366 days, current statuses by documented source date, scoped operational denominators; no exports or occupancy inference |
| UI-05 Inbox | Existing read/read-all/feed and source links → NotificationService | Recipient and current parent visibility; unread notices ≠ pending decisions; no academic notifications invented |
| UI-06 Integration | Independent browser + committed PostgreSQL checks across five roles and full regression | All widths, keyboard/focus, invalid/conflict/repeated/unauthorized cases |

All listed screens use real Flask services. Detailed controls, parameter contracts,
persisted effects and regression references are in the
[integration matrix](integration-verification.md). Existing personal actions remain
subject to their original role and ownership checks; administration does not make
an account a student organizer or give it another professor's approval rights.

## Browser coverage

Actual Flask/Edge with disposable PostgreSQL fixtures, at **1440, 1024, 768, 390
and 320 pixels**. Counts are page/width observations, not distinct screens.

| Iteration | Page/width observations | Keyboard steps | POSTs | Verified non-login outcomes |
| --- | ---: | ---: | ---: | ---: |
| UI-01 populated | 15 | 265 | 5 | 0 (logins only) |
| UI-01 empty | 15 | 250 | 5 | 0 (logins only) |
| UI-02 final implementation | 50 | 369 | 6 | 4 |
| UI-03 | 50 | 448 | 8 | 6 |
| UI-04 | 60 | 1173 | 16 | 11 |
| UI-05 | 40 | 280 | 9 | 4 |
| UI-06 independent pipeline | 50 | 730 | 18 | 12 |
| UI-06 configuration controls | 15 | 330 | 15 | 14 |

UI-02 was repeated after the final shared-query extraction. UI-06 also repeats
the retained Professor, Student, legacy eligibility and logout browser suites;
their separate counts and later configuration-control checks are in the
[final acceptance report](acceptance-report.md). Each important POST is checked
against an independent committed PostgreSQL read. Expected 400/403/404/409
responses are recorded separately from unexpected errors.

Representative images, dimensions and hashes are in
[the screenshot gallery](screenshots.md). Raw state dumps and intermediate
captures remain ignored local evidence, outside Git.

## D1 requirements and focused coverage

| Requirement | Screen and existing controls | Focused verification |
| --- | --- | --- |
| R18 · Resource Management | `/administration/resources` offers searchable room and laboratory records, recorded facilities, faculty ownership and separate independent and physical-meeting permissions. Equipment inventory shows aggregate stock and current physical availability. Existing room policies, inventory desks and waiting-list and recurrence configuration remain the control points. | `test_administration_management`, room closure and waiting-offer cases, authenticated browser |
| R19 · University Directory | `/administration/directory` lists people, primary and recorded roles, units and explicit faculty assignments. It links to professor–assistant associations, room approvers and equipment custodians. Account provisioning, password resets and administrator grants use the trusted CLI. | `test_administration_management`, administration authorization, authenticated browser |
| R20 · Academic Management | `/administration/academic` shows periods, sections and CRNs, recorded teaching assignments, published timetable entries and bindings. Missing bindings are shown for weekly commitments and requests in the active allocation. Existing binding and visibility forms stay authoritative. | `test_administration_management`, allocation result and date-binding tests, authenticated browser |
| R21 · Administration Dashboard | `/administration/` shows campus-wide eligibility, allocation and configuration alongside operational queues limited to current approver and custody assignments. It adds live offers, physically overdue loans, unresolved dates and configuration gaps. | `test_administration`, `test_administration_management`, authenticated browser |

D1 management pages provide projections and links. Configuration corrections use existing guarded actions. Changes to base room capacity, building and facilities or university identity records have no new browser write path. D2 implements R17 and the remaining R10 lifecycle under Academic Management. Administrators review owner proposals, inspect native candidate outcomes and activate effective cancellation or replacement. [Effective publication and focused coverage](../professor-services/effective-publication.md).
