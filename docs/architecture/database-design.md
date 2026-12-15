# PostgreSQL application persistence and dated calendars

## Effective academic publication (0051o)

The active effective version supplies academic occupancy and current outcomes.
The last ordinary run pointer remains the native history and eligibility-proof
reference. See the [effective publication design](../professor-services/effective-publication.md)
for immutable snapshots, provenance, the migration and the ER diagram.

## Generalized meeting pilot (0051f)

The schema now has **75 application tables** plus Alembic. Six additive tables
store group meetings, participant responses, confirmed commitments,
revision-scoped move consent, history, and separately published hard
availability. The existing recipient-scoped inbox includes group meeting
events in its source constraint.

One approved student room request may supply an exact interval to an active
physical meeting. The room remains under the existing faculty-approved
reservation lifecycle. Group confirmation and room cancellation use the
shared dated calendar lock. Group commitments release on cancellation
while their history remains auditable.

The opt-in synthetic launcher enables the pilot. See the [architecture
and permission matrix](../research/cdmcs-rehearsal/group-meeting-architecture.md)
and [focused Mermaid ER source](group-meeting-er.mmd).

## Academic course catalogue (0051e)

That revision brought the schema to **69 application tables** plus Alembic. `course`
identifies an offering by course code. A `course_section` has one CRN per
`academic_period` and retains its published title, quota and source metadata.
`teaching_assignment` preserves every named instructor in publication order
and links to a university profile only when the identity is established.
`course_session` records each scheduled weekly meeting with its original
published values, normalized half-open times and a room link where known.
`enrollment` links an existing student to a section for their private timetable.
`course_import` records source digests, provenance and import results by period.

Dated availability and calendars expand the same normalized course records.
Missing rooms leave teaching and enrolment conflicts in effect for the linked
people. An unscheduled section contributes no busy intervals. Room and
appointment recommendations use the existing dated engine inputs. The weekly
academic allocation publication gate rejects dated teaching conflicts before
replacing an active run.

## Durable logout revocation (0051b)

That revision brought the schema to **62 application tables** plus Alembic. `logged_out_session`
records one signed login's denial using university identity, account generation,
SHA-256 nonce digest and server logout time. It contains no cookie or plaintext
CSRF token. Logout commits before clearing the cookie; each subsequent authenticated
HTTP request checks the record. A delayed cookie refresh cannot restore access.
Other browser logins and the existing global account-revocation mechanism remain
independent. Denials survive account deletion/reprovisioning. A populated downgrade
refuses denial loss. See [rollout and retention requirements](../database-operations.md).

## Academic eligibility review (0051a)

That revision brought the schema to **61 application tables** plus Alembic. `request_eligibility`
stores independent human review, provenance, reviewed request revision and review
version. `eligibility_event` holds immutable review/invalidation history.
`allocation_eligibility` binds each run to its reviewed request revisions.
`resource_request.faculty_declaration` stores unverified declared context.

Only currently Eligible revisions enter academic snapshots. Application-state
locking and immutable run proofs reject stale execution/publication. Material edits
invalidate review; inputs included in the active publication remain read-only.
Migration marks every old request Legacy/Pending Eligibility Review without
changing existing results. Outstanding current legacy reviews block replacement;
rejection preserves current reservations until authorized replacement. A populated
downgrade refuses history loss. See the [approved contracts and rollout assumptions](../srs/professor-workflows.md).

## Institutional cost-policy foundation (0050b)

That revision brought the schema to **58 application tables** plus Alembic. Four empty
institutional cost-policy tables separate immutable values, governance history,
an optional current pointer and explicit authority history. No numerical defaults,
authority grants or optimizer activation are introduced. The internal governance
service reuses these tables without a schema change; no public management API or
authority-assignment operation is provided.
See [institutional policy architecture](institutional-cost-policy-design.md).

## Private preference persistence (0050a)

That revision brought the schema to **54 application tables** plus Alembic.
`scheduling_preference_revision` holds private, append-only self-owned intent and
deactivation history keyed by university identity and positive BIGINT revision.
It does not publish availability, store numerical policies or enable an optimizer.
See [personal preference architecture](personal-preferences-design.md) for access,
transactions, account lifecycle and the separately authorized erasure boundary.

## Dated recurring reservations (0049a / 0049b)

