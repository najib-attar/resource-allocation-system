"""Native pilot search with group-level explanations and no calendar writes."""

from collections import defaultdict
from dataclasses import replace
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import select

from .calendar_service import calendar_snapshot, epoch, local_instant, university_zone
from .cdmcs_rehearsal import FlexibleMeeting, TIER_POLICY, _compile, _direct_rows, _relocation_rows, _run
from .cdmcs_runtime import MAX_SEARCH_DATES, SEARCH_CONTEXT_DAYS, bounded_search
from .group_meeting_rooms import meeting_room_candidates, require_meeting_room
from .group_meeting_service import STUDENT_MEETING_KEY, MeetingError, hard_windows, professor_office_windows, relocation_target
from .persistence.models import GroupMeeting, GroupMeetingParticipant


def _facts(session, fixture, actor, selection, *, exclude=(), room=None):
    required, optional, duration, _, _, _ = selection
    return calendar_snapshot(session, actor, required, optional, duration, fixture.start, fixture.end,
        exclude_group_meetings=exclude, linked_room_request=room)


def _replacement_candidates(facts, windows, target, affected, first, last):
    busy = defaultdict(list)
    for row in facts["busy"]:
        if row["userId"] in affected:
            busy[row["userId"]].append((row["start"], row["end"]))
    start = max(first, datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=1))
    origin = first
    duration = target.end_at - target.start_at
    minutes = int((start - origin).total_seconds() // 60)
    start = origin + timedelta(minutes=(-minutes % 15) + minutes)
    matches = []
    while start + duration <= last:
        end = start + duration
        if start != target.start_at and all(any(a <= start and end <= b for a, b in windows[uid])
                and not any(a < epoch(end) and b > epoch(start) for a, b in busy[uid]) for uid in affected):
            matches.append(start)
        start += timedelta(minutes=15)
    # Keep both ends of the free range. Sampling only the earliest proposals
    # could place every replacement inside a longer new meeting.
    return tuple(dict.fromkeys(matches[:2] + matches[-2:]))


def _gap_count(events, local_days):
    ordered = sorted(events)
    return sum(left[1] < right[0] and local_days[left[0]] == local_days[right[0]]
               for left, right in zip(ordered, ordered[1:]))


def _metrics(payload, row, earliest):
    start, end = row["start_minute"], row["end_minute"]
    people, days = payload["required_people"], payload["local_day_index"]
    old = defaultdict(list)
    new = defaultdict(list)
    for event in payload["existing"]:
        a, b = event["start"], event["start"] + event["duration"]
        replacement = row["replacement_start_minute"] if event["id"] == row["moved_meeting_id"] else a
        for uid in event["people"]:
            old[uid].append((a, b))
            new[uid].append((replacement, replacement + (b - a)))
    preferred = 0
    for uid in people:
        new[uid].append((start, end))
        prefix = payload["profiles"][uid]["rate_prefix"]
        preferred += sum(prefix[i + 1] - prefix[i] == TIER_POLICY["preferred_rate"] for i in range(start, end))
    return {"wait": start - earliest, "coverage": round(100 * preferred / ((end - start) * len(people))),
            "gaps": sum(_gap_count(new[uid], days) - _gap_count(old[uid], days) for uid in people),
            "cost": row["total_cost"]}


def _rank(fixture, selection, payload, rows, *, earliest=None, target=None):
    if earliest is None:
        earliest = min(payload["candidate_starts"])
    zone = university_zone()
    preferred = selection[-1]
    result = []
    for row in rows:
        start = fixture.start + timedelta(minutes=row["start_minute"])
        end = fixture.start + timedelta(minutes=row["end_minute"])
        move_time = (fixture.start + timedelta(minutes=row["replacement_start_minute"])
                     if target is not None else None)
        result.append({"start": start, "display": f"{start.astimezone(zone):%a %d %b, %H:%M} – {end.astimezone(zone):%H:%M}",
            "move": (target.id, target.revision, move_time.isoformat()) if target else None,
            "original": (f"{target.start_at.astimezone(zone):%a %d %b, %H:%M} – "
                         f"{target.end_at.astimezone(zone):%H:%M}") if target else None,
            "replacement": (f"{move_time.astimezone(zone):%a %d %b, %H:%M} – "
                f"{(move_time + (target.end_at - target.start_at)).astimezone(zone):%H:%M}") if target else None,
            "rank": (row["total_cost"], row["fairness_max_burden"],
                     abs((start - preferred).total_seconds()) if preferred else 0, start),
            **_metrics(payload, row, earliest)})
    return result


def _direct_requests(payload, find_room):
    starts = payload["candidate_starts"]
    limit = payload["limit"]
    if not find_room or len(starts) <= limit:
        yield payload
        return

    # Fixed-calendar search has at most one solution per start. Reserve one
    # output slot per batch for the global delay reference, even if it is busy.
    earliest, *remaining = sorted(starts)
    for offset in range(0, len(remaining), limit - 1):
        yield dict(payload, candidate_starts=[earliest, *remaining[offset:offset + limit - 1]])


def _direct_results(fixture, payload, exhaustive):
    rows = {}
    earliest = min(payload["candidate_starts"])
    for index, request in enumerate(_direct_requests(payload, exhaustive)):
        batch = {row["start_minute"]: row for row in _direct_rows(_run(fixture, request), request)}
        if index and batch.get(earliest) != rows.get(earliest):
            raise ValueError("Inconsistent native result for the shared candidate")
        rows.update(batch)
    return rows.values()


def _search_context(fixture, first, last):
    if not bounded_search(fixture):
        return replace(fixture, flexible=())
    zone = university_zone()
    first_day = first.astimezone(zone).date()
    last_day = (last - timedelta(minutes=1)).astimezone(zone).date()
    if (last_day - first_day).days >= MAX_SEARCH_DATES:
        raise MeetingError(f"Choose at most {MAX_SEARCH_DATES} consecutive dates for one search.")
    # Whole local dates preserve the start-date test in the native gap cost.
    # Outside the padding, no event can affect a changed same-date gap.
    start = local_instant(datetime.combine(first_day - timedelta(days=SEARCH_CONTEXT_DAYS), time()), zone)
    end = local_instant(datetime.combine(last_day + timedelta(days=SEARCH_CONTEXT_DAYS + 1), time()), zone)
    return replace(fixture, start=start, end=end, flexible=())


def appointment_options(session, fixture, actor, roster, selection, *, exhaustive=False):
    """Rank ordinary appointments on their existing office-hour grid."""
    required, _, duration, first, last, _ = selection
    fixed = _search_context(fixture, first, last)
    facts, revision = _facts(session, fixed, actor, selection)
    published = defaultdict(list)
    for row in sorted(facts["published"], key=lambda row: row["start"]):
        if row["userId"] == actor:
            continue
        windows = published[row["userId"]]
        if windows and row["start"] <= windows[-1][1]:
            windows[-1] = (windows[-1][0], max(windows[-1][1], row["end"]))
        else:
            windows.append((row["start"], row["end"]))
    # Ordinary appointments require office-hour coverage for professors only.
    # The student's unresolved facts and conflicts remain hard constraints.
    published[actor] = [(epoch(fixed.start), epoch(fixed.end))]
    windows = {uid: [(datetime.fromtimestamp(a, timezone.utc), datetime.fromtimestamp(b, timezone.utc))
                     for a, b in published[uid]] for uid in required}
    future = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=1)
    low, high = epoch(max(first, future)), epoch(last)
    starts = []
    for left, right in published[min(required[1:])]:
        begin = max(left, low)
        begin += (left - begin) % 900
        starts.extend(range(begin, min(right, high) - duration * 60 + 1, 900))
    payload, _, _, _ = _compile(session, fixed, actor, roster, selection,
        hard_windows=windows, facts_snapshot=(facts, revision), candidate_starts=starts)
    if payload is None:
        return [], revision
    rows = _direct_results(fixed, payload, True)
    ranked = sorted(_rank(fixed, selection, payload, rows), key=lambda item: item["rank"])
    return (ranked if exhaustive else ranked[:100]), revision


