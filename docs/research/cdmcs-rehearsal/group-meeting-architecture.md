# Generalized meeting pilot architecture

The pilot extends Campus Space with revisioned group meetings in the
opt-in synthetic İTÜ environment. It uses the same account, calendar,
room approval, and inbox records as the rest of the application. The
standalone CDMCS executable ranks choices. The meeting service confirms
bookings only after it rechecks the proposal and records all current
decisions inside a PostgreSQL transaction. The regular scheduler
continues to handle ordinary appointments.

## Application boundaries

```mermaid
flowchart LR
    P["Student, Instructor, Research Assistant, Staff or Administrator portal"] --> A["Signed session, current fictional roster and CSRF"]
    A --> M["Generalized meeting workflow"]
    A --> S["Own soft preferences and hard availability"]
    M --> C["Shared dated calendar projection"]
    S --> C
    C --> D[("PostgreSQL")]
    C --> O["Verified standalone CDMCS"]
    O --> E["Direct choices and one-move proposals"]
    E --> M
    M --> V["Current approvals, explicit move consent and calendar recheck"]
    R["Existing room request and faculty approval"] --> V
    V --> T["Shared calendar lock and transaction"]
    T --> D
    D --> I["Private inbox and participant calendars"]
```

The meeting's organizer is accountable for the current request. Required
hosts and guests share the same conflict rules. Their two sides express
one-to-one, one-to-many, many-to-one, or many-to-many relationships.
Optional invitees can respond without reserving their calendars. Duration
is 15 to 120 minutes in 15-minute steps within the owned fictional
fixture's dates.

Calendar projection combines published teaching, confirmed bookings, and
personal blocks. Users publish separate hard weekly windows for the pilot.
An empty hard window leaves the user unavailable for proposed times.
Preferred weekdays and hours and desired gaps contribute to the modeled
cost through the private preference contract. Relocation opt-in lets a
confirmed flexible online meeting be considered for a move. Each actual
move still requires explicit consent.

## Pilot permission matrix

All actions require a provisioned, active fictional identity and an
authenticated session on an owned fictional profile.

| Fictional identity | Start as organizer and select participants | Respond as a member | Physical booking authority |
| --- | --- | --- | --- |
| Student | May organize under their own identity | May respond within their assigned membership | May request an exact scoped room or attach an existing compatible approved booking |
| Instructor | May organize under their own identity | May respond within their assigned membership | May submit an exact scoped room request for designated faculty review |
| Research Assistant | May organize under their own identity | May respond within their assigned membership | May submit an exact scoped room request for designated faculty review |
| Staff | May organize under their own identity | May respond within their assigned membership | May submit an exact scoped room request when another account is the designated approver |
| Administrator | May organize under their own identity | May respond within their assigned membership | May submit an exact scoped room request when another account is the designated approver |

| Operation | Actor and state |
| --- | --- |
| View a meeting or its updates | A current participant of that meeting, through their private campus inbox or calendar |
| Approve or decline a requested time | Each required participant other than the organizer decides the current revision. Organizing approves the proposed new time for the organizer. |
| Accept or decline an optional invitation | Its optional invitee may respond while the future meeting is pending or confirmed. Their response cannot veto confirmation or create a commitment. |
| Consent to or refuse relocation | Each required participant of the affected meeting decides explicitly. The requesting organizer also needs explicit consent if affected. |
| Cancel | Any required participant may cancel the current future pending or confirmed meeting. A confirmed cancellation releases group commitments. The room booking keeps its existing owner and lifecycle. |
| Propose a different time | The organizer may revise a current pending online meeting. The revision clears earlier required approvals and the move proposal. |
| Replace a confirmed arrangement | The organizer proposes a replacement for the same duration and participant set. Every required participant must accept. Physical replacements require faculty approval of the replacement room before the proposal can be sent. |
| Manage personal scheduling settings | The owner publishes their own hard availability and updates their own private soft preferences. |

These permissions are available only through the opt-in pilot. Staff and
Administrator roles have no general access to other participants'
meetings, preferences, or approvals.

## Owned runtime and search context

The generalized meeting routes can be installed without the research
rehearsal routes. Ordinary application startup installs neither. The
dedicated faculty launcher verifies ownership of a persisted profile. The
research launcher issues ownership evidence for the disposable cluster it creates.
Activation checks the local listener, database and schema identity, data
directory, postmaster generation, ownership marker, Alembic head, exact
fictional roster and pinned executable. Runtime transactions recheck the
database identity and roster. Authentication, meetings, room approvals,
Calendar and Inbox use the same bound database object. The bound application
accepts authenticated workspace requests on loopback. Executable digests,
read-only search transactions and the existing native process limits still
apply.