That extension brought the schema to **53 application tables** plus Alembic. `reservation_series`
links exactly one existing room or borrowing request, retaining its bounded weekly
rule, original timezone and retry identity. `reservation_occurrence` stores the
complete ordered dated expansion and lifecycle state. Existing request details,
participants, requested items, staff assignments and event/notification systems
are reused, not copied per date. See [recurrence design](recurring-reservations-design.md).

Optional occurrence FKs extend room reservations, organizer commitments, equipment
reservations and extensions. Room reservation/organizer keys now include start_at
while keeping existing overlap exclusions. Deferred aggregate checks prohibit
missing dates, partial confirmation without student consent, incorrect quantities and inconsistent
physical-loan state. Occurrence dates/source identity are immutable; cancellation
changes future state while retaining history. A partial unique unit index prevents
two simultaneous outstanding physical handovers. Extensions must belong to the
same borrowing series; single-period waiting entries cannot point to a series.

`0049b` binds new series to explicitly designated `academic_period` semesters,
records all-required/partial consent and per-date decisions, and adds the shared
`reservation_priority_override` audit. Existing parent priorities cannot change
without a same-transaction immutable actor/time/original/selected/reason record.
Application-state policies hold explicit quotas and permitted priority levels;
no university limits or semester dates are invented. Nullable semester FKs retain
pre-migration records without guessing; administration binds them explicitly.
Parent partial-confirmation summaries are derived from authoritative occurrences.

The migration retains all original rows and identifiers. Downgrade refuses to
discard recurring history; review/export is required rather than silent loss.

## Resource feedback extension (0048a)

This extension introduced tables 49 and 50.
`resource_feedback` links exactly one actual room-use record or handed-over
equipment reservation to its reporter and original owning faculty. `feedback_event`
stores private revisioned actor/time history. Existing notifications gain a fourth
exclusive event source; booking audiences do not receive another participant's
report. Source checks, immutable-association triggers, retry/event uniqueness,
short row locks and transactional publication protect integrity and privacy.
Student group membership reuses explicit `room_invitation` records; no enrollment
or equipment-participant relationship is inferred. See
[feedback architecture](resource-feedback-design.md),
[focused ER diagram](feedback-er.svg) and [Mermaid source](feedback-er.mmd).

## Boundary and authority

PostgreSQL replaces operational CSV inputs, config.txt, and the published local
engine-result.json. Flask application services own transactions. The existing
C++17 engine, EngineGateway, executable verification, and JSON protocol v1 remain
unchanged for room allocation. Iteration 42 adds a separate dated appointment
operation and authenticated application workflows. Iteration 43 adds a separate
student-room selection operation and faculty-approved exclusive reservations.
CSV is an explicit import/export or standalone CLI compatibility tool,
not a database fallback or a second writable application store.

`DatabaseResultAdapter` pins one repository view and delegates file-free formatting
to `BackendResultAdapter`. Internal table names are logical entities, not CSV paths;
existing Raw Data bookmarks are explicit presentation aliases. Offline CSV-to-DTO
conversion belongs only to the importer, never `EngineGateway` or normal request
persistence.

## ER diagrams and physical inventory

Migration `0051n` adds `research_association`, `delegated_research_task` and
`delegated_research_event`. The active professor/assistant pair has a unique
partial index. Each association retains the author and time of establishment
and revocation. A delegated task stays linked to its original association.
The association-scoped submission key, unique event revision, and unique
recipient/event receipt support retry safety. The audit guard preserves
association history, task identities, terminal task state and event snapshots.
An optional Inbox FK is subject to the existing one-source constraint.
Existing `research_task` rows are private and require no migration or backfill.

Migration `0051m` adds `request_withdrawal`, a durable record keyed by the
withdrawn request and its previous revision. An insertion locks application
state, verifies the unpublished revision and advances the existing academic
revision guard. Existing eligibility audit triggers invalidate stale runs
and decisions. The new review guard prevents later approval of a withdrawn
request. `academic_request_section` records the selected course sections.
The service checks each teaching assignment while writing the link, and the
FKs preserve the source relationship. No links are inferred from old request
titles or course codes.

The optional notification FK `academic_history_id` points to a committed
publication receipt in `request_history`. Each run/request has at most one
publication receipt, with at most one delivery per recipient. The source
check still requires exactly one event. Downgrade stops if it would discard
withdrawals, linked sections or publication delivery records.