def plan(session, fixture, actor, roster, selection, room_id, features, *, replace_meeting=None, find_room=False,
         consider_moves=True, exhaustive=False, student_office_hours=False):
    required, optional, duration, first, last, _ = selection
    future = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=1)
    minutes = max(0, int((future - first).total_seconds() // 60))
    first += timedelta(minutes=minutes + (-minutes % 15))
    if first >= last:
        raise MeetingError("Choose a search range with future availability.")
    selection = (*selection[:3], first, last, selection[-1])
    if not fixture.start <= first < last <= fixture.end:
        raise MeetingError("Choose a search range within the meeting period.")
    room = None
    if room_id is not None:
        from .group_meeting_rooms import meeting_room_choices
        room = next((choice for choice in meeting_room_choices(session, actor, replacement_for=replace_meeting)
                     if choice.request_id == room_id), None)
        if (room is None or room.end - room.start != timedelta(minutes=duration)
                or not first <= room.start < room.end <= last):
            raise MeetingError("Choose the approved room's exact date and duration.")
        require_meeting_room(session, actor, room_id, room.start, room.end, [*required, *optional], features,
                             replacement_for=replace_meeting)
        selection = (*selection[:3], room.start, room.end, selection[-1])
    fixed = _search_context(fixture, selection[3], selection[4])
    windows, _ = hard_windows(session, required, fixed.start, fixed.end)
    if student_office_hours or (replace_meeting is not None
            and (replace_meeting.submission_key or "").startswith(STUDENT_MEETING_KEY)):
        professors = [uid for uid in required if roster[uid]["role"] == "Instructor"]
        office = professor_office_windows(session, professors, fixed.start, fixed.end)
        for uid, intervals in office.items():
            windows[uid] = [(max(a, left), min(b, right)) for a, b in windows[uid] for left, right in intervals
                            if a < right and left < b]
    if any(not windows[uid] for uid in required):
        return [], [], room
    # A newly requested room must coexist with the original commitment
    # until faculty and participant approvals complete.
    exclude = (replace_meeting.id,) if replace_meeting is not None and not find_room else ()
    facts = _facts(session, fixed, actor, selection, exclude=exclude, room=room_id)
    payload, _, _, _ = _compile(session, fixed, actor, roster, selection, hard_windows=windows, facts_snapshot=facts)
    if payload is None:
        return [], [], room
    if replace_meeting is not None:
        original = (epoch(replace_meeting.start_at) - epoch(fixed.start)) // 60
        payload["candidate_starts"] = [value for value in payload["candidate_starts"] if value != original]
        if not payload["candidate_starts"]:
            return [], [], room
    rows = _direct_results(fixed, payload, find_room or exhaustive or bounded_search(fixture))
    direct_rows = _rank(fixed, selection, payload, rows)
    if find_room:
        rooms = meeting_room_candidates(session, actor, [*required, *optional],
            (item["start"] for item in direct_rows), duration, features)
        options = [{**item, "candidate_room": candidate}
                   for item in sorted(direct_rows, key=lambda item: item["rank"])
                   for candidate in rooms.get(item["start"], ())]
        return (options if exhaustive else options[:8]), [], None
    moved = []
    if consider_moves and room_id is None and replace_meeting is None:
        query = select(GroupMeeting.id).join(GroupMeetingParticipant).where(
            GroupMeeting.status == "Confirmed", GroupMeeting.flexible.is_(True), GroupMeeting.move_target_id.is_(None),
            GroupMeeting.start_at < last, GroupMeeting.end_at > first, GroupMeetingParticipant.user_id == actor,
            GroupMeetingParticipant.side != "optional").order_by(GroupMeeting.start_at, GroupMeeting.id).limit(3)
        for target_id in session.scalars(query):
            try:
                target, affected = relocation_target(session, actor, roster, target_id, set(required))
            except MeetingError:
                continue
            unblocked = _facts(session, fixed, actor, selection, exclude=(target.id,))
            move_first, move_last = (first, last) if bounded_search(fixture) else (fixture.start, fixture.end)
            replacements = _replacement_candidates(unblocked[0], windows, target, affected, move_first, move_last)
            if not replacements:
                continue
            subject = FlexibleMeeting(tuple(sorted(affected)), target.start_at, target.end_at, replacements)
            candidate, flex, _, _ = _compile(session, replace(fixed, flexible=(subject,)), actor, roster, selection,
                hard_windows=windows, facts_snapshot=unblocked)
            if candidate is not None:
                rows = _relocation_rows(fixed, candidate, flex)
                moved.extend(_rank(fixed, selection, candidate, rows, earliest=min(payload["candidate_starts"]), target=target))
    direct = sorted(direct_rows, key=lambda item: item["rank"])
    return (direct if exhaustive else direct[:8]), sorted(moved, key=lambda item: item["rank"])[:8], room
