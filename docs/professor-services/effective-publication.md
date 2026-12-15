# Effective academic publication

D2 implements R17 and the published-change portion of R10. The reviewed B2.1 decision and its native witness results remain the design basis. Native protocols and optimization strategies are unchanged.

## Migration and authority

Migration \`0051o\` captures the active successful allocation as one effective version. Each item preserves the source request and revision, native decision, complete resource fragments and assigned seats, required participants, visibility, attribution and copied academic period and exception data. An empty binding list preserves unresolved dates. The effective publication stores the exact request and fragment data as JSONB keyed by declaration ID. The database exposes the selected version through \`active_academic_item\`. See the [database diagram](../architecture/effective-publication-er.mmd).

\`application_state.active_publication_id\` selects current assignments. The existing \`active_run_id\` selects the last ordinary native run for audit and ordinary allocation compatibility. The ordinary publication trigger captures a full effective version during the same transaction that advances the validated native pointer. Dated conflict checks run before the transaction commits. Existing eligibility proofs are preserved and exclude retired input. Administrative binding and visibility changes copy the effective version with revised applicability. Historical native outputs and the effective-version chain are retained. A downgrade can remove an unused effective schema and restore the previous proof functions. Any effective publication or change history requires a separately reviewed archival and rollback procedure.

## Lifecycle

1. The owner submits a proposal against the current effective version, source declaration revision and eligibility review version. A replacement may change the weekly slots, requested resource, participant count and binding dates. The source request, participants, course links and exam metadata remain recorded. An optional explicit date range uses the university timezone. The unpublished candidate is isolated from the live declaration tables.
2. A different administrator approves or rejects the proposal with a reason. Approval covers the exact submitted inputs and leaves the incumbent effective. The decision and private Inbox notice commit together.
3. A replacement runs the configured native strategy on a private snapshot containing genuine effective incumbents and the approved candidate. It excludes the target incumbent. The candidate uses a reserved declaration identifier that is absent from the live database until activation. The artifact contains the captured input, SHA-256 digest, build metadata and native result, or an execution error. The effective set uses only the approved target's unchanged native fragments.
4. Activation takes the existing application-state lock and rechecks the source, authorization, revisions and relevant inputs. It compares the replacement against retained academic assignments and current room, teaching, participant and closure protections. Split fragments activate together. Compatible shared rooms require exact matching slots and an unchanged aggregate seat limit. Cancellation skips the native engine and removes only its authorized item.
5. The pointer, declaration retirement, effective revision history and Inbox event commit together. Post-commit waiting-list reevaluation uses the current effective version. An intervening publication stales the proposal. An unsuccessful native run or blocked replacement leaves the incumbent in force.

## Consumer cutover

| Consumer | Effective contract |
|---|---|
| Repository and allocation execution | Ordinary eligibility and native result persistence keep their existing contracts. The effective snapshot is captured before the shared conflict validators run. Current display tables use the effective projection. Explicit run history uses persisted native decisions and allocations. |
| Academic bindings and dated occupancy | Effective items carry immutable period applicability. University Calendar and personal schedule expand that data. University busy slots and teaching continue using their respective existing authorities. |
| Professor and Research Assistant | Current request status, allocation fragments and academic activity use the effective item view. Professor Home and My Availability share the dated projections. |
| Student Portal | Calendar and schedule inherit effective occupancy through the existing shared projections. |
| Room, waiting-list and facility actions | Room and organizer projections use effective rooms and dates for search, approval, holds and closures. Academic changes reuse the final room, teaching and commitment validators and the post-commit room queue refresh. |
| Appointments and CDMCS | Person scheduling and physical room search share the effective projections. Existing approval, commitment and reschedule locks remain in place. |
| Administration | Academic Management links proposal processing. Current allocations, unresolved dates, eligibility indicators and dashboard totals use the effective projection. Run detail retains native provenance. |
| Inbox and audit | Decision and activation events use private, unique request-history identities. The proposal timeline and candidate artifact are visible only to the owner and authorized administrators. |

A conservative replacement may be refused when the strategy's genuine candidate cannot coexist with retained reservations, when required applicability is unresolved, or when the captured inputs or calendar revision change. A new reviewed proposal is required after a failed or stale attempt. Complete application acceptance remains pending.

## Post-publication date and metadata edits

Period and binding changes project all affected items from the statement under the application-state lock. The pointer guard compares newly introduced dated occurrences with retained effective room and participant occupancy. Shared exams require compatible exact slots and fit within aggregate room capacity. Existing reservations, closures, waiting holds and confirmed participant commitments also protect the new dates. The binding service still runs its existing room and teaching validators. A conflict rolls back the period or binding write, the successor and the pointer together. Visibility and attribution changes preserve every native fragment and must match the underlying authorized metadata.

## Schema and SQL authority

The [schema catalog](../architecture/database-schema-catalog.md) includes all five D2 tables and the effective pointer. SQLAlchemy Core declares the SQL-written tables once for schema inspection. PostgreSQL owns `active_academic_item`, the date projection functions and the handoff triggers. Dedicated integration cases cover the view and procedural objects alongside Alembic's table comparison.

The application authenticates each actor and supplies the recorded owner, reviewer or activation actor to PostgreSQL. These recorded identities share the application's database connection role. Trusted SQL operators stage genuine ordinary results on a running run, mark it successful, and advance the native pointer with current eligibility proofs. A backward handoff is rejected. Successful run artifacts are immutable after completion.

The effective pointer requires a current authorized proposal, the exact allowed delta and, for replacement, the matching approved native artifact. Retirement is checked again at commit against the applied version and effective event. Retired declarations remain outside ordinary eligibility. Schema-owner operations that disable triggers or rewrite schema objects are outside the application's permission model.