![High-level ER diagram](database-er-high-level.svg)

- [High-level Mermaid source](database-er-high-level.mmd): principal entities, using only actual foreign-key relationships.
- [Complete physical ER diagram](database-er-physical.svg) and [Mermaid source](database-er-physical.mmd) cover the application tables, Alembic's infrastructure table, and their columns and relationships.
- [Physical schema catalog](database-schema-catalog.md): every column's type/nullability/default, composite keys, unique/check constraints, indexes and deletion policy.

`alembic_version` is Alembic's migration infrastructure. The diagram sources
and catalog are generated from the application models and include this marker. Use
`python scripts/generate_database_diagrams.py`; `--check` detects drift in tests/CI.
The zoomable SVGs reflect these same table and relationship sources.
The portable Mermaid sources can also be rendered with Mermaid CLI, for example:

```text
mmdc -i docs/architecture/database-er-physical.mmd -o docs/architecture/database-er-physical.svg -t neutral -b white
```

Mermaid-safe labels such as `varchar_32` mean SQL `varchar(32)`; the catalog uses
exact PostgreSQL type names.

Cardinalities describe committed physical constraints: every request has at least
one slot. Deferred subtype triggers allow temporary incompleteness inside a
transaction, but not at commit; non-recurring requests require exactly one slot.
An exam-details row belongs to exactly one request; a request has at most one.
The optional parent/primary-unit/run FKs allow unknown organizational hierarchy
and pre-publication state. A run may be inactive; only the singleton state selects
the active run. Composite allocation/suggestion FKs cannot cross run boundaries.

## Tables

### Dated calendar and identity additions

The original 18 allocation tables remain intact. The following ten additive tables
support UC-STU-01 without forcing room-independent appointments into resource requests.

| Table | Responsibility / important relationship |
|---|---|
| login_account | One optional hashed, revocable login per university user; unique username and explicit administration grant |
| academic_period | Explicit named inclusive date interval and recorded timezone; no inferred dates |
| legacy_calendar_binding | Exactly one busy-slot or resource-request reference, academic period, optional planning week, excluded dates |
| professor_availability | Bounded weekday/minute publication for an Instructor, timezone and excluded dates |
| calendar_block | Dated user interval, including professor blocks and organizer unavailability |
| appointment | Student organizer, purpose/duration, aware start/end, revision and lifecycle status |
| appointment_professor | Required professor decision for the appointment's current revision |
| appointment_invitation | Optional student invitation, unanswered or declined |
| appointment_commitment | Confirmed organizer/professor reservation; stored half-open range with per-user GiST exclusion |
| appointment_event | Participant-visible lifecycle history with actor and revision |

`btree_gist` supplies integer equality alongside timestamp-range overlap. The
exclusion constraint prohibits overlap for a mandatory person but allows adjacent
intervals; it does not prohibit shared rooms or reserve optional invitees. Deferred
aggregate triggers require at least one professor, valid participant roles and
current revisions. Confirmed appointments require unanimous approvals and the
exact organizer/professor commitment set with matching times; all other states
must have no commitments. Child writes serialize on the appointment aggregate.

`application_state.calendar_revision` coordinates calendar publication separately
from allocation input revisions. C++ evaluates a repeatable-read snapshot outside
the transaction. The final short locked transaction rejects stale calendar or
appointment revisions, writes approvals/state/commitments/history together and
increments calendar revision when confirmed reservations change. Cancellation and
rescheduling release commitments; changing time resets every approval.

New university result publication checks explicitly mapped commitments against
confirmed appointments before replacing the active run. Unresolved new applicability
for a confirmed participant fails safely. The previous run remains authoritative.
Unbound legacy records are never backfilled or silently ignored during mandatory
appointment evaluation. Details are in [appointment architecture](appointments-design.md).

