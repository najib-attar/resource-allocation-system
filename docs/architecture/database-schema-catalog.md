# Physical schema catalog

Generated from SQLAlchemy metadata. `alembic_version` is migration infrastructure, not one of the 90 application tables.

Foreign keys use PostgreSQL **NO ACTION** unless explicitly marked RESTRICT; no implicit cascading deletion. Nullable columns are explicitly listed; all others are NOT NULL.
ORM Python defaults are not server defaults. SQL import/admin tools must supply required values unless an identity/server default is listed.

## academic_candidate

Private immutable native input, result and build provenance for an approved replacement.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| change_id | bigint | PK; FK -> academic_change.id | no | - |
| approval_revision | integer | - | no | - |
| calendar_revision | bigint | - | no | - |
| input_revision | bigint | - | no | - |
| snapshot | jsonb | - | no | - |
| digest | text | - | no | - |
| result | jsonb | - | yes | - |
| build | jsonb | - | yes | - |
| error | text | - | yes | - |
| created_at | timestamp with time zone | - | no | now() |

- Primary key: `change_id`.
- Foreign key: `(change_id) -> academic_change (id)`; NO ACTION.
- Check: `(result IS NULL) = (build IS NULL)`.
- Check: `digest ~ '^[0-9a-f]{64}$'`.
- Check: `result IS NOT NULL OR error IS NOT NULL`.

## academic_change

Owner-scoped proposal tied to the exact effective version, request revision and eligibility proof.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| publication_id | bigint | FK -> effective_publication.id | no | - |
| request_id | integer | FK -> resource_request.id | no | - |
| request_revision | integer | - | no | - |
| eligibility_version | integer | - | no | - |
| owner_id | integer | FK -> university_user.id | no | - |
| kind | text | - | no | - |
| reason | text | - | no | - |
| proposed | jsonb | - | yes | - |
| bindings | jsonb | - | yes | - |
| replacement_id | integer | - | yes | - |
| status | text | - | no | 'Submitted' |
| revision | integer | - | no | 1 |
| reviewer_id | integer | FK -> university_user.id | yes | - |

- Primary key: `id`.
- Foreign key: `(owner_id) -> university_user (id)`; NO ACTION.
- Foreign key: `(publication_id) -> effective_publication (id)`; NO ACTION.
- Foreign key: `(request_id) -> resource_request (id)`; NO ACTION.
- Foreign key: `(reviewer_id) -> university_user (id)`; NO ACTION.
- Check: `(kind = 'replace') = (proposed IS NOT NULL AND bindings IS NOT NULL AND replacement_id IS NOT NULL)`.
- Check: `kind IN ('cancel', 'replace')`.
- Check: `length(btrim(reason)) BETWEEN 1 AND 2000`.
- Check: `reviewer_id IS NULL OR reviewer_id <> owner_id`.
- Check: `revision > 0`.
- Check: `status IN ('Submitted', 'Approved', 'Rejected', 'Candidate ready', 'Unsuccessful', 'Effective', 'Stale')`.
- Unique: `replacement_id`.
- Index: `ix_academic_change_owner_id (owner_id)`.
- Index: `ix_academic_change_request_id (request_id)`.
- Index: `ix_academic_change_reviewer_id (reviewer_id)`.
- Index: `uq_academic_change_open (publication_id, request_id)`.

## academic_change_event

Append-only proposal review, candidate and activation audit.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| change_id | bigint | FK -> academic_change.id | no | - |
| revision | integer | - | no | - |
| status | text | - | no | - |
| actor_id | integer | FK -> university_user.id | no | - |
| reason | text | - | no | - |
| created_at | timestamp with time zone | - | no | now() |

- Primary key: `id`.
- Foreign key: `(actor_id) -> university_user (id)`; NO ACTION.
- Foreign key: `(change_id) -> academic_change (id)`; NO ACTION.
- Unique: `change_id, revision`.
- Index: `ix_academic_change_event_actor_id (actor_id)`.

## academic_period

Explicit named calendar validity and timezone; no inferred legacy dates.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | integer | PK | no | identity |
| name | varchar(200) | - | no | - |
| start_date | date | - | no | - |
| end_date | date | - | no | - |
| timezone | varchar(100) | - | no | - |
| is_semester | boolean | - | no | false |

- Primary key: `id`.
- Check: `start_date <= end_date`.
- Unique: `name`.

## academic_request_section

Authoritative links from an academic request to selected course sections, checked against the owner teaching assignments at submission.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| request_id | integer | PK; FK -> resource_request.id | no | - |
| section_id | integer | PK; FK -> course_section.id | no | - |

- Primary key: `request_id, section_id`.
- Foreign key: `(request_id) -> resource_request (id)`; NO ACTION.
- Foreign key: `(section_id) -> course_section (id)`; NO ACTION.
- Index: `ix_academic_request_section_section_id (section_id)`.

## academic_retirement

Permanent declaration exclusion committed with its authorized effective successor.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| request_id | integer | PK; FK -> resource_request.id | no | - |
| change_id | bigint | FK -> academic_change.id | no | - |
| publication_id | bigint | FK -> effective_publication.id | no | - |

- Primary key: `request_id`.
- Foreign key: `(change_id) -> academic_change (id)`; NO ACTION.
- Foreign key: `(publication_id) -> effective_publication (id)`; NO ACTION.
- Foreign key: `(request_id) -> resource_request (id)`; NO ACTION.
- Unique: `change_id`.
- Index: `ix_academic_retirement_publication_id (publication_id)`.

## allocation

Assigned resource/time/count, linked to exactly one run/request decision.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| run_id | bigint | FK -> request_decision.run_id | no | - |
| request_id | integer | FK -> request_decision.request_id | no | - |
| engine_id | integer | - | no | - |
| resource_id | integer | FK -> resource.id | no | - |
| day | integer | - | no | - |
| start_minutes | integer | - | no | - |
| end_minutes | integer | - | no | - |
| assigned_participants | integer | - | no | - |

- Primary key: `id`.
- Foreign key: `(resource_id) -> resource (id)`; NO ACTION.
- Foreign key: `(run_id, request_id) -> request_decision (run_id, request_id)`; NO ACTION.
- Check: `assigned_participants > 0`.
- Check: `day BETWEEN 1 AND 7`.
- Check: `engine_id >= 0`.
- Check: `start_minutes >= 0 AND start_minutes < end_minutes AND end_minutes <= 1440`.
- Unique: `run_id, engine_id`.
- Index: `ix_allocation_decision (run_id, request_id)`.
- Index: `ix_allocation_request_id (request_id)`.
- Index: `ix_allocation_resource_id (resource_id)`.

## allocation_eligibility

Immutable per-run request revision and eligibility-version proof used to reject stale replacement publications.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| run_id | bigint | PK; FK -> allocation_run.id | no | - |
| request_id | integer | PK; FK -> resource_request.id | no | - |
| request_revision | integer | - | no | - |
| eligibility_version | integer | - | no | - |

- Primary key: `run_id, request_id`.
- Foreign key: `(request_id) -> resource_request (id)`; NO ACTION.
- Foreign key: `(run_id) -> allocation_run (id)`; NO ACTION.
- Index: `ix_allocation_eligibility_request_id (request_id)`.

## allocation_participant

Ordered required human commitments of an allocation.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| allocation_id | bigint | PK; FK -> allocation.id | no | - |
| user_id | integer | PK; FK -> university_user.id | no | - |
| ordinal | integer | - | no | 0 |

- Primary key: `allocation_id, user_id`.
- Foreign key: `(allocation_id) -> allocation (id)`; NO ACTION.
- Foreign key: `(user_id) -> university_user (id)`; NO ACTION.
- Check: `ordinal >= 0`.
- Index: `ix_allocation_participant_user_id (user_id)`.

## allocation_run

Immutable input/build provenance and execution status for one engine batch.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| correlation_id | varchar(32) | - | no | - |
| input_revision | bigint | - | no | - |
| strategy | varchar(50) | - | no | - |
| status | varchar(20) | - | no | ORM: running |
| snapshot | jsonb | - | no | - |
| build | jsonb | - | no | ORM callable |
| engine_version | text | - | no | ORM:  |
| error | text | - | no | ORM:  |
| created_at | timestamp with time zone | - | no | now() |

- Primary key: `id`.
- Check: `input_revision >= 0`.
- Check: `status IN ('running','success','failed','superseded')`.
- Check: `strategy IN ('greedy','priority','multi_room_exam_greedy','multi_room_exam_best_fit','shared_room_exam_best_fit')`.
- Unique: `correlation_id`.
- Index: `ix_allocation_run_status (status)`.

## application_state

Singleton strategy and revisions, last ordinary native run and authoritative effective publication.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | integer | PK | no | - |
| input_revision | bigint | - | no | ORM: 0 |
| strategy | varchar(50) | - | no | ORM: greedy |
| active_run_id | bigint | FK -> allocation_run.id | yes | - |
| active_publication_id | bigint | FK -> effective_publication.id | yes | - |
| calendar_revision | bigint | - | no | 0 |
| waiting_notice_minutes | integer | - | yes | - |
| recurring_limits | jsonb | - | no | '{}'::jsonb |
| reservation_priorities | jsonb | - | no | '[]'::jsonb |

- Primary key: `id`.
- Foreign key: `(active_publication_id) -> effective_publication (id)`; NO ACTION.
- Foreign key: `(active_run_id) -> allocation_run (id)`; NO ACTION.
- Check: `id = 1 AND input_revision >= 0`.
- Check: `strategy IN ('greedy','priority','multi_room_exam_greedy','multi_room_exam_best_fit','shared_room_exam_best_fit')`.
- Check: `waiting_notice_minutes > 0`.

## appointment

Dated organizer request, duration, current revision and lifecycle state.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| organizer_id | integer | FK -> university_user.id | no | - |
| purpose | text | - | no | - |
| duration_minutes | integer | - | no | - |
| start_at | timestamp with time zone | - | no | - |
| end_at | timestamp with time zone | - | no | - |
| revision | integer | - | no | ORM: 1 |
| status | varchar(30) | - | no | ORM: Pending Approval |
| created_at | timestamp with time zone | - | no | now() |

- Primary key: `id`.
- Foreign key: `(organizer_id) -> university_user (id)`; NO ACTION.
- Check: `end_at = start_at + duration_minutes * interval '1 minute'`.
- Check: `revision > 0 AND duration_minutes > 0 AND start_at < end_at`.
- Check: `status IN ('Pending Approval','Declined','Confirmed','Cancelled')`.
- Index: `ix_appointment_organizer_start (organizer_id, start_at)`.

## appointment_commitment

Confirmed mandatory-person reservations with half-open overlap exclusion.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| appointment_id | bigint | PK; FK -> appointment.id | no | - |
| user_id | integer | PK; FK -> university_user.id | no | - |
| start_at | timestamp with time zone | - | no | - |
| end_at | timestamp with time zone | - | no | - |
| period | tstzrange | - | no | computed: tstzrange(start_at, end_at, '[)') |

- Primary key: `appointment_id, user_id`.
- Foreign key: `(appointment_id) -> appointment (id)`; NO ACTION.
- Foreign key: `(user_id) -> university_user (id)`; NO ACTION.
- Check: `start_at < end_at`.

## appointment_event

Participant-visible, timestamped appointment lifecycle history.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| appointment_id | bigint | FK -> appointment.id | no | - |
| actor_id | integer | FK -> university_user.id | no | - |
| revision | integer | - | no | - |
| message | text | - | no | - |
| created_at | timestamp with time zone | - | no | now() |

- Primary key: `id`.
- Foreign key: `(actor_id) -> university_user (id)`; NO ACTION.
- Foreign key: `(appointment_id) -> appointment (id)`; NO ACTION.
- Check: `revision > 0`.
- Index: `ix_appointment_event_actor_id (actor_id)`.
- Index: `ix_appointment_event_appointment_id (appointment_id)`.

## appointment_invitation

