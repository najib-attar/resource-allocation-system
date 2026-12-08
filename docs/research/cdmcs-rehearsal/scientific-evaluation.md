# CDMCS scientific evaluation

This controlled holdout study asks whether modeling preferences improves placement quality, whether one consent-based move extends feasibility, how the modeled cost is distributed, and how native work scales within the tested limits. Before measurement, we expected cost-first ranking to reduce or tie modeled cost at fixed feasibility, one permitted blocking move to recover some direct-infeasible requests, and larger candidate sets to increase search work. Cost dominance on a shared candidate set follows from the objective. The empirical questions for these synthetic calendars are the sizes and frequencies of the differences, the costs in other metrics, and the measured timing.

## Provenance and design

The [preliminary W0–W5 sweep](preliminary-w0-w5.md) used fixed calendars and selected a different demonstration trade-off. The later [weight study](weight-analysis.md) used 576 outcomes from 18 configurations on 32 requests, with criteria chosen after inspecting the synthetic results. Both are historical tuning evidence. The final-validation archive at commit `e98549800636b3170e74c61c6a351dcb5f8f9fe4` has a separate native/CP-SAT/exhaustive matrix of 291 scenarios and zero mismatched instances. Its performance and sensitivity results remain in that archive. P6 independently generates calendars and uses the existing V15 all-pairs/full-calendar Python oracle. It does not repeat the calibration sweep or reuse archived measurements as P6 observations.

The [frozen design](../../../research/cdmcs/p6/design.json) crosses four meeting shapes, three occupancy levels, four scenario regimes and four replicates, giving 192 requests and four observations per full stratum. The four regimes are direct feasible with no eligible move, direct infeasible but recoverable by a move, both options feasible, and infeasible under both policies. The last regime is split evenly between a protected blocker and absent published hard windows for one required participant. The shapes describe fictional party sizes. Required counts observed are 2, 3, 4, 5, 6 and 8. Occupancy has 3, 8 or 14 sampled half-hour background commitments per person plus any regime-specific commitments. Reserved intervals ensure the intended contrasts exist without choosing cases by their scores. The remaining two-day calendar is seeded. Preferred bands, days, break lengths and published windows vary independently. The new meeting is 30 minutes long. The optional-move regime includes up to two eligible targets with four permitted replacement starts, including next-day starts.

Main seeds run consecutively from 760061000 through 760061191. The manifest checks for an empty intersection against all 32 weight-study seeds, the sensitivity export, the 16 seeds in the independent final-validation matrix and the archived V1/benchmark seeds. The smoke split uses separate seeds. The design hash recorded before running the main matrix was `724981dc7d2d0d84713102497752edfac68510e1ceadfdd69c160baa30edffd0`. Every prescribed main request is included.

The final replicate in each stratum uses a protected afternoon class, for 48 requests. A deterministic draw uses only the ISO weekday and published start/end minutes of one of nine distinct afternoon slots from the checksum-pinned public 2026–2027 fall course archive. The slot retains its weekday in the synthetic reference week. Assignment to a fictional participant, any room on the test request, the rest of the calendar and all preferences are synthetic. This uses an archived public timetable pattern. It provides no evidence about current faculty availability or actual institutional occupancy.

## Methods and rubric

| Method | Feasible universe | Selection key in ascending order |
| --- | --- | --- |
| A. Earliest direct | Direct only | New start |
| B. Optimal direct | Direct only | Total cost, maximum positive individual burden, new start |
| C. Earliest one-move | Direct or one eligible blocking move | New start, target ID (empty first), replacement start |
| D. Full CDMCS | Same as C | Total cost, maximum positive individual burden, new start, target ID, replacement start |
| E. Fairness first | Same as D | Maximum positive individual burden, total cost, new start, target ID, replacement start |
| F. Two-replacement cap | As D, using only the two earliest supplied replacement starts | Same as D |

E and F preserve the archived fairness-first strategy and its two-replacement bounded baseline as supplementary comparisons. The archived earliest strategy searched the supplied relocation universe and corresponds to C. A and C stop after the first feasible placement and score it with the same objective. B and D use the pinned native executable. E and F select from the independent exhaustive scores for the stated universes. Every method uses the same new-meeting candidate starts, required participants, resources, protected commitments and hard constraints. B disables replacement starts and keeps the same original commitments. A move must remove the sole conflicting eligible commitment, place it without any new conflict, and fit all affected parties' published hard windows.

