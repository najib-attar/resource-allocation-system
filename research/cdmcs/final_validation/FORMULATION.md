# Finite participant-set model

## Inputs and feasible arrangements

The experiment schedules **one new group meeting**. Let $A$ and $B$ be the
labelled disjoint sides of the request, $P=A\cup B$ the set of distinct required
participants, and $O$ a disjoint set of optional invitees. The four studied
shapes are $1:1$, $1:4$, $4:1$, and $4:4$. Students, professors, research
assistants, and administrative staff appear as participant metadata. The
optimizer receives opaque IDs. A consistent renaming preserves the feasible
set and both numerical objective values. It can change a tie involving
renamed commitment IDs. Relabelling roles alone changes neither feasibility
nor ordering. The $1:4$ and $4:1$ cases have the same size and constraint
model, with independently drawn calendars in the supplied study.

Let $H$ be the horizon in elapsed UTC minutes, $T$ the explicit set of
candidate starts, $R$ the explicit set of replacement starts and $d$ the new
meeting's duration. A caller-supplied nondecreasing array $D(t)$ maps minutes
to local civil dates. Every interval is half-open, $[t,t+d)$, with
$0\le t<t+d\le H$. Take $T\ne\varnothing$ and $P\ne\varnothing$.
Adjacent intervals can share an endpoint. Rates and
civil dates come from the caller's timezone mapping.

Every existing commitment $e$ has a stable ID, original interval, required
people $P_e$, exclusive resources $Q_e$, and a protected or flexible flag.
People and resources use distinct namespaces. The original calendar is
conflict-free on every key. Every required participant needs a known calendar,
and a proposed interval must fit wholly in one of that person's published
windows or one explicit exception window. Touching windows do not combine.
A replacement uses the same availability rule. Existing commitments may stay
in place when current publication windows would reject a new request there.

The new meeting's exclusive resources are explicit. Their occupied times
come from existing commitments. Room access, capacity and facilities belong
to upstream eligibility if a future application selects the resources. A
protected lecture, examination, closure or commitment stays fixed. Relocation
is permitted only for the single distinct flexible commitment that blocks
the selected start, even if it shares several keys. The replacement keeps
its duration and keys, starts in $R$, and cannot overlap the new meeting or
the unchanged calendar on a shared key. With relocation disabled, every
original stays fixed.

Use $x_t\in\{0,1\}$ for new starts and $y_{er}\in\{0,1\}$ for relocations.
Exactly one $x_t$ is true and at most one $y_{er}$ is true. A flexible original
uses a keep binary $k_e$ satisfying $k_e+\sum_r y_{er}=1$. Protected originals
have $k_e=1$. A move binary implies a selected start for which its original
event is a blocker. Presence-controlled no-overlap constraints enforce
attendance and resource exclusivity. Optional invitees affect neither the
hard constraints nor the native objective. The experiments record their
known publication coverage and unknown states descriptively.

## Incremental cost and burden

For participant $p$, the prefix $F_p$ contains cumulative nonnegative
integer per-minute rates. Preferred hour, other hour on a preferred day, and
nonpreferred-day rates are separate parameters. Let $\mathcal{C}_p$ be the
personal calendar in start/ID order.

$$
C_p(\mathcal{C}_p)=
\sum_{e\in\mathcal{C}_p}[F_p(e_{\mathrm{end}})-F_p(e_{\mathrm{start}})]
+\sum_{(a,b)\ \mathrm{adjacent\ in}\ \mathcal{C}_p}G_p(a,b).
$$

For a gap $g=b_{\mathrm{start}}-a_{\mathrm{end}}$, $G_p(a,b)$ is
$w_p|g-\gamma_p|$ if the events start on the same local date and
$0\le g\le L_p$. It is zero otherwise. The desired gap is $\gamma_p$,
the weight is $w_p$, and the nearby cutoff is $L_p$. The sensitivity
experiment tests a separate taper to zero over another 30 minutes.
It leaves the original scorer unchanged.

Let $I_p^N,I_p^M$ indicate extra availability requests for the new and moved
events, and $I_p^R$ indicate required membership in the moved event. A
profile's exception fee is $f_p$ and its relocation burden is $m_p$,
which has one common value in I1.