Optional student participation status; no mandatory acceptance.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| appointment_id | bigint | PK; FK -> appointment.id | no | - |
| user_id | integer | PK; FK -> university_user.id | no | - |
| status | varchar(20) | - | no | ORM: Invited |

- Primary key: `appointment_id, user_id`.
- Foreign key: `(appointment_id) -> appointment (id)`; NO ACTION.
- Foreign key: `(user_id) -> university_user (id)`; NO ACTION.
- Check: `status IN ('Invited','Declined')`.
- Index: `ix_appointment_invitation_user_id (user_id)`.

## appointment_professor

Required professor decisions for the appointment revision.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| appointment_id | bigint | PK; FK -> appointment.id | no | - |
| user_id | integer | PK; FK -> university_user.id | no | - |
| revision | integer | - | no | - |
| decision | varchar(20) | - | no | ORM: Pending |

- Primary key: `appointment_id, user_id`.
- Foreign key: `(appointment_id) -> appointment (id)`; NO ACTION.
- Foreign key: `(user_id) -> university_user (id)`; NO ACTION.
- Check: `decision IN ('Pending','Approved','Declined')`.
- Check: `revision > 0`.
- Index: `ix_appointment_professor_user_id (user_id)`.

## borrow_extension

Explicit custodian decision on a proposed later due date for an active loan.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | integer | PK | no | identity |
| request_id | integer | FK -> borrow_request.id | no | - |
| occurrence_id | bigint | FK -> reservation_occurrence.id | yes | - |
| due_at | timestamp with time zone | - | no | - |
| status | varchar(20) | - | no | ORM: Pending |
| reason | text | - | no | - |
| decided_by | integer | FK -> login_account.user_id | yes | - |
| created_at | timestamp with time zone | - | no | now() |

- Primary key: `id`.
- Foreign key: `(decided_by) -> login_account (user_id)`; NO ACTION.
- Foreign key: `(occurrence_id) -> reservation_occurrence (id)`; NO ACTION.
- Foreign key: `(request_id) -> borrow_request (id)`; NO ACTION.
- Check: `status IN ('Pending','Approved','Rejected')`.
- Index: `ix_borrow_extension_decided_by (decided_by)`.
- Index: `ix_borrow_extension_occurrence_id (occurrence_id)`.
- Index: `ix_borrow_extension_request_id (request_id)`.
- Index: `uq_pending_borrow_extension (request_id)`.

## borrow_item

Same-faculty requested type, quantity and exact additional specifications.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | integer | PK | no | identity |
| request_id | integer | FK -> borrow_request.id | no | - |
| faculty_id | integer | FK -> borrow_request.faculty_id; FK -> equipment_type.faculty_id | no | - |
| type_id | integer | FK -> equipment_type.id | no | - |
| quantity | integer | - | no | - |
| specifications | jsonb | - | no | ORM callable |

- Primary key: `id`.
- Foreign key: `(request_id, faculty_id) -> borrow_request (id, faculty_id)`; NO ACTION.
- Foreign key: `(type_id, faculty_id) -> equipment_type (id, faculty_id)`; NO ACTION.
- Check: `quantity BETWEEN 1 AND 1000 AND jsonb_typeof(specifications) = 'object'`.
- Unique: `id, type_id`.
- Unique: `request_id, type_id`.
- Index: `ix_borrow_item_faculty_id (faculty_id)`.
- Index: `ix_borrow_item_request_faculty (request_id, faculty_id)`.
- Index: `ix_borrow_item_type_faculty (type_id, faculty_id)`.

## borrow_request

Student borrowing interval, purpose, lifecycle and idempotent submission identity.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| priority | integer | - | no | 0 |
| id | integer | PK | no | identity |
| borrower_id | integer | FK -> university_user.id | no | - |
| faculty_id | integer | FK -> organization_unit.id | no | - |
| purpose | text | - | no | - |
| notes | text | - | no | ORM:  |
| start_at | timestamp with time zone | - | no | - |
| due_at | timestamp with time zone | - | no | - |
| status | varchar(30) | - | no | ORM: Pending Approval |
| submission_key | varchar(32) | - | no | - |
| submission_fingerprint | varchar(64) | - | no | - |
| created_at | timestamp with time zone | - | no | now() |

- Primary key: `id`.
- Foreign key: `(borrower_id) -> university_user (id)`; NO ACTION.
- Foreign key: `(faculty_id) -> organization_unit (id)`; NO ACTION.
- Check: `start_at < due_at`.
- Check: `status IN ('Pending Approval','Approved','Rejected','Borrowed','Partially Returned','Returned','Cancelled')`.
- Check: `submission_key ~ '^[0-9a-f]{32}$' AND submission_fingerprint ~ '^[0-9a-f]{64}$'`.
- Unique: `borrower_id, submission_key`.
- Unique: `id, faculty_id`.
- Index: `ix_borrow_faculty_status (faculty_id, status)`.
- Index: `ix_borrow_request_borrower_id (borrower_id)`.

## busy_slot

Explicit weekly user commitments, independent of allocation runs.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | integer | PK | no | identity |
| user_id | integer | FK -> university_user.id | no | - |
| source_order | integer | - | no | - |
| day | integer | - | no | - |
| start_minutes | integer | - | no | - |
| end_minutes | integer | - | no | - |
| reason | text | - | no | ORM:  |

- Primary key: `id`.
- Foreign key: `(user_id) -> university_user (id)`; NO ACTION.
- Check: `day BETWEEN 1 AND 7`.
- Check: `source_order > 0`.
- Check: `start_minutes >= 0 AND start_minutes < end_minutes AND end_minutes <= 1440`.
- Unique: `source_order`.
- Index: `ix_busy_slot_user_id (user_id)`.

## calendar_block

Private dated unavailable intervals for a university user.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| user_id | integer | FK -> university_user.id | no | - |
| start_at | timestamp with time zone | - | no | - |
| end_at | timestamp with time zone | - | no | - |
| reason | text | - | no | ORM:  |

- Primary key: `id`.
- Foreign key: `(user_id) -> university_user (id)`; NO ACTION.
- Check: `start_at < end_at`.
- Index: `ix_calendar_block_user_start (user_id, start_at)`.

## course

Shared catalogue identity with one course code and canonical title.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | integer | PK | no | identity |
| code | varchar(40) | - | no | - |
| title | text | - | no | - |

- Primary key: `id`.
- Check: `length(btrim(code)) > 0 AND length(btrim(title)) > 0`.
- Unique: `code`.

## course_import

Source and supplement digests, provenance and validation report for one imported academic period.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| academic_period_id | integer | PK; FK -> academic_period.id | no | - |
| source_sha256 | varchar(64) | - | no | - |
| supplement_sha256 | varchar(64) | - | yes | - |
| provenance | jsonb | - | no | - |
| report | jsonb | - | no | - |

- Primary key: `academic_period_id`.
- Foreign key: `(academic_period_id) -> academic_period (id)`; NO ACTION.

## course_section

One published CRN per academic period with exact section title, source metadata and optional quota.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | integer | PK | no | identity |
| course_id | integer | FK -> course.id | no | - |
| academic_period_id | integer | FK -> academic_period.id | no | - |
| crn | varchar(24) | - | no | - |
| published_title | text | - | no | - |
| branch | varchar(24) | - | no | - |
| academic_level | varchar(12) | - | no | - |
| instruction_method | text | - | no | - |
| quota | integer | - | yes | - |
| source_kind | varchar(12) | - | no | - |
| source_url | text | - | no | - |
| publication_status | varchar(20) | - | no | - |
| published_schedule | jsonb | - | no | - |
| excluded_dates | jsonb | - | no | - |

- Primary key: `id`.
- Foreign key: `(academic_period_id) -> academic_period (id)`; NO ACTION.
- Foreign key: `(course_id) -> course (id)`; NO ACTION.
- Check: `publication_status IN ('scheduled','unpublished')`.
- Check: `quota IS NULL OR quota >= 0`.
- Check: `source_kind IN ('archive','obs')`.
- Unique: `academic_period_id, crn`.
- Index: `ix_course_section_course_id (course_id)`.

## course_session

Ordered published weekly meeting with half-open interval boundaries and an optional existing room.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | integer | PK | no | identity |
| section_id | integer | FK -> course_section.id | no | - |
| ordinal | integer | - | no | - |
| resource_id | integer | FK -> resource.id | yes | - |
| building_code | text | - | yes | - |
| room_code | text | - | yes | - |
| day | integer | - | no | - |
| start_minutes | integer | - | no | - |
| end_minutes | integer | - | no | - |
| published_day | text | - | yes | - |
| published_start | varchar(5) | - | yes | - |
| published_end | varchar(5) | - | yes | - |
| published_building | text | - | yes | - |
| published_room | text | - | yes | - |
| valid_until | date | - | yes | - |

- Primary key: `id`.
- Foreign key: `(resource_id) -> resource (id)`; NO ACTION.
- Foreign key: `(section_id) -> course_section (id)`; NO ACTION.
- Check: `ordinal > 0 AND day BETWEEN 1 AND 7 AND start_minutes >= 0 AND start_minutes < end_minutes AND end_minutes <= 1440`.
- Unique: `section_id, ordinal`.
- Index: `ix_course_session_resource_id (resource_id)`.

## delegated_research_event

Immutable research task revision and progress history, with an optional scoped Inbox delivery.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| task_id | bigint | FK -> delegated_research_task.id | no | - |
| revision | integer | - | no | - |
| actor_id | integer | FK -> university_user.id | no | - |
| kind | varchar(20) | - | no | - |
| snapshot | jsonb | - | no | - |
| created_at | timestamp with time zone | - | no | now() |

- Primary key: `id`.
- Foreign key: `(actor_id) -> university_user (id)`; NO ACTION.
- Foreign key: `(task_id) -> delegated_research_task (id)`; NO ACTION.
- Check: `kind IN ('Assigned','Revised','Started','Completed','Cancelled')`.
- Check: `revision > 0`.
- Unique: `task_id, revision`.
- Index: `ix_delegated_research_event_actor_id (actor_id)`.

## delegated_research_task

Assigned research work bound to one association lifetime, with a revision, status and optional deadline.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| association_id | bigint | FK -> research_association.id | no | - |
| submission_key | uuid | - | no | - |
| title | varchar(160) | - | no | - |
| description | text | - | no | - |
| due_date | date | - | yes | - |
| status | varchar(20) | - | no | Pending |
| revision | integer | - | no | 1 |

- Primary key: `id`.
- Foreign key: `(association_id) -> research_association (id)`; NO ACTION.
- Check: `revision > 0 AND char_length(btrim(title)) > 0 AND char_length(btrim(description)) BETWEEN 1 AND 4000`.
- Check: `status IN ('Pending','In Progress','Completed','Cancelled')`.
- Unique: `association_id, submission_key`.

## effective_publication

Immutable version of effective academic assignments with frozen bindings and native provenance.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| parent_id | bigint | FK -> effective_publication.id | yes | - |
| ordinary_run_id | bigint | FK -> allocation_run.id | no | - |
| items | jsonb | - | no | - |
| cause | text | - | no | - |
| created_at | timestamp with time zone | - | no | now() |

- Primary key: `id`.
- Foreign key: `(ordinary_run_id) -> allocation_run (id)`; NO ACTION.
- Foreign key: `(parent_id) -> effective_publication (id)`; NO ACTION.
- Check: `cause IN ('backfill', 'allocation', 'binding', 'metadata', 'cancellation', 'replacement')`.
- Check: `jsonb_typeof(items) = 'object'`.
- Index: `ix_effective_ordinary_run (ordinary_run_id)`.
- Index: `ix_effective_publication_parent_id (parent_id)`.

## eligibility_event

Append-only eligibility decision/revision audit, separate from allocation outcomes and calendar publication.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| request_id | integer | FK -> resource_request.id | no | - |
| version | integer | - | no | - |
| request_revision | integer | - | no | - |
| status | varchar(40) | - | no | - |
| origin | varchar(24) | - | no | - |
| actor_id | integer | FK -> university_user.id | yes | - |
| reason | text | - | no | - |
| created_at | timestamp with time zone | - | no | now() |