The finite comparison is exhaustive **within its supplied one-blocking-move universe**. The application gates relocation eligibility, examines at most three candidate targets before the full eligibility check, and takes the first two and last two unique replacement openings per target. Its three selected dates and neighboring scoring context bound the search. The [post-hoc scope check](#post-hoc-application-scope-check) measures two eligibility rules that can be reconstructed from the archive.

The shared rubric matches `web/cdmcs_rehearsal.py::TIER_POLICY`. For each required attendee or person on the relocated commitment, the signed personal burden is the change in summed time costs and nearby-gap costs from the original calendar, plus 50 points if on the relocated commitment. Time rates are 1 point/minute in a preferred band, 2 on a preferred day outside its bands, and 4 on a nonpreferred day. Nearby-gap cost is 1 times the absolute deviation, in minutes, from the preferred break for adjacent same-local-start-date events no more than 120 minutes apart. Total cost is the sum of personal burdens plus 25 points for a move and 10 points per local civil day from the original earliest candidate. Extra availability is disabled in the design. Negative component values and negative total costs are meaningful. Maximum burden is the largest positive personal burden, floored at zero. It is a secondary native ranking objective and does not guarantee equal treatment.

| Measure | Unit and denominator |
| --- | --- |
| Success | Feasible recommendation per request, including infeasible requests in the denominator |
| Wait | Elapsed minutes from the earliest original candidate to the new meeting start, for feasible selections |
| Preferred coverage | Rate-1 participant-minutes divided by all required participant-minutes for the new meeting, pooled over feasible selections. A paired difference uses each request's coverage ratio. |
| Fragmentation | Signed change in positive adjacent same-day idle gaps across affected calendars, per feasible selection. Gaps longer than 120 minutes count here. |
| Gap cost change | Signed change in rubric points for nearby gaps, per feasible selection |
| Modeled cost and maximum burden | Points per feasible selection. Paired differences exclude requests where either method is infeasible. |
| Individual burden | Signed points per affected participant and feasible selected arrangement. Repeated synthetic people or different affected sets are separate observations. |
| Move frequency | Conditional proposals per feasible selection |
| Affected people and displacement | Number of people required on the relocated commitment, overlap with the new meeting's required participants, and absolute minutes from the original to replacement start, per selected move only |

Primary cost contrasts use signed point differences and absolute magnitudes in original units. Summaries report median, mean, range and empirical nearest-rank p10/p90 as applicable. No synthetic confidence interval, human acceptance estimate, significance test or cost percentage is used.

## Quality and feasibility

| Method | Feasible / 192 | Conditional proposals / feasible | Median wait (min) | Preferred coverage | Median net gaps | Median gap cost | Median total cost | Median maximum burden |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 96 | 0/96 | 30 | 40.87% | 3 | 75 | 307.5 | 120 |
| B | 96 | 0/96 | 90 | 43.30% | 3 | 37.5 | 285 | 120 |
| C | 144 | 96/144 | 0 | 50.23% | 3 | 127.5 | 447.5 | 180 |
| D | 144 | 65/144 | 7.5 | 50.18% | 3 | 45 | 312.5 | 135 |
| E | 144 | 59/144 | 15 | 46.60% | 3 | 52.5 | 327.5 | 120 |
| F | 144 | 60/144 | 15 | 49.80% | 3 | 45 | 347.5 | 135 |

These unpaired medians cover each method's own feasible set. A and B reached 50% of requests. Every move-enabled method reached 75%. The 48 newly feasible requests are the prescribed move-required stratum, so the 25-point difference is specific to the fixture mix. All 48 hard-infeasible requests remained infeasible, including all 24 protected blockers. Among the 48 requests where both routes were feasible, C proposed relocation in all 48 and D did so in 17. In those 17 the relocation reduced modeled total cost relative to optimal direct. No relocation proposal was accepted or executed in this offline experiment.

| Cost contrast (left minus right) | Matched n | Lower / equal / higher | Mean difference (points) | Median [p10, p90] (points) |
| --- | ---: | ---: | ---: | ---: |
| B − A | 96 | 34 / 62 / 0 | −36.6 | 0 [−120, 0] |
| C − A | 96 | 4 / 48 / 44 | +96.5 | 0 [0, +305] |
| D − A | 96 | 50 / 46 / 0 | −49.6 | −12.5 [−175, 0] |
| D − B | 96 | 17 / 79 / 0 | −13.1 | 0 [−45, 0] |
| D − C | 144 | 112 / 32 / 0 | −135.8 | −107.5 [−305, 0] |
| D − E | 144 | 31 / 113 / 0 | −12.1 | 0 [−45, 0] |
| D − F | 144 | 30 / 114 / 0 | −24.5 | 0 [−105, 0] |

The median absolute D–C difference was 107.5 points. D–C saved a median 60 gap-cost points while the median net gap-count difference was zero. C–A illustrates the effect of taking the earliest available move without ranking its cost. It increased modeled cost on 44 of the 96 requests where both methods made a recommendation. D moved fewer commitments than C but chose substantially longer displacements among its selected moves. D's median was 1,215 minutes [180, 1,650], compared with C's 165 [150, 180]. The median moved meeting had two people for both methods. D's median overlap with the new meeting was one required participant, compared with 1.5 for C. Displacement is measured here and has no separate term in the objective.

| Stratum | Requests | A/B feasible | C/D feasible | D conditional | Median D−A cost | Median D−C cost |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1:1 | 48 | 24 | 36 | 14 | −25 | −157.5 |
| 1:N | 48 | 24 | 36 | 14 | 0 | −100 |
| N:1 | 48 | 24 | 36 | 16 | 0 | −105 |
| N:N | 48 | 24 | 36 | 21 | −17.5 | −67.5 |
| Low occupancy | 64 | 32 | 48 | 18 | −17.5 | −127.5 |
| Medium occupancy | 64 | 32 | 48 | 23 | −17.5 | −100 |
| High occupancy | 64 | 32 | 48 | 24 | 0 | −77.5 |
| Timetable-derived anchor | 48 | 24 | 36 | 19 | −22.5 | −72.5 |

The exported paired table includes crossed shape-by-occupancy cells and the 144 entirely synthetic requests. The timetable-derived subset is the final replicate by construction and differs in participant mix, so its contrast with the synthetic-only subset does not isolate any effect of the public class.

## Fairness and unfavorable outcomes

On the 96 requests feasible for A–D, median maximum positive burdens were 120, 120, 165 and 120 points respectively. Pooled median signed individual burdens were 75, 60, 75 and 60 points across 438, 438, 462 and 449 participant-placement observations. On all 144 matched D–C requests, the paired maximum burden fell by a median 30 points [−140, 0], but rose on nine. D had a higher maximum burden than B on seven of 96 and than fairness-first E on 31 of 144. Against C, D also waited longer on 72 of 144, reduced preferred coverage on 27, and added more gaps on 45. No baseline beat D on the common total cost in a paired comparison, as expected for a cost-first optimum of a superset.

- Seed `760061035` shows a speed loss to earliest. D waited 1,515 minutes longer than A/C and changed cost from 375 to 25.
- Seed `760061115` shows a coverage loss to earliest and fairness-first. Preferred participant-minutes fell from 150/240 to 30/240, while modeled cost fell from 810 to 795.
- Seed `760061185` shows a burden loss to optimal direct and fairness-first. D's conditional proposal cost 385 with maximum positive burden 245. B/E chose a direct arrangement costing 405 with maximum burden 120.

## Correctness and scaling

The independent V15 oracle enumerated 919 feasible arrangements on the 192 main cases, including 231 direct arrangements. Both native modes matched exact status, feasible counts, all returned scores and ranking, truncation, and permission requirements. A/C matched the corresponding lexicographic exhaustive selections. Sixteen cases were repeated in both native modes and produced 32 byte-identical reruns. No protected commitment was proposed for relocation.

The scale matrix crosses 2/4/6/8 required participants, 16/64/128/256 starts, low/high occupancy (7–113 existing commitments), and direct/one-move mode. Each of the 64 cells had one discarded warm-up and eight measured paired trials. Modes within a participant/count/occupancy cell share background, preferences, blocker and candidate grid, with movement enabled only in the second mode. Calendar seeds vary across candidate counts and occupancy. Those comparisons capture workload families and do not isolate a pure candidate-count effect. The exhaustive oracle checked all cells, including the canonical top 100 and feasible count where output was truncated. Every measured archived timing-harness response was byte-identical to the corresponding pinned native CLI response.

Measurements used Windows 11 build 26300 on an Intel Core i5‑10210U with eight logical CPUs, Python 3.13.17, tzdata 2026.2 and the archived GNU 14.3.0 MinGW-w64 Release C++17 build. The thesis figures were generated using Matplotlib 3.10.7. The timing harness measures native index construction plus search before constructing the output DOM. The canonical subprocess time includes launch, parse, validation, result construction, serialization and transport elapsed as seen by the caller. Python separately measures converting fixtures into request data, JSON encoding, and parsing plus oracle-based checking of response rows. The last includes research verification work beyond production validation.

| Native boundary, 8 required / 256 starts | Low direct median / p90 | Low one-move median / p90 | High direct median / p90 | High one-move median / p90 |
| --- | ---: | ---: | ---: | ---: |
| Index + search (ms) | 2.75 / 3.94 | 11.86 / 14.55 | 2.64 / 2.75 | 9.34 / 10.41 |
| Parse + native validation (ms) | 5.73 / 7.93 | 6.10 / 7.14 | 6.68 / 7.03 | 6.08 / 6.26 |
| Canonical subprocess (ms) | 33.36 / 40.73 | 48.62 / 53.69 | 36.63 / 42.91 | 40.88 / 43.34 |

Across cells, median index + search ranged from 0.054 to 15.49 ms, and median canonical process elapsed time from 26.80 to 53.27 ms. The largest cell p90 was 19.41 ms for index + search and 77.13 ms for the canonical process. Python request preparation cell medians ranged from 5.16 to 8.56 ms, encoding from 0.82 to 4.06 ms, and decode plus response checking from 0.13 to 2.78 ms. Sample p90 with eight repetitions is the observed maximum and should be read as a coarse tail description. On all main cases, median/p90 for the reference Python A/C selection-plus-scoring stage was 0.16/1.68 and 0.38/2.08 ms. The B/D native process stage was 29.63/34.83 and 29.66/34.92 ms. These stages use different implementation boundaries and are not a controlled language or end-to-end application comparison.

In an offline directory scan with 40 measured repetitions per size, filtering 7 or 220 fictional IDs to the same six selected participants took median/p90 4.10/4.70 or 12.15/14.20 µs. Both produced the same native input checksum. The directory measurement excludes database access, authentication and browser work. End-to-end application search, concurrent throughput and real faculty deployment performance were outside this study.

## Post-hoc application scope check

P8 reused the scores and original 192 requests from P6. The analysis checked the archived A–F selections and metrics against the saved inputs, and cross-checked the original D selections and affected voter sets with the archived native rows. Of 65 standalone D proposals involving a move, 35 involved someone outside the new meeting's required set, 36 involved a room resource on the new request, and 35 met both conditions. The union is 36. These counts are about the originally selected proposals, while the filter applies across **all** 919 scored arrangements.

The service requires the old meeting's required set to be a subset of the new meeting's required set. The planner and service permit only direct recommendations for a new group meeting tied to a room reservation, and the planner's find-room path uses direct rows. The replay uses the P6 `fictional-room` resource as the marker for a new physical request. It keeps its direct rows as scored, without assuming a real approved reservation. V15 already excludes moves of protected commitments. Two filters removed 328 move arrangements, leaving 591 arrangements across 120 requests. Exactly 24 of the 48 original move-required requests lost all feasibility. The other 24 remain feasible only with a move. The 96 requests with direct feasibility and the original 48 infeasible requests remain in their respective groups.

| Post-hoc method | Feasible / 192 | Move proposals | Median wait (min) | Median maximum burden (points) | Median displacement (min, moves only) |
| --- | ---: | ---: | ---: | ---: | ---: |
| A | 96 | 0 | 30 | 120 | — |
| B | 96 | 0 | 90 | 120 | — |
| C | 120 | 48 | 0 | 150 | 165 |
| D | 120 | 29 | 37.5 | 120 | 225 |
| E | 120 | 29 | 37.5 | 120 | 1,230 |
| F | 120 | 28 | 60 | 120 | 195 |

| Paired total cost, left minus right | Matched n | Lower / equal / higher | Median [p10, p90], points | Mean, points |
| --- | ---: | ---: | ---: | ---: |
| B − A | 96 | 34 / 62 / 0 | 0 [−120, 0] | −36.56 |
| C − A | 96 | 1 / 72 / 23 | 0 [0, +210] | +54.79 |
| D − A | 96 | 39 / 57 / 0 | 0 [−125, 0] | −40.05 |
| D − B | 96 | 5 / 91 / 0 | 0 [0, 0] | −3.49 |
| D − C | 120 | 75 / 45 / 0 | −30 [−270, 0] | −101.83 |
| D − E | 120 | 14 / 106 / 0 | 0 [−10, 0] | −5.83 |
| D − F | 120 | 11 / 109 / 0 | 0 [0, 0] | −14.38 |

On the 120 matched D–C requests, the median paired change in wait was zero minutes [0, 1,440] and the median change in maximum burden was −15 points [−140, 0]. Among D's 29 move proposals, the displacement p10/p90 was 180/1,650 minutes. Absolute relocation displacement has no direct cost term. On the 120 requests still feasible for D, filtering raised the mean minimum cost by 7.67 points relative to the original D selections. Zero-cost ties, negative deltas and the infeasible cases retain their original interpretation.

The archive lacks application organizer and membership role records, per-person relocation opt-in, verified active identity/roster state, meeting status/type/revision details beyond synthetic flexibility and resource labels, the history of relocation-dependent targets, and live future eligibility. It also lacks real room approval, room capacities and participant access checks, exact UI search bounds and target-query ordering context, the full calendar used to generate and sample replacement openings, and live calendar/preference ticket freshness. Those constraints are not inferred from the supplied score lists. The replay also retains the original score keys and earliest anchor. It does not reproduce application re-ranking, proposal rendering, consent votes, final transactional validation or any resulting calendar writes. This is a post-hoc restricted universe on the same observations, with no new holdout or application execution.

The [restricted machine-readable summary](evidence/scientific/restricted/summary.json) and [per-request, per-method selections](evidence/scientific/restricted/selections.csv) accompany the unchanged [P6 archive](evidence/scientific/p6-evidence.zip).

## Validity and reproduction

Regime balance and reserved intervals set the expected feasibility rates. The study explores contrast magnitude under a designed mix, not success prevalence in practice. The time horizon, synthetic calendar patterns, placement durations, eligible targets and provisional coefficients constrain generalization. Costs and fairness are model outputs. The study gives no evidence of human satisfaction, willingness to consent, or institutional fairness. Hardware, process launch and local system load can move latency estimates. There are no claims about unsupported sizes or production service levels.

From the application checkout, use the archived final-validation checkout with its canonical and instrumented binaries. The archive is at `e98549800636b3170e74c61c6a351dcb5f8f9fe4`. Pass the approved public course JSON from the reviewed academic inputs. The runner checks both executable hashes and the input archive hash against the design.

~~~powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONTZPATH = ''
$fv = 'C:/path/to/final-validation-checkout'
$archive = 'C:/path/to/itu_course_seed_2026_2027_fall.json'
$python = "$fv/build/cdmcs-final/venv/Scripts/python.exe"
$common = @('--binary', "$fv/build/cdmcs-final/native/cdmcs_i1.exe",
            '--timed-binary', "$fv/build/cdmcs-final/timed/cdmcs_timing.exe",
            '--public-archive', $archive,
            '--final-validation', "$fv/research/cdmcs/final_validation")
& $python -m unittest -v research.cdmcs.p6.test_evaluation
& $python -m research.cdmcs.p6.evaluate smoke @common --output build/cdmcs-p6-smoke
& $python -m research.cdmcs.p6.evaluate main @common --output build/cdmcs-p6-evaluation
& $python -m research.cdmcs.p6.evaluate scale @common --output build/cdmcs-p6-evaluation
& $python -m research.cdmcs.p6.summarize --raw build/cdmcs-p6-evaluation --output build/cdmcs-p6-evaluation/tables
~~~

The [portable P6 archive](evidence/scientific/p6-evidence.zip) contains the three original JSONL files, design and provenance manifests, four aggregate tables and four thesis figures in SVG and PNG. Its internal checksum list covers every evidence member. To recreate the original tables and figures from the preserved raw inputs, extract the archive and point the last command at that directory. All 12 reproduced output files matched byte for byte in the recorded environment. New timing runs will vary.

Use the archived scores directly for the post-hoc analysis. Python with the `Europe/Istanbul` timezone data is sufficient for this command.

~~~powershell
& $python -m research.cdmcs.p8.restricted --raw docs/research/cdmcs-rehearsal/evidence/scientific/p6-evidence.zip --output build/cdmcs-p8-restricted
~~~
