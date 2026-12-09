# Resource waiting lists (UC-STU-05)

The room and equipment forms continue to use the same booking services, calendar
snapshots and version 1 native matching. Queue entries retain their original
requirements and link to one pending room or equipment request. Migration
\`0051l\` adds an offer, its resource holds and a reminder delivery ledger. Existing
queue entries keep consent and preapproval, and existing assignments keep their
original confirmed reservations.

![Waiting-list relationships](waiting-list-er.svg)

[Physical Mermaid source](waiting-list-er.mmd)

## Queue and offer lifecycle

1. The student joins an eligible queue when their complete request is unavailable.
   The current owning-faculty approver or custodian reviews and can preapprove it.
2. Processing selects feasible entries by configured priority, then FCFS. Review
   alone creates no reservation. Each offer holds the exact room or the complete
   set of compatible equipment units at the original interval. Only the student
   receives its offer notification.
3. The student opens the offer from Waiting Lists or Inbox and explicitly accepts
   or declines. Acceptance rechecks the recorded preapproval, current staff
   authority, purpose/access policies, participant eligibility, exact resources,
   calendar conflicts and remaining notice. It records the reservation and its
   notification while releasing the temporary hold in the same transaction.
4. A decline, withdrawal, expiry or invalidation releases the hold. The resulting
   status remains visible in queue history. A change to the responsible approver
   requires fresh review. An already issued offer becomes invalid and the student
   can make a new request.

The confirmation period defaults to 30 minutes and is capped by the requested
start minus the larger of the current or previously recorded minimum notice.
Administrators must explicitly configure notice before offers can be issued.
An offer with no positive confirmation period is skipped. An entry still waiting
when its requested start passes expires. Existing queue positions are contextual
to faculty, resource kind, interval and mandatory requirements. Offers leave the
active ranked positions. Equipment handover and verified return remain separate.

## Availability and concurrency

Room publication, physical CDMCS matching and independent room reservations share
the calendar-state lock and the same anonymous busy intervals. Published academic
allocations and teaching imports check room holds alongside existing bookings.
Equipment approval, collection, return and extension serialize on the owning
faculty. The matching snapshot protects each held unit for the offered interval.
PostgreSQL excludes overlapping offers and serializes reservation and closure
writes against the same resources before checking for conflicting holds. Actual
calendar commitments are created only when a reservation is recorded.

The queue entry, final reservation, hold release and Inbox records commit
together on acceptance. Accept/decline and scheduler expiry use the same booking
locks. Expiry commits independently of matching the next queue entry, so an
engine outage cannot keep an expired hold in place after a successful expiry
pass. Releases and other availability changes request a queue recheck after
commit. A failed recheck can be retried without undoing that change.

See [processor setup and recovery](../database-operations.md#resource-waiting-lists)
and [regression cases](../testing/waiting-list-test-cases.md).