| Table | Important columns and relationships |
|---|---|
| role | Integer PK; unique name. Primary engine roles remain Student, TeachingAssistant, Staff, Instructor, Administrator. Assigned role labels are preserved, not new priority policies. |
| organization_unit | Integer PK; unique name; nullable type and self-referencing parent FK. Unknown hierarchy/type remains unknown instead of inferred from display names. |
| university_user | Integer PK; primary role FK and nullable primary unit FK; name, email, status and current profile fields. No password or authentication is introduced in this iteration. |
| user_role | Composite user/role PK; assignment ordinal. Preserves assignedRoles order. |
| resource | Integer PK; unique source ordinal; type, name, capacity, building, three feature booleans and availability. |
| resource_request | Integer PK; generated submission ordinal; requester/resource FKs; type, requirements and revision; nullable unique submission key and content fingerprint for exact retries. |
| request_slot | Composite request/ordinal PK; weekday, start/end minutes. Recurring requests retain their ordered occurrence list. |
| exam_details | Request PK/FK; course code/name, exam type, can-split flag. |
| request_participant | Request/user composite PK and unique per-request ordinal; participant role label. |
| busy_slot | Integer PK; user FK, source ordinal, weekday, minutes, reason. |
| application_state | Singleton PK 1; selected strategy, input revision, nullable active-run FK. |
| allocation_run | Generated bigint PK; unique JSON run ID; captured input revision, strategy, status, immutable JSON input snapshot, build metadata and failure explanation. |
| request_decision | Composite run/request PK; status, reason and immutable structured decision payload including engine lifecycle history. |
| allocation | Database PK; run-local allocation ID unique within run; decision/resource FKs; weekday/minutes and assigned count. |
| allocation_participant | Allocation/user composite PK; mandatory human commitments returned by the engine. |
| suggestion_group | Composite decision FK/PK. An empty group preserves "scan found no alternative", distinct from no scan. |
| meeting_suggestion | Group FK; rank, resource FK, slot, score, distances, conflict count and reason. |
| request_history | Integer PK; request FK, optional run FK, event kind/text, timestamp. Application save/import events and run decisions retain their provenance. |

Entity IDs sent to protocol v1 are positive signed 32-bit integers. Run IDs and
database-only allocation/history identifiers are not engine entity IDs. Primary
and foreign keys prevent ambiguous references; CHECK constraints validate types,
positive counts and half-open weekday intervals; UNIQUE constraints prevent
duplicate participants and repeated per-run allocation IDs. Foreign-key and
run/request/resource indexes support the current views.

## Table-by-table architecture review

All 18 tables have distinct current responsibilities; no appointment/authentication
tables were added. The catalog above contains the complete physical verification.

| Table | Necessity, normalization and reviewed relationship |
|---|---|
| role | Necessary shared labels; unique names. Primary role controls C++ dispatch; assigned labels do not introduce new policies. |
| organization_unit | Necessary shared unit names; optional type/parent preserve unknown CSV hierarchy. Self-parent prohibited in SQL; full forests are validated iteratively before initialization and every snapshot. Unsupported manual SQL cycles fail safely on application reads; no organizational editor/type policy is invented. |
| university_user | Necessary identity/profile; unique source order, positive ID and nonnegative year. One profile table avoids unnecessary per-role joins; role-specific empty fields intentionally preserve the protocol. Email is not unique because existing profiles may omit it. |
| user_role | Necessary many-to-many assignment; composite PK prevents duplicates, unique positive ordinal preserves ordering, reverse role index supports referential lookups. |
| resource | Necessary independent resource entity; positive capacity and allowed subtype, explicit facilities/availability, unique positive source order. Three booleans match the current feature set; no generic feature framework needed. |
| resource_request | Necessary request identity/requirements; separate requester/resource FKs and positive unique submission order. Optional unique retry key/fingerprint preserve the same saved identity on exact form resubmission. Per-request revision is metadata; global input_revision controls publication. |
| request_slot | Necessary one-to-many occurrences; composite request/positive ordinal PK, weekday/minute checks. Recurring requests retain multiple occurrences, not duplicated parent requests. |
| exam_details | Necessary conditional one-to-one subtype metadata. Deferred SQL constraints require this row if and only if its parent is an Exam; application checks remain for actionable errors. |
| request_participant | Necessary many-to-many committee membership; composite identity plus unique positive ordinal; reverse user index. Participant role text is descriptive, not access authorization. |
| busy_slot | Necessary independent commitments; valid weekly intervals, user FK and unique positive source order. Overlapping busy slots are legitimate input, so no artificial uniqueness/exclusion rule. |
| allocation_run | Necessary execution provenance; unique correlation ID, allowed status/strategy, nonnegative captured revision, timestamp and immutable JSON input/build. Snapshot duplication preserves exactly what an old run evaluated. |
| application_state | Necessary singleton configuration/publication boundary; PK fixed to 1 and nullable run FK. No redundant index for its single active-run reference. |
| request_decision | Necessary run/request evaluation; composite PK, unique positive per-run ordinal, status check and request lookup index. JSON duplicates some columns intentionally for complete immutable protocol detail; read/publication guards detect inconsistent projections. |
| allocation | Necessary decision/resource assignment; bigint DB identity separate from unique run-local engine ID; composite decision FK, interval/count checks and targeted indexes. Redundant run-only index removed; composite/run-engine indexes already cover that prefix. |
| allocation_participant | Necessary per-allocation human commitments; composite identity and reverse user index. Ordinal zero is retained solely for pre-0041a unknown historical ordering; new application writes use ordered positive values. |
| suggestion_group | Necessary distinction between no scan and a scan with no alternatives; composite decision PK/FK plus unique positive scan ordinal. |
| meeting_suggestion | Necessary ranked alternatives; composite group/rank PK, valid interval, nonnegative scores/distances, resource FK/index. Scores are engine output, not recomputed in Flask. |
| request_history | Necessary timestamped save/import/seed/decision provenance; request FK and optional run FK with lookup indexes. Full engine lifecycle detail remains in the decision payload; this table records application events. |