- Primary key: `id`.
- Foreign key: `(actor_id) -> university_user (id)`; NO ACTION.
- Foreign key: `(request_id) -> resource_request (id)`; NO ACTION.
- Unique: `request_id, version`.
- Index: `ix_eligibility_event_actor_id (actor_id)`.
- Index: `ix_eligibility_event_request_id (request_id)`.

## enrollment

Private synthetic student association to a course section for personal schedule and availability.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| section_id | integer | PK; FK -> course_section.id | no | - |
| user_id | integer | PK; FK -> university_user.id | no | - |

- Primary key: `section_id, user_id`.
- Foreign key: `(section_id) -> course_section (id)`; NO ACTION.
- Foreign key: `(user_id) -> university_user (id)`; NO ACTION.
- Index: `ix_enrollment_user_id (user_id)`.

## equipment_category

Extensible named equipment categories, independent of room types.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | integer | PK | no | identity |
| name | varchar(150) | - | no | - |

- Primary key: `id`.
- Unique: `name`.

## equipment_custodian

One current designated equipment staff/administrator account per owning faculty.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| faculty_id | integer | PK; FK -> organization_unit.id | no | - |
| user_id | integer | FK -> login_account.user_id | no | - |

- Primary key: `faculty_id`.
- Foreign key: `(faculty_id) -> organization_unit (id)`; NO ACTION.
- Foreign key: `(user_id) -> login_account (user_id)`; NO ACTION.
- Index: `ix_equipment_custodian_user_id (user_id)`.

## equipment_event

Actor/time/faculty-scoped inventory, configuration and borrowing lifecycle audit.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| faculty_id | integer | FK -> organization_unit.id | no | - |
| request_id | integer | FK -> borrow_request.id | yes | - |
| unit_id | integer | FK -> equipment_unit.id | yes | - |
| actor_id | integer | FK -> university_user.id | no | - |
| message | text | - | no | - |
| created_at | timestamp with time zone | - | no | now() |

- Primary key: `id`.
- Foreign key: `(actor_id) -> university_user (id)`; NO ACTION.
- Foreign key: `(faculty_id) -> organization_unit (id)`; NO ACTION.
- Foreign key: `(request_id) -> borrow_request (id)`; NO ACTION.
- Foreign key: `(unit_id) -> equipment_unit (id)`; NO ACTION.
- Index: `ix_equipment_event_actor_id (actor_id)`.
- Index: `ix_equipment_event_faculty_id (faculty_id)`.
- Index: `ix_equipment_event_request_id (request_id)`.
- Index: `ix_equipment_event_unit_id (unit_id)`.

## equipment_reservation

Specific reserved asset, excluded overlapping interval, physical handover and verified return.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | integer | PK | no | identity |
| item_id | integer | FK -> borrow_item.id | no | - |
| occurrence_id | bigint | FK -> reservation_occurrence.id | yes | - |
| type_id | integer | FK -> borrow_item.type_id; FK -> equipment_unit.type_id | no | - |
| unit_id | integer | FK -> equipment_unit.id | no | - |
| start_at | timestamp with time zone | - | no | - |
| due_at | timestamp with time zone | - | no | - |
| period | tstzrange | - | no | computed: tstzrange(start_at, due_at, '[)') |
| released | boolean | - | no | ORM: False |
| handed_at | timestamp with time zone | - | yes | - |
| handed_by | integer | FK -> login_account.user_id | yes | - |
| handover_condition | text | - | yes | - |
| returned_at | timestamp with time zone | - | yes | - |
| received_by | integer | FK -> login_account.user_id | yes | - |
| return_condition | text | - | yes | - |

- Primary key: `id`.
- Foreign key: `(handed_by) -> login_account (user_id)`; NO ACTION.
- Foreign key: `(item_id, type_id) -> borrow_item (id, type_id)`; NO ACTION.
- Foreign key: `(occurrence_id) -> reservation_occurrence (id)`; NO ACTION.
- Foreign key: `(received_by) -> login_account (user_id)`; NO ACTION.
- Foreign key: `(unit_id, type_id) -> equipment_unit (id, type_id)`; NO ACTION.
- Check: `NOT released OR handed_at IS NULL OR returned_at IS NOT NULL`.
- Check: `handed_at IS NULL OR (handed_by IS NOT NULL AND handover_condition IS NOT NULL)`.
- Check: `returned_at IS NULL OR (handed_at IS NOT NULL AND returned_at >= handed_at AND released)`.
- Check: `returned_at IS NULL OR (received_by IS NOT NULL AND return_condition IS NOT NULL)`.
- Check: `start_at < due_at`.
- Index: `ix_equipment_reservation_handed_by (handed_by)`.
- Index: `ix_equipment_reservation_item_type (item_id, type_id)`.
- Index: `ix_equipment_reservation_occurrence_id (occurrence_id)`.
- Index: `ix_equipment_reservation_received_by (received_by)`.
- Index: `ix_equipment_reservation_type_id (type_id)`.
- Index: `ix_equipment_reservation_unit_type (unit_id, type_id)`.
- Index: `uq_equipment_outstanding_unit (unit_id)`.

## equipment_type

Faculty-owned equipment catalog, exact specifications and configurable borrowing policy.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | integer | PK | no | identity |
| faculty_id | integer | FK -> organization_unit.id | no | - |
| category_id | integer | FK -> equipment_category.id | no | - |
| name | varchar(200) | - | no | - |
| description | text | - | no | ORM:  |
| specifications | jsonb | - | no | ORM callable |
| max_loan_days | integer | - | no | - |
| eligible_faculty_ids | jsonb | - | no | ORM callable |
| pickup_instructions | text | - | no | ORM:  |
| enabled | boolean | - | no | ORM: True |

- Primary key: `id`.
- Foreign key: `(category_id) -> equipment_category (id)`; NO ACTION.
- Foreign key: `(faculty_id) -> organization_unit (id)`; NO ACTION.
- Check: `jsonb_typeof(specifications) = 'object' AND jsonb_typeof(eligible_faculty_ids) = 'array'`.
- Check: `max_loan_days BETWEEN 1 AND 365`.
- Unique: `id, faculty_id`.
- Index: `ix_equipment_type_category_id (category_id)`.
- Index: `ix_equipment_type_faculty_id (faculty_id)`.

## equipment_unit

Individually identifiable physical asset and current physical condition.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | integer | PK | no | identity |
| type_id | integer | FK -> equipment_type.id | no | - |
| asset_tag | varchar(150) | - | no | - |
| condition | varchar(20) | - | no | ORM: usable |
| notes | text | - | no | ORM:  |

- Primary key: `id`.
- Foreign key: `(type_id) -> equipment_type (id)`; NO ACTION.
- Check: `condition IN ('usable','maintenance','damaged','missing','lost','retired')`.
- Unique: `asset_tag`.
- Unique: `id, type_id`.
- Index: `ix_equipment_unit_type_id (type_id)`.

## exam_details

Optional one-to-one examination metadata.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| request_id | integer | PK; FK -> resource_request.id | no | - |
| course_code | text | - | no | ORM:  |
| course_name | text | - | no | ORM:  |
| exam_type | text | - | no | ORM:  |
| can_split | boolean | - | no | ORM: False |

- Primary key: `request_id`.
- Foreign key: `(request_id) -> resource_request (id)`; NO ACTION.

## faculty_room_approver

Current designated administrative account for a room-owning faculty.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| faculty_id | integer | PK; FK -> organization_unit.id | no | - |
| user_id | integer | FK -> login_account.user_id | no | - |

- Primary key: `faculty_id`.
- Foreign key: `(faculty_id) -> organization_unit (id)`; NO ACTION.
- Foreign key: `(user_id) -> login_account (user_id)`; NO ACTION.
- Index: `ix_faculty_room_approver_user_id (user_id)`.

## feedback_event

Private actor/time/status history, staff responses and idempotent actions; existing notification receipts are reused.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| report_id | bigint | FK -> resource_feedback.id | no | - |
| actor_id | integer | FK -> university_user.id | no | - |
| revision | integer | - | no | - |
| status | varchar(20) | - | no | - |
| message | text | - | no | - |
| action_key | varchar(32) | - | no | - |
| fingerprint | varchar(64) | - | no | - |
| created_at | timestamp with time zone | - | no | clock_timestamp() |

- Primary key: `id`.
- Foreign key: `(actor_id) -> university_user (id)`; NO ACTION.
- Foreign key: `(report_id) -> resource_feedback (id)`; NO ACTION.
- Check: `action_key ~ '^[0-9a-f]{32}$' AND fingerprint ~ '^[0-9a-f]{64}$'`.
- Check: `revision > 0 AND length(btrim(message)) BETWEEN 1 AND 4500`.
- Check: `status IN ('Submitted','Under Review','Resolved','Closed')`.
- Unique: `report_id, action_key`.
- Unique: `report_id, revision`.
- Index: `ix_feedback_event_actor_id (actor_id)`.
- Index: `ix_feedback_event_report_id (report_id)`.

## group_meeting

Persistent synthetic pilot meeting with an accountable organizer, a dated revision, an optional approved room link and at most one move target.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| organizer_id | integer | FK -> university_user.id | no | - |
| purpose | text | - | no | - |
| start_at | timestamp with time zone | - | no | - |
| end_at | timestamp with time zone | - | no | - |
| revision | integer | - | no | ORM: 1 |
| status | varchar(30) | - | no | ORM: Pending Approval |
| location_mode | varchar(10) | - | no | - |
| join_url | varchar(512) | - | yes | - |
| room_request_id | bigint | FK -> student_room_request.id | yes | - |
| required_features | jsonb | - | no | ORM callable |
| flexible | boolean | - | no | ORM: False |
| move_target_id | bigint | FK -> group_meeting.id | yes | - |
| move_target_revision | integer | - | yes | - |
| move_start_at | timestamp with time zone | - | yes | - |
| submission_key | varchar(64) | - | yes | - |
| created_at | timestamp with time zone | - | no | now() |

- Primary key: `id`.
- Foreign key: `(move_target_id) -> group_meeting (id)`; NO ACTION.
- Foreign key: `(organizer_id) -> university_user (id)`; NO ACTION.
- Foreign key: `(room_request_id) -> student_room_request (id)`; NO ACTION.
- Check: `(location_mode = 'online' AND room_request_id IS NULL) OR (location_mode = 'physical' AND room_request_id IS NOT NULL AND NOT flexible)`.
- Check: `jsonb_typeof(required_features) = 'array' AND '["projector","whiteboard","computers"]'::jsonb @> required_features`.
- Check: `num_nonnulls(move_target_id, move_target_revision, move_start_at) IN (0, 3) AND (move_target_id IS NULL OR (move_target_id <> id AND location_mode = 'online' AND move_target_revision > 0))`.
- Check: `revision > 0 AND end_at > start_at AND end_at - start_at <= interval '120 minutes'`.
- Check: `status IN ('Pending Approval','Confirmed','Declined','Cancelled')`.
- Unique: `submission_key`.
- Index: `ix_group_meeting_move_target_id (move_target_id)`.
- Index: `ix_group_meeting_organizer_id (organizer_id)`.
- Index: `uq_group_meeting_active_room (room_request_id)`.

## group_meeting_availability

Owner-published weekly hard availability for the synthetic meeting pilot, with date bounds, relocation opt-in and optimistic revision.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| owner_id | integer | PK; FK -> university_user.id | no | - |
| revision | integer | - | no | - |
| valid_from | date | - | no | - |
| valid_until | date | - | no | - |
| windows | jsonb | - | no | - |
| allow_relocation | boolean | - | no | ORM: False |

- Primary key: `owner_id`.
- Foreign key: `(owner_id) -> university_user (id)`; NO ACTION.
- Check: `jsonb_typeof(windows) = 'array' AND jsonb_array_length(windows) <= 28`.
- Check: `revision > 0 AND valid_from <= valid_until`.

