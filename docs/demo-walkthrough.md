# Run and explore the fictional university demo

The Windows launcher creates an owned, loopback-only PostgreSQL profile with
fictional university records. It starts the actual Flask application and C++
integration; it does not replace workflows with mock responses.

## Prerequisites and startup

Install Python 3.12/3.13, PostgreSQL 17 tools and a C++17 `g++` compiler. From the
repository root in PowerShell:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\run_demo.ps1
```

The launcher installs pinned Python dependencies into its profile environment,
prepares its private PostgreSQL server, upgrades that designated demo database,
verifies the authoritative engine and seeds fictional inputs once. Open
`http://127.0.0.1:5000` and keep the terminal open.

If tools are outside the discovered locations, supply `-PythonPath`, `-CompilerPath`
or `-PostgresBin` (the PostgreSQL `bin` directory). The launcher does not install
system tools, modify Windows services or reset an unrelated database. Internet is
needed for missing Python packages.

The launcher builds a missing or stale engine before preparing the database.
On subsequent launches it verifies the executable and source fingerprints and
reuses a matching build. Supply `-CompilerPath` if `g++` is outside PATH.

## Persistent profiles and accounts

The default profile is `build/local-demos/university-demo/`. Its private
`settings.json` selects the connection, generated demo password and explicit
academic period. New profiles default to PostgreSQL port **55443** and fictional
dates **7–31 January 2030**. An existing profile keeps its saved settings, which
may differ. Use the launcher's printed summary rather than a machine-specific port.