All FKs use **NO ACTION**, not cascading deletes: referenced history/results cannot
silently disappear. ORM defaults are not automatic SQL defaults; explicit SQL
tools must supply required fields. Structural keys, nullability, unique/check
constraints and deletion behavior are tested against live PostgreSQL for every
table. Revision `0041d` enforces slot/exam/participant subtype completeness with
deferred constraint triggers; before-child parent-row writes prevent write skew,
including repeatable-read transactions. Atomic subtype/slot replacement is allowed.
An empty committee remains valid engine input that can be rejected by C++, not a
new database approval policy. Arbitrary direct SQL is not a supported
alternative application write path.

## Query and integrity findings

Added revision `0041b` validates ordering and scores, adds decision/scan ordering
uniqueness and six reverse/composite lookup indexes. `0041c` removes the redundant
allocation run-only index without deleting data. Upgrading invalid old records
fails atomically; the migration never silently repairs/discards them.

`0041d` validates existing subtype records before installing its SQL functions and
triggers; inconsistent old records abort the upgrade without deletion. `0041e`
adds nullable submission key/fingerprint columns, a unique key and a paired-value
check; existing/imported records remain null. Neither revision adds a table.
SQL functions are migration-owned, so dedicated live trigger/concurrency tests
supplement Alembic's model drift check. Cardinalities and the catalog reflect them.

Reads use bounded bulk queries rather than lazy ORM relationships: the 1,200-request
demo snapshot is tested to use at most 15 SQL statements and return its connection.
Publication batches allocation inserts rather than flushing once per allocation.
Legacy participant-calendar projection loads only the requested users' busy slots,
relevant active-run allocations and explicit committee membership. Academic periods
are joined only through the selected records' bindings. The regression fixture
loads three ORM rows with at most three SELECTs instead of eight rows/six SELECTs;
this measures database work, not a production latency improvement. Bindings outside
the requested horizon remain configured rather than being mistaken for unresolved
dates. No inferred enrollment, duplicate calendar store or schema change is added.
Normal sessions are short-lived and return connections to a pre-ping pool; readers
use repeatable read. There is no database transaction held during C++ computation.

Result validation checks duplicated counts/IDs/room metadata against actual returned
allocations and the captured inputs. The database handles references/rollback;
C++ still handles capacity sharing, conflicts, eligibility and strategy ordering.
No SQL overlap rule is introduced that would forbid legitimate shared-room exams.

Exact keyed Save Only/Submit and Run retries reuse one saved request, history event
and input revision; conflicting reuse returns HTTP 409. The UI supplies a random
key per form. This is not authentication/CSRF protection or engine job deduplication.
All runs remain retained, and no automatic deletion or retry scheduler is added;
see the operations guide for the explicit retention/retry boundaries.

Full snapshots/results are intentionally loaded for the bounded weekly prototype.
Unbounded run/history retention and whole-batch rendering will eventually need
pagination/retention; local demo timings are not a production scalability proof.

## Time and allocation semantics