## group_meeting_commitment

Exact interval reserved for each confirmed required participant. Optional invitees have no commitment row.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| meeting_id | bigint | PK; FK -> group_meeting_participant.meeting_id | no | - |
| user_id | integer | PK; FK -> group_meeting_participant.user_id | no | - |
| start_at | timestamp with time zone | - | no | - |
| end_at | timestamp with time zone | - | no | - |
| period | tstzrange | - | no | computed: tstzrange(start_at, end_at, '[)') |

- Primary key: `meeting_id, user_id`.
- Foreign key: `(meeting_id, user_id) -> group_meeting_participant (meeting_id, user_id)`; NO ACTION.
- Check: `start_at < end_at`.
- Index: `ix_group_meeting_commitment_user_id (user_id)`.

## group_meeting_consent

Explicit revision-scoped move decision by each required participant affected by the proposed replacement.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| meeting_id | bigint | PK; FK -> group_meeting.id | no | - |
| user_id | integer | PK; FK -> university_user.id | no | - |
| revision | integer | - | no | - |
| decision | varchar(10) | - | no | - |

- Primary key: `meeting_id, user_id`.
- Foreign key: `(meeting_id) -> group_meeting (id)`; NO ACTION.
- Foreign key: `(user_id) -> university_user (id)`; NO ACTION.
- Check: `decision IN ('Pending','Approved','Declined')`.
- Check: `revision > 0`.
- Index: `ix_group_meeting_consent_user_id (user_id)`.

## group_meeting_event

Participant-scoped lifecycle, confirmation and relocation history for the pilot inbox.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| meeting_id | bigint | FK -> group_meeting.id | no | - |
| actor_id | integer | FK -> university_user.id | no | - |
| revision | integer | - | no | - |
| message | text | - | no | - |
| created_at | timestamp with time zone | - | no | now() |

- Primary key: `id`.
- Foreign key: `(actor_id) -> university_user (id)`; NO ACTION.
- Foreign key: `(meeting_id) -> group_meeting (id)`; NO ACTION.
- Check: `revision > 0`.
- Index: `ix_group_meeting_event_actor_id (actor_id)`.
- Index: `ix_group_meeting_event_meeting_id (meeting_id)`.

## group_meeting_participant

One required host, required attendee or optional invitee identity per meeting with a current revision response.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| meeting_id | bigint | PK; FK -> group_meeting.id | no | - |
| user_id | integer | PK; FK -> university_user.id | no | - |
| revision | integer | - | no | - |
| side | varchar(10) | - | no | - |
| decision | varchar(10) | - | no | - |

- Primary key: `meeting_id, user_id`.
- Foreign key: `(meeting_id) -> group_meeting (id)`; NO ACTION.
- Foreign key: `(user_id) -> university_user (id)`; NO ACTION.
- Check: `((side = 'host' OR side = 'guest') AND decision IN ('Pending', 'Approved', 'Declined')) OR (side = 'optional' AND decision IN ('Invited', 'Accepted', 'Declined'))`.
- Check: `revision > 0`.
- Index: `ix_group_meeting_participant_user_id (user_id)`.

## group_meeting_reschedule

A replacement proposal for a confirmed meeting, recording its source revision and original arrangement.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| meeting_id | bigint | FK -> group_meeting.id | no | - |
| source_revision | integer | - | no | - |
| original_start_at | timestamp with time zone | - | no | - |
| original_end_at | timestamp with time zone | - | no | - |
| original_room_request_id | bigint | FK -> student_room_request.id | yes | - |
| start_at | timestamp with time zone | - | no | - |
| end_at | timestamp with time zone | - | no | - |
| room_request_id | bigint | FK -> student_room_request.id | yes | - |
| status | varchar(20) | - | no | - |
| submission_key | varchar(64) | - | yes | - |
| created_at | timestamp with time zone | - | no | now() |
| resolved_at | timestamp with time zone | - | yes | - |

- Primary key: `id`.
- Foreign key: `(meeting_id) -> group_meeting (id)`; NO ACTION.
- Foreign key: `(original_room_request_id) -> student_room_request (id)`; NO ACTION.
- Foreign key: `(room_request_id) -> student_room_request (id)`; NO ACTION.
- Check: `(original_room_request_id IS NULL) = (room_request_id IS NULL)`.
- Check: `(status = 'Pending Approval') = (resolved_at IS NULL)`.
- Check: `source_revision > 0 AND original_start_at < original_end_at AND start_at <> original_start_at AND end_at - start_at = original_end_at - original_start_at`.
- Check: `status IN ('Pending Approval','Applied','Declined','Withdrawn','Superseded')`.
- Unique: `submission_key`.
- Index: `ix_group_meeting_reschedule_meeting_id (meeting_id)`.
- Index: `ix_group_meeting_reschedule_original_room_request_id (original_room_request_id)`.
- Index: `ix_group_meeting_reschedule_room_request_id (room_request_id)`.
- Index: `uq_group_reschedule_applied (meeting_id, source_revision)`.
- Index: `uq_group_reschedule_pending (meeting_id)`.

## group_meeting_reschedule_decision

A required participant's decision on one confirmed meeting replacement proposal.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| proposal_id | bigint | PK; FK -> group_meeting_reschedule.id | no | - |
| user_id | integer | PK; FK -> university_user.id | no | - |
| decision | varchar(10) | - | no | - |
| decided_at | timestamp with time zone | - | yes | - |

- Primary key: `proposal_id, user_id`.
- Foreign key: `(proposal_id) -> group_meeting_reschedule (id)`; NO ACTION.
- Foreign key: `(user_id) -> university_user (id)`; NO ACTION.
- Check: `(decision = 'Pending') = (decided_at IS NULL)`.
- Check: `decision IN ('Pending','Approved','Declined')`.
- Index: `ix_group_meeting_reschedule_decision_user_id (user_id)`.

## legacy_calendar_binding

Explicit period/planning-week association for an undated busy slot or request.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| period_id | integer | FK -> academic_period.id | no | - |
| busy_slot_id | integer | FK -> busy_slot.id | yes | - |
| request_id | integer | FK -> resource_request.id | yes | - |
| week_start | date | - | yes | - |
| excluded_dates | jsonb | - | no | ORM callable |

- Primary key: `id`.
- Foreign key: `(busy_slot_id) -> busy_slot (id)`; NO ACTION.
- Foreign key: `(period_id) -> academic_period (id)`; NO ACTION.
- Foreign key: `(request_id) -> resource_request (id)`; NO ACTION.
- Check: `(busy_slot_id IS NULL) <> (request_id IS NULL)`.
- Unique: `period_id, busy_slot_id`.
- Unique: `period_id, request_id`.
- Index: `ix_legacy_calendar_binding_busy_slot_id (busy_slot_id)`.
- Index: `ix_legacy_calendar_binding_period_id (period_id)`.
- Index: `ix_legacy_calendar_binding_request_id (request_id)`.

## logged_out_session

Durable per-login denial keyed by account generation and SHA-256 nonce digest; prevents signed-cookie replay after logout without ending other logins.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| user_id | integer | PK; FK -> university_user.id | no | - |
| session_version | integer | PK | no | - |
| token_digest | varchar(64) | PK | no | - |
| logged_out_at | timestamp with time zone | - | no | now() |

- Primary key: `user_id, session_version, token_digest`.
- Foreign key: `(user_id) -> university_user (id)`; NO ACTION.
- Check: `session_version > 0`.
- Check: `token_digest ~ '^[0-9a-f]{64}$'`.

## login_account

Trusted login identity, password hash, administration grant, revocation and throttling.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| user_id | integer | PK; FK -> university_user.id | no | - |
| username | varchar(100) | - | no | - |
| password_hash | text | - | no | - |
| enabled | boolean | - | no | ORM: True |
| administrator | boolean | - | no | ORM: False |
| session_version | integer | - | no | ORM: 1 |
| failed_attempts | integer | - | no | ORM: 0 |
| locked_until | timestamp with time zone | - | yes | - |

- Primary key: `user_id`.
- Foreign key: `(user_id) -> university_user (id)`; NO ACTION.
- Check: `failed_attempts >= 0 AND session_version > 0`.
- Unique: `username`.

## meeting_suggestion

Ranked structured time/resource alternatives returned by C++.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| run_id | bigint | PK; FK -> suggestion_group.run_id | no | - |
| request_id | integer | PK; FK -> suggestion_group.request_id | no | - |
| rank | integer | PK | no | - |
| resource_id | integer | FK -> resource.id | no | - |
| day | integer | - | no | - |
| start_minutes | integer | - | no | - |
| end_minutes | integer | - | no | - |
| score | integer | - | no | - |
| time_distance | integer | - | no | - |
| day_distance | integer | - | no | - |
| conflict_count | integer | - | no | - |
| reason | text | - | no | - |

- Primary key: `run_id, request_id, rank`.
- Foreign key: `(resource_id) -> resource (id)`; NO ACTION.
- Foreign key: `(run_id, request_id) -> suggestion_group (run_id, request_id)`; NO ACTION.
- Check: `day BETWEEN 1 AND 7`.
- Check: `rank > 0 AND score >= 0 AND time_distance >= 0 AND day_distance >= 0 AND conflict_count >= 0`.
- Check: `start_minutes >= 0 AND start_minutes < end_minutes AND end_minutes <= 1440`.
- Index: `ix_meeting_suggestion_resource_id (resource_id)`.

## notification

Recipient-scoped event inbox and durable read state with exactly one source, including delegated research events.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| recipient_id | integer | FK -> university_user.id | no | - |
| appointment_event_id | bigint | FK -> appointment_event.id | yes | - |
| room_event_id | bigint | FK -> room_event.id | yes | - |
| equipment_event_id | bigint | FK -> equipment_event.id | yes | - |
| feedback_event_id | bigint | FK -> feedback_event.id | yes | - |
| eligibility_event_id | bigint | FK -> eligibility_event.id | yes | - |
| group_meeting_event_id | bigint | FK -> group_meeting_event.id | yes | - |
| academic_history_id | bigint | FK -> request_history.id | yes | - |
| delegated_research_event_id | bigint | FK -> delegated_research_event.id | yes | - |
| read_at | timestamp with time zone | - | yes | - |

- Primary key: `id`.
- Foreign key: `(academic_history_id) -> request_history (id)`; NO ACTION.
- Foreign key: `(appointment_event_id) -> appointment_event (id)`; NO ACTION.
- Foreign key: `(delegated_research_event_id) -> delegated_research_event (id)`; NO ACTION.
- Foreign key: `(eligibility_event_id) -> eligibility_event (id)`; NO ACTION.
- Foreign key: `(equipment_event_id) -> equipment_event (id)`; NO ACTION.
- Foreign key: `(feedback_event_id) -> feedback_event (id)`; NO ACTION.
- Foreign key: `(group_meeting_event_id) -> group_meeting_event (id)`; NO ACTION.
- Foreign key: `(recipient_id) -> university_user (id)`; NO ACTION.
- Foreign key: `(room_event_id) -> room_event (id)`; NO ACTION.
- Check: `num_nonnulls(appointment_event_id, room_event_id, equipment_event_id, feedback_event_id, eligibility_event_id, group_meeting_event_id, academic_history_id, delegated_research_event_id) = 1`.
- Unique: `recipient_id, academic_history_id`.
- Unique: `recipient_id, appointment_event_id`.
- Unique: `recipient_id, delegated_research_event_id`.
- Unique: `recipient_id, eligibility_event_id`.
- Unique: `recipient_id, equipment_event_id`.
- Unique: `recipient_id, feedback_event_id`.
- Unique: `recipient_id, group_meeting_event_id`.
- Unique: `recipient_id, room_event_id`.
- Index: `ix_notification_academic_history_id (academic_history_id)`.
- Index: `ix_notification_appointment_event_id (appointment_event_id)`.
- Index: `ix_notification_delegated_research_event_id (delegated_research_event_id)`.
- Index: `ix_notification_eligibility_event_id (eligibility_event_id)`.
- Index: `ix_notification_equipment_event_id (equipment_event_id)`.
- Index: `ix_notification_feedback_event_id (feedback_event_id)`.
- Index: `ix_notification_group_meeting_event_id (group_meeting_event_id)`.
- Index: `ix_notification_recipient_read_id (recipient_id, read_at, id)`.
- Index: `ix_notification_room_event_id (room_event_id)`.

