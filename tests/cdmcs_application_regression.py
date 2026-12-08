"""Run CI-style application discovery on owned disposable PostgreSQL clusters."""

import argparse
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.run_cdmcs_rehearsal import disposable_postgres, postgres_tool
from web.backend_executable import file_sha256, resolve_backend_executable


def leaves(suite):
    for entry in suite:
        if isinstance(entry, unittest.TestSuite):
            yield from leaves(entry)
        else:
            yield entry


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def result_summary(result):
    def methods(entries):
        return sorted({getattr(test, "test_case", test).id() for test, _ in entries})

    failed, errors, skipped = map(methods, (result.failures, result.errors, result.skipped))
    return dict(total=result.testsRun, passed=result.testsRun - len(set(failed + errors + skipped)),
                failures=failed, errors=errors, skips=skipped,
                failure_records=len(result.failures), error_records=len(result.errors),
                skip_records=len(result.skipped))


def worker(args):
    # Connection details live inside this worker's environment only.
    with TemporaryDirectory(prefix="cdmcs-application-evaluation-") as temporary:
        with disposable_postgres(Path(temporary).resolve(), args.postgres_bin, 0) as url:
            os.environ["TEST_DATABASE_URL"] = url.render_as_string(hide_password=False)
            sys.path.insert(0, str(ROOT / "tests"))
            loader = unittest.TestLoader()
            suite = loader.loadTestsFromNames(args.modules)
            if loader.errors:
                raise RuntimeError("Test selection failed to load.")
            started = monotonic()
            result = unittest.TextTestRunner(verbosity=2).run(suite)
            write_json(args.output, result_summary(result) | dict(seconds=round(monotonic() - started, 2)))
    return 0 if result.wasSuccessful() else 1


def run(args):
    if args.modules:
        return worker(args)
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests"), pattern="test_*.py")
    if loader.errors:
        raise RuntimeError("Application discovery failed to load.")
    modules = {}
    for test in leaves(suite):
        module = type(test).__module__
        modules[module] = modules.get(module, 0) + 1
    shards = [[] for _ in range(args.jobs)]
    loads = [0] * args.jobs
    factors = {"test_waiting_lists": 2.2, "test_equipment": 1.5, "test_room_requests": 1.7}

    def weight(module, count):
        return count * factors.get(module, 1)

    for module, count in sorted(modules.items(), key=lambda item: (-weight(*item), item[0])):
        destination = min(range(args.jobs), key=loads.__getitem__)
        shards[destination].append(module)
        loads[destination] += weight(module, count)
    args.output.mkdir(parents=True, exist_ok=False)
    print(f"Discovered {sum(modules.values())} test methods in {len(modules)} modules; {args.jobs} owned shards.", flush=True)
    jobs = []
    started = monotonic()
    for index, names in enumerate(shards, 1):
        destination = args.output / f"shard-{index}.json"
        with destination.with_suffix(".log").open("wb") as output:
            jobs.append((destination, subprocess.Popen([
                sys.executable, "-B", str(Path(__file__).resolve()), "--postgres-bin", str(args.postgres_bin),
                "--engine", str(args.engine), "--engine-sha256", args.engine_sha256,
                "--output", str(destination), "--modules", *names,
            ], cwd=ROOT, stdout=output, stderr=subprocess.STDOUT)))
    codes = [process.wait() for _, process in jobs]
    if any(not path.is_file() for path, _ in jobs):
        raise RuntimeError("A shard did not record results. See the local shard logs.")
    results = [json.loads(path.read_text(encoding="utf-8")) for path, _ in jobs]
    summary = {"discovered": sum(modules.values()), "modules": len(modules), "jobs": args.jobs,
               "seconds": round(monotonic() - started, 2), "exit_codes": codes, "shards": results}
    write_json(args.output / "summary.json", summary)
    print(json.dumps(summary), flush=True)
    return int(any(codes) or sum(row["total"] for row in results) != summary["discovered"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--postgres-bin", type=Path, required=True)
    parser.add_argument("--engine", type=Path, required=True)
    parser.add_argument("--engine-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--jobs", type=int, choices=(1, 2, 3, 4), default=3)
    parser.add_argument("--modules", nargs="+", help="Run only these unittest modules or cases on one owned cluster.")
    args = parser.parse_args()
    if {"DATABASE_URL", "TEST_DATABASE_URL"} & os.environ.keys():
        parser.error("Unset database URLs before running an owned disposable evaluation.")
    args.postgres_bin = args.postgres_bin.resolve(strict=True)
    args.engine = args.engine.resolve(strict=True)
    args.output = args.output.resolve()
    if file_sha256(args.engine) != args.engine_sha256.lower():
        parser.error("CDMCS executable digest does not match.")
    for name in ("initdb", "postgres", "pg_ctl", "pg_dump", "pg_restore"):
        if not Path(postgres_tool(args.postgres_bin, name)).is_file():
            parser.error(f"Missing PostgreSQL tool {name}.")
    backend = resolve_backend_executable(ROOT, os.environ.get("RESOURCE_ALLOCATION_BACKEND"))
    os.environ.update(CDMCS_REHEARSAL_TEST_ENGINE=str(args.engine),
                      RESOURCE_ALLOCATION_BACKEND=str(backend.path),
                      POSTGRES_TEST_TOOLS_DIR=str(args.postgres_bin))
    print(f"{platform.python_version()} · {platform.system()} {platform.release()} · "
          f"backend SHA-256 {file_sha256(backend.path)}", flush=True)
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
