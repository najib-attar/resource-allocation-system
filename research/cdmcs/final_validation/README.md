# CDMCS final research validation

This stage extends the existing standalone C++ CDMCS research. It studies
a single group meeting with required participants and at most one
blocking flexible commitment relocation. It proposes schedules without
connecting to real calendars or creating reservations.

| Deliverable | Location |
| --- | --- |
| Mathematical formulation, exactness proof and complexity | [Formulation](FORMULATION.md) |
| Literature, algorithms, experiment design and questionnaire | [Methodology](METHODOLOGY.md) |
| Executed results, limits and test report | [Results](RESULTS.md) |
| Short brief for academic review | [Supervisor brief](SUPERVISOR.md) |
| Separate proposal for student, professor, assistant and staff workflows | [Integration proposal](INTEGRATION_PROPOSAL.md) |
| Raw, synthetic evidence and comparison figures | [Evidence](evidence/README.md) |

## What the final stage adds

The archived fixed-calendar study has **240 instances and 22,320 candidate
contexts**. The reconstruction matches all seven non-timing outcome fields
for each trial. The C++ engine, independent complete calendar recomputation and
CP-SAT agree on **5,206 feasible contexts in 206 requests** and on the exact
optima. On the feasible cases, cost-first optimization reduced aggregate
modeled cost from **95,620 to 71,570** compared with earliest feasible.

The additional matrix evaluates **291** synthetic instances. Matching searches
under the single-blocker restriction agree on feasible sets, scores and
optima. Allowing one move increased feasibility from **208 to 250**. These
moves are conditional proposals.

## Existing stage recovery

| Stage | Reused behavior and review finding |
| --- | --- |
| [I1](../i1/README.md) | Preserved the standalone finite C++ solver and the original hashed Python references. Timing hooks compile only in the separate instrumented target. The ordinary executable and JSON contract remain the equivalence target. |
| [I3a](../i3a/README.md) | Preserved the synthetic snapshot adapter and common-candidate production feasibility comparison. Production ranking has a different objective. |
| [I3b](../i3b/README.md) | Preserved permission-scoped, read-only calendar projection. It is separate from solver admission. |
| [I3c](../i3c/README.md) | Preserved explicitly invoked, bounded shadow execution. Research admission remains synthetic-only. |
| [D1](../i3d/d1/README.md) | Preserved synthetic cost compilation and its separation from private preference persistence. The weights in the archive are illustrative. |
| [D2/D2.5](../i3d/d2/README.md) | Preserved fixed-calendar partitions and their original benchmarking evidence. This stage adds relocation-aware complete-set reconstruction. |

The research started at checked main revision
~~~text
2a927b37c99d72da843a63ad7bcd38b020f018ff
~~~
Migration numbers and earlier test totals in stage guides are historical
checkpoints. Production appointments use their current solver. I1's native
output is bounded top-100 plus a count. The new runner validates that boundary
and recovers larger feasible sets with delay-preserving slices.

## Reproduce on Windows

Run from the repository root with MinGW-w64 C++17, CMake 3.18+, tar/curl,
and Python 3.13 available. This stage uses the pinned research dependencies
below and the same Boost 1.85.0 headers as I1. On Linux, use the corresponding
virtual-environment path, remove the MinGW generator choice and omit the
executable suffix.

~~~powershell
$root = 'build/cdmcs-final'
New-Item -ItemType Directory -Force "$root/deps" | Out-Null
python -m venv "$root/venv"
$py = (Resolve-Path "$root/venv/Scripts/python.exe").Path
& $py -m pip install -r research/cdmcs/final_validation/requirements.txt
curl.exe --fail --location --output "$root/deps/boost_1_85_0.tar.bz2" https://archives.boost.io/release/1.85.0/source/boost_1_85_0.tar.bz2
$hash = (Get-FileHash -Algorithm SHA256 "$root/deps/boost_1_85_0.tar.bz2").Hash
if ($hash -ne '7009FE1FAA1697476BDC7027703A2BADB84E849B7B0BAAD5086B087B971F8617') {
    throw 'Unexpected Boost source checksum'
}
tar.exe -xjf "$root/deps/boost_1_85_0.tar.bz2" -C "$root/deps" boost_1_85_0/boost boost_1_85_0/LICENSE_1_0.txt
$boost = (Resolve-Path "$root/deps/boost_1_85_0").Path
cmake -S research/cdmcs/i1 -B "$root/native" -G 'MinGW Makefiles' -DCMAKE_BUILD_TYPE=Release "-DBOOST_JSON_INCLUDE_DIR=$boost" "-DPython3_EXECUTABLE=$py"
cmake --build "$root/native" --parallel 2
cmake -S research/cdmcs/final_validation -B "$root/timed" -G 'MinGW Makefiles' -DCMAKE_BUILD_TYPE=Release "-DBOOST_JSON_INCLUDE_DIR=$boost"
cmake --build "$root/timed" --parallel 2
$env:CDMCS_FINAL_NATIVE = (Resolve-Path "$root/native/cdmcs_i1.exe").Path
ctest --test-dir "$root/native" --output-on-failure
& $py -B -m unittest discover -s research/cdmcs/final_validation/tests -v
~~~

~~~powershell
$archive = 'research/cdmcs/final_validation/evidence/CDMCS_fixed_calendar_evidence.zip'
if ((Get-FileHash -Algorithm SHA256 $archive).Hash -ne '2DE811CF3EE9936788AE72CB9648754FB2C959186B3B9B1E40E267D8056FC1C6') {
    throw 'Unexpected fixed-calendar evidence checksum'
}
& $py -m zipfile -e $archive "$root/vendor-replay"
$archiveCsv = "$root/vendor-replay/cdmcs_fixed_calendar_trials.csv"
& $py -B -m research.cdmcs.final_validation.experiment --binary "$root/native/cdmcs_i1.exe" --output "$root/replay" --suite all --archive-csv $archiveCsv
& $py -B -m research.cdmcs.final_validation.sensitivity --output "$root/replay"
$cpu = (Get-CimInstance Win32_Processor | Select-Object -First 1).Name
$ramBytes = [int64](Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory
& $py -B -m research.cdmcs.final_validation.performance --binary "$root/native/cdmcs_i1.exe" --timed-binary "$root/timed/cdmcs_timing.exe" --output "$root/replay" --compiler 'GNU MinGW-w64 C++17 Release -O3 -DNDEBUG' --cpu $cpu --ram-bytes $ramBytes --warmup 5 --repeats 64
& $py -B -m research.cdmcs.final_validation.figures --evidence "$root/replay" --output "$root/replay"
~~~

Verify the checksums and reconcile the retained evidence independently of
the local replay.

~~~powershell
& $py -B -m research.cdmcs.final_validation.verify_evidence
~~~

To rerun the archived Python script itself, extract the reviewed ZIP into
a fresh local directory and run its Python file there. It writes its CSV
and JSON alongside the script. The source-archive digest and original
and repeated measurements are recorded in [the evidence index](evidence/README.md).
The reconstruction reads the archival CSV for comparison and generates
its own fixtures, scores, candidate assignments and solver results.

~~~powershell
& $py -m zipfile -e $archive "$root/vendor-repeat"
& $py -B "$root/vendor-repeat/cdmcs_fixed_calendar_experiment.py"
~~~

The application requires no new dependencies for these experiments. Its
existing scheduler can be verified independently with the
[application CI workflow](../../../.github/workflows/backend-postgresql-regression.yml).