## organization_unit

Named university units with optional known type and parent.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | integer | PK | no | identity |
| name | varchar(255) | - | no | - |
| unit_type | varchar(100) | - | yes | - |
| parent_id | integer | FK -> organization_unit.id | yes | - |

- Primary key: `id`.
- Foreign key: `(parent_id) -> organization_unit (id)`; NO ACTION.
- Check: `parent_id IS NULL OR parent_id <> id`.
- Unique: `name`.
- Index: `ix_organization_unit_parent_id (parent_id)`.

## professor_availability

Bounded weekly published office-hour patterns and date exceptions.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| user_id | integer | FK -> university_user.id | no | - |
| day | integer | - | no | - |
| start_minutes | integer | - | no | - |
| end_minutes | integer | - | no | - |
| valid_from | date | - | no | - |
| valid_until | date | - | no | - |
| timezone | varchar(100) | - | no | - |
| excluded_dates | jsonb | - | no | ORM callable |

- Primary key: `id`.
- Foreign key: `(user_id) -> university_user (id)`; NO ACTION.
- Check: `day BETWEEN 1 AND 7`.
- Check: `start_minutes >= 0 AND start_minutes < end_minutes AND end_minutes <= 1440`.
- Check: `valid_from <= valid_until`.
- Index: `ix_professor_availability_user_id (user_id)`.

## reminder_delivery

Atomic Inbox delivery key for a reminder phase and commitment or loan occurrence.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| key | varchar(64) | PK | no | - |
| delivered_at | timestamp with time zone | - | no | - |

- Primary key: `key`.

## request_decision

One decision per run/request, including immutable engine detail/history.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| run_id | bigint | PK; FK -> allocation_run.id | no | - |
| request_id | integer | PK; FK -> resource_request.id | no | - |
| ordinal | integer | - | no | - |
| status | varchar(20) | - | no | - |
| reason | text | - | no | - |
| payload | jsonb | - | no | - |

- Primary key: `run_id, request_id`.
- Foreign key: `(request_id) -> resource_request (id)`; NO ACTION.
- Foreign key: `(run_id) -> allocation_run (id)`; NO ACTION.
- Check: `ordinal > 0`.
- Check: `status IN ('Approved','Rejected')`.
- Unique: `run_id, ordinal`.
- Index: `ix_request_decision_request_id (request_id)`.

## request_eligibility

Explicit administrative eligibility for the current request revision; legacy provenance is unverified, never automatically approved.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| request_id | integer | PK; FK -> resource_request.id | no | - |
| origin | varchar(24) | - | no | Repository |
| submitted_by | integer | FK -> university_user.id | yes | - |
| legacy_revision | integer | - | yes | - |
| status | varchar(40) | - | no | Pending Eligibility Review |
| version | integer | - | no | 0 |
| reviewed_revision | integer | - | yes | - |
| reviewer_id | integer | FK -> university_user.id | yes | - |
| reason | text | - | no |  |
| decided_at | timestamp with time zone | - | yes | - |

- Primary key: `request_id`.
- Foreign key: `(request_id) -> resource_request (id)`; NO ACTION.
- Foreign key: `(reviewer_id) -> university_user (id)`; NO ACTION.
- Foreign key: `(submitted_by) -> university_user (id)`; NO ACTION.
- Check: `(status = 'Pending Eligibility Review' AND reviewed_revision IS NULL AND reviewer_id IS NULL AND decided_at IS NULL) OR (status <> 'Pending Eligibility Review' AND reviewed_revision > 0 AND reviewer_id IS NOT NULL AND decided_at IS NOT NULL AND length(btrim(reason)) BETWEEN 1 AND 2000)`.
- Check: `origin <> 'Professor' OR submitted_by IS NOT NULL`.
- Check: `origin IN ('Legacy','Repository','Import','Demo','Professor','Administration')`.
- Check: `status IN ('Pending Eligibility Review','Eligible','Eligibility Rejected')`.
- Check: `version >= 0`.
- Index: `ix_request_eligibility_reviewer_id (reviewer_id)`.
- Index: `ix_request_eligibility_status (status)`.
- Index: `ix_request_eligibility_submitted_by (submitted_by)`.

## request_history

Timestamped save/import/decision events with optional run provenance.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| request_id | integer | FK -> resource_request.id | no | - |
| run_id | bigint | FK -> allocation_run.id | yes | - |
| kind | varchar(30) | - | no | - |
| message | text | - | no | - |
| created_at | timestamp with time zone | - | no | now() |

- Primary key: `id`.
- Foreign key: `(request_id) -> resource_request (id)`; NO ACTION.
- Foreign key: `(run_id) -> allocation_run (id)`; NO ACTION.
- Index: `ix_request_history_request_id (request_id)`.
- Index: `ix_request_history_run_id (run_id)`.
- Index: `uq_request_history_publication (run_id, request_id)`.

## request_participant

Ordered required committee participants and descriptive roles.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| request_id | integer | PK; FK -> resource_request.id | no | - |
| user_id | integer | PK; FK -> university_user.id | no | - |
| ordinal | integer | - | no | - |
| role | text | - | no | ORM: Participant |

- Primary key: `request_id, user_id`.
- Foreign key: `(request_id) -> resource_request (id)`; NO ACTION.
- Foreign key: `(user_id) -> university_user (id)`; NO ACTION.
- Check: `ordinal > 0`.
- Unique: `request_id, ordinal`.
- Index: `ix_request_participant_user_id (user_id)`.

## request_slot

Ordered weekly occurrences; multiple rows represent recurrence.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| request_id | integer | PK; FK -> resource_request.id | no | - |
| ordinal | integer | PK | no | - |
| day | integer | - | no | - |
| start_minutes | integer | - | no | - |
| end_minutes | integer | - | no | - |

- Primary key: `request_id, ordinal`.
- Foreign key: `(request_id) -> resource_request (id)`; NO ACTION.
- Check: `day BETWEEN 1 AND 7`.
- Check: `ordinal > 0`.
- Check: `start_minutes >= 0 AND start_minutes < end_minutes AND end_minutes <= 1440`.

## request_withdrawal

Permanent withdrawal of an owner request revision before active publication; invalidates eligibility and in-flight allocation inputs.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| request_id | integer | PK; FK -> resource_request.id | no | - |
| request_revision | integer | - | no | - |

- Primary key: `request_id`.
- Foreign key: `(request_id) -> resource_request (id)`; NO ACTION.
- Check: `request_revision > 0`.

## research_association

Explicit administrator-authorized professor and research assistant relationship with permanent creation and revocation audit.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| professor_id | integer | FK -> university_user.id | no | - |
| assistant_id | integer | FK -> university_user.id | no | - |
| created_by | integer | FK -> university_user.id | no | - |
| created_at | timestamp with time zone | - | no | now() |
| revoked_by | integer | FK -> university_user.id | yes | - |
| revoked_at | timestamp with time zone | - | yes | - |

- Primary key: `id`.
- Foreign key: `(assistant_id) -> university_user (id)`; NO ACTION.
- Foreign key: `(created_by) -> university_user (id)`; NO ACTION.
- Foreign key: `(professor_id) -> university_user (id)`; NO ACTION.
- Foreign key: `(revoked_by) -> university_user (id)`; NO ACTION.
- Check: `(revoked_by IS NULL) = (revoked_at IS NULL)`.
- Check: `professor_id <> assistant_id`.
- Index: `ix_research_association_assistant_id (assistant_id)`.
- Index: `ix_research_association_created_by (created_by)`.
- Index: `ix_research_association_revoked_by (revoked_by)`.
- Index: `uq_research_association_active (professor_id, assistant_id)`.

## research_task

Private owner-scoped research planning tasks with due dates and revisions.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| owner_id | integer | PK; FK -> university_user.id | no | - |
| id | uuid | PK | no | - |
| title | varchar(160) | - | no | - |
| due_date | date | - | yes | - |
| completed_at | timestamp with time zone | - | yes | - |
| created_at | timestamp with time zone | - | no | now() |
| revision | integer | - | no | 1 |

- Primary key: `owner_id, id`.
- Foreign key: `(owner_id) -> university_user (id)`; NO ACTION.
- Check: `char_length(btrim(title)) > 0`.
- Check: `revision > 0`.

## reservation_occurrence

Ordered real dated series interval, cancellation/completion state and exact links to existing reservations and physical loans.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| series_id | bigint | FK -> reservation_series.id | no | - |
| ordinal | integer | - | no | - |
| start_at | timestamp with time zone | - | no | - |
| end_at | timestamp with time zone | - | no | - |
| period | tstzrange | - | no | computed: tstzrange(start_at, end_at, '[)') |
| status | varchar(12) | - | no | ORM: Proposed |
| explanation | text | - | no | '' |
| decided_by | integer | FK -> login_account.user_id | yes | - |
| decided_at | timestamp with time zone | - | yes | - |

- Primary key: `id`.
- Foreign key: `(decided_by) -> login_account (user_id)`; NO ACTION.
- Foreign key: `(series_id) -> reservation_series (id)`; NO ACTION.
- Check: `ordinal BETWEEN 1 AND 366 AND start_at < end_at AND status IN ('Proposed','Unavailable','Rejected','Reserved','Completed','Cancelled')`.
- Unique: `series_id, ordinal`.
- Index: `ix_reservation_occurrence_decided_by (decided_by)`.
- Index: `ix_reservation_occurrence_series_id (series_id)`.

## reservation_priority_override

Immutable shared room/equipment priority override with responsible actor, server time, original/selected priority and mandatory reason.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| room_request_id | bigint | FK -> student_room_request.id | yes | - |
| borrow_request_id | integer | FK -> borrow_request.id | yes | - |
| actor_id | integer | FK -> login_account.user_id | no | - |
| original_priority | integer | - | no | - |
| selected_priority | integer | - | no | - |
| reason | text | - | no | - |
| created_at | timestamp with time zone | - | no | clock_timestamp() |
| transaction_id | bigint | - | no | txid_current() |

- Primary key: `id`.
- Foreign key: `(actor_id) -> login_account (user_id)`; NO ACTION.
- Foreign key: `(borrow_request_id) -> borrow_request (id)`; NO ACTION.
- Foreign key: `(room_request_id) -> student_room_request (id)`; NO ACTION.
- Check: `length(btrim(reason)) BETWEEN 1 AND 2000`.
- Check: `num_nonnulls(room_request_id, borrow_request_id) = 1`.
- Check: `original_priority >= 0 AND selected_priority >= 0 AND original_priority <> selected_priority`.
- Index: `ix_reservation_priority_override_actor_id (actor_id)`.
- Index: `ix_reservation_priority_override_borrow_request_id (borrow_request_id)`.
- Index: `ix_reservation_priority_override_room_request_id (room_request_id)`.

## reservation_series

Shared immutable bounded weekly proposal linked to one existing room or borrowing request; no duplicated requirements or approval system.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| room_request_id | bigint | FK -> student_room_request.id | yes | - |
| borrow_request_id | integer | FK -> borrow_request.id | yes | - |
| period_id | integer | FK -> academic_period.id | yes | - |
| approval_mode | varchar(10) | - | no | all |
| start_date | date | - | no | - |
| end_date | date | - | no | - |
| start_minutes | integer | - | no | - |
| duration_minutes | integer | - | no | - |
| weekdays | jsonb | - | no | - |
| timezone | varchar(64) | - | no | - |
| submission_key | varchar(32) | - | no | - |
| fingerprint | varchar(64) | - | no | - |
| created_at | timestamp with time zone | - | no | clock_timestamp() |

