# Retained synthetic evidence

The supplied ZIP is retained byte for byte. Its SHA-256 is
`2de811cf3ee9936788ae72cb9648754fb2c959186b3b9b1e40e267d8056fc1c6`.
It contains its source, methodology, Linux per-trial timings and summary.
The [Windows replay](replay/cdmcs_fixed_calendar_trials.csv) records the
reviewed script's independent execution in a different directory, and
the [replay summary](replay/cdmcs_fixed_calendar_summary.json) lists its
runtime dependencies and matching outcome counts.
[Original fixed-calendar evidence](CDMCS_fixed_calendar_evidence.zip)

| Study | Per-instance measurements | Full raw records and summaries |
| --- | --- | --- |
| Archive reconstruction | [240 rows](archive_cases.csv) | [Candidate scores and solver stages](archive_raw.jsonl.gz) · [Summary](archive_summary.json) |
| Matrix and relocation | [291 rows](matrix_cases.csv) | [Native plans and CP-SAT states](matrix_raw.jsonl.gz) · [Summary](matrix_summary.json) |
| Cost-coefficient sensitivity | [576 paired observations](sensitivity_cases.csv) | [Summary](sensitivity_summary.json) · [Gap series](gap_curve.csv) |
| Repeated performance | [448 repetitions and 35 warm-ups](performance_trials.csv) | [Machine, compiler and timing distributions](performance_summary.json) |
| Verification | [Environment and verification totals](verification.json) | [File checksums](SHA256SUMS.txt) |

The gzip JSONL files have one record per instance. Each row contains a
reproducible fixture identity and native input digest, independent full
scores, actual native response rows and process timings, CP-SAT placements,
stage statuses, incumbents and bounds. A native response spanning multiple
slices is retained as a verified sorted union with metrics for each child.
Python code can read the raw rows directly with `gzip.open(..., "rt")`.
The native performance rows retain nanosecond times and byte counts.
A warm-up flag keeps the warm-ups out of the summary distribution.

## Figures

- [Archive cost and fairness](figures/archive_cost_and_fairness.png)
- [Single-relocation feasibility](figures/relocation_feasibility.png)
- [Nearby-gap cutoff sensitivity](figures/gap_cutoff.png)
- [Runtime and peak working set](figures/native_performance.png)
- [Paired synthetic bootstrap](figures/archive_bootstrap.json)

All inputs are synthetic. Reproduction commands and analysis boundaries
are in the [stage guide](../README.md).
