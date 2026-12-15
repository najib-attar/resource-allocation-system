"""Dated owner-only availability projection. All writes stay in source services."""

from datetime import date, datetime, time, timedelta

from sqlalchemy import select

from .calendar_service import expand_weekly, local_instant, university_zone
from .group_meeting_preferences import availability_intervals
from .personal_schedule_service import read_schedule, select_calendar
from .persistence.models import GroupMeetingAvailability, ProfessorAvailability
from .scheduling_preference_service import SchedulingPreferenceService


def availability_windows(session, actor, start, end, *, meeting_settings=False, office_hours=True):
    """Expand explicit publications and soft windows for a dated interval."""
    zone = university_zone()
    windows = []

    def add(intervals, kind):
        windows.extend(dict(start=a.astimezone(zone), end=b.astimezone(zone), kind=kind)
                       for a, b in intervals)

    if office_hours:
        hours = session.scalars(select(ProfessorAvailability).where(
            ProfessorAvailability.user_id == actor,
            ProfessorAvailability.valid_from <= end.astimezone(zone).date() + timedelta(days=1),
            ProfessorAvailability.valid_until >= start.astimezone(zone).date() - timedelta(days=1)))
        for row in hours:
            add(expand_weekly(row.day, row.start_minutes, row.end_minutes, row.valid_from,
                              row.valid_until, row.timezone, start, end, row.excluded_dates), "Office hours")

    hard_windows = ()
    preferences = None
    meeting_settings = meeting_settings and session.info.get("group_meeting_pilot", False)
    if meeting_settings:
        hard = session.get(GroupMeetingAvailability, actor)
        hard_windows = availability_intervals(hard, start, end, zone)
        add(hard_windows, "Meeting availability")
        view = SchedulingPreferenceService._view(SchedulingPreferenceService._latest(session, actor))
        if view.values and view.values.timezone == zone.key:
            preferences = view.values
            for weekday, left, right in preferences.windows:
                add(expand_weekly(weekday, left, right, preferences.first, preferences.last,
                                  zone.key, start, end), "Preferred time")
    return windows, hard_windows, preferences


def read_availability(session, actor, week=None, *, meeting_settings=False, office_hours=True):
    zone = university_zone()
    selection = select_calendar(week=week)
    start, end = selection["start"], selection["end"]
    schedule = read_schedule(session, actor, selection)
    meeting_settings = meeting_settings and session.info.get("group_meeting_pilot", False)
    windows, hard_windows, preferences = availability_windows(
        session, actor, start, end, meeting_settings=meeting_settings, office_hours=office_hours)

    days = []
    for offset in range(7):
        day = selection["weekStart"] + timedelta(days=offset)
        left = local_instant(datetime.combine(day, time()), zone, check_range=False).astimezone(zone)
        right = local_instant(datetime.combine(day + timedelta(days=1), time()), zone,
                              check_range=False).astimezone(zone)
        events = schedule["days"][offset]["entries"] if offset < 5 else schedule["weekend"]
        entries = []
        for event in (*events, *windows):
            if event["start"] < right and event["end"] > left:
                entries.append({**event, "start": max(event["start"], left),
                                "end": min(event["end"], right)})
        entries.sort(key=lambda item: (item["start"], item["end"], item["kind"]))
        days.append(dict(date=day, entries=entries, preferred=bool(preferences
            and preferences.first <= day <= preferences.last and day.isoweekday() in preferences.weekdays)))

    previous = selection["weekStart"] - timedelta(days=7)
    following = selection["weekStart"] + timedelta(days=7)
    return dict(days=days, selection=selection, unresolved=schedule["unresolved"],
                meeting_settings=meeting_settings, has_general_windows=bool(hard_windows),
                preferred_gap=preferences.desired_gap if preferences
                and preferences.first <= selection["weekEnd"] and preferences.last >= selection["weekStart"] else None,
                previous=max(previous, date(1970, 1, 1)) if previous + timedelta(days=6) >= date(1970, 1, 1) else None,
                following=following if following <= date(2099, 12, 31) else None)
