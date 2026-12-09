# UC-STU-05 - Resource waiting lists

The [approved use case](../use-cases/UC-STU-05-resource-waiting-lists.pdf) extends,
not replaces, UC-STU-02 and UC-STU-03. See the
[implementation boundaries](../architecture/waiting-lists-design.md).

- Authenticated eligible students may join when their original complete room or
  equipment requirements cannot currently be met. Current versioned policy must
  be explicitly accepted; PostgreSQL records the student, version and timestamp.
- Room review is scoped to one explicitly selected owning faculty; only compatible
  rooms from that faculty may be offered. Equipment retains its
  original single-faculty request and exact quantities/specifications.
- Current responsible staff may pre-approve or reject despite unavailable stock.
  Review alone reserves nothing. Normal approval routes cannot bypass a queue.
  A replacement responsible authority must review again.
- A compatible room or the complete equipment quantity is held for a time-limited
  offer. Only the student who owns the entry can accept or decline. Acceptance
  rechecks existing authorization, preapproval, policy, current availability and
  notice before recording a reservation. Collection remains a separate verified
  handover. Decline or expiry releases the hold for other eligible entries.
- Minimum advance notice has no invented default: an administrator must explicitly
  configure positive minutes. Larger already-recorded minima are retained. Late
  availability cannot cause a last-minute offer or penalty. Entries
  still waiting at their requested start expire without a reservation.
- Configured priority comes first, followed by FCFS order. Estimated and eligible positions are explicitly
  contextual to the same faculty, kind, exact interval and mandatory requirements;
  other compatible queues may compete. A position is not a guarantee. Requests
  cannot be partially fulfilled or silently moved to another interval.
- Students may withdraw waiting entries without penalty. Rejection, cancellation,
  expiration, eligibility changes and fulfillment remove active positions.
- Existing notifications cover join, review, first eligible top-three entry,
  reaching one, the offer and deadline, assignment and closure. Milestone notifications are deduplicated.
- Room release/reopening and verified usable equipment return/repair trigger
  reevaluation. Overdue dates and return intent never count as physical returns.
  Maintenance rechecks recover safely after interruptions or direct data changes.
- Students see only their own queue information. Current responsible staff see
  authorized applicants/history. Existing authentication, CSRF, notifications,
  appointments, calendars and all academic allocation strategies are preserved.
- No financial penalty, automatic no-show ban or university-wide restriction is
  introduced. Such conduct rules require a separately approved university policy.
