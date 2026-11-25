# Executed CDMCS comparison

Measured on 25 November 2026 using synthetic calendars. See the
[methodology](METHODOLOGY.md), [restricted proof](FORMULATION.md) and
[evidence index](evidence/README.md) for interpretation and raw outputs.

## Fixed-calendar reproduction

The supplied Python script reran on Windows with SciPy 1.17.0. All seven
non-timing fields across all 240 trials matched the independent
reconstruction. Native C++ and CP-SAT both agreed with its full feasible
sets and lexicographic optima.

| Relationship | Instances | Feasible | Mean earliest cost | Mean cost-first optimum |
| --- | ---: | ---: | ---: | ---: |
| One to one | 60 | 60 | 173.75 | 88.42 |
| One to many | 60 | 48 | 489.27 | 364.48 |
| Many to one | 60 | 58 | 496.98 | 386.64 |
| Many to many | 60 | 40 | 822.12 | 658.62 |
| Total | **240** | **206** |  |  |

There were **22,320 candidate contexts** and **5,206 feasible contexts**.
CP-SAT proved 206 cost optima and 34 infeasible cases in its own interval
model. The archived SciPy experiment prechecked those 34 before calling
MILP. No score, feasible-set or optimum mismatches were found. Cost-first
optimization reduced aggregate modeled cost from 95,620 to 71,570, a
**25.1516%** reduction, reported as **25.2%** to one decimal place.
The stratified paired bootstrap yielded **22.49–27.85%** across its central
95% of resamples. It characterizes this synthetic design and does not
account for human preferences or model uncertainty. [Archive summary](evidence/archive_summary.json) ·
[Bootstrap](evidence/figures/archive_bootstrap.json)

157 feasible cases had lower modeled cost than earliest feasible.
Fairness-first reduced maximum positive burden in 58 of the 206 feasible
cases. Across all 206, its mean maximum burden was 9.17 units lower and
its mean total cost was 15.83 units higher than cost-first. The (1:4)
and (4:1) differences come from independent draws on equal-sized group
models. The archive's Linux timings and this Windows replay's timings
are kept separately. Neither estimates the native kernel's speed.
[Cost and fairness comparison](evidence/figures/archive_cost_and_fairness.png)

## Matrix and relocation

The **291** additional cases contained **8,633** queried starts and
**4,685** feasible start/replacement arrangements across **2,644** feasible
starts. The exact native and CP-SAT comparisons found no mismatches. With
single relocation allowed, there were 250 successful, 37 infeasible and
4 unresolved required-calendar cases. CP-SAT proved the optimum for every
successful case and enumerated the same sets as the oracle.

| Policy | Feasible cases | Chosen moves | Aggregate total cost | Sum of maximum burdens | Disruption cost | Mean elapsed delay (min) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A · Native without relocation | 208 | 0 | 76,702 | 25,860 | 0 | 953.53 |
| B · Native with at most one relocation | 250 | 117 | 84,422 | 30,677 | 4,545 | 940.84 |
| C · CP-SAT with the same relocation restriction | 250 | 117 | 84,422 | 30,677 | 4,545 | 940.84 |

The enabled policy found **42 additional feasible instances** and
**3,038 feasible arrangements involving a move**. Those arrangements are
candidate proposals. On the **208 jointly feasible cases**, compare like
for like. Allowing one move reduced modeled cost from **76,702 to 67,532**
and summed maximum positive burden from **25,860 to 24,527**. It selected
75 moves and added 2,785 units of disruption cost within the reported
objective. Total elapsed delay across those paired cases increased from
198,335 to 205,210 minutes. The tested tradeoff can therefore improve
modeled cost while recommending a later meeting.

The bounded two-replacement baseline was feasible on 250 cases in this
fixture set and incurred 86,629 total modeled units, compared with 84,422
for the exact optimum. This coverage is an observed outcome. Limiting
the search can miss a feasible move or the minimum on other inputs.
Protected-event, exception and unresolved-calendar witnesses verified the
permission boundary. A conditional move remains pending consent.
[Matrix and policy summary](evidence/matrix_summary.json) ·
[Relocation comparison](evidence/figures/relocation_feasibility.png)

## Sensitivity

The sensitivity study evaluated **576 paired observations** from
32 fixtures and 18 variants with identical hard constraints. Uniform
minute rates changed the chosen plan in 17 cases. Removing the gap
weight changed 28, tightening the nearby cutoff to 30 minutes changed 27,
and raising the fixed relocation penalty changed 11. Setting delay
weight to 40 changed four. These are sensitivity results, not estimates
of which parameters users favor. [Sensitivity summary](evidence/sensitivity_summary.json)

