# Professor Services v1 — approved contracts

The nine supplied UC-PROF PDFs and handoff audit are reference material. The user's later eligibility, legacy-data and published-revision decisions govern implementation. Original handoff files remain unchanged.

## Current integration and reviewed source

Student [PR #24](https://github.com/najib-attar/resource-allocation-system/pull/24)
and Professor [PR #25](https://github.com/najib-attar/resource-allocation-system/pull/25)
are merged into `main`. Professor Services was developed separately on
`codex/professor-services-v1`, based on audited Student UI-10 commit `747c925`,
then integrated with main. The Professor eligibility-notice migration is `0051c`.
No deployment is implied by the merge.

Initial reviewed main was `d9a63f3ef0f5f22b56a79af670c740a13f7bb6ad`.
Subsequent integration preserves governance/CDMCS work and C++ strategies/protocols.
Authentication now includes durable per-login logout revocation from `0051b`;
see [operations and rollout](../database-operations.md).

## Identity and supported inputs

The existing role is **Instructor**. An active enabled Instructor may submit, read and revise only self-owned academic requests. Identity comes from the signed session and is checked again in the service. Administrator flags, committee participation, public attribution and declarations grant no access to a peer's private request.

Exam, OneTime, Recurring and CommitteeMeeting reuse ResourceRequest, explicit resource IDs, weekday/minute slots, exam details and required participants. Faculty/course/activity descriptions are declarations, not verified affiliations. New exams require course code/name and a supported examination type. Committees require at least one active, unique participant; they do not create student-professor appointments. Existing resource/role/conflict rules still determine allocation.

Academic recurrence uses the existing weekly-slot contract, not the dated student reservation-series contract. Dated commitments require existing explicit period bindings; no dates, enrollment or faculty entitlement are inferred.

## R09 — My Availability

An authenticated Instructor manages their own availability from the Professor workspace. The Overview presents a dated Monday–Sunday week in the configured university timezone. It combines published academic commitments, confirmed appointments and meetings, optional attendance, valid office-hour occurrences, published general meeting windows, soft preferences and personal unavailable periods. Undated academic records show a warning. Empty days and missing general availability provide no confirmation of free time.

| Section | Existing contract |
|---|---|
| Overview | The read-only `/professor/availability` view uses the owner-scoped personal schedule, explicit academic bindings, published teaching, and the established recurring window expansion. |
| Office Hours | `/appointments/availability` uses `ProfessorAvailability` and `AppointmentService.publish_hours/remove_hours`. Inclusive validity dates, excluded dates and protection of future confirmed appointments remain in force. Ordinary student appointments use these hours. |
| General Availability | `/meetings/preferences?section=general` uses `GroupMeetingAvailability` and the existing group-meeting revision and validation path. Required participants need explicit hard windows within the meeting period. Relocation opt-in retains the existing consent and conflict checks. |
| Scheduling Preferences | `/meetings/preferences?section=preferences` uses `SchedulingPreferenceRevision` and `GroupMeetingPreferenceService`. Preferred weekdays, preferred windows and desired gap affect ranking under the existing effective-date and timezone rules. Feasibility continues to use hard windows and calendar conflicts. |
| Personal Blocks | `/appointments/calendar?section=blocks` uses `CalendarBlock` and `AppointmentService.block/unblock`. Ownership, CSRF, interval checks and confirmed-commitment protection apply. Reasons are private to the owner. Published teaching and other academic allocations remain active. |

The group meeting settings require the existing CDMCS workspace and its authenticated roster boundary. When CDMCS is disabled, both tabs explain that the settings are unavailable. General availability supports the existing date-bounded weekly publication and relocation opt-in. Date-specific exceptions are supported by Office Hours. Dated personal blocks can indicate unavailability on specific dates. The existing general and soft forms allow one interval on a new weekday and preserve any additional stored intervals. The full University Calendar and legacy endpoints remain available.

## R10 and R11 — Academic lifecycle and My Courses

R10 adds an owner withdrawal record for the current revision of a pending or
eligible declaration outside the active publication. Withdrawal preserves
request, review and allocation history. The revision and eligibility guards
invalidate stale reviews and running allocation snapshots. Eligibility
approval and rejection retain their existing Inbox receipts. Successful
allocation publications write a separate private Inbox notice for each
processed professor-origin request revision in the published run.

Published requests use the D2 owner proposal and administrative review workflow.
Approval preserves the incumbent. An authorized activation either releases the
incumbent or publishes a genuine replacement. See [effective academic publication](../professor-services/effective-publication.md).

R11 adds actions to My Courses for an exam, additional lecture, or laboratory
session using the existing academic request form. Teaching-assignment section
IDs identify one course and term. The server validates the caller's assignment
to every selected section and derives exam course code and title from the
catalogue. Related requests come from persisted section links and are visible
to the requesting professor. Revisions retain the original links. Section
quota reflects published capacity metadata. Enrollment counts come from
available enrollment records, deduplicated by student across sections.
Missing records remain unspecified. The allocation engine uses the
professor's declared expected attendance. Manual requests retain their
existing declaration fields and can have no course link.

## R12 — Research Tasks

Administration explicitly associates enabled Instructors with enabled
Research Assistants. Both parties can have multiple associations. The
existing Research Assistant profile rules establish role eligibility.
Departments, courses and historical interactions provide no assignment authority.

Professors can assign work with a title, description and optional deadline
and can revise or cancel outstanding work. Assistants move their assigned
tasks from Pending to In Progress to Completed. Completed and cancelled
tasks keep their history. Revision checks and row locks serialize changes.
Assignment, revision and cancellation notify the assistant. Completion
notifies the professor. Inbox receipts commit with the event and use the
same current relationship checks as task pages.

Revocation hides all task details and Inbox entries for that association
from both participants while preserving the stored audit. A later
association creates a new history. An inactive account or ineligible role
suspends both parties' access while that condition persists. Administrators
manage association metadata. Assistants manage private personal tasks
separately. Deadlines stay on task pages and any meeting uses the existing
Meetings service.

## R13 — Professor Home and My Activity

Professor Home uses one repeatable-read snapshot for decisions, dated
occupancy, academic counts, delegated tasks and the Inbox. The action list
includes outstanding appointment approvals, current group meeting responses
and rescheduling votes, room invitations, and eligible owner corrections
after an eligibility rejection. Administrative review and allocation remain
administrative work. Delegated deadlines and Inbox changes appear as reminders
and updates. Task deadlines stay off the calendar.

Today's schedule uses the university timezone, authorized teaching and
academic bindings, confirmed meetings and room use, private blocks, office
hours, and configured preferred time windows. Availability and soft
preferences have separate labels. Optional and completed entries are marked.
Upcoming counts cover the next seven local calendar dates including today.
The weekly count includes only remaining blocking commitments. Missing dated
bindings still produce a warning.

My Activity filters authorized appointments, general meetings, academic
requests, delegated tasks, room activity and own equipment or waiting-list
records in the database before pagination. The service keeps current domain
states and available revision numbers. One recurring reservation series has
one activity record. Calendar occurrences and the complete history remain on
their source routes. A physical booking is collapsed only when a visible
confirmed meeting represents the same dated arrangement. Independent bookings
stay visible when referenced by cancelled or inaccessible meetings.

### Professor Portal coverage

| Requirement | Disposition |
|---|---|
| R09 | Unified Availability covers current commitments, office hours, group settings and personal blocks. |
| R10 | Owner withdrawal, eligibility and allocation notices, and D2 published cancellation and replacement are implemented. Separate decisions and effective activation are recorded in request history and the Inbox. |
| R11 | My Courses uses explicit teaching-assignment and section links. |
| R12 | Research task delegation uses explicit active administrative associations. |
| R13 | Professor Home and My Activity use authorized read projections and existing action routes. |

## Three independent state axes

| Axis | Authoritative state | Meaning |
|---|---|---|
| Administrative eligibility | Pending Eligibility Review / Eligible / Eligibility Rejected, reviewer/reason/time, reviewed revision and review version | Human review; never a reservation or guarantee |
| Allocation | Existing Pending / Approved / Rejected from the active successful run | Existing C++ outcome; Pending means no active decision for this revision |
| Calendar publication | Existing academic bindings, publication metadata and visibility | Dated projection; review does not change existing commitments |

New records begin Pending Eligibility Review. A different active administrator may approve/reject with a reason and current request/review revisions. Self-review is prohibited, including administrator-owned legacy requests; another administrator is needed. Review alone changes no reservation or calendar commitment.

Only Eligible records reviewed at the current request revision enter allocation. All repository snapshot/start/publication paths enforce this. Presentation snapshots retain all records but cannot be executed. The production Python gateway refuses raw unguarded academic inputs; standalone protocol fixtures require an explicit opt-in unused by production. C++ JSON is unchanged and its CLI has no database publication authority.

PROF-UI-08 hardens the existing boundary: the default gateway accepts only canonical repository input types and invokes their canonical validator directly. A duck-typed marker, subclass or overwritten instance method is not evidence of administrative eligibility. This changes no eligibility policy, role permission, C++ strategy or wire protocol.

## Revisions, concurrency and audit

Owners may revise unpublished requests with an expected revision. Material revisions reset eligibility, clear the reviewer/reviewed revision and record history. Database triggers also invalidate reviewed parent/subtype/slot/participant edits outside the service.

Every request included in the active publication is read-only, including engine-rejected outcomes and requests whose eligibility was later rejected. Service and database checks cover direct requests and concurrency. Professor revisions and eligibility decisions leave existing reservations, request inputs and calendar commitments intact until authorized replacement excludes the request. Separate existing administrative calendar-publication metadata operations retain their own permissions and semantics. Versioned replacement requests are explicitly deferred.

Academic inputs, eligibility decisions, run capture and publication serialize through ApplicationState. Runs store input revision plus immutable per-request revision/review-version proof. The gateway revalidates captured inputs before execution. A later edit/review makes an in-flight run stale; publication refuses it and retains previous results. It does not retroactively rewrite already captured engine input.

Eligibility events and run proofs cannot be rewritten, deleted or truncated. Request/review versions reject stale forms. Existing global CSRF covers all new POSTs. Professors receive no eligibility, allocation, strategy, staff room-review or calendar-publication authority.

## Legacy compatibility and migration

Migration `0051a` adds `faculty_declaration` and three tables: `request_eligibility`, `eligibility_event`, `allocation_eligibility` (61 application tables). All existing requests become Legacy / Pending Eligibility Review with baseline revision and audit record. None is automatically approved. Allocations, decisions, history, active publication and reservations are preserved.

Outstanding legacy reviews in the current published batch block a new run and replacement publication. The administrative queue lists their IDs and explains the block. Rejection excludes a legacy record from future snapshots but preserves its reservation until authorized replacement; the review screen warns about the pending change. Every legacy request requires individual review before future participation, including records outside the current publication.

Rollout requires a maintenance window: stop old workers, back up, apply Alembic through current head `0051b` (including `0051a`), restart matching code. Migration increments input revision to invalidate old in-flight publications. No operational migration was executed. A populated downgrade refuses eligibility/provenance/history loss; archival/rollback needs separate review. Historical fixture replay is restricted to owned random test schemas and is not a production rollback tool.

New imports, repository saves and demo seeds remain pending by default. Local-demo `seed --review-academics` explicitly reviews only newly generated fictional data through the real administrator service; it does not approve existing profiles or legacy databases. Admin save/run shortcuts now lead to review first.

## Existing workflows and remaining scope

UC-PROF-01–05 retain appointment hours/approvals, personal blocks, optional room invitations, calendar and Inbox. Confirmed appointments prevent incompatible blocks/hour removal. Optional attendance grants no faculty approval or custody rights.

UC-PROF-06–08 have shared Jinja intake/revision forms and JSON submission. UC-PROF-09 has owner list/detail filters, allocations, reasons/history and explicit bindings. Reads are private/no-store. Academic service errors use JSON for the API; existing authentication, CSRF and general HTTP errors retain their established response behavior. Database failures return safe errors; invalid/private/stale operations commit no partial change.

A recorded administrator eligibility decision on a professor-submitted request
creates a private Inbox receipt for its owner. The receipt links to the exact
review reason. The Professor Portal follows the implemented
[frontend sequence](../professor-services/frontend-plan.md), using the shared
Campus Space system. Allocation notifications, cancellation and versioned
published replacements remain deferred.

See [traceability](../professor-services/traceability.md) and [acceptance](../professor-services/acceptance-report.md) for executed evidence and limitations.
