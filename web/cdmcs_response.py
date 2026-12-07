"""Validate the direct and single-target variants of the pinned native protocol."""

from .cost_policy_values import OBJECTIVE, OPERATION


_HEADER = {"operation", "model", "status", "solutions_evaluated", "returned_count", "truncated", "recommendations"}
_ROW = {"start_minute", "end_minute", "total_cost", "fairness_max_burden", "moved_meeting_id",
        "replacement_start_minute", "required_permissions", "proposal_status"}
_INT64_MAX = 2**63 - 1


def _integer(value, low, high):
    return type(value) is int and low <= value <= high


def _check(condition):
    if not condition:
        raise ValueError("Invalid native meeting response")


def _keys(people, resources):
    return {(True, key) for key in people} | {(False, key) for key in resources}


def validate_recommendations(response, request, *, target=None):
    _check(type(response) is dict and response.keys() == _HEADER
           and response["operation"] == OPERATION and response["model"] == OBJECTIVE)
    status = response["status"]
    unresolved = bool(set(request["required_people"]) & set(request.get("unresolved_people", ())))
    _check(status in ("OK", "NO_FEASIBLE_PROPOSAL", "UNRESOLVED_CALENDAR")
           and (status == "UNRESOLVED_CALENDAR") == unresolved)
    starts, horizon, duration = set(request["candidate_starts"]), request["horizon_minutes"], request["duration"]
    flexible = [event for event in request["existing"] if event["flexible"]]
    _check(flexible == ([target] if target is not None else []))
    replacements = set(request["replacement_starts"]) if target is not None else set()
    count, returned = response["solutions_evaluated"], response["returned_count"]
    rows = response["recommendations"]
    _check(_integer(count, 0, len(starts) * max(1, len(replacements)))
           and _integer(returned, 0, request["limit"]) and returned == min(count, request["limit"])
           and type(rows) is list and len(rows) == returned
           and type(response["truncated"]) is bool and response["truncated"] == (count > returned)
           and (status == "OK") == (count > 0))

    people = request["required_people"]
    new_keys = _keys(people, request["required_resources"])
    events = [(event["start"], event["start"] + event["duration"], event["id"],
               _keys(event["people"], event["resources"])) for event in request["existing"]]

    def blockers(start, end, keys, omit=None):
        return {identity for a, b, identity, other in events
                if a < end and start < b and identity != omit and keys & other}

    def published(participants, start, end):
        return all(any(a <= start and end <= b for a, b in request["profiles"][person]["published"])
                   for person in participants)

    identities = set()
    previous = None
    for row in rows:
        _check(type(row) is dict and row.keys() == _ROW)
        start, end = row["start_minute"], row["end_minute"]
        cost, fairness = row["total_cost"], row["fairness_max_burden"]
        _check(_integer(start, 0, horizon - duration) and start in starts
               and _integer(end, 1, horizon) and end == start + duration
               and _integer(cost, -_INT64_MAX - 1, _INT64_MAX) and _integer(fairness, 0, _INT64_MAX)
               and published(people, start, end))
        moved, replacement = row["moved_meeting_id"], row["replacement_start_minute"]
        blocked = blockers(start, end, new_keys)
        if moved is None:
            _check(replacement is None and not blocked)
            approvals = []
            proposal = "DIRECT_PENDING_NORMAL_MEETING_APPROVAL"
        else:
            _check(target is not None and moved == target["id"] and blocked == {moved}
                   and _integer(replacement, 0, horizon - target["duration"]) and replacement in replacements)
            move_end = replacement + target["duration"]
            move_keys = _keys(target["people"], target["resources"])
            _check(published(target["people"], replacement, move_end)
                   and not blockers(replacement, move_end, move_keys, omit=moved)
                   and not (replacement < end and start < move_end and new_keys & move_keys))
            approvals = target["people"]
            proposal = "CONDITIONAL_PENDING_APPROVAL"
        _check(row["proposal_status"] == proposal and row["required_permissions"] == {
            "new_meeting_extra_availability": [], "relocated_meeting_extra_availability": [],
            "relocation_participant_approval": approvals})

        identity = (start, moved, replacement)
        # Native uses empty ID and -1 for an unmoved arrangement.
        key = (cost, fairness, start, moved or "", replacement if moved is not None else -1)
        _check(identity not in identities and (previous is None or previous <= key))
        identities.add(identity)
        previous = key
    return status
