# CDMCS findings for supervisor review

The prototype schedules a single group meeting using one participant-set
model for one-to-one, one-to-many, many-to-one and many-to-many requests.
The synthetic fixtures include students, professors, research assistants
and administrative staff. This is isolated research.

| Claim status | Finding |
| --- | --- |
| Mathematically proven within the stated assumptions | For a finite list of starts, conflict-free source calendars and at most one move of the sole flexible blocker, the solver evaluates every feasible arrangement. Its local scoring changes equal the complete-calendar objective. The result is exact for that finite model and lexicographic order. |
| Experimentally supported | The 240 archived instances reproduced 5,206 feasible contexts and 206 feasible requests. The fresh C++ engine and independent CP-SAT formulation agreed with full recomputation. Aggregate modeled cost was 25.2% below earliest feasible. |
| Experimentally supported | In 291 additional synthetic cases, allowing one flexible move raised feasibility from 208 to 250. Native and CP-SAT optima agreed. Conditional moves preserve protected events and would require consent. |
| Experimentally supported | Fairness-first reduced the largest positive burden in 58 of 206 archive cases. It increased mean total modeled cost by 15.83 units and decreased mean maximum burden by 9.17 units on those 206 cases. |
| Hypotheses for future evaluation | Whether people prefer the lower-cost schedules, how coefficient values should be calibrated, how often relocation consent would be granted, and whether the result transfers to real campus workflows. |

The performance experiment separates process startup, message transfer,
parsing, index preparation and search. For the reference fixture, native
search took a median 0.138 ms and the end-to-end path took 19.304 ms.
A startup control took 11.314 ms. The study does not infer a general
algorithmic speedup from process overhead.

The strongest comparison is the agreement of three distinct decision paths.
The production scheduler remains separate. Any proposal for a generalized
workflow should first settle who may organize, how private availability
is projected, what consent a relocation requires, and how the transaction
rechecks approvals and conflicts. [Formulation](FORMULATION.md) ·
[Results](RESULTS.md) · [Raw evidence](evidence/README.md) ·
[Proposed application integration](INTEGRATION_PROPOSAL.md)
