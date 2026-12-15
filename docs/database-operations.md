# PostgreSQL setup and safe operations

## Current schema (0051p)

Revision `0051p` adds the missing foreign-key indexes for delegation and
effective publication. The migration changes indexes only.

## Effective academic publication (0051o)

Revision `0051o` backfills an effective publication from the active academic
allocation and preserves historical native results and unresolved dates. Read the
[effective publication migration contract](professor-services/effective-publication.md#migration-and-authority)
before approving a rollout or recovery procedure.

## Group meetings (0051f)

Revision `0051f` adds six empty group meeting tables and a nullable
group-event reference to the shared Inbox. It preserves the existing
appointment, resource, credential and notification records. The group
meeting routes and native optimizer are registered only by the owned
synthetic pilot launcher. Downgrade to `0051e` is supported when pilot
tables are empty. Stored group meetings or availability prevent downgrade
to preserve decisions and published availability.
[Pilot guide](research/cdmcs-rehearsal/README.md)

## Academic course catalogue (0051e)

Revision `0051e` adds six tables for the course catalogue, sections, public
teaching assignments, weekly meetings, private enrolments and import provenance.
This revision had 69 application tables plus Alembic's revision marker. The schema
upgrade starts with empty course tables. The trusted local İTÜ demo importer
populates them separately. Apply the migration using the existing backup and
worker restart procedure. The downgrade to `0051d` is supported while the six
tables are empty. A populated catalogue or import record prevents downgrade.

## Research Assistant tasks (0051d)

Revision `0051d` adds an empty `research_task` table for Research Assistant
personal planning. Apply it using the existing backup and worker restart
procedure. Tasks remain private to the account owner. Downgrading to
`0051c` is supported while the table is empty. Once tasks exist, the migration
refuses downgrade to preserve saved work.

## Academic eligibility notices (0051c)

Revision `0051c` adds a nullable eligibility event reference to `notification`.
A committed administrator review of a professor-submitted request records one
private receipt for its instructor owner. Source exclusivity, a foreign key
and recipient/event uniqueness protect delivery. Existing notices and eligibility
history are preserved. Earlier decisions do not generate retroactive notices.

Back up and stop application workers before upgrading. Start matching workers
afterward. Downgrade to `0051b` is supported while the new source has no receipts.
Once eligibility notices exist, the migration refuses downgrade to protect them.

## Durable logout sessions (0051b)

Revision `0051b` adds `logged_out_session` (62 application tables plus Alembic).
Logout commits a denial for the signed login's random nonce before clearing the
cookie. Authentication checks that denial on every request, including a cookie
refreshed by an older in-flight response. Only a SHA-256 nonce digest, university
identity, account generation and logout time are stored. Passwords, other browser
logins, the eight-hour sliding lifetime and all reservations are unchanged.

The additive upgrade starts with an empty table. Matching authentication code
requires one fresh login for cookies issued before the fix: historical logouts
cannot be reconstructed safely. Passwords and stored application data are
preserved. New signed logins carry a format marker and a random CSRF nonce used
to identify their session. A malformed or missing nonce requires signing in again.
Keep denials durable: refreshed cookies can arrive after logout, so their signing
time alone is insufficient for safely expiring a denial. There is no automatic
purge. Rows survive account deletion/reprovisioning and must not be manually
deleted to roll back the fix. An empty downgrade is supported; a populated
downgrade refuses to reactivate logged-out cookies. Review retention/compaction
separately before introducing an absolute per-login expiry or deletion procedure.

Stop all old workers, back up, upgrade, then start matching code; mixed old/new
authentication workers are unsafe. No operational database was migrated during
verification. The local synthetic demo launcher applies the additive upgrade on
restart without reseeding existing accounts or appointments.

## Academic eligibility (0051a)

That revision brought the schema to 61 application tables plus Alembic. It adds
academic eligibility/provenance, immutable review history, per-run revision proof
and a declared faculty-context field. Existing requests become Legacy/Pending
Eligibility Review; none is approved automatically. Existing published results and
reservations remain unchanged. Review each legacy request individually; outstanding
reviews in the current batch block replacement. Rejection preserves the current
reservation until authorized replacement publication.

Stop old workers, back up, apply `python -m alembic upgrade head`, then restart
matching code. This is a reviewed rollout procedure, not authorization to migrate
an operational database. Material unpublished revisions invalidate approval;
active published inputs are read-only. Populated downgrade refuses audit loss.
See [Professor contracts](srs/professor-workflows.md) for concurrency and recovery assumptions.

## Institutional cost-policy foundation (0050b)

That revision introduced 58 application tables plus Alembic.
It creates four empty institutional cost-policy foundation tables, not an active
policy or an administration interface. No coefficients, authority grants or head
row are seeded. Downgrade locks all four tables before checking and refuses any
populated state/history. No operational migration is authorized by test execution.
The internal governance service does not assign authority or invoke an optimizer.
It requires explicit current capabilities and separate approval/activation; no
public management interface is installed. A successful governance write initializes
the singleton, so even that head alone makes the existing safe downgrade refuse.
See [institutional cost-policy architecture](architecture/institutional-cost-policy-design.md).

## Private preference foundation (0050a)

That revision introduced 54 application tables plus Alembic.
It adds empty, private personal-preference history only. It does not initialize
preferences or weights, publish availability, invoke an optimizer or alter bookings.
See [private preference operations](#private-preference-revisions-0050a) below.

## Resource feedback upgrade (Iteration 48)

Back up an existing database using the procedures below before applying migrations.
With the intended `DATABASE_URL` configured, run `python -m alembic upgrade head`.
That extension's revision is `0048a`: 50 application tables plus Alembic infrastructure. This additive
migration preserves existing room, loan, calendar and waiting-list records. It
does not seed reports, change inventory or modify engine configuration.

`python -m alembic check` verifies schema/model consistency. A downgrade refuses
to discard nonempty feedback or explicit student group registrations; export and
review such data separately rather than forcing a destructive rollback.
Tests own isolated schemas and verify empty downgrade/re-upgrade, integrity,
retries, concurrent writers and transaction rollback.

Open **Issues & Feedback** for own reports or the responsible-staff inbox. Create
reports from an actual room booking or handed-over equipment loan; general
feedback requires completed room use or verified per-unit return. Room organizers
can explicitly register student participants. Reports remain private even between
members of the same group.

Urgent reports direct users to contact university staff; this is not an emergency
service. Reports never block resources automatically. Faculty room managers use
scoped closures, custodians use existing inventory condition/return controls, and
administration retains ownership/policy authority. Confirmed conflicts require
explicit authorized decisions, never silent cancellation. Maintenance and related
open-report audit/notifications share one transaction.

No new dependencies, C++ rebuild or JSON protocol migration is required when the
existing authoritative engine build is valid. See
[feedback architecture](architecture/resource-feedback-design.md).

Iteration 41 makes PostgreSQL the normal web application's source of truth.
The C++ engine still receives JSON protocol v1 and has no SQL dependency.
See [database design](architecture/database-design.md) for the ER diagram and
[engine protocol](engine-protocol.md) for the unchanged execution contract.

## Setup

Use Python 3.12 or 3.13, PostgreSQL 17, and g++ with C++17 support. From the
repository root, create/activate your Python virtual environment, then:

```powershell
python -m pip install -r requirements.txt
python scripts/build_backend.py
$env:DATABASE_URL = 'postgresql+psycopg://USER:PASSWORD@localhost:5432/resource_allocation'
python -m alembic upgrade head
python scripts/import_csv.py --data-dir data --dry-run
python scripts/import_csv.py --data-dir data
$env:RESOURCE_ALLOCATION_SECRET_KEY = '<at least 32 random characters; keep private>'
$env:RESOURCE_ALLOCATION_TIMEZONE = 'Europe/Istanbul'
python scripts/manage_accounts.py --user-id EXISTING_ADMIN_USER_ID --username campus-admin --administrator
python web/app.py
```

Create a **new empty** `resource_allocation` database and an appropriate local
role beforehand, using your PostgreSQL administration tools. Substitute your own
credentials; URL-encode special password characters. The application does not
create databases, auto-run migrations, or silently fall back to files. For Linux,
use `export DATABASE_URL='...'`; the Python commands are unchanged.

`.env.example` documents settings but is not loaded automatically. Configure
environment variables in your shell/service. Keep actual `.env` files and secrets
out of Git. Use a non-superuser application account and restrict network access;
use authenticated TLS connections for a remote database. CI's trust-authenticated
database is disposable test infrastructure, not a production configuration.

Open `http://127.0.0.1:5000` and sign in with the provisioned identity. Before
Run Allocation, an authorized administrator must individually review imported
academic requests in **Academic Eligibility**. Only eligible current revisions
enter the first run; submission/import alone reserves nothing. Existing generated
result files are **not** an operational fallback. The standalone C++ CSV CLI still works in an
isolated working directory and does not update the database.

## Accounts and appointment calendars

Provision accounts only for existing university users. Passwords are entered via
`getpass`, never command-line arguments or stored demo defaults. The utility refuses
overwrite unless `--reset-password` is explicit; resets revoke old signed sessions.
Student and Instructor roles come from the university identity, not a client-selected
role. Use `--administrator` only for trusted management accounts. Legacy technical
dashboard/raw-data/weekly views require administration; appointment records and
dated calendars are participant-scoped. Signed sessions expire after eight hours;
all POSTs, including login/logout and legacy forms, require CSRF tokens.

Generate the secret using `python -c "import secrets; print(secrets.token_hex(32))"`
and configure it privately. Set `RESOURCE_ALLOCATION_SECURE_COOKIE=1` behind HTTPS.
The local development server binds loopback and debug is disabled unless explicitly
enabled with `RESOURCE_ALLOCATION_DEBUG=1`; it is not a production server.

Migrations 0042a/0042b add the dated foundation and aggregate integrity checks.
Migration permissions must permit installing the standard `btree_gist` extension;
the runtime application account should not have migration/DDL privileges. Restore
schema-only dumps into a new database with that extension installed in public
before restoring GiST constraints. Full-database backups should include extensions.

Professors publish weekday hours with explicit validity dates and exceptions.
Students/professors manage dated personal blocks in My Schedule. Europe/Istanbul
is explicitly configured; all stored instants are aware, intervals half-open, and
ambiguous/nonexistent local times rejected. Changing server/browser timezone does
not assign dates to legacy records.

Administration Calendar Setup associates exactly one legacy busy record or resource
request with a named academic period, optionally a specific Monday planning week
and excluded dates. Blank week means recurrence only within the entered validity.
Use actual known dates; never guess an old record's semester from today's date.
Unknown mandatory calendar applicability yields an actionable configuration error.
Optional invitees with unresolved calendars are not counted known-free.

Pending appointments reserve nothing. All required professors must approve the
same revision, with C++ availability rechecked before confirmation. Time changes
reset approvals; cancellation releases mandatory commitments. Optional invitations
need no acceptance and may decline without cancelling. Calendar mutations that
invalidate confirmed reservations are refused until the appointment is cancelled
or rescheduled. Removing published hours conservatively requires first resolving
all future confirmed appointments for that professor.

Search is bounded to 32 days, publication patterns to two years per pattern, duration
to one day, and returned recommendations to the first 20 by default. Manual valid
proposals are not restricted to the 15-minute recommendation grid. These are
transport/search bounds, not inferred academic calendar rules. Known university
participants are requesters and explicit committee members; attendee counts do
not provide a student enrollment roster.

## Import safeguards

- Back up original CSVs before cutover and keep that independent backup. The
  importer only reads files and never deletes or rewrites them.
- Dry-run validates files, IDs, types, numeric/time fields and references without
  writing to PostgreSQL. Missing optional auxiliary files produce explicit warnings.
- Actual import refuses any populated application target. There is no overwrite,
  truncate or destructive-reset switch. Do not use an existing database as a test target.
- All inserts commit together or roll back together. IDs, profile metadata,
  resource/request order, recurring slots, participants and busy slots are preserved.
- Unknown columns, duplicate identities and invalid references are reported rather
  than silently discarded. Correct the source or decide its meaning before retrying.
- Generated CSVs/local result JSON are not trustworthy migration inputs: they may
  be stale. Preserve them as offline artifacts and regenerate verified results.

Schema upgrades use reviewed Alembic revisions. Before future production upgrades,
take a PostgreSQL backup (`pg_dump`) and verify a restore into a separate database.
This iteration performs no destructive migration of an existing application DB.

## Workflow and failures

Save Only commits the request, participants and history, without invoking C++.
Save and review eligibility commits the request before individual administrator
review. Allocation is a separate authorized action using only Eligible current
revisions. Engine errors, timeouts or publication failures leave inputs saved and keep the
previous successful run visible. A lost HTTP response does not undo a committed save.
Each rendered request form carries a random submission key. An exact retry with
the same key reuses the existing request ID without another save/history/revision;
different content with that key returns HTTP 409. Keys are retained with requests,
not expired automatically. Imported records and unkeyed legacy POST clients keep
their existing semantics: each unkeyed save is a new request. This is not an
authentication or CSRF token.

Submit and Run retries can run the engine again after reusing the saved request.
Runs have distinct correlation IDs; only one successful run is active. Engine
execution is not deduplicated or scheduled automatically, and a changed input
revision still requires a fresh run. There is no retry loop hidden in Flask.

Each run captures its strategy and ordered inputs in PostgreSQL. The engine runs
outside a transaction. Short `application_state` row locks coordinate input changes
and result publication. Publication verifies the captured input revision, rejects
stale runs and prevents older runs from replacing newer completed runs. All result
records and the active-run pointer commit atomically. Every response pins one
repeatable-read database view; suggestions are structured, not recovered from text.

`RESOURCE_ALLOCATION_DB_LOCK_TIMEOUT` defaults to 5 seconds. Lock contention returns
HTTP 503 with `Retry-After: 2` and no partial input writes. Engine timeout defaults
to 30 seconds (`RESOURCE_ALLOCATION_ENGINE_TIMEOUT`). Missing configuration/database
errors produce explicit failures, not CSV fallback; SQL parameters and connection
credentials are not echoed in web errors/logs. A worker crash releases DB locks.
A run interrupted outside a transaction may remain marked `running`; it never
becomes authoritative without successful publication. Administrative retention/
abandoned-run cleanup is not automated yet.

Keep all operational writes through the repository's transaction/revision protocol.
Uncoordinated manual SQL can bypass revision checks. Room allocation rebuilds a
complete weekly batch, separately from the dated appointment reservation workflow.
Shared-room exams retain their existing capacity-sharing policy, so a
blanket SQL room-overlap prohibition would be incorrect.

## Integrity upgrades and retention

Migrate to head before starting the current application. Revision `0041d` checks
old subtype data and installs deferred SQL constraints: every request has slots,
non-recurring requests have one slot, only exams have required exam details, and
only committee requests have participant mappings. Empty committees remain engine
inputs that may be rejected. Replacing slots/subtypes in one transaction is safe;
concurrent child edits serialize on the parent request. A malformed existing
subtype aborts the upgrade without deleting records. Back up and explicitly review
repairs; never silently remove a request to make a migration pass.

`0041e` adds nullable unique form retry keys and fingerprints; old/imported records
remain unchanged. Organizational forests are validated before initialization and
snapshot construction. A corrupt/manual cycle fails clearly before C++ execution.
The current application has no organizational editor; SQL bypassing the repository
is not a supported application write interface or revision protocol.

All runs, decisions and history are retained by default. This deliberately avoids
deleting audit evidence or an active publication without an approved retention
policy. An interrupted worker may leave a `running` record, but a new run is safe;
never classify it as failed solely because a timer expired. Use read-only inspection:

```sql
SELECT status, count(*), min(created_at), max(created_at)
FROM allocation_run GROUP BY status;
SELECT active_run_id, input_revision FROM application_state WHERE id = 1;
SELECT count(*), coalesce(sum(pg_column_size(snapshot)), 0) AS snapshot_bytes
FROM allocation_run;
```

Automatic pruning, abandoned-run reconciliation and engine-job deduplication are
administrative lifecycle work requiring a retention/retry policy, not missing
storage for current features. They are not enabled in this iteration. Monitor
growth, preserve backups, and obtain approval before any destructive cleanup.

## Fictional demonstration database

For a one-command Windows setup including login accounts and explicitly dated
appointment availability, use `powershell -NoProfile -ExecutionPolicy Bypass -File
scripts/run_demo.ps1`. See the [demo walkthrough](demo-walkthrough.md). This launcher
owns one local PostgreSQL cluster under Git-ignored
`build/local-demos/university-demo/`. Its saved settings select the single
application database (`resource_allocation` for new setups), shared by academic
allocations, appointments, student room requests and equipment borrowing. It does
not reset existing data or connect to an unrelated database from your normal
shell. The current local walkthrough uses this database directly; no second
operational demo database is needed. Disposable test and recovery databases remain
isolated and must be removed when their verification finishes.

Create a **new empty development database**, configure `DATABASE_URL`, and migrate
to head. Then seed directly into PostgreSQL, not into the regression CSV fixtures:

```powershell
python scripts/seed_demo_database.py --seed 41 --dry-run
python scripts/seed_demo_database.py --seed 41
python web/app.py
```

Default data: 106 users across all five roles, 20 classrooms/laboratories/meeting
rooms, six faculty/department units, 120 requests covering all four types, and
12 professor busy slots. Committee participants, room/participant conflicts,
features, capacities, recurring teaching and compatible multi-room exams are
included. Names/IDs are fictional; email addresses use `example.invalid`.
Only the real C++ engine generates decisions/allocations/suggestions.

`--size large` uses 1,060 users, 200 resources, 1,200 requests and 120 busy slots.
`--seed` makes input generation reproducible; allocation remains strategy-dependent.
An empty seed creates requests awaiting eligibility review. `--run-allocation`
requires already reviewed inputs and reports an error when none is eligible.
For new fictional local-demo profiles only, `seed --review-academics` explicitly
performs individual synthetic administrator reviews before invoking C++.
If the engine fails afterward, the seed remains saved and pending, with no partial
results published. Inspect Users, Spaces, Requests, Allocation Summary and Schedules.

The tool refuses **every populated target** and has no reset/force switch. To
start another demo, create another empty development database. No reset is
automated: any later reset of existing development data needs separate explicit
approval and a verified backup; production data must never be reset by this tool.

## Backup and recovery

Use PostgreSQL client tools matching the server major version. Store backups
outside the repository with restricted permissions; they may contain personal
information in a real installation. Keep passwords in environment/service secrets
or a protected PostgreSQL password file, not command arguments or committed URLs.

```powershell
# PGHOST/PGPORT/PGUSER and protected authentication settings identify the server.
pg_dump --format=custom --file=resource-allocation.dump --dbname=resource_allocation
createdb resource_allocation_restore_check
pg_restore --exit-on-error --no-owner --no-privileges --dbname=resource_allocation_restore_check resource-allocation.dump
```

The destination must be **new and empty**. Do not use `--clean`, overwrite a live
database or delete the original while verifying recovery. A real operational
restore also requires provisioned roles/privileges and reviewed configuration;
`--no-owner --no-privileges` above is for an isolated verification destination.
Point a separate application instance to the restored database, compare entity
counts, active-run decisions/allocations/suggestions and next generated request ID,
then verify dashboard/schedules. Restore the schema's Alembic version with the
dump and run normal upgrades only when reviewed. Backup creation alone is not
evidence that recovery works.

The automated recovery test uses `pg_dump`/`pg_restore`, creates a unique
`ras_restore_<uuid>` database and verifies exact published results, identity
continuation and a new Flask process. It retains that isolated database rather
than deleting any existing database. Local test schema cleanup never affects it.

## CSV Compatibility

| Category | Current treatment |
|---|---|
| Standalone C++ CSV CLI | `src/data/` readers/writers and no-argument CLI preserved. |
| Optional import/export | Validated `scripts/import_csv.py`, offline snapshot parsing and standalone CLI exports preserved. |
| Regression fixtures | Original `data/` and `tests/fixtures/` files preserved untouched. |
| Historical documentation | Previous iteration reports preserved; active guides describe PostgreSQL. |

`BackendResultAdapter` is file-free presentation code; `DatabaseResultAdapter`
pins one coherent repository view and exposes `get_table("requests")`, not a CSV
reader. `engine_result_projection.py` shares input/result display projections and
`result_table_schema.py` defines their columns. Old Raw Data URL selectors remain
aliases for database views, not filesystem paths. `CsvInputs` and its DTO conversion
are confined to the explicit importer. Request validation is shared independently
of import machinery. Suggestions are presented only from structured engine data.
Normal workflows, cold restart and database failures are tested with
CSV/config/lock/local-result IO forbidden.

## Tests and CI

Create a separate disposable test database and set:

```powershell
$env:TEST_DATABASE_URL = 'postgresql+psycopg://USER:PASSWORD@localhost:5432/resource_allocation_test'
python -m unittest discover -s tests -p 'test_*.py' -v
powershell -ExecutionPolicy Bypass -File tests/run_tests.ps1
```

Database tests create unique owned `ras_test_<uuid>` schemas, migrate them, and
clean up only those schemas. They never reset the configured database's public
schema or use SQLite as a PostgreSQL substitute. The test role needs schema
creation rights **only in that disposable database**. Without `TEST_DATABASE_URL`,
database tests explicitly skip; that is not full migration verification.

Real recovery additionally needs `CREATEDB` on the **isolated test server** and
matching client tools. Set `POSTGRES_TEST_TOOLS_DIR` to their directory locally.
CI runs matching clients through its PostgreSQL service container using the
step-scoped `POSTGRES_TEST_TOOLS_CONTAINER`. Without tools, recovery explicitly
skips; that is incomplete recovery verification. Do not grant the production web
role these test/admin permissions.

The Linux GitHub Actions job provisions PostgreSQL 17.11, installs pinned direct
dependencies, builds the authoritative engine, and runs the C++ and Python suites.
Windows verification uses real PostgreSQL too. Linux-specific permission checks
cannot be claimed verified by a Windows local run. The implementation branch is
published only when authorized; inspect the draft PR's actual Actions results
before merge rather than treating local lint as remote verification.

## Student room configuration

Apply Alembic head before using UC-STU-02 and the notification inbox. These additive migrations do
not infer resource owners or academic dates. As a trusted university administrator,
open **Room Policies**: designate the faculty's active administrative approver,
set each known room's owning faculty/categories and optional user whitelist, and
publish dated closures where needed. An unconfigured room is intentionally not
student-bookable. A missing/disabled approver prevents selection/approval.

`RESOURCE_ALLOCATION_ROOM_STRATEGY=best_fit` is the default student single-room
selection; `greedy` is also supported. This is independent of the five existing
academic allocation strategies. The engine is called with `--rooms-json`, never
shared CSV/config. See [room architecture](architecture/student-room-design.md).

Pending requests reserve nothing. Faculty approval rechecks the exact room and
current revision, then commits the room and organizing student's commitments
together. A stale selection needs a new revision. Cancellation releases time but
retains history. Optional professor RSVP is not an exclusive personal reservation.
Existing academic allocations still require explicit calendar bindings before
their applicability can be treated as known. Later academic runs cannot overwrite
confirmed student bookings or closures. Do not bypass these application services
with ad-hoc SQL updates to schedules/policies.

The fictional [demo walkthrough](demo-walkthrough.md#student-room-request-demonstration)
uses the same primary local profile as appointments and equipment, an explicit
fictional academic period, and real engine results.
Existing profiles are not automatically assigned invented room owners. Their
stored data and credentials are preserved on restart.

## Scope boundaries

The shared notification bell uses transactional appointment/room history and
per-user PostgreSQL read state. Migration `0043c` preserves existing data and
backfills relevant history. Restart the application after upgrading; the local
demo launcher performs `alembic upgrade head` automatically. Photo uploads and
availability-watch alerts are not implemented; the header uses an initials avatar.

Iteration 42 includes authentication and dated appointment approvals/invitations;
it does not deploy the application publicly or infer dates for undated records.
Do not expose the Flask development server publicly. Weekly room schedules remain
weekday/minute intervals, while appointment calendars use explicit dates/timezones.
PostgreSQL persists both workflows; CSV remains an offline compatibility/import tool.

## Equipment borrowing

Upgrade to Alembic head before serving equipment pages. The nine additive
inventory/loan tables bring the application total to 47. Existing room/appointment
data is preserved; `notification` additionally references equipment events.
See the [equipment guide](equipment-borrowing-guide.md) for authorized custodian
assignment, inventory registration, policy configuration and fictional seeding.
New local-demo profiles include equipment; existing profiles are never reseeded.
The explicit `scripts/seed_equipment_demo.py` utility refuses existing equipment
configuration and requires acknowledgement of a development database.

Backups/restores must include the entire application schema, not only inventory
tables: requests, physical loan records, lifecycle history and notification receipts
are one consistent dataset. The existing pg_dump/pg_restore procedure remains
applicable. Never repair an overdue loan by deleting reservations or recording an
unverified return. A busy faculty/engine error rolls back the current equipment
operation; it does not publish a partial reservation.

## Unified calendar

Run `python -m alembic upgrade head` before serving the unified calendar (`0045a`).
The additive migration preserves all existing requests and adds private-by-default
academic publication metadata; there are still 47 application tables. Back up
existing databases before upgrades using the procedure above.

All roles use **Calendar**. Month/week/day navigation and filters read live records;
refresh after changes in another window. Personal blocks remain in **My Schedule**.
Administrators may publish academic titles, times, locations and optional instructor
labels using **Academic Publication**, after explicitly binding the relevant period
in **Calendar Setup**. Do not publish a private title or guess legacy academic dates.
Committees cannot be published. Published schedules do not imply enrollment, and
instructor labels do not create new scheduling commitments.

No calendar-specific seed, result file or background synchronization task is needed.
Equipment reminders depend on actual loan/reservation records; a due date is not
a verified return. Cancellation and rescheduling remain in the original workflows.

## Resource waiting lists

Back up first, then run `python -m alembic upgrade head` before enabling the
processor. Revision `0051l` adds offers, holds and reminder delivery keys while
retaining historical assignments and notification records.

An administrator must open **Administration -> Waiting-list Policy** and explicitly
set positive minimum advance-notice minutes. No university default is assumed.
Students may join and staff may review while notice is unset. Offer issuance
starts once a minimum is configured. Larger recorded minima still apply.

Students join from an unavailable eligible room/equipment form after reading and
accepting policy `waiting-lists-v1`. **Waiting Lists** displays their own queue;
responsible faculty staff use the same page for scoped pre-approval/rejection.
Release/return and relevant configuration actions trigger rechecks after commit.
Equipment must be physically returned; a due date alone releases nothing.

Run the following from the checkout using the same university timezone, PostgreSQL
configuration and verified native backend as the app:

```powershell
python scripts/process_waiting_lists.py
python scripts/process_waiting_lists.py --kind equipment
```

Invoke the same command through an operating-system or future production
scheduler every minute, using the application's `DATABASE_URL` and backend
configuration. A PostgreSQL advisory lease makes concurrent invocations skip
the same pass. Each faculty queue and reminder pass has its own transaction.
Completed passes survive interruption. A failed expiry skips matching for its own
resource kind and faculty. Other scopes can continue within the shared budget.
The invocation reports failed scopes for retry. The next pass retries unfinished
work and sends the current reminder phase. `--budget-seconds` sets the processing
budget (default 45). On a persistent budget failure, increase the budget or
schedule separate `--kind` and `--faculty-id` scopes. Omitting the faculty scope
includes appointment, room and enabled CDMCS commitment reminders.

For the owned fictional CDMCS profile, enable the scheduler on the serving
launcher. It starts one worker after ownership, schema and executable
verification. The worker runs immediately, waits the configured interval
between passes, and retries failures while the web server continues to serve.
It uses the same runtime database checks and PostgreSQL lease as the standalone
processor. Its transaction budget applies only to its own work. On shutdown the
launcher signals the worker and joins it before closing the database. An
in-flight PostgreSQL or native call may need to finish or time out first.

```powershell
python scripts/run_cdmcs_faculty.py --profile <a3-profile> --postgres-bin <postgres-bin> serve --enable-cdmcs --engine <cdmcs-exe> --engine-sha256 <approved-digest> --backend <allocation-exe> --schedule-every-seconds 60
```

Omit `--schedule-every-seconds` to serve without the local worker. A separate
one-shot maintenance pass can use the launcher-owned profile while it is
offline. The profile lock rejects a second launcher while the app is serving.

```powershell
python scripts/process_waiting_lists.py --profile <a3-profile> --postgres-bin <postgres-bin> --engine <cdmcs-exe> --engine-sha256 <approved-digest> --backend <allocation-exe>
```

An explicit `--backend` selects the verified allocation executable for
scheduled matching. The CDMCS executable retains its separate pinned digest.

Configure `RESOURCE_ALLOCATION_OFFER_MINUTES` (default 30) and
`RESOURCE_ALLOCATION_REMINDER_{PICKUP,RETURN,FINAL,OVERDUE,COMMITMENT}_MINUTES`
(defaults 1440, 1440, 60, 1440 and 60). Both the app and processor must share the
offer setting. The reminder ledger and Inbox event commit together. Keys are
scoped to the commitment revision or actual equipment occurrence, timestamp and
phase. Cancellation, extension and physical return take effect on the next scan;
previously delivered updates remain in Inbox history. The overdue phase repeats
while at least one unit of the occurrence remains physically outstanding.
Recurring room reminders follow reserved occurrences, including in a series
with dates still awaiting approval.

See [queue architecture, notice, privacy and limitations](architecture/waiting-lists-design.md)
and [current requirements](srs/UC-STU-05-requirements.md). Live verification uses
isolated PostgreSQL schemas, never the operational demonstration database.

## Recurring room and equipment reservations

Back up the configured database, then run `python -m alembic upgrade head`
(revision `0049b`) and `python scripts/build_backend.py` before serving recurring
forms. The migration is additive except for extending the two room commitment
primary keys with their existing start_at values; existing data is retained.
Never reset an application database to enable this feature. A downgrade refuses
to discard an existing recurring series.

In **Find a room** or **Find equipment**, choose **Weekly recurring periods**,
an explicitly configured academic semester, approval mode (all dates required or
partial approval allowed), first/last start dates, weekdays, local start time and duration. For
equipment the pickup/return fields define each occurrence's elapsed duration;
ordinary multi-day borrowing remains a single continuous loan. Review the full
dated preview before submission. Faculty/custodian details show every occurrence
before any decision. All-required mode confirms all feasible dates atomically or
none. Partial mode lets staff explicitly select dates; unselected, unavailable,
rejected and cancelled dates remain visible without reservations. Quantities and
mandatory requirements are never reduced silently.

Room approval reserves one consistent room across all active dates. Equipment
approval reserves exact units for each pickup; staff must choose the individual
occurrence for handover and inspect each actual return. A late return never frees
an asset automatically, even if a later pickup is reserved. Extensions require
an explicit collected occurrence and may not overlap future reservations.

Cancel one future date from its row or cancel all remaining future dates from the
series. Past room uses and physical loans remain historical; active borrowed units
still require physical return. Material changes require a fresh proposal/approval,
not editing historical dates. Calendars link to individual dated occurrences;
equipment dates remain reminders, not participant-busy intervals.

Current single-period waiting-list policies do not authorize series enrollment.
Unavailable series show per-date conflicts and require a revised complete proposal;
they are never split into independent queues. Existing eligible queues are
processed with their normal coordinator before an equal/lower-priority series is
approved. Existing confirmed reservations never move. Under **Administration >
Waiting-list Policy**, configure explicit semesters, per-student/service weekly
minutes (60 = one hour), active-series caps and additional priority levels. Blank
caps mean no configured quota. All dates, including equipment returns, must fit
one designated semester. Existing academic periods are not automatically semesters.
Completed use counts toward its original calendar week; an overdue physical loan
still counts as active. Custodian-approved recurring extensions recheck semester
and quota limits as well as the existing inventory conflict rules.
An existing period can be designated using its exact configured name/dates.

Responsible faculty staff/custodians can override a future request's priority only
to a permitted level and with a mandatory reason. The immutable database audit
records the actor, timestamp and original/selected priorities. Equal-priority
eligible queues remain FCFS. Pending series do not reserve resources, even after
a priority change; already issued confirmations are never recalled.

Previously created series without a semester stay intact but cannot be approved
until administration uses the explicit series-binding form on the policy page.
Binding validates every original date and never rewrites the calendar. Backups
remain required before migrations; no reset or automatic semester inference occurs.

## Private preference revisions (0050a)

This additive migration creates an empty personal-preference history table; it
does not backfill preferences, weights, availability or bookings. Run migrations
only through the established reviewed process. D3-B verification uses a separately
owned synthetic PostgreSQL database, never operational data.

Preference history belongs to the university identity, survives login deletion and
is not exposed through existing raw-data/admin pages. Downgrade refuses populated
history. End-user deactivation is not erasure. No retention period or application
erasure endpoint exists; the institution must approve the privileged audited DBA
process and non-owner application credentials before adopting erasure operations.
See [architecture and account-lifecycle limitations](architecture/personal-preferences-design.md).