### Student room additions (Iteration 43)

| Table | Responsibility / important relationship |
|---|---|
| faculty_room_approver | One current designated administrative account per owning faculty |
| room_policy | One explicit owning faculty and student-use/category/access policy per resource |
| room_access | Composite room/user whitelist for restricted rooms |
| room_closure | Date-specific resource unavailability |
| student_room_request | Organizer, verified room, faculty/approver, requirements, dated interval, revision and decision |
| room_invitation | Optional Instructor attendance and response for the current revision |
| room_reservation | One exact confirmed request/resource interval, with per-room GiST overlap exclusion |
| room_organizer_commitment | Exact organizing-student interval, with per-person exclusion and cross-appointment protection |
| room_event | Participant-scoped lifecycle/history, actor and revision |

Migrations `0043a` and `0043b` are additive. Unconfigured resources stay unbookable;
no ownership or academic dates are backfilled. Deferred aggregate triggers enforce
exact approval/revision/commitments and forbid pending reservations. Room-faculty
checks, FKs and bounded category/interval constraints protect stored shape.
Student room exclusivity does not prohibit legitimate sharing among academic exams.
Before faculty confirmation, C++ validates the exact selected room outside the write
transaction; the final state-row lock checks the calendar revision and commits
reservation, organizer commitment and history together. Later academic publication
uses the same lock and cannot overwrite a confirmed student booking or room closure.
Cancellation releases reservations atomically without deleting history.
Optional professor RSVP is not an exclusive personal reservation.
See [student room architecture](student-room-design.md).

### Shared notification inbox

Additive migration `0043c` adds `notification`, bringing the application total to
38 at that revision. Iteration 44 extends its source constraint to exactly one
appointment, room or equipment event. Unique recipient/event pairs prevent duplicates. Source messages
remain in history, not duplicated or parsed for decisions. `read_at` stores each
recipient's durable read state; indexes cover recipient/read/ID and each source FK.
Existing events are backfilled only for their current authorized participants,
excluding the actor. New history and recipient entries commit in the same workflow
transaction, so rollback cannot leave a false approval notification.

Inbox reads recheck current participant/assigned-approver visibility. Removed
invitees cannot retrieve old private content just because an inbox row remains.
Mark-all-read uses the displayed ID boundary: later arrivals stay unread. This
inbox does not reserve time or subscribe to room/professor availability.

### Equipment borrowing additions (Iteration 44)

Migrations `0044a`-`0044c` add nine equipment tables, for **47 application
tables**. [Equipment architecture](equipment-borrowing-design.md) explains the
separate type/physical-unit model, faculty custodian, requests/items, asset
reservations, extensions and actor-scoped events. [Focused ER](equipment-er.svg)
and [Mermaid source](equipment-er.mmd) show the reused identity/ownership links.

Composite FKs enforce request/type faculty consistency and reservation/item/unit
type consistency. A partial GiST exclusion prevents overlapping unreleased asset
reservations. Deferred aggregate triggers enforce nonempty item lists, exact
quantities and physical handover/return state. Half-open aware timestamp intervals
and leading composite-FK indexes support integrity and efficient lookups. A
physical-release check forbids releasing a handed-out but unreturned unit. The
half-open intervals allow adjacent future reservations, but an active unreturned loan always blocks
new matching until physical return, independent of due date.

Equipment operations use a bounded **faculty-row lock**, not the weekly allocation
input revision lock. The C++ matching call runs under this scoped transaction;
failures roll back reservations, lifecycle changes, history and notifications
together. Different faculties remain independent. Submission identities use a
borrower/key uniqueness constraint and immutable payload fingerprint. No existing
room or appointment table is repurposed and no database dependency is added to C++.

Weekly `TimeSlot` and the original allocation protocol v1 remain undated.
Appointments and student room requests use separate dated operations, explicit
academic-period projection and timezone-aware commitments. No term dates are
inferred for legacy records. Appointment approvals and room-faculty approval are
distinct lifecycles, sharing calendar-revision coordination rather than rules.

There is deliberately no blanket exclusion constraint on room allocation rows.
SharedRoomExamBestFitStrategy permits compatible exam sharing and assigns seats
against remaining capacity. Existing C++ rules/strategies remain authoritative;
SQL constraints must not silently impose a different allocation policy.

