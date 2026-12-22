"""Central operating-hour policy for physical room reservations."""

from datetime import datetime, time, timedelta
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .calendar_service import CalendarError, aware


TIMEZONE = "Europe/Istanbul"
DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
DEFAULT_DAYS = {str(day): [510, 1080] for day in range(1, 6)}
DEFAULT_CONFIG = {"timezone": TIMEZONE, "default": DEFAULT_DAYS, "faculties": {}}


def _week(value):
    if not isinstance(value, dict):
        raise CalendarError("Configure opening and closing times for each weekday.")
    result = {}
    for key, interval in value.items():
        try:
            day = int(key)
        except (TypeError, ValueError) as error:
            raise CalendarError("Choose a valid weekday.") from error
        if str(day) != str(key) or day < 1 or day > 7 or not isinstance(interval, list) or len(interval) != 2:
            raise CalendarError("Configure valid weekday intervals.")
        opening, closing = interval
        if (type(opening) is not int or type(closing) is not int or not 0 <= opening < closing <= 1440):
            raise CalendarError("Each opening time must be before its closing time.")
        result[str(day)] = [opening, closing]
    return result


def normalize_config(value):
    if value in (None, {}):
        return {"timezone": TIMEZONE, "default": dict(DEFAULT_DAYS), "faculties": {}}
    if not isinstance(value, dict):
        raise CalendarError("Operating-hour policy is invalid.")
    zone = value.get("timezone", TIMEZONE)
    try:
        ZoneInfo(zone)
    except (ZoneInfoNotFoundError, TypeError):
        raise CalendarError("Choose a valid university timezone.") from None
    default = _week(value.get("default", DEFAULT_DAYS))
    raw_faculties = value.get("faculties", {})
    if not isinstance(raw_faculties, dict):
        raise CalendarError("Faculty operating-hour settings are invalid.")
    faculties = {}
    for identity, days in raw_faculties.items():
        if not str(identity).isdigit() or int(identity) <= 0:
            raise CalendarError("Faculty operating-hour scope is invalid.")
        faculties[str(int(identity))] = _week(days)
    return {"timezone": zone, "default": default, "faculties": faculties}


def schedule_for(config, faculty_id=None):
    config = normalize_config(config)
    days = config["faculties"].get(str(faculty_id), config["default"]) if faculty_id else config["default"]
    return {"timezone": config["timezone"], "days": days}


def interval_fits(schedule, start, end):
    """True only if the complete, aware interval fits in one open local day."""
    try:
        start, end = aware(start), aware(end)
        zone = ZoneInfo(schedule["timezone"])
        local_start, local_end = start.astimezone(zone), end.astimezone(zone)
        if end <= start:
            return False
        if local_end.date() == local_start.date():
            end_minute = local_end.hour * 60 + local_end.minute
            if local_end.second or local_end.microsecond:
                end_minute += 1
        elif (local_end.date() == local_start.date() + timedelta(days=1)
              and local_end.time().replace(tzinfo=None) == time(0)):
            end_minute = 1440
        else:
            return False
        opening, closing = schedule["days"].get(str(local_start.isoweekday()), (None, None))
        if opening is None:
            return False
        start_minute = local_start.hour * 60 + local_start.minute
        return start_minute >= opening and end_minute <= closing
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def intervals_fit(schedule, intervals):
    return bool(intervals) and all(interval_fits(schedule, start, end) for start, end in intervals)


def parse_form(form):
    days = {}
    for day in range(1, 8):
        if form.get(f"day_{day}_closed") == "yes":
            continue
        opening, closing = form.get(f"day_{day}_open", ""), form.get(f"day_{day}_close", "")
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", opening) or not re.fullmatch(
                r"(?:[01]\d|2[0-3]):[0-5]\d|24:00", closing):
            raise CalendarError("Enter valid 24-hour opening and closing times, or mark the day closed.")
        first = int(opening[:2]) * 60 + int(opening[3:])
        last = 1440 if closing == "24:00" else int(closing[:2]) * 60 + int(closing[3:])
        if first >= last:
            raise CalendarError("Each opening time must be before its closing time.")
        days[str(day)] = [first, last]
    return days


def format_minutes(minutes):
    return "24:00" if minutes == 1440 else f"{minutes // 60:02d}:{minutes % 60:02d}"


def display_days(schedule):
    return [{"day": day, "name": DAY_NAMES[day - 1],
             "opening": format_minutes(interval[0]), "closing": format_minutes(interval[1])}
            for day in range(1, 8) if (interval := schedule["days"].get(str(day)))]
