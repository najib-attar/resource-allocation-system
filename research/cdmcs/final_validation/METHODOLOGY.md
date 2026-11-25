# Algorithms, evidence and experimental method

## Research context

Sen and Durfee formalized distributed meeting scheduling and examined how
calendar load and coordination strategies affect the search. CDMCS here
studies a centralized finite search on authorized synthetic snapshots. It
does not identify an optimal negotiation protocol. [Sen and Durfee, 1998](https://deepblue.lib.umich.edu/bitstream/handle/2027.42/42829/10726_2004_Article_153020.pdf?isAllowed=y&sequence=1)

The groupTime prototype distinguishes calendar availability from time
preferences. Berry and colleagues investigated eliciting preferences for
relaxing over-constrained meeting requests. These motivate the distinction
between published windows, preference rates, exception requests and consent
in this study. [groupTime, CHI 2006](https://hci.stanford.edu/publications/paper.php?id=25) ·
[Berry et al., 2007](https://en.aaai.org/Papers/Workshops/2007/WS-07-10/WS07-10-002.pdf)

Sun, Mok, Sen and Sarrafzadeh report varied calendar preferences and
differences between preference and practice. Their observations motivate
elicitation and sensitivity analysis. They do not provide calibration for
this university or the coefficients in these fixtures. [Sun et al., 2024](https://www.microsoft.com/en-us/research/publication/rhythm-of-work-mixed-methods-characterization-of-information-workers-scheduling-preferences-and-practices/)

Bertsimas, Farias and Trichakis study the tension between aggregate
efficiency and fairness. The experiment measures one specific
minimax-positive-burden criterion and the associated aggregate cost on
paired feasible calendars. Their theoretical bounds are outside this
experiment's claim. [Bertsimas, Farias and Trichakis, 2011](https://doi.org/10.1287/opre.1100.0865)

CP-SAT is an integer constraint solver. This experiment uses an independent
model in OR-Tools with one worker, a fixed solver seed and explicit time
budgets. It retains each lexicographic solve's incumbent, bound, status and
gap instead of treating time-limited feasibility as proof. [Perron, Didier and Gay, 2023](https://doi.org/10.4230/LIPIcs.CP.2023.3) ·
[OR-Tools v9.14 status guidance](https://github.com/google/or-tools/blob/v9.14/ortools/sat/docs/troubleshooting.md)

## Comparison methods

| Method | Input and decision |
| --- | --- |
| Earliest feasible | Select the minimum permitted placement key by new start, moved ID and replacement time. Report calendar cost and burden after selection. |
| Full recomputation | Enumerate direct and allowed replacement placements, reject conflicts and unavailable windows, recompute complete personal calendars, then minimize the native key. |
| Native CDMCS | Existing C++ indexes, sole-blocker candidate search, exact neighbour deltas and bounded native result ordering. |
| Independent CP-SAT | Boolean start/keep/replacement variables and presence-controlled intervals for people and resources. Use integer score expressions on direct choices and Boolean start/replacement conjunctions. Solve cost, burden and placement order in stages. |
| Fairness-first | Minimize maximum positive burden first, then total cost and placement order on the same feasible set. Verified by both full enumeration and CP-SAT. |
| Bounded relocation | Explore all new starts and at most the first two supplied replacement alternatives per start in sorted order. Use the same hard constraints and cost key on evaluated plans. A missed solution is a search-budget outcome. |

The first method is a time-priority baseline. Comparing its modeled outcome
with the cost optimum describes the effect of the objective. It is not an
algorithmic superiority claim. Native, full recomputation and cost-first
CP-SAT compare the same objective and candidate universe.

~~~text
full recomputation:
  for each new start, check whole-person availability and identify blockers
  try the direct insertion or each permitted replacement of the sole flexible blocker
  reject overlaps on shared typed keys
  rebuild the affected personal calendars and score their complete costs
  return all valid scores in lexicographic order

independent CP-SAT:
  create start choices, keep choices and replacement choices from raw facts
  require one start and at most one relocation
  impose availability, blocker implications and per-key interval no-overlap
  derive direct/joint integer coefficients from complete calendar costs
  solve primary, secondary and tie objectives sequentially
  solve a separate objective-free copy to enumerate feasible placements

native:
  index each original person/resource timeline
  inspect each proposed start for availability and distinct blockers
  cache structurally valid replacements for each encountered movable blocker
  score exact local changes and maintain sorted bounded output
~~~

See [the formulation and proof](FORMULATION.md) for the precise scope and
the distinction between reference scoring and solver feasibility.

## Archive and matrix

The fixed-calendar ZIP is an independent Python incremental-versus-full
recomputation experiment. In its full recomputation arm, a per-minute
busy mask fixes candidate eligibility, and SciPy HiGHS solves a one-hot
integer selection over those candidates. The 34 archived infeasible cases
skip MILP after the mask check. Its exploratory timings cover different
Python pipeline work and a different operating system. The supplied source
was reviewed and rerun in an isolated copy. A separate fixture generator
replays the documented seed and random draw order without importing the
archive script. It compares all non-timing outcome fields before drawing
conclusions from the native and CP-SAT runs.

The broader matrix pairs relocation policies on exactly the same input.
It covers sparse/dense occupancy, different participant counts and role
labels, durations, horizons, grid resolutions, optional counts, preference
diversity, commitment loads, fixed/flexible mixtures, replacement options
and relocation weights. It uses four reproducible draws per relationship
and scenario. Controlled witnesses exercise a forced move, protection,
two blockers, unavailable replacements, optional and mandatory unknown
calendars, exceptions, resource-only movement, adjacent times, a blocked
delay anchor and ties. This is a designed scenario matrix with small strata,
not a balanced estimate of prevalence on campus.

Cost comparisons include only cases with a feasible outcome for the
methods being compared. Feasibility counts retain all cases and list
unresolved separately. A paired relocation cost comparison includes the
intersection of feasible instances. Increased feasibility, number of
candidate moves and number of chosen moves are separate measures.
Differences in modeled units can be negative. Reports retain per-case
outputs, chosen plans, integer objectives, timing and solver evidence.
The archive confidence band uses 2,000 paired bootstrap resamples within
the 12 shape-and-density strata at a fixed resampling seed. Both outcomes
for a case travel together. Infeasible cases contribute to feasibility and
have no cost in the aggregate ratio. The band describes repeat samples from
the observed synthetic design, without testing a university population.

## Performance

The timing driver uses the same C++ search code and an optimized build
matched to the ordinary executable. Each measured response must match the
ordinary executable byte for byte. It records parse/validation, index
construction, search, response construction, JSON serialization and
in-child pipe I/O as separate elapsed-clock intervals. The host separately
times document preparation, encoding, process round trip and decoding.
Unobserved host/child lifecycle work remains as a remainder. A matched-size
transport-only control and a startup-only control characterize overhead
without subtracting either estimate to manufacture an algorithmic speedup.

The seven fixed workloads cover grid size, required participants and
replacement count. The methods run in deterministically shuffled order,
following five recorded warm-ups per workload. Each scenario has 64
retained measured repetitions. Report median, interquartile range and
interpolated p95. The tail estimate is descriptive on one machine, with
roughly three trials above the p95. Peak resident memory is the child
process working set on Windows and includes runtime, JSON and index memory.
It is not the isolated storage cost of the algorithm or a Python/CP-SAT
memory measurement. The CPU model, environment and compiler are recorded
in the performance summary. The D2.5 batching evidence remains separate.

## Proposed participant study

Recruit consenting participants across the four academic roles and record
only coarse, self-reported calendar load and scheduling responsibilities.
Obtain any required university ethics review before collecting data. Train
and evaluate any personalized calibration on different participants or
different weeks, depending on which generalization is claimed.

Use a brief questionnaire with a neutral opt-out and randomized option order.

1. Mark usual preferred weekdays and time windows. Separately identify hard
   unavailability, tentative availability, and times requiring consent.
2. Choose between a slot during preferred hours and a nearby slot outside
   preferred hours. Repeat on a nonpreferred day with delay held constant.
3. Choose between equal-duration meetings with gaps of 0, 15, 30 and 60
   minutes. Include a work block whose start date is the next day.
4. Compare two otherwise matched choices around the model's nearby cutoff.
   Ask whether a gradual change or a sharp threshold reflects the preference.
5. Choose between a meeting today at a less desirable hour and one or more
   days later at a preferred hour. Vary stated urgency.
6. Compare leaving one flexible meeting in place with moving it after
   unanimous consent. Vary notice, number affected and difficulty of moving.
7. Compare low aggregate inconvenience with a configuration that reduces
   the greatest personal burden. Display anonymous numeric examples.
8. Ask who may consent to an exception or relocation and which events the
   respondent treats as protected. Record disagreement as policy input.

Pre-register paired choices, exclusion criteria and subgroup summaries.
Report sample size, missing answers and uncertainty. These studies use no
human responses and establish no calibrated campus preference weights.