- Primary key: `id`.
- Foreign key: `(borrow_request_id) -> borrow_request (id)`; NO ACTION.
- Foreign key: `(period_id) -> academic_period (id)`; NO ACTION.
- Foreign key: `(room_request_id) -> student_room_request (id)`; NO ACTION.
- Check: `approval_mode IN ('all','partial')`.
- Check: `jsonb_typeof(weekdays) = 'array' AND jsonb_array_length(weekdays) BETWEEN 1 AND 7 AND '[1,2,3,4,5,6,7]'::jsonb @> weekdays`.
- Check: `num_nonnulls(room_request_id, borrow_request_id) = 1`.
- Check: `start_date <= end_date AND end_date-start_date <= 730 AND start_minutes BETWEEN 0 AND 1439 AND duration_minutes BETWEEN 1 AND 525600`.
- Check: `submission_key ~ '^[0-9a-f]{32}$' AND fingerprint ~ '^[0-9a-f]{64}$'`.
- Unique: `borrow_request_id`.
- Unique: `room_request_id`.
- Unique: `submission_key`.
- Index: `ix_reservation_series_period_id (period_id)`.

## resource

Typed classrooms, laboratories and meeting rooms with facilities and capacity.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | integer | PK | no | identity |
| source_order | integer | - | no | - |
| type | varchar(30) | - | no | - |
| name | text | - | no | - |
| capacity | integer | - | no | - |
| building | text | - | no | ORM:  |
| projector | boolean | - | no | ORM: False |
| whiteboard | boolean | - | no | ORM: False |
| computers | boolean | - | no | ORM: False |
| available | boolean | - | no | ORM: True |

- Primary key: `id`.
- Check: `id > 0 AND capacity > 0`.
- Check: `source_order > 0`.
- Check: `type IN ('Classroom','Laboratory','MeetingRoom')`.
- Unique: `source_order`.

## resource_feedback

Private optional room/equipment usage report, immutable reporter/booking association, current review state and retry identity.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| room_request_id | bigint | FK -> student_room_request.id | yes | - |
| room_resource_id | integer | FK -> resource.id | yes | - |
| room_revision | integer | - | yes | - |
| equipment_reservation_id | integer | FK -> equipment_reservation.id | yes | - |
| reporter_id | integer | FK -> university_user.id | no | - |
| faculty_id | integer | FK -> organization_unit.id | no | - |
| assigned_to_id | integer | FK -> login_account.user_id | no | - |
| category | varchar(20) | - | no | - |
| description | text | - | no | - |
| status | varchar(20) | - | no | ORM: Submitted |
| priority | varchar(10) | - | no | ORM: normal |
| response | text | - | no | ORM:  |
| revision | integer | - | no | ORM: 1 |
| submission_key | varchar(32) | - | no | - |
| fingerprint | varchar(64) | - | no | - |
| created_at | timestamp with time zone | - | no | clock_timestamp() |
| updated_at | timestamp with time zone | - | no | clock_timestamp() |

- Primary key: `id`.
- Foreign key: `(assigned_to_id) -> login_account (user_id)`; NO ACTION.
- Foreign key: `(equipment_reservation_id) -> equipment_reservation (id)`; NO ACTION.
- Foreign key: `(faculty_id) -> organization_unit (id)`; NO ACTION.
- Foreign key: `(reporter_id) -> university_user (id)`; NO ACTION.
- Foreign key: `(room_request_id) -> student_room_request (id)`; NO ACTION.
- Foreign key: `(room_resource_id) -> resource (id)`; NO ACTION.
- Check: `(room_request_id IS NOT NULL AND room_resource_id IS NOT NULL AND room_revision IS NOT NULL AND room_revision > 0 AND equipment_reservation_id IS NULL) OR (room_request_id IS NULL AND room_resource_id IS NULL AND room_revision IS NULL AND equipment_reservation_id IS NOT NULL)`.
- Check: `category IN ('problem','improvement','general')`.
- Check: `length(btrim(description)) BETWEEN 1 AND 4000 AND length(response) <= 4000 AND revision > 0`.
- Check: `priority IN ('low','normal','high','urgent')`.
- Check: `status IN ('Submitted','Under Review','Resolved','Closed')`.
- Check: `submission_key ~ '^[0-9a-f]{32}$' AND fingerprint ~ '^[0-9a-f]{64}$'`.
- Unique: `reporter_id, submission_key`.
- Index: `ix_feedback_faculty_status (faculty_id, status, id)`.
- Index: `ix_feedback_reporter_created (reporter_id, created_at, id)`.
- Index: `ix_resource_feedback_assigned_to_id (assigned_to_id)`.
- Index: `ix_resource_feedback_equipment_reservation_id (equipment_reservation_id)`.
- Index: `ix_resource_feedback_room_request_id (room_request_id)`.
- Index: `ix_resource_feedback_room_resource_id (room_resource_id)`.

## resource_request

Ordered request identity, requirements and private-by-default academic publication; optional explicit instructor label.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | integer | PK | no | identity |
| submission_order | bigint | - | no | identity |
| type | varchar(30) | - | no | - |
| requester_id | integer | FK -> university_user.id | no | - |
| resource_id | integer | FK -> resource.id | no | - |
| participant_count | integer | - | no | - |
| title | text | - | no | ORM:  |
| purpose | text | - | no | ORM:  |
| required_feature | text | - | no | ORM:  |
| required_building | text | - | no | ORM:  |
| revision | integer | - | no | ORM: 1 |
| submission_key | varchar(32) | - | yes | - |
| submission_fingerprint | varchar(64) | - | yes | - |
| calendar_public | boolean | - | no | false |
| academic_instructor_id | integer | FK -> university_user.id | yes | - |
| faculty_declaration | text | - | no |  |

- Primary key: `id`.
- Foreign key: `(academic_instructor_id) -> university_user (id)`; NO ACTION.
- Foreign key: `(requester_id) -> university_user (id)`; NO ACTION.
- Foreign key: `(resource_id) -> resource (id)`; NO ACTION.
- Check: `(submission_key IS NULL AND submission_fingerprint IS NULL) OR (submission_key IS NOT NULL AND submission_fingerprint IS NOT NULL AND submission_key ~ '^[0-9a-f]{32}$' AND submission_fingerprint ~ '^[0-9a-f]{64}$')`.
- Check: `NOT calendar_public OR type <> 'CommitteeMeeting'`.
- Check: `id > 0 AND participant_count > 0 AND revision > 0`.
- Check: `submission_order > 0`.
- Check: `type IN ('OneTime','Recurring','Exam','CommitteeMeeting')`.
- Unique: `submission_key`.
- Unique: `submission_order`.
- Index: `ix_resource_request_academic_instructor_id (academic_instructor_id)`.
- Index: `ix_resource_request_requester_id (requester_id)`.
- Index: `ix_resource_request_resource_id (resource_id)`.

## role

Primary engine roles and preserved assigned-role labels; not authentication permissions.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | integer | PK | no | identity |
| name | varchar(100) | - | no | - |

- Primary key: `id`.
- Unique: `name`.

## room_access

Allowed university users for explicitly restricted student rooms.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| resource_id | integer | PK; FK -> room_policy.resource_id | no | - |
| user_id | integer | PK; FK -> university_user.id | no | - |

- Primary key: `resource_id, user_id`.
- Foreign key: `(resource_id) -> room_policy (resource_id)`; NO ACTION.
- Foreign key: `(user_id) -> university_user (id)`; NO ACTION.
- Index: `ix_room_access_user_id (user_id)`.

## room_closure

Dated room unavailability, independent of private request details.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| resource_id | integer | FK -> resource.id | no | - |
| start_at | timestamp with time zone | - | no | - |
| end_at | timestamp with time zone | - | no | - |
| reason | text | - | no | ORM:  |

- Primary key: `id`.
- Foreign key: `(resource_id) -> resource (id)`; NO ACTION.
- Check: `start_at < end_at`.
- Index: `ix_room_closure_resource_start (resource_id, start_at)`.

## room_event

Private timestamped room request lifecycle and invitation history.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| request_id | bigint | FK -> student_room_request.id | no | - |
| actor_id | integer | FK -> university_user.id | no | - |
| revision | integer | - | no | - |
| message | text | - | no | - |
| created_at | timestamp with time zone | - | no | now() |

- Primary key: `id`.
- Foreign key: `(actor_id) -> university_user (id)`; NO ACTION.
- Foreign key: `(request_id) -> student_room_request (id)`; NO ACTION.
- Check: `revision > 0`.
- Index: `ix_room_event_actor_id (actor_id)`.
- Index: `ix_room_event_request_id (request_id)`.

## room_invitation

Optional professor attendance response for the current room request revision.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| request_id | bigint | PK; FK -> student_room_request.id | no | - |
| user_id | integer | PK; FK -> university_user.id | no | - |
| revision | integer | - | no | - |
| status | varchar(20) | - | no | ORM: Invited |

- Primary key: `request_id, user_id`.
- Foreign key: `(request_id) -> student_room_request (id)`; NO ACTION.
- Foreign key: `(user_id) -> university_user (id)`; NO ACTION.
- Check: `revision > 0`.
- Check: `status IN ('Invited','Accepted','Declined')`.
- Index: `ix_room_invitation_user_id (user_id)`.

## room_organizer_commitment

Confirmed organizing-student interval with cross-appointment conflict protection.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| request_id | bigint | PK; FK -> student_room_request.id | no | - |
| user_id | integer | FK -> university_user.id | no | - |
| start_at | timestamp with time zone | PK | no | - |
| end_at | timestamp with time zone | - | no | - |
| occurrence_id | bigint | FK -> reservation_occurrence.id | yes | - |
| period | tstzrange | - | no | computed: tstzrange(start_at, end_at, '[)') |

- Primary key: `request_id, start_at`.
- Foreign key: `(occurrence_id) -> reservation_occurrence (id)`; NO ACTION.
- Foreign key: `(request_id) -> student_room_request (id)`; NO ACTION.
- Foreign key: `(user_id) -> university_user (id)`; NO ACTION.
- Check: `start_at < end_at`.
- Unique: `occurrence_id`.
- Index: `ix_room_organizer_commitment_user_id (user_id)`.

## room_policy

Explicit owning faculty, bookability, permitted categories and whitelist policy.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| resource_id | integer | PK; FK -> resource.id | no | - |
| faculty_id | integer | FK -> organization_unit.id | no | - |
| enabled | boolean | - | no | ORM: False |
| restricted | boolean | - | no | ORM: False |
| categories | jsonb | - | no | ORM callable |
| physical_meetings | boolean | - | yes | - |

- Primary key: `resource_id`.
- Foreign key: `(faculty_id) -> organization_unit (id)`; NO ACTION.
- Foreign key: `(resource_id) -> resource (id)`; NO ACTION.
- Check: `jsonb_typeof(categories) = 'array' AND jsonb_array_length(categories) <= 5 AND (jsonb_array_length(categories) > 0 OR physical_meetings IS TRUE) AND '["study","meeting","lecture","club","other"]'::jsonb @> categories`.
- Index: `ix_room_policy_faculty_id (faculty_id)`.

## room_reservation

Exact confirmed exclusive room interval; GiST overlap exclusion.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| request_id | bigint | PK; FK -> student_room_request.id | no | - |
| resource_id | integer | FK -> resource.id | no | - |
| start_at | timestamp with time zone | PK | no | - |
| end_at | timestamp with time zone | - | no | - |
| occurrence_id | bigint | FK -> reservation_occurrence.id | yes | - |
| period | tstzrange | - | no | computed: tstzrange(start_at, end_at, '[)') |

- Primary key: `request_id, start_at`.
- Foreign key: `(occurrence_id) -> reservation_occurrence (id)`; NO ACTION.
- Foreign key: `(request_id) -> student_room_request (id)`; NO ACTION.
- Foreign key: `(resource_id) -> resource (id)`; NO ACTION.
- Check: `start_at < end_at`.
- Unique: `occurrence_id`.
- Index: `ix_room_reservation_resource_id (resource_id)`.