## Snapshot, concurrency and publication

Weekly allocation input writes briefly lock application_state using SELECT FOR UPDATE, change
the relevant records, and increment input_revision in the same transaction.
Request IDs and submission order use PostgreSQL identities, not MAX(id)+1.
Lock acquisition has a configurable finite timeout.

A run captures a coherent ordered snapshot and creates its run record under this
short lock. C++ executes after committing that transaction, without a global
database lock or open transaction. Publication locks application_state again,
checks the captured revision and refuses stale input. A later completed run cannot
be replaced by an earlier run. Decisions, allocations, participants, suggestions,
history, run status and the active-run pointer commit together. Failed/stale runs
leave the last successful run active. Readers load one repeatable-read snapshot
and one active run, never a mixture of generations.

Save Only commits request/participants/history without allocation. Submit and Run
first commits the request, then executes allocation. If engine execution or
publication fails, the saved request remains pending and previous results remain
visible. An input revision change is a clear retry failure, not an implicit retry
or a partial success.

## CSV mapping and migration

| Existing input | Database destination |
|---|---|
| users.csv | Users, primary/assigned roles, named primary units; preserve profile fields and IDs. |
| spaces.csv | Resources and original file ordering. |
| requests.csv | Requests, ordered slots, exam details and original submission ordering. |
| request_participants.csv | Committee participant mappings and their order. |
| user_busy_slots.csv | Weekly busy slots and reasons. |
| config.txt | Selected strategy; missing/empty/unknown legacy values use the existing greedy fallback. |
| Generated result CSVs/local JSON | Not imported as authoritative results; regenerate using the verified engine. |

The importer validates all files and references before writing, supports dry-run,
and refuses an already populated application. Parsing errors identify the file
and row; reference errors identify the affected entity. No silent skipping or
invented references. Explicit IDs and
ordinals are preserved, then identity sequences are advanced safely. Import is
one transaction. Re-running is rejected rather than overwriting data. Existing
files are never modified/deleted; no destructive migration is authorized.

Alembic revisions are reviewed and tested against real PostgreSQL. Development
and CI use isolated databases. Connection URLs/secrets come from the environment,
never source control. Ordinary web reads/writes must succeed with the CSV data
directory and local result JSON unavailable after cutover.

## Unified calendar publication (0045a)

The calendar adds no event tables. It projects the current allocation run, explicit
academic-period bindings, appointments, room requests, equipment custody and own
blocks in one repeatable-read transaction. `resource_request.calendar_public` is
NOT NULL and defaults to false; a database check prohibits publishing committees.
The nullable indexed `academic_instructor_id` references an existing university
identity and is an explicitly chosen display label, not an inferred enrollment or
new scheduling commitment. Only administrators may publish, and changes enter
request history. Existing engine snapshots and JSON protocols are unchanged.

See [calendar architecture and privacy](unified-calendar-design.md). The regenerated
physical/high-level Mermaid and SVG diagrams include the instructor foreign key.

## Shared waiting-list extension (0047a)

`waiting_list_entry` adds queue metadata, not another request/reservation store.
Exactly one unique room-request or borrowing-request FK is present. Deferred
triggers verify owner/faculty consistency and prohibit active queues from holding
confirmed parents. Unique student/submission identity and fingerprints protect
retries; queue/faculty/status indexes support fair scans. Consent version/time,
current pre-approval, contextual queue key and durable notification milestone
flags live here. `application_state.waiting_notice_minutes` is nullable with a
positive-value check; NULL intentionally disables offer issuance.

Existing calendar-state/faculty locks, GiST exclusions, aggregate integrity,
event tables and notification receipts are reused. See the focused
[waiting-list ER](waiting-list-er.svg), [Mermaid source](waiting-list-er.mmd)
and [transaction/authority design](waiting-lists-design.md).

## Waiting offers and reminders (0051l)

`waiting_offer` records one offer per entry and retains its final outcome.
`waiting_resource_hold` stores a room or one equipment unit per row. GiST
exclusions prevent overlap between offer holds. Resource-row locks and
cross-table triggers protect those holds from reservations and room closures.
The academic and teaching publication gates check the same room intervals.
`reminder_delivery` stores the delivery key committed with the Inbox event.
The additive migration leaves existing requests, queue assignments and
notification history in place. Downgrade is gated when A3 history exists.
