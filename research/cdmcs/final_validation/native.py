"""Run and verify the unchanged standalone research executable."""

from dataclasses import dataclass, replace
import json
import subprocess
from time import perf_counter_ns

from .model import Plan


@dataclass(frozen=True)
class NativeResult:
    status: str
    rows: tuple[dict, ...]
    calls: tuple[dict, ...]
    count: int


def json_bytes(payload):
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def row_plan(row):
    moved_id = row["moved_meeting_id"]
    replacement = row["replacement_start_minute"]
    return Plan(row["start_minute"], moved_id or "", replacement if replacement is not None else -1)


def row_key(row):
    plan = row_plan(row)
    return row["total_cost"], row["fairness_max_burden"], plan.start, plan.moved_id, plan.replacement


def invoke(binary, payload, *, timeout=25):
    """Return the protocol response and measured transport-facing boundaries."""
    tick = perf_counter_ns()
    data = json_bytes(payload)
    encoded = perf_counter_ns()
    try:
        completed = subprocess.run([str(binary)], input=data, capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return {"status": "TIME_LIMIT"}, dict(input_bytes=len(data), encode_ns=encoded - tick,
                                               process_ns=perf_counter_ns() - encoded, returncode=None)
    received = perf_counter_ns()
    response = json.loads(completed.stdout)
    expected = {"INVALID_INPUT": 2, "ENGINE_ERROR": 3}.get(response["status"], 0)
    if completed.returncode != expected:
        raise ValueError("Native exit status disagrees with its response.")
    return response, dict(input_bytes=len(data), output_bytes=len(completed.stdout), encode_ns=encoded - tick,
                          process_ns=received - encoded, decode_ns=perf_counter_ns() - received,
                          returncode=completed.returncode)


def _partitions(problem):
    # Every slice reserves the original earliest start to preserve the D2 delay reference.
    # At most one placement per start/replacement permits a complete <=100-row slice.
    anchor = min(problem.starts)
    starts = sorted(set(problem.starts) - {anchor})
    replacements = sorted(problem.replacements)
    groups = [replacements[i:i + 50] for i in range(0, len(replacements), 50)] or [[]]
    for group in groups:
        target_size = 100 // max(1, len(group)) - 1
        targets = [starts[i:i + target_size] for i in range(0, len(starts), target_size)] or [[]]
        for target in targets:
            yield [anchor, *target], group


def evaluate(binary, problem, *, relocate=True):
    """Read every feasible context, including native results exceeding one top-100 response."""
    if not relocate:
        problem = replace(problem, replacements=())
    response, measures = invoke(binary, problem.native_request())
    calls = [dict(status=response["status"], **measures)]
    count = response.get("solutions_evaluated", 0)
    if response["status"] not in ("OK", "NO_FEASIBLE_PROPOSAL", "UNRESOLVED_CALENDAR"):
        return NativeResult(response["status"], (), tuple(calls), count)
    top = response["recommendations"]
    if len(top) != response["returned_count"] or response["truncated"] != (count > len(top)):
        raise ValueError("Native count, output length and truncation disagree.")
    rows = {row_plan(row): row for row in top}
    if len(rows) != len(top):
        raise ValueError("Native response contains duplicate plans.")
    if response["truncated"]:
        for starts, replacements in _partitions(problem):
            part, measures = invoke(binary, problem.native_request(starts=starts, replacements=replacements))
            calls.append(dict(status=part["status"], **measures))
            if part["status"] not in ("OK", "NO_FEASIBLE_PROPOSAL") or part["truncated"]:
                raise ValueError("Native comparison slice did not return a complete feasible set.")
            for row in part["recommendations"]:
                plan = row_plan(row)
                if plan in rows and rows[plan] != row:
                    raise ValueError("An identical plan changed score or permissions between partitions.")
                rows[plan] = row
    ordered = sorted(rows.values(), key=row_key)
    if len(ordered) != count or ordered[:len(top)] != top:
        raise ValueError("Complete sliced results disagree with the original native response.")
    return NativeResult(response["status"], tuple(ordered), tuple(calls), count)


def matches(reference, native, problem):
    if [row.cost_key() for row in reference] != [row_key(row) for row in native.rows]:
        return False
    for expected, actual in zip(reference, native.rows):
        permissions = {
            "new_meeting_extra_availability": list(expected.new_exceptions),
            "relocated_meeting_extra_availability": list(expected.moved_exceptions),
            "relocation_participant_approval": list(expected.move_approvals),
        }
        status = ("CONDITIONAL_PENDING_APPROVAL" if expected.plan.moved_id or expected.new_exceptions
                  else "DIRECT_PENDING_NORMAL_MEETING_APPROVAL")
        if (actual["end_minute"] != expected.plan.start + problem.duration
                or actual["required_permissions"] != permissions or actual["proposal_status"] != status):
            return False
    return native.status == ("UNRESOLVED_CALENDAR" if problem.unresolved_required
                             else "OK" if reference else "NO_FEASIBLE_PROPOSAL")