## scheduling_cost_policy_authority_revision

Immutable explicit named-capability grant/revocation history; no default authority for any existing role.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| user_id | integer | PK; FK -> university_user.id | no | - |
| capability | varchar(16) | PK | no | - |
| revision | bigint | PK | no | - |
| decision | varchar(12) | - | no | - |
| actor_id | integer | FK -> university_user.id | no | - |
| effective_from | timestamp with time zone | - | no | - |
| effective_until | timestamp with time zone | - | no | - |
| reason | text | - | no | - |
| authorization_ref | text | - | no | - |
| created_at | timestamp with time zone | - | no | clock_timestamp() |

- Primary key: `user_id, capability, revision`.
- Foreign key: `(actor_id) -> university_user (id)`; RESTRICT.
- Foreign key: `(user_id) -> university_user (id)`; RESTRICT.
- Check: `capability IN ('propose','approve','audit')`.
- Check: `decision IN ('Granted','Revoked')`.
- Check: `isfinite(effective_from) AND isfinite(effective_until) AND effective_from < effective_until`.
- Check: `length(btrim(reason)) BETWEEN 1 AND 2000`.
- Check: `octet_length(authorization_ref) BETWEEN 1 AND 256 AND length(btrim(authorization_ref)) > 0`.
- Check: `revision > 0`.
- Index: `ix_scheduling_cost_policy_authority_revision_actor_id (actor_id)`.

## scheduling_cost_policy_event

Immutable governance decision associations and explicit approval/activation/deactivation provenance; no management commands.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| policy_id | varchar(32) | FK -> scheduling_cost_policy_revision.policy_id | no | - |
| policy_revision | bigint | FK -> scheduling_cost_policy_revision.revision | no | - |
| event_type | varchar(16) | - | no | - |
| actor_id | integer | FK -> scheduling_cost_policy_authority_revision.user_id; FK -> university_user.id | no | - |
| actor_capability | varchar(16) | FK -> scheduling_cost_policy_authority_revision.capability | no | - |
| authority_revision | bigint | FK -> scheduling_cost_policy_authority_revision.revision | no | - |
| head_version | bigint | - | no | - |
| preceding_event_id | bigint | FK -> scheduling_cost_policy_event.id | yes | - |
| reason | text | - | no | - |
| created_at | timestamp with time zone | - | no | clock_timestamp() |

- Primary key: `id`.
- Foreign key: `(actor_id) -> university_user (id)`; RESTRICT.
- Foreign key: `(actor_id, actor_capability, authority_revision) -> scheduling_cost_policy_authority_revision (user_id, capability, revision)`; RESTRICT.
- Foreign key: `(policy_id, policy_revision) -> scheduling_cost_policy_revision (policy_id, revision)`; RESTRICT.
- Foreign key: `(preceding_event_id) -> scheduling_cost_policy_event (id)`; RESTRICT.
- Check: `(event_type IN ('Approved','Rejected') AND preceding_event_id IS NULL) OR (event_type IN ('Activated','Deactivated') AND preceding_event_id IS NOT NULL)`.
- Check: `actor_capability = 'approve' AND authority_revision > 0 AND head_version > 0`.
- Check: `event_type IN ('Approved','Rejected','Activated','Deactivated')`.
- Check: `length(btrim(reason)) BETWEEN 1 AND 2000`.
- Unique: `head_version`.
- Index: `ix_cost_event_actor (actor_id, actor_capability, authority_revision)`.
- Index: `ix_cost_event_policy (policy_id, policy_revision)`.
- Index: `ix_scheduling_cost_policy_event_preceding_event_id (preceding_event_id)`.

## scheduling_cost_policy_head

Optional singleton optimistic concurrency and active-event pointer; empty until future authorized governance initializes it.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | integer | PK | no | - |
| version | bigint | - | no | - |
| active_event_id | bigint | FK -> scheduling_cost_policy_event.id | yes | - |
| updated_at | timestamp with time zone | - | no | clock_timestamp() |

- Primary key: `id`.
- Foreign key: `(active_event_id) -> scheduling_cost_policy_event (id)`; RESTRICT.
- Check: `id = 1 AND version >= 0`.
- Index: `ix_scheduling_cost_policy_head_active_event_id (active_event_id)`.

## scheduling_cost_policy_revision

Immutable institutional numerical intent and canonical digest; not approval, activation or calibrated defaults.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| policy_id | varchar(32) | PK | no | - |
| revision | bigint | PK | no | - |
| contract_version | integer | - | no | - |
| objective_version | integer | - | no | - |
| engine_operation | varchar(32) | - | no | - |
| objective_model | varchar(64) | - | no | - |
| rate_model | varchar(64) | - | no | - |
| timezone | varchar(256) | - | no | - |
| effective_from | timestamp with time zone | - | no | - |
| effective_until | timestamp with time zone | - | no | - |
| cost_unit | text | - | no | - |
| calibration_ref | text | - | no | - |
| provenance_type | varchar(32) | - | no | - |
| provenance_ref | text | - | no | - |
| content_digest | varchar(64) | - | no | - |
| preferred_rate | integer | - | no | - |
| outside_window_rate | integer | - | no | - |
| outside_day_rate | integer | - | no | - |
| gap_weight | integer | - | no | - |
| nearby_limit | integer | - | no | - |
| exception_fee | integer | - | no | - |
| move_fixed_cost | integer | - | no | - |
| move_participant_cost | integer | - | no | - |
| delay_per_day | integer | - | no | - |
| proposer_id | integer | FK -> scheduling_cost_policy_authority_revision.user_id; FK -> university_user.id | no | - |
| proposer_capability | varchar(16) | FK -> scheduling_cost_policy_authority_revision.capability | no | - |
| proposer_authority_revision | bigint | FK -> scheduling_cost_policy_authority_revision.revision | no | - |
| created_at | timestamp with time zone | - | no | clock_timestamp() |

- Primary key: `policy_id, revision`.
- Foreign key: `(proposer_id) -> university_user (id)`; RESTRICT.
- Foreign key: `(proposer_id, proposer_capability, proposer_authority_revision) -> scheduling_cost_policy_authority_revision (user_id, capability, revision)`; RESTRICT.
- Check: `content_digest ~ '^[0-9a-f]{64}$'`.
- Check: `contract_version = 1 AND objective_version = 1 AND engine_operation = 'cdmcs_schedule_v1' AND objective_model = 'V15_restricted_one_blocking_move' AND rate_model = 'weekday_window_tiers_v1'`.
- Check: `exception_fee BETWEEN 0 AND 10000000 AND move_fixed_cost BETWEEN 0 AND 10000000 AND move_participant_cost BETWEEN 0 AND 10000000 AND delay_per_day BETWEEN 0 AND 10000000`.
- Check: `gap_weight BETWEEN 0 AND 100000 AND nearby_limit BETWEEN 0 AND 10080`.
- Check: `isfinite(effective_from) AND isfinite(effective_until) AND effective_from >= TIMESTAMPTZ '1970-01-01 00:00:00+00' AND effective_until < TIMESTAMPTZ '2100-01-01 00:00:00+00' AND effective_from < effective_until`.
- Check: `octet_length(calibration_ref) BETWEEN 1 AND 256 AND length(btrim(calibration_ref)) > 0`.
- Check: `octet_length(cost_unit) BETWEEN 1 AND 256 AND length(btrim(cost_unit)) > 0`.
- Check: `octet_length(provenance_ref) BETWEEN 1 AND 256 AND length(btrim(provenance_ref)) > 0`.
- Check: `octet_length(timezone) BETWEEN 1 AND 256 AND length(btrim(timezone)) > 0`.
- Check: `policy_id = 'university' AND revision > 0`.
- Check: `preferred_rate BETWEEN 0 AND outside_window_rate AND outside_window_rate <= outside_day_rate AND outside_day_rate <= 100000000`.
- Check: `proposer_capability = 'propose' AND proposer_authority_revision > 0`.
- Check: `provenance_type = 'institutional_policy'`.
- Index: `ix_cost_revision_proposer (proposer_id, proposer_capability, proposer_authority_revision)`.

## scheduling_preference_revision

Private self-owned append-only configured/deactivated personal intent; no availability, numerical policy or optimizer activation.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| owner_id | integer | PK; FK -> university_user.id | no | - |
| revision | bigint | PK | no | - |
| contract_version | integer | - | no | - |
| status | varchar(20) | - | no | - |
| timezone | varchar(256) | - | yes | - |
| effective_from | date | - | yes | - |
| effective_until | date | - | yes | - |
| preferred_weekdays | jsonb | - | yes | - |
| preferred_windows | jsonb | - | yes | - |
| gap_indifferent | boolean | - | yes | - |
| desired_gap_minutes | integer | - | yes | - |
| created_at | timestamp with time zone | - | no | clock_timestamp() |

- Primary key: `owner_id, revision`.
- Foreign key: `(owner_id) -> university_user (id)`; RESTRICT.
- Check: `(status = 'deactivated' AND timezone IS NULL AND effective_from IS NULL AND effective_until IS NULL AND preferred_weekdays IS NULL AND preferred_windows IS NULL AND gap_indifferent IS NULL AND desired_gap_minutes IS NULL) OR (status = 'configured' AND timezone IS NOT NULL AND effective_from IS NOT NULL AND effective_until IS NOT NULL AND preferred_weekdays IS NOT NULL AND preferred_windows IS NOT NULL AND gap_indifferent IS NOT NULL AND ((gap_indifferent AND desired_gap_minutes IS NULL) OR (NOT gap_indifferent AND desired_gap_minutes IS NOT NULL)))`.
- Check: `desired_gap_minutes BETWEEN 0 AND 1440`.
- Check: `effective_from >= DATE '1970-01-01' AND effective_from <= effective_until AND effective_until < DATE '2100-01-01'`.
- Check: `jsonb_typeof(preferred_weekdays) = 'array' AND jsonb_array_length(preferred_weekdays) <= 7 AND '[1,2,3,4,5,6,7]'::jsonb @> preferred_weekdays`.
- Check: `jsonb_typeof(preferred_windows) = 'array' AND jsonb_array_length(preferred_windows) <= 64 AND octet_length(preferred_windows::text) <= 16384`.
- Check: `octet_length(timezone) BETWEEN 1 AND 256`.
- Check: `revision > 0 AND contract_version > 0`.
- Check: `status IN ('configured','deactivated')`.

## student_room_request

Student needs, selected verified room, faculty approval, dated interval and revision.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| organizer_id | integer | FK -> university_user.id | no | - |
| priority | integer | - | no | 0 |
| resource_id | integer | FK -> resource.id | no | - |
| faculty_id | integer | FK -> organization_unit.id | no | - |
| approver_id | integer | FK -> login_account.user_id | no | - |
| category | varchar(30) | - | no | - |
| purpose | text | - | no | - |
| description | text | - | no | ORM:  |
| club_affiliation | text | - | no | ORM:  |
| attendee_count | integer | - | no | - |
| required_features | jsonb | - | no | ORM callable |
| preferred_faculty_id | integer | FK -> organization_unit.id | yes | - |
| preferred_building | text | - | no | ORM:  |
| start_at | timestamp with time zone | - | no | - |
| end_at | timestamp with time zone | - | no | - |
| duration_minutes | integer | - | no | - |
| revision | integer | - | no | ORM: 1 |
| status | varchar(30) | - | no | ORM: Pending Faculty Approval |
| approved_revision | integer | - | yes | - |
| approved_by | integer | FK -> login_account.user_id | yes | - |
| explanation | text | - | no | ORM:  |
| group_participant_ids | jsonb | - | yes | - |
| group_submission_key | varchar(64) | - | yes | - |
| replacement_meeting_id | bigint | FK -> group_meeting.id | yes | - |
| replacement_source_revision | integer | - | yes | - |
| created_at | timestamp with time zone | - | no | now() |