At the default 120-minute cutoff, the controlled witness drops from
105 penalty units at 120 minutes to zero at 121. The separate tapered
variant moved from 105 to 102 at the same boundary and changed six
selections across the paired fixtures. The cutoff can reward starting
just outside its boundary. The taper reduces that jump while extending
the span of nonzero penalty. No optimizer or production policy changed
to accommodate the alternative. [Gap figure](evidence/figures/gap_cutoff.png)

## Measured performance and memory

Both native targets were built on Windows 11 with GNU 14.3.0, MinGW-w64,
C++17 Release, `-O3 -DNDEBUG` and Boost 1.85.0. The host used an Intel
Core i5-10210U with 8,415,133,696 bytes of installed memory visible to
the operating system. There were **64 measured repetitions and five
recorded warm-ups for each of seven workloads**.
Instrumented and ordinary native responses matched byte for byte.

| Workload | Required | Starts | Replacements | Median search (ms) | Median end to end (ms) | End-to-end p95 (ms) | Median peak (MiB) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Coarse grid | 5 | 16 | 0 | 0.090 | 19.374 | 21.681 | 5.195 |
| Reference | 5 | 30 | 0 | 0.138 | 19.304 | 22.903 | 5.199 |
| Fine grid | 5 | 142 | 0 | 0.515 | 20.293 | 23.863 | 5.203 |
| Two participants | 2 | 30 | 0 | 0.077 | 15.168 | 16.883 | 4.848 |
| Sixteen participants | 16 | 30 | 0 | 0.267 | 32.282 | 36.375 | 6.348 |
| Two replacement choices | 5 | 19 | 2 | 0.231 | 22.810 | 26.496 | 5.469 |
| 24 replacement choices | 5 | 19 | 24 | 1.698 | 25.175 | 34.762 | 5.473 |

For the reference workload, median host preparation and JSON encoding
were 2.096 and 1.372 ms. Native parsing and validation used 3.858 ms,
index construction 0.007 ms, response object construction 0.009 ms,
serialization 0.014 ms and measured child pipe I/O 0.284 ms. Native
end-to-end latency had an 18.216–20.840 ms interquartile range. The
startup-only and matched transport controls had medians of 11.314 and
11.565 ms. They illustrate why native process latency and search latency
need different interpretations. Median CP-SAT model preparation and
lexicographic solver times were 2.164 and 7.557 ms on that same
reference problem. Full Python recomputation searched in 0.926 ms
after its own preparation. These boundaries are not interchangeable.
[Raw timing and memory](evidence/performance_trials.csv) ·
[Performance distributions](evidence/performance_summary.json)

## Limits and conclusion

CDMCS is exact for the finite stated model when it finishes within
its resource limits. The experiments support the implemented objective
and the tested feasibility equivalence. They establish neither a
human benefit, an unrestricted optimum, a real campus feasibility rate,
nor a hardware-independent speed advantage. Resource-assigned rooms,
live calendar privacy, exception consent, role-specific initiation,
simultaneous independent requests and policy calibration require
separate work. [Integration proposal](INTEGRATION_PROPOSAL.md)

## Verification

The fresh Release executable passed both original CTest suites. The
differential runner checked 618 cases and 7,202 arrangements. The
hardening runner executed 25 tests. All 14 final-stage test methods
passed, including full native set reconstruction across truncated
responses, protected events, ties, unknown calendars, negative modeled
costs and time-limit classification.

| Fresh regression run | Passed | Failed | Skipped |
| --- | ---: | ---: | ---: |
| Existing I3a synthetic adapter and native comparison | 37 | 0 | 0 |
| Existing I3b read-only PostgreSQL projection | 47 | 0 | 0 |
| Existing I3c bounded shadow comparison | 47 | 0 | 0 |
| Existing D1 native preference and contract tests | 84 | 0 | 0 |
| Existing D2 and D2.5 fixed-calendar and batching tests | 56 | 0 | 0 |
| Appointment and calendar application regressions on disposable PostgreSQL | 57 | 0 | 0 |
| Application runtime smokes on Windows | 2 | 0 | 0 |

The evidence checker verified original ZIP bytes, archive and replay
agreement, per-trial reconstruction, retained solver sets and optima, and
the sensitivity and performance row counts. The application checks ran
against the recorded research base. [Verification record](evidence/verification.json)