Rehearsal mode retains the original short fixture and scoring context.
Faculty test mode requires an owned disposable database and a testing
application. The faculty modes support up to 256 approved fictional
identities and an academic period of up to 366 elapsed days. A selection
contains at most eight people, including the organizer and optional invitees.
Persistent local mode uses its pinned academic inputs and explicit
`serve --enable-cdmcs` activation.

Both faculty modes allow selection of up to three consecutive local dates
within the academic period. Each computation reads those dates and two
local dates on each side, including at an academic-period boundary.
Hard publications determine candidate eligibility within the selected
range. The academic bounds continue to govern booking and consent actions.
For one-move alternatives, replacement starts come from the selected
range on a 15-minute grid. The planner examines at most three candidate
targets before full eligibility validation and keeps the first two and
last two distinct free replacements for each eligible target.

The extra local dates keep nearby commitments and the native start-date
comparison intact. Even an eligible old arrangement crossing into the
search can start on the preceding local date. Left clipping therefore
occurs on an earlier date than any event whose insertion or removal
changes a gap. Fixed event costs cancel in the schedule delta. Commitments
and unresolved facts within scope remain protected. The compiler keeps its
256-candidate ceiling. The native batches share the earliest candidate
and identical context, which preserves the local-day delay reference.
Over-budget selections must be narrowed before any recommendation is
returned. The process runner pins the executable, caps each invocation at
five seconds within the shared 35-second search budget, and applies
256 MiB memory, 4 MiB input and 512 KiB per-stream output limits. A
PostgreSQL advisory transaction lease gates search admission per owned database.

Each search uses the newest personal preference revision when its timezone
and effective dates cover the whole calculation period. The short
rehearsal uses its original fixture-wide rule. Faculty participants
can save one effective range without covering the academic term. Missing,
deactivated, unreadable or inapplicable revisions use the same synthetic
defaults. The public policy notice stays independent of participants'
private states.

## Persistent profile and migration

The original İTÜ profile serves the regular app through its separate
verification launcher. The dedicated faculty launcher verifies the local
fictional profile independently and requires current Alembic head `0051k`.
The following migration observations are historical.

On 26 November 2026 the owned PostgreSQL 17.11 profile at `0051e` held
239 identities, 220 enabled logins, 117 courses, 147 sections, 132 scheduled
sessions, 147 teaching assignments, 338 enrollments and 38 resources.
All 120 seeded students had enrollments. They comprised 100 BLG, 10 YZV
and 10 SGM students over four academic years. There were 214 published
availability patterns. Appointments, room reservations, allocation runs,
private preference revisions and notifications were empty at inspection.

A private custom-format backup was restored on a separate loopback PostgreSQL
cluster. All 69 existing tables and all 41 existing sequences matched across
the `0051e → 0051h → 0051e → 0051h` rehearsal. Alembic reported no pending
schema changes at the upgraded head. The shared CDMCS fact projection
retained 544 participant teaching intervals, 101 room teaching intervals,
and 169 published availability intervals in the week of 23 November.
Native ranking and mutations use synthetic test identities. The separately
approved migration moved the existing profile to `0051h`. A read-only check
on 27 November matched all 69 original tables and 41 original sequences
against the pre-migration backup.

The persistent aggregate was introduced in revision `0051f`. Revision
`0051g` keeps separate proposal history and required-participant decisions
when a confirmed meeting is rescheduled. Both the original and replacement
intervals remain in the record. On the final approval, one transaction
rechecks calendars and any replacement room, updates the meeting's exact
commitments, and publishes private notifications. Decline and withdrawal
leave the original in place. A cancelled or otherwise moved original
supersedes a pending replacement.

Revision `0051h` records the exact group room scope on the existing room
request. Candidate hints use the same room occupancy and access policies as
the room service. Submission and approval revalidate the signed room/time
through the established C++ room operation. The faculty approver is distinct
from the organizer. One confirmed reservation is reused by the group. When
a scoped room is replaced, the previous scoped hold is released with the
calendar change. A separately created Student room booking keeps its
own lifecycle. Empty pilot additions can be downgraded. With pilot history,
the migration guards refuse loss of proposal and scoped booking records.

Revision `0051i` protects decisions attached to resolved replacement
proposals from mutation. It governs the synthetic pilot. The current launcher
requires the repository's schema head. Confirmed group
holds stay part of conflict checks if the pilot interface is disabled.
Revision `0051j` binds replacement room requests to their intended confirmed
meeting and source revision. The approved-room link resumes rescheduling
that meeting. The original remains in place until required participants
approve and a final transaction validates and applies the replacement.
Revision `0051k` separates the physical-meeting room permission from
independent room activity categories. The planner, faculty approval and
final room attachment use the same permission.