$$
b_p=C_p(\mathcal{C}'_p)-C_p(\mathcal{C}_p)
       +f_p(I_p^N+I_p^M)+m_p I_p^R,
\qquad
C=\sum_p b_p + m_0 I^R + \lambda[D(t)-D(\min T)].
$$

The administrative fixed move fee $m_0$ and delay weight $\lambda$ are
outside personal burdens. Delay uses the earliest submitted start, even
when blocked. The fairness statistic is $\max(0,\max_p b_p)$. An insertion
can reduce total modeled cost. Elapsed minutes to the proposed meeting
are recorded separately from the local-date delay charge.

The native objective minimizes $(C,\text{burden},t,\text{moved ID},r)$
lexicographically. A direct proposal uses the empty moved ID and $r=-1$.
The fairness-first variant reverses the first two fields on the same
feasible set.

## Restricted exactness

For an available proposed start, the original calendar determines its
distinct blockers. No blockers permits one direct plan. A protected
blocker or at least two distinct blockers makes the start impossible under
the one-move restriction. One flexible blocker permits exactly the
replacement starts in $R$ that remain feasible after the original is
removed and both new intervals are added. Thus the search covers every
and only feasible arrangements in the defined universe.

Each personal cost consists of event terms and edges between adjacent
events. Deletion removes one event term and up to two edges, restoring
the edge between the former neighbours. Insertion makes the reverse
change. Sequentially removing the moved event, inserting the new event,
and inserting the replacement accounts for shared neighbours and people
attending both events. This yields the full-calendar delta, including
explicit fees and delay. Comparing every accepted score tuple proves
the native minimum when evaluation completes within its stated limits.
Blocked, unknown and invalid inputs have distinct statuses.

CP-SAT creates intervals for the new, kept, and moved events from raw
calendar facts. The keep/move constraints and no-overlap constraints
imply the same blocker argument in both directions. Direct score terms
use $x_t$. Moved terms use $z_{ter}=x_t\land y_{er}$, with two upper
inequalities and the lower bound $x_t+y_{er}-1$. Their coefficients
come from complete calendar recomputation. The solver proves and fixes
the primary value, repeats for the secondary value, and then minimizes
the rank of the placement key. A time-limited run may have a bound or
an incumbent for its current objective without proving the remaining
lexicographic fields. A separate satisfaction solve enumerates the
placements without an objective.

A native response can contain up to 100 recommendations. For a larger
response, the evidence runner partitions candidate and replacement
starts so each slice can yield at most 100 arrangements. Each slice
includes the original earliest start, retaining the D2 delay reference.
Repeated plans must match before deduplication. The final union must
agree with the original total and top-100 order. This process recovers
research evidence and has its own timing costs.

## Complexity

Use $K=|T|$, $R_n=|R|$, $J$ for distinct movable blockers, $M$ for
original person/resource memberships, $P_n$ for profiles, $q$ for the
maximum keys per event, $p$ for affected participants, $W$ for windows
per profile, and $L$ for the output cap. Let $z$ bound overlap visits per
search across keys, $B$ be wire length, and $D_n=K\max(1,R_n)$ bound
direct and joint attempts, including rejected placements. A conservative
native time bound with bounded ID lengths is

~~~text
O(B log(2+B) + P_n H + M log(2+M)
  + (K + J R_n) ((q+z) log(2+M) + p(W + log(2+P_n)))
  + D_n (q² + p² + p log(2+M+P_n) + L log(2+L))).
~~~

Space includes parsed wire input, prefixes, calendar indexes, cached
replacement memberships and bounded output, giving
$O(B+P_n H+M+JR_n(q+p)+L(q+p))$. The oracle scans conflicts and recomputes
personal timelines for each scored plan. With $N$ existing events, its
mandatory per-plan work is bounded by
$O((1+N)(q+p)+p((1+N)\log(2+N)+W))$. Multiply by $D_n$ and add one-time
baseline preparation, final sorting, descriptive optional-calendar
scans and storage of feasible rows. The CP-SAT model can construct
$O(K+JR_n+KJR_n)$ Boolean choices and joint terms, with
$O(q(N+K+JR_n))$ event memberships in its no-overlap lists. Solver
search may take exponential time in the number of Boolean variables.
Explicit minute expansion is pseudo-polynomial in a compact binary
representation of the horizon.

Each group request has one common start. Simultaneous scheduling of
independent requests would need a separate assignment for each request,
cross-request conflicts, and a batch-wide objective and fairness policy.
The existing D2.5 batching partitions one fixed-calendar candidate search.

## Consent

Direct proposals go through the authorized mandatory approval workflow.
Conditional proposals also require the relevant exception consents, the
moved event's participant approvals, and applicable resource authority.
All required actors must approve the same revision. A later transaction
must revalidate conflicts under a fresh calendar view before making a
reservation. The research generates recommendations and evidence in a
synthetic environment.
