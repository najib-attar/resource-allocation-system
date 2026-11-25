# Proposal for a generalized appointment workflow

This is a proposal for a separately approved application change. The
research and current application remain isolated.

## Access and workflow

| Workspace | Existing authority | Proposed decision to review |
| --- | --- | --- |
| Student | Organize an appointment under the student's own identity and the existing professor selection policy | Define whether several organizers can jointly own a request or are required attendees of one accountable organizer. |
| Professor | Publish office hours and review requests naming them as a required participant | Define when professors can initiate requests and which participant sets they may select. |
| Research Assistant | Use the restricted TeachingAssistant role with its existing workspace | Define whether a verified assistant designation permits organizing or attending a lab meeting and who supervises it. |
| Staff and Administrator | Existing scoped resource or administrative functions | Define approved coordination roles and explicit delegation. Public university titles alone confer no such rights. |

A proposed request would hold one authenticated organizer, a distinct
required participant set, optional invitees, duration and any separately
authorized resource keys. All required participants would review the same
revision. An optional response would remain outside mandatory approval.
Appointment requests and academic resource allocation would retain their
existing domain boundaries and separate permissions.

## Sequence for review

1. Approve a use-case and access matrix for each organizer role, required and
   optional participation, delegated coordination, and resource authority.
   Preserve existing IDs, appointment audit history and visibility rules.
2. Prototype a normalized participant aggregate in disposable fixtures.
   Preserve existing professor approval semantics and validate every revised
   interval, participant role and withdrawal path. Test direct routes, CSRF,
   session revocation, idempotency and concurrent changes before any pilot.
3. Extend the existing authorized read-only projection to the approved set.
   Scope it to an authenticated request and use opaque IDs. Distinguish
   unknown availability from free time. Keep source calendars and individual
   preference scores out of logs and ordinary API responses.
4. Evaluate an opt-in synthetic shadow output against the current scheduler.
   Keep candidate sets, versions and expiry auditable. Review exception
   policy, consent for study data and retention separately before any live
   projection is admitted to the optimizer.
5. Only after separate approval, show conditional options under a limited
   pilot. Bind each proposal to a request revision and calendar snapshot.
   Require explicit consents for each exception and from every affected
   required participant of any proposed move. A move involving a resource
   also needs its resource authority. Lectures, exams and other protected
   records remain immutable through this workflow.
6. Keep reservation authority with the existing application transaction.
   Revalidate the revision, current consent, permissions and conflicts under
   the state lock. Persist the new meeting and any separately authorized move
   atomically. Expire stale proposals without changing calendars. Retain the
   existing scheduling path as the operational fallback.

Review rollout and rollback criteria after synthetic and cross-role testing.
A resource schedule with multiple independent requests would require its own
model, verification and approval. Outcomes from the single-group research
cannot establish its correctness.