### Persistent fictional faculty profile

The [dedicated faculty launcher](../../demo-walkthrough.md#persistent-fictional-faculty-meetings)
verifies the six local academic files before provisioning a separate cluster.
The existing ITU database is independent of this workflow. Fictional teaching
identities are resolved against the public roster in memory. The provisioned
catalog retains section IDs, teaching and room intervals, and academic dates.
Unmapped instructors remain unresolved in the catalog.

Initialization publishes a completion manifest last. Its digest is anchored
in a PostgreSQL database comment, alongside the persisted cluster system
identifier in the manifest. Activation checks the manifest, current process
and data directory, loopback endpoint, schema head, academic import hashes,
full roster mapping, and native executable digest. The profile's stable
database identity and session secret survive orderly restarts. The regular
application and generalized routes share one verified database binding.
Meeting participation is still limited to eight people. The standalone
rehearsal keeps its own runtime and registration.

Search admission uses a fresh PostgreSQL connection and a transaction
advisory lock. The connection disables idle-in-transaction and transaction-wide
timeouts while holding the lease, with a bounded SQL statement timeout. It
verifies the same backend owns the lock before each native invocation and
before releasing results. If the server drops the lease during an invocation,
that invocation can continue up to its process budget. Its response is
discarded once the loss is observed. A second worker may acquire admission
in that interval. Cloud database compatibility and Linux verification remain
deployment blockers.

## Confirmation and relocation

```mermaid
stateDiagram-v2
    state "Pending approval" as Pending
    [*] --> Pending: Organizer submits a dated revision
    Pending --> Pending: Required approval or individual move consent
    Pending --> Pending: Organizer revises pending online time
    Pending --> Confirmed: All decisions approve and revalidation passes
    Pending --> Declined: Required refusal or denied move consent
    Pending --> Cancelled: Required participant cancels
    Confirmed --> Cancelled: Required participant cancels
```

A direct choice must agree with the required calendars. An online
meeting can include a participant-scoped HTTPS join link. A physical
meeting also needs the organizer's own approved Student Room Request in
category Meeting for the exact same interval. Review uses the approved
and present facilities, the approved total headcount, current room
capacity, and the room whitelist when restricted. The room usage
projection checks teaching, academic allocations, closures, and other
reservations. The organizer's already approved linked slot is the only
room commitment excluded from their group feasibility check. No new room
reservation is written by the meeting service. Cancel the group meeting
before releasing its confirmed room through the usual room workflow.

A one-move proposal targets an eligible confirmed flexible online
meeting. The requester must belong to its required set, that set must
be included in the new required set, and each affected person must
opt in and consent to the exact revision. The replacement and new
interval must both be feasible and cannot overlap. The service rechecks
availability, the target revision, all approvals, and both intervals
under the shared calendar lock. It then moves the target, reserves the
new group and writes both sets of notifications in one transaction.
A failed recheck rolls the whole operation back. Refusal preserves the
original reservation. Protected teaching, ordinary confirmed appointments,
and physical group meetings stay fixed.

The native objective sums signed personal time and nearby-gap deltas, 10
points per local civil day from the earliest start, and 25 fixed plus 50 per
affected required participant for a move. It uses time rates 1/2/4, gap
weight 1 and a 120-minute cutoff. Maximum positive individual burden
breaks cost ties before chronological ordering. Absolute relocation
displacement has no direct cost term. The [weight study](weight-analysis.md)
records the synthetic selection of coefficients.

## Persistence diagram

The [focused Mermaid ER source](../../architecture/group-meeting-er.mmd)
shows six tables introduced by migration `0051f` and the existing room,
user, and inbox relationships. See the
[complete physical diagram](../../architecture/database-er-physical.svg)
and [column and constraint catalog](../../architecture/database-schema-catalog.md).

| Table | Responsibility |
| --- | --- |
| `group_meeting` | Organizer, dates, status, current revision, online link or linked room, and optional move target |
| `group_meeting_participant` | Required host, required guest, or optional invitee and their decision |
| `group_meeting_commitment` | Exact half-open dates reserved for each confirmed required participant |
| `group_meeting_consent` | Per-person decision for a proposed move at the current meeting revision |
| `group_meeting_availability` | Owner-published weekly hard windows, validity dates, and relocation opt-in |
| `group_meeting_event` | Timestamped meeting history and source for recipient-scoped notification records |

The partial unique room index limits an approved request to one active
group meeting. Deferred constraints preserve complete confirmed
commitments and prevent release of a linked confirmed room.
The existing `scheduling_preference_revision` table remains the source
of soft preferences. A populated pilot must be explicitly resolved
before downgrading, preserving its approval and availability history.
