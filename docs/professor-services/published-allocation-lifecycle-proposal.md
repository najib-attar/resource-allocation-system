# R10 published allocation changes

The [B2.1 architecture decision](published-allocation-architecture-decision.md) compares this proposal with a guarded whole-run approach under the approved cancellation and replacement policy.

D2 implements the reviewed lifecycle. See the [effective publication implementation](effective-publication.md) for the current contract and consumer cutover.

## Review boundary

The current repository stores one authoritative `ApplicationState.active_run_id`. A successful run contains its own eligibility proof, immutable input snapshot, decisions, allocations, participants, and suggestions. The publication trigger requires the run to represent all current eligible input revisions. The calendar, room occupancy, Professor Portal and administrative reports all project from that run. Academic bindings still refer to request identities, so editing a binding in place can affect an existing publication.

An ordinary batch can run successfully while rejecting an individual request. Entering an approved proposed revision into the current allocation input would therefore allow a successful batch to remove the old room without finding a replacement. Copying old result rows into the engine result would violate the run's eligibility and result provenance. Treating a rejected eligibility decision as cancellation would also change the meaning of an existing administrative action.

## Proposed states and authorization

| State | Authority and effect |
|---|---|
| Submitted | The owning Instructor records a proposed typed declaration or a cancellation reason against the exact request revision and active publication. The source allocation remains effective. |
| Rejected | A different authorized administrator records the reason and expected decision version. The source allocation remains effective. |
| Approved for processing | An authorized administrator authorizes a candidate. A modification still requires eligibility review of its exact proposed inputs and allocation by the existing strategy. |
| Allocation unsuccessful | The attempt records its outcome. The source publication remains effective and the proposal can be retried through a fresh reviewed version. |
| Effective | One authorized publication transaction makes the approved cancellation or successful replacement effective and records the preceding publication. |
| Stale | A superseding publication, binding, decision or proposal revision prevents execution. The owner can open a new proposal against the current source. |

Use durable proposal identities, immutable revision and decision history, and the existing role and CSRF checks. Permit one open proposal per active allocation subject. Keep pending proposed dates and occupancy private. A decision may be communicated via an owner Inbox event, with separate keys for the decision version and effective publication. Publish the Inbox events inside the corresponding state transaction.

## Publication mechanism for independent review

1. Design a versioned effective publication distinct from the engine's batch execution record. Each effective item needs its reviewed request revision, immutable applicable dates and exclusions, participant roles, resource allocations, and source-run provenance. Migrate current effective assignments into a baseline effective publication while preserving historical runs and bindings.
2. Build a candidate in an isolated snapshot. Use the native strategy and result validator for proposed changes. Preserve existing assignments explicitly. If the engine cannot reserve protected incumbents with its current input contract, validate the candidate against the incumbents and reject a conflicting candidate. Check all associated resources for split exams and preserve permitted shared-room groups as a unit where required.
3. Acquire the existing application-state lock and compare the source publication, proposal versions, eligibility proof and applicable calendar inputs. Reproject the candidate with authoritative dates. Validate room reservations, closures, waiting-list holds, scheduled teaching, required participants, appointments and confirmed CDMCS commitments against the resulting effective set. Unresolved required occupancy blocks activation. A failed candidate leaves the previous effective pointer intact.
4. Atomically move the effective publication pointer, append the change and allocation audit records, and enqueue Inbox deliveries. Update all effective-occupancy consumers together. Keep native-run reporting available from its historical execution record.

Independent review should settle the policy on which other assignments may move during a replacement and whether the implementation must support direct database publication. Before activation, verify failed replacement preservation, cancellation rollback, simultaneous approve/reject attempts, concurrent waiting-list or CDMCS holds, migrated legacy bookings, and consistency across calendar, availability and engine reporting.