The launcher prints generated student, professor and administrator sign-ins.
Choose the displayed users for the walkthrough below; use the generated password
from that profile. Never upload private settings or reuse demo credentials in a
real installation. Normal account provisioning is documented in
[database operations](database-operations.md#accounts-and-appointment-calendars).

All services in a profile share one application database. Rerunning the same
command preserves users, passwords, appointments, requests, notifications and
manual decisions. Conflicting explicit settings are rejected rather than applied
as a reset. Do not delete a profile to repair an error or treat an existing
database as disposable.

To work as two users at once, use separate browser profiles or one normal window
and one InPrivate/incognito window. Two ordinary tabs in the same profile share
the login cookie.

## Appointment walkthrough

Use a future date inside the profile's printed academic period and the selected
professor's published hours. If the saved fictional period is in the past, review
its development calendar explicitly rather than assuming the launcher resets it.

1. Sign in as a printed student. Home links to **Appointments** and the existing
   service hubs; an empty schedule is a valid initial state.
2. Start a new appointment. Select the configured faculty and one printed professor.
   Select more required professors for unanimous approval, and optionally invite
   another printed student through the separate student chooser.
3. Enter purpose/duration and a date. Choose an available-time recommendation or
   a manual proposal. Both are checked against published hours and commitments.
4. Submit for professor approval. **Pending Approval** reserves no time.
5. In the professor's separate browser, open the appointment notification or the
   pending Appointments list and approve the current revision.
6. If multiple professors are required, each must approve independently. After the
   last approval, the appointment becomes **Confirmed**.
7. Open Calendar or My Schedule in both accounts at that date. The confirmed
   mandatory commitments are recorded for the organizer and required professors.
8. An optional student may decline without cancelling the meeting. As organizer,
   reschedule to invalidate earlier approvals, or cancel to release commitments.

Professors publish weekly patterns, validity dates and exclusions through **Office
Hours**. Personal blocks use **My Schedule**. Existing confirmed commitments
remain protected; absent professor hours are not treated as free availability.

## Rooms and equipment

### Student room-request demonstration

From Student Home, open Rooms, describe the activity, capacity/facilities and date,
then review real recommendations and busy/free availability. Submit the selected
room for faculty approval. The detail identifies the responsible approver; use
that printed staff/administrative account to approve or reject. Other accounts
cannot substitute for the assigned approver. Pending requests reserve nothing.

An approved room request appears as confirmed on the authorized calendar. Optional
professor invitations grant attendance choice, not faculty approval authority.
Configured semesters and existing policy govern recurring requests and occurrence
actions. Existing profiles are never silently reassigned room ownership.

### Equipment borrowing

For borrowing, use the [equipment walkthrough](equipment-borrowing-guide.md).
Approval, physical collection and verified return are separate. A due time never
means an asset has physically returned; only authorized custodians perform handover
and inspection. Eligible waiting-list and private feedback links appear in their
existing resource workflows.

### Optional service examples

To add the existing labeled appointment/room/equipment examples to an owned
fictional profile:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\run_demo.ps1 -ServiceExamples
```

The real services perform these decisions; the printed summary shows detail URLs,
statuses and assigned deciding accounts. Rerunning reports existing examples and
preserves manual decisions. If a date/resource is unavailable, inspect the error;
the tool does not relax calendars or policies to force success. Do not use this
seed against operational data.

## ITU BBF local demonstration

This separate profile uses a reviewed public personnel roster and OBS meeting
times with 120 fictional students. Local UTF-8 inputs live in
`data/itu_demo/roster.json` and `data/itu_demo/schedule.json`. They stay outside
Git. Seed 42 and the official class dates are fixed for this profile.

From a checkout containing the inputs, start the owned ITU database and Flask
application using Windows PowerShell:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\run_demo.ps1 -Dataset itu -Profile itu-bbf-fall-2026 -WebPort 5001
```

The default ITU PostgreSQL port is 55546 and the database is `ras_itu_demo`.
Use a different unused port for a different profile, and specify tool paths
with `-PythonPath`, `-CompilerPath` or `-PostgresBin` when required.
The saved dataset type prevents a profile from switching to a different seed.
The data files are needed for initial setup. Keep an independently verified
backup before retiring any previous demo.

Retrieve a single password locally from the Windows-user-restricted profile
directory. The launcher prints usernames and never prints ITU passwords.

```powershell
$credentials = Get-Content -LiteralPath .\build\local-demos\itu-bbf-fall-2026\credentials.json -Raw -Encoding UTF8 | ConvertFrom-Json
$credentials.student001
Remove-Variable credentials
```

Use `$credentials.admin` for the synthetic administrator or a quoted property
such as `$credentials.'demo.feza.buzluca'` for a listed demo username. Staff are
directory identities in this prototype. The supplied public titles confer no
application approval rights. Visiting academics, affiliation-only coordinators
and provisional entries stay directory-only.

The separate profile manifest preserves provenance, source discrepancies,
department and title, application account eligibility, and generated student
cohorts and enrolments. OBS section schedules represent a partial demonstration
timetable until the full course archive is installed. Office hours and
equipment are simulated. Academic requests, allocations and operational
workflows start empty. Build any optional examples through the existing service
screens so their approvals remain visible.

### Fall course archive

Place the supplied `itu_course_seed_2026_2027_fall.json` in
`data/itu_demo/`. The file is local and Git-ignored. A new ITU profile
installs it during setup. Once an existing profile has applied Alembic head,
stop its Flask process, leave its PostgreSQL server running, and import the
archive with the following command.

```powershell
$profile = '.\build\local-demos\itu-bbf-fall-2026'
& "$profile\venv\Scripts\python.exe" .\scripts\setup_local_demo.py --state-dir $profile install-itu-courses
```

The transaction adds the course catalogue, CRNs, teaching assignments and
simulated student enrollments. It replaces generated teaching and enrollment
projections for this semester. It refuses changes that conflict with confirmed
appointments, reservations, or the active academic publication. Repeating the
import with the same files leaves the database unchanged. An altered archive
requires a separately reviewed replacement.

The supplied archive retains its 133 sections and 116 weekly meetings. Optional
`course_room_schedule.json` adds official OBS sections with different CRNs
occupying BBB rooms in the same term. The older `room_schedule.json` can supply
room occupancy if the enriched file is absent. The supplied archive takes
precedence. The private `course-import-report.json` lists unmatched names,
archive/OBS differences, and quota/capacity discrepancies.

Use **My Courses** from the student or professor home, or open **Course
Catalogue** from University Calendar. Classroom timetable links show known
availability for authorized users. The printed end minute is preserved. For
feasibility, a printed `09:30–12:29` means the half-open interval
`[09:30, 12:30)`. Sessions without known rooms still block the relevant
person's time. MDB locations remain outside the reservable BBB inventory. The
academic weekly engine uses its original wire contract and a transactional
publication check rejects teaching conflicts.

Choose **Download this week (.ics)** in My Courses to import the selected
week's dated classes into a calendar app. The file includes your class times,
course codes, CRNs, and known locations available to your account. It is a
snapshot of the selected week.

### BBB room inventory and published occupancy

Fresh ITU profiles load [the BBB catalog](../data/itu_demo/resources.json).
`resource-manifest.json` in the private demo profile records the catalog,
verification notes, and the published meetings linked to each room. The catalog
uses one seating capacity per space. All capacities and facility tags are
demonstration values. Projectors, whiteboards and computers map to the existing
booking filters. Other facilities and the published research-lab areas are
directory metadata.

The eight standard classrooms, conference hall, and three meeting rooms use the
existing faculty room approval workflow. Z-16, Z-18, 103, Yeni Lab, and the four
historical teaching labs remain provisional and unavailable. The 16 named
research labs have restricted policies, an empty allowlist, and availability
off for both booking paths. Bringing a lab into use requires an explicit
availability decision and appropriate access configuration. The weekly
academic allocator has no per-user room allowlist.

The local optional `data/itu_demo/room_schedule.json` adds BBB meetings from OBS
without changing instructor or student schedules. If it is absent, occupancy is
limited to the original published sections in `schedule.json`. Matched meetings
become dated room holds during the published teaching period, with recess dates
excluded. Room codes outside the catalog or missing in OBS remain in the local
manifest. The student room engine sees the holds when recommending and validating
bookings. After the course archive is installed, the normalized sessions replace
these initial holds. The weekly academic engine can still propose a conflicting
room. The publication guard rejects that result before it can reserve the room
or replace an active publication.

To update an already initialized ITU profile, back up its owned PostgreSQL
database and run the following while PostgreSQL is running. The update
replaces the exact, unused 12-room legacy seed in one transaction. A changed
inventory, changed room policies, or related requests or history cause it to
stop with the existing data intact. Repeating the command preserves the installed
catalog and any subsequent room administration.

```powershell
$profile = '.\build\local-demos\itu-bbf-fall-2026'
& "$profile\venv\Scripts\python.exe" .\scripts\setup_local_demo.py --state-dir $profile update-itu-resources
```

[Official academic calendar](https://www.takvim.sis.itu.edu.tr/AkademikTakvim/TR/akademik-takvim/AkademikTakvimTablo.php) · [ITU OBS course schedules](https://obs.itu.edu.tr/public/DersProgram)

## Persistent fictional faculty meetings

The dedicated faculty launcher opens the regular Campus Space workspaces and
adds **Group meetings** for fictional Student, Instructor, Research Assistant,
Staff, and Administrator accounts. It uses its own local PostgreSQL cluster
and leaves the existing ITU demo separate. The disposable research rehearsal
has its own launcher.

Run in the checkout that owns the fictional profile. Use the application
Python environment, PostgreSQL 17 tools, the verified regular scheduler
and the pinned native CDMCS executable. The working profile must be complete,
match the pinned academic and executable inputs, and be at the current Alembic head.
The verified local environment used Python 3.12.14 and PostgreSQL 17.11.
Replace the example tool paths with the local verified paths.

```powershell
$py = 'C:\path\to\venv\Scripts\python.exe'
$profile = 'p5-evaluation'
$pg = 'C:\path\to\pgsql\bin'
$native = 'C:\path\to\cdmcs_i1.exe'
$backend = 'build/backend/allocation_system.exe'
$nativeSha = '3cccc1c373393c8fc4acf0f36d9e80edc787a613b27cf8143bd7a0884be55b5f'
$env:PYTHONTZPATH = ''
& $py -B -u scripts/run_cdmcs_faculty.py --profile $profile --postgres-bin $pg serve --enable-cdmcs --port 55547 --backend $backend --engine $native --engine-sha256 $nativeSha
```

The command shape was exercised in prior persistent acceptance. The
read-only CLI help was checked in P8. For an interactive walkthrough that
creates meetings, choose a dedicated presentation profile. Preserve the
reviewed evaluation profiles. To provision a new profile, set a fresh name
and use the approved directory containing the roster, schedule, resources,
Fall 2026 course archive and both room schedules. Initialization checks
all six hashes and creates independent fictional identities and sign-ins.

```powershell
$profile = 'faculty-presentation'
$inputs = 'C:\path\to\approved\data\itu_demo'
& $py -B -u scripts/run_cdmcs_faculty.py --profile $profile --postgres-bin $pg initialize --academic-inputs $inputs --engine $native --engine-sha256 $nativeSha
& $py -B -u scripts/run_cdmcs_faculty.py --profile $profile --postgres-bin $pg serve --enable-cdmcs --port 55547 --backend $backend --engine $native --engine-sha256 $nativeSha
```

1. Open `http://127.0.0.1:55547`. Privately locate the role and fictional sign-in in `faculty-profile.json` and `fictional-logins.json` under `build/cdmcs-faculty-profiles/<profile>`. Keep credentials out of slides and screen sharing. Use separate browser contexts for each organizer, required participant and faculty reviewer.

The Student workspace opens the unified scheduler from **Schedule a meeting**. With CDMCS enabled, old appointment creation links redirect to that scheduler. Existing appointment requests and invitations remain available from **Meetings**. The standard demo launcher uses its own profile and retains the appointment form.
2. Open **Group meetings → Find meeting times** from the role workspace or **Appointments**. Select a required guest. Add co-hosts and more required guests to show the four shapes. Optional invitees respond separately. Pick a duration and future dates within the term. Choose a direct option and submit it with a clearly fictional purpose.
3. Open the pending invitation in each required participant's **Inbox** and approve the current revision. Check that the meeting becomes confirmed in **Calendar** and **Group meetings**.
4. For relocation, enable consideration in each affected person's own scheduling settings. Confirm an online meeting marked flexible. As a required attendee, search for a new online meeting whose required group includes the entire old required group. Choose a range that contains the confirmed target and alternative openings. Select a proposal explicitly labeled as a possible move.
5. Demonstrate refusal by having an affected participant choose **Refuse relocation**. Confirm the old meeting still occupies its original time and the new proposal is declined.
6. Search again and submit another conditional proposal. Record each required new-meeting approval and each separate move consent, including explicit consent from the organizer when affected. Before the last consent, check that the original time is still reserved. After the final consent, verify the old meeting moved and the new one is confirmed.
7. Use **Find a room** for a physical meeting. Submit the room/time pair to its designated faculty reviewer, then approve it from that reviewer's own workspace. As organizer, open the approved room's **Use this room for the group meeting** link. Submit and collect the required meeting approvals.
8. Open the confirmed meeting's **Rescheduling and replacement approvals**. Request a replacement room and have the designated reviewer approve it. Resume the original meeting from the approved room details, then collect the required replacement votes. Verify that the old arrangement remains active until the final vote and that the superseded room is released when the replacement applies.
9. Check Calendar entries, private Inbox updates and the persisted revision or reschedule history. Use Ctrl+C in the launch terminal for orderly shutdown of the app and its owned PostgreSQL process. Use the same serve command to verify history after restart and reauthenticate if needed.

While the server is stopped, create a named custom-format backup.

```powershell
python scripts/run_cdmcs_faculty.py --profile $profile --postgres-bin $pg backup --name before-review
```

Restore backups only into newly provisioned isolated infrastructure for
verification. The launcher binds the live profile to its original cluster,
so a restored copy has a different ownership identity.

The academic calendar uses 28 September through 31 December 2026 in
Europe/Istanbul, including the published recess. The launcher keeps the
course, classroom, and enrollment timetable on those dates. Search for future
dates within the term, up to three consecutive dates per search. The last
day is December 31, 2026, Istanbul time. After that, the pinned profile
supports historical review. It has no future term dates for new bookings.
For a later graduation demonstration, use the archived screenshots or
recorded workflows. A later live scenario would need a separately approved
fictional future-dated fixture and owned profile, or verified inputs for a
real later publication. Keep the official Fall 2026 dates and reviewed
profiles intact. This package adds no future-term provisioning path.

The demonstration publishes weekday meeting availability from 09:00 to 17:00.
Teaching, enrollment, existing appointments, room occupancy, and private
blocks still constrain feasibility. Initial soft preferences use weekday
10:00–16:00 or 11:00–16:00 windows, depending on fictional account number,
and a 15-minute desired break. The settings page identifies the initialized
revision. Each person may edit their own settings. Relocation starts disabled
and requires explicit opt-in plus affected participants' consent for each move.
These hours and preferences are synthetic demonstration inputs.

This profile is for loopback use. Deployment work still includes active
native child cleanup after abrupt Linux worker termination, Linux resource and
admission verification, database lease connection-loss behavior, managed
PostgreSQL compatibility, production WSGI/HTTPS and secrets management.

## Research Assistant workspace

A freshly seeded fictional profile prints an `assistant1` sign-in. Open
**Research Tasks** and use **All**, **Personal** or **Assigned** to select
a source, then filter by status. You can add, edit, complete and reopen your
private tasks. Professor-assigned tasks use **Mark In Progress** and **Mark
Completed** and retain their revision history. Deadlines also appear on Home.

Use **Availability** to review commitments by week and manage Personal Blocks.
General Availability and Scheduling Preferences are available when CDMCS is
enabled. Home summarizes actions, upcoming commitments and Inbox updates.
Open **My Activity** to browse your task, meeting, academic and resource history.

A profile already seeded by an older version keeps its accounts. For an
existing university identity with the primary `TeachingAssistant` role and the
trusted assistant type `Research Assistant` or `Research and teaching`, use
[account provisioning](database-operations.md#accounts-and-appointment-calendars)
to set up a sign-in if needed.

## Inbox and calendar downloads

Use **Service** and **Read status** in the full Inbox to find updates. **Older
updates** keeps the selection while browsing. **Mark matching as read** clears
unread updates matching that selection, including earlier pages.

On a confirmed appointment, the student organizer and required professors can
choose **Download calendar file (.ics)**. Import it into your calendar
application. The file includes the time and a generic title. If the appointment
is moved or cancelled, update your imported entry separately.

## Academic requests, eligibility and allocation

As a professor, open Academic Requests and submit an Exam, OneTime, Recurring or
CommitteeMeeting declaration. These use existing weekly resource contracts;
course/faculty descriptions do not verify affiliations. Submission starts
**Pending Eligibility Review**, without allocation or reservation.

As an administrator, open **Academic Eligibility** and review each relevant request
with a recorded reason. Default seeding/import does not approve academic inputs.
Only eligible current revisions can enter **Run Allocation**. Relevant unreviewed
legacy requests block replacement; rejection preserves current published
reservations until an authorized replacement. Eligibility review itself does not
reserve a room. The administrative request-save shortcut leads to review first.

For an exam requested by a professor who already has a confirmed meeting, use
**Calendar Setup** to bind the exam to its actual week before running allocation.
An undated exam can block the new run because the application must protect that
meeting. After a successful run, use **Academic Publication** to set calendar
visibility and, where appropriate, select the responsible instructor.

After allocation, professors can inspect their own outcomes and actual resources.
Eligible and allocated are different states. Active published inputs remain
read-only. A material unpublished revision requires another review. The
professorâ€™s Inbox links to each recorded eligibility decision and its reason.
Allocation notifications, cancellation and versioned replacements are deferred.

The unified Calendar offers month/week/day navigation and category/status filters.
Weekly academic inputs need explicit **Calendar Setup** applicability; authorized
**Academic Publication** controls visibility. No dates, student enrollment or
professor teaching responsibility are inferred from declarations. Equipment entries
are reminders rather than personal busy time.

## Restart and configuration

`Ctrl+C` stops Flask; the owned PostgreSQL server can remain running locally.
Rerun the same launcher to resume. Restart after Python changes; refreshing a
non-debug server does not reload modules. `-SetupOnly` prepares without serving,
and `-WebPort 5001` selects a different web port.

For a deliberately new fictional profile, `-Profile NAME`, `-PostgresPort PORT`,
`-AcademicStart YYYY-MM-DD` and `-AcademicEnd YYYY-MM-DD` select its initial settings.
These are new-profile options, not a migration/reset procedure for saved users.
The launcher checks the engine on every start. Use [database operations](database-operations.md) for manual
setup, backup and controlled upgrades, and the [developer guide](../web/README.md)
for environment configuration and tests.