- Primary key: `id`.
- Foreign key: `(approved_by) -> login_account (user_id)`; NO ACTION.
- Foreign key: `(approver_id) -> login_account (user_id)`; NO ACTION.
- Foreign key: `(faculty_id) -> organization_unit (id)`; NO ACTION.
- Foreign key: `(organizer_id) -> university_user (id)`; NO ACTION.
- Foreign key: `(preferred_faculty_id) -> organization_unit (id)`; NO ACTION.
- Foreign key: `(replacement_meeting_id) -> group_meeting (id)`; NO ACTION.
- Foreign key: `(resource_id) -> resource (id)`; NO ACTION.
- Check: `category IN ('study','meeting','lecture','club','other')`.
- Check: `end_at = start_at + duration_minutes * interval '1 minute'`.
- Check: `jsonb_typeof(required_features) = 'array' AND '["projector","whiteboard","computers"]'::jsonb @> required_features`.
- Check: `num_nonnulls(replacement_meeting_id, replacement_source_revision) = 0 OR (num_nonnulls(replacement_meeting_id, replacement_source_revision) = 2 AND replacement_source_revision > 0 AND group_participant_ids IS NOT NULL)`.
- Check: `revision > 0 AND attendee_count > 0 AND duration_minutes BETWEEN 1 AND 1440 AND start_at < end_at`.
- Check: `status <> 'Confirmed' OR (approved_revision IS NOT NULL AND approved_revision = revision AND approved_by IS NOT NULL AND approved_by = approver_id)`.
- Check: `status IN ('Pending Faculty Approval','Needs Revision','Rejected','Confirmed','Cancelled')`.
- Unique: `group_submission_key`.
- Index: `ix_student_room_approver_status (approver_id, status)`.
- Index: `ix_student_room_organizer_start (organizer_id, start_at)`.
- Index: `ix_student_room_request_approved_by (approved_by)`.
- Index: `ix_student_room_request_faculty_id (faculty_id)`.
- Index: `ix_student_room_request_preferred_faculty_id (preferred_faculty_id)`.
- Index: `ix_student_room_request_replacement_meeting_id (replacement_meeting_id)`.
- Index: `ix_student_room_request_resource_id (resource_id)`.

## suggestion_group

Decision-specific suggestion scan, including a scan yielding no alternatives.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| run_id | bigint | PK; FK -> request_decision.run_id | no | - |
| request_id | integer | PK; FK -> request_decision.request_id | no | - |
| ordinal | integer | - | no | - |

- Primary key: `run_id, request_id`.
- Foreign key: `(run_id, request_id) -> request_decision (run_id, request_id)`; NO ACTION.
- Check: `ordinal > 0`.
- Unique: `run_id, ordinal`.

## teaching_assignment

Ordered public instructor attribution with an optional existing university identity.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| section_id | integer | PK; FK -> course_section.id | no | - |
| ordinal | integer | PK | no | - |
| user_id | integer | FK -> university_user.id | yes | - |
| published_name | text | - | no | - |

- Primary key: `section_id, ordinal`.
- Foreign key: `(section_id) -> course_section (id)`; NO ACTION.
- Foreign key: `(user_id) -> university_user (id)`; NO ACTION.
- Check: `ordinal > 0 AND length(btrim(published_name)) > 0`.
- Index: `ix_teaching_assignment_user_id (user_id)`.

## university_user

University identity and profile; primary role and optional primary unit.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | integer | PK | no | identity |
| source_order | integer | - | no | - |
| name | text | - | no | - |
| primary_role_id | integer | FK -> role.id | no | - |
| primary_unit_id | integer | FK -> organization_unit.id | yes | - |
| email | text | - | no | ORM:  |
| status | text | - | no | ORM: active |
| student_no | text | - | no | ORM:  |
| program | text | - | no | ORM:  |
| year_level | integer | - | no | ORM: 0 |
| title | text | - | no | ORM:  |
| office_room | text | - | no | ORM:  |
| assistant_type | text | - | no | ORM:  |
| job_title | text | - | no | ORM:  |
| admin_level | text | - | no | ORM:  |

- Primary key: `id`.
- Foreign key: `(primary_role_id) -> role (id)`; NO ACTION.
- Foreign key: `(primary_unit_id) -> organization_unit (id)`; NO ACTION.
- Check: `id > 0`.
- Check: `source_order > 0`.
- Check: `year_level >= 0`.
- Unique: `source_order`.
- Index: `ix_university_user_primary_role_id (primary_role_id)`.
- Index: `ix_university_user_primary_unit_id (primary_unit_id)`.

## user_role

Ordered many-to-many assigned role labels.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| user_id | integer | PK; FK -> university_user.id | no | - |
| role_id | integer | PK; FK -> role.id | no | - |
| ordinal | integer | - | no | - |

- Primary key: `user_id, role_id`.
- Foreign key: `(role_id) -> role (id)`; NO ACTION.
- Foreign key: `(user_id) -> university_user (id)`; NO ACTION.
- Check: `ordinal > 0`.
- Unique: `user_id, ordinal`.
- Index: `ix_user_role_role_id (role_id)`.

## waiting_list_entry

Shared consent, responsible-staff preapproval, contextual FCFS identity and notification milestones; requirements and reservations remain in the original room/borrowing records.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| room_request_id | bigint | FK -> student_room_request.id | yes | - |
| borrow_request_id | integer | FK -> borrow_request.id | yes | - |
| owner_id | integer | FK -> university_user.id | no | - |
| faculty_id | integer | FK -> organization_unit.id | no | - |
| submission_key | varchar(32) | - | no | - |
| fingerprint | varchar(64) | - | no | - |
| queue_key | varchar(64) | - | no | - |
| policy_version | varchar(100) | - | no | - |
| accepted_at | timestamp with time zone | - | no | clock_timestamp() |
| notice_minutes | integer | - | yes | - |
| status | varchar(20) | - | no | ORM: Pending Review |
| approved_by | integer | FK -> login_account.user_id | yes | - |
| approved_at | timestamp with time zone | - | yes | - |
| top_three_notified | boolean | - | no | ORM: False |
| first_notified | boolean | - | no | ORM: False |
| explanation | text | - | no | ORM: Awaiting responsible staff review; no resource is reserved. |

- Primary key: `id`.
- Foreign key: `(approved_by) -> login_account (user_id)`; NO ACTION.
- Foreign key: `(borrow_request_id) -> borrow_request (id)`; NO ACTION.
- Foreign key: `(faculty_id) -> organization_unit (id)`; NO ACTION.
- Foreign key: `(owner_id) -> university_user (id)`; NO ACTION.
- Foreign key: `(room_request_id) -> student_room_request (id)`; NO ACTION.
- Check: `length(policy_version) > 0 AND (notice_minutes IS NULL OR notice_minutes > 0)`.
- Check: `num_nonnulls(room_request_id, borrow_request_id) = 1`.
- Check: `status IN ('Pending Review','Preapproved','Assigned','Rejected','Cancelled','Expired','Ineligible')`.
- Check: `status NOT IN ('Preapproved','Assigned') OR (approved_by IS NOT NULL AND approved_at IS NOT NULL)`.
- Check: `submission_key ~ '^[0-9a-f]{32}$' AND fingerprint ~ '^[0-9a-f]{64}$' AND queue_key ~ '^[0-9a-f]{64}$'`.
- Unique: `borrow_request_id`.
- Unique: `owner_id, submission_key`.
- Unique: `room_request_id`.
- Index: `ix_waiting_faculty_status_id (faculty_id, status, id)`.
- Index: `ix_waiting_list_entry_approved_by (approved_by)`.
- Index: `ix_waiting_list_entry_owner_id (owner_id)`.
- Index: `ix_waiting_queue_status_id (queue_key, status, id)`.

## waiting_offer

One explicit, time-limited confirmation offer per queue entry, with its outcome retained.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| entry_id | bigint | PK; FK -> waiting_list_entry.id | no | - |
| created_at | timestamp with time zone | - | no | - |
| deadline | timestamp with time zone | - | no | - |
| status | varchar(20) | - | no | - |
| resource_label | text | - | no | - |

- Primary key: `entry_id`.
- Foreign key: `(entry_id) -> waiting_list_entry (id)`; NO ACTION.
- Check: `created_at < deadline`.
- Check: `status IN ('Open','Accepted','Declined','Expired','Invalidated')`.
- Index: `ix_waiting_offer_status_deadline (status, deadline)`.

## waiting_resource_hold

Exact held room or equipment unit and interval, protected against conflicting holds and reservations.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| id | bigint | PK | no | identity |
| offer_id | bigint | FK -> waiting_offer.entry_id | no | - |
| room_id | integer | FK -> resource.id | yes | - |
| unit_id | integer | FK -> equipment_unit.id | yes | - |
| start_at | timestamp with time zone | - | no | - |
| end_at | timestamp with time zone | - | no | - |
| period | tstzrange | - | no | computed: tstzrange(start_at, end_at, '[)') |

- Primary key: `id`.
- Foreign key: `(offer_id) -> waiting_offer (entry_id)`; NO ACTION.
- Foreign key: `(room_id) -> resource (id)`; NO ACTION.
- Foreign key: `(unit_id) -> equipment_unit (id)`; NO ACTION.
- Check: `num_nonnulls(room_id, unit_id) = 1 AND start_at < end_at`.
- Index: `ix_waiting_resource_hold_offer_id (offer_id)`.

## Confirmed appointment overlap protection

Revision `0042a` uses PostgreSQL btree_gist and an exclusion constraint on `(user_id WITH =, period WITH &&)` in `appointment_commitment`. The generated timestamp range is `[start_at, end_at)`; adjacent reservations are allowed. Cancellation releases commitment rows while appointment/history records remain.

## Group meeting pilot integrity

Revision `0051f` adds six tables and links group events to the existing private notification inbox.
The pilot serializes confirmation under the calendar lock. Deferred constraints require the current required approvals and exact participant commitment rows. A GiST exclusion forbids overlapping group meeting commitments for a person.
One active group meeting may link to a room request. The already approved room interval is reused. Deferred protection prevents the release of that room while its linked meeting is confirmed.
Revision `0051g` retains confirmed meeting replacement proposals and required decisions. Revision `0051h` adds scoped group room requests to the existing faculty approval lifecycle.
Downgrade requires an empty group meeting and hard-availability history. See the [pilot architecture and permission matrix](../research/cdmcs-rehearsal/group-meeting-architecture.md).

## alembic_version (infrastructure)

Alembic's existing revision marker, not an additional application entity.

| Column | PostgreSQL Type | Keys | Nullable | Generated / Default |
|---|---|---|---|---|
| version_num | varchar(32) | PK | no | - |

No foreign keys, additional indexes or cascading deletion.

## Deferred request subtype integrity

Revision `0041d` adds commit-time constraint triggers to `resource_request`, `request_slot`, `exam_details` and `request_participant`.
Every request has 1-10000 slots; non-recurring requests have exactly one. Exam details exist if and only if the request is an Exam. Participant mappings belong only to CommitteeMeeting requests (an empty committee remains a valid rejected engine input).
Before child writes, a no-op parent revision update serializes each request aggregate and prevents concurrent child-table write skew, including under repeatable read. The triggers do not evaluate allocation rules or increment the application input revision.
SQLAlchemy metadata/Alembic drift checks do not inspect SQL functions; dedicated live tests verify these migration-owned triggers. The physical diagram shows at least one request slot; subtype-specific cardinality is conditional.

## Effective academic publication

Revision `0051o` adds five SQL-written tables registered once as SQLAlchemy Core metadata and maps the effective pointer on `application_state`.
The SQL-managed `active_academic_item` view is a read projection. PostgreSQL owns the publication, metadata revision, dated conflict, deferred retirement and native history triggers. These objects are outside Alembic's table comparison.
The partial `uq_academic_change_open` index applies to Submitted, Approved and Candidate ready proposals. See the [effective publication contract](../professor-services/effective-publication.md) for trust and activation boundaries.
