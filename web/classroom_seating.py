"""Classroom layout validation and exam seat counting."""

from collections import defaultdict
from re import fullmatch


def parse_rows(value):
    if not isinstance(value, str) or len(value) > 60000:
        raise ValueError("Enter a seating plan of at most 60,000 characters.")
    rows = {}
    seats = 0
    for line in value.splitlines():
        if not line.strip():
            continue
        label, separator, blocks = line.partition(":")
        label = label.strip()
        if (not separator or not fullmatch(r"[\w-]{1,20}", label)
                or label.casefold() in rows or len(rows) >= 200):
            raise ValueError("Use up to 200 distinct row labels followed by a colon.")
        row = {"label": label, "blocks": []}
        numbers = set()
        for block in blocks.split("|"):
            positions = block.split()
            if not positions or len(positions) > 200:
                raise ValueError("Each seating block needs 1–200 seats.")
            for position in positions:
                number = position.removesuffix("*")
                if not fullmatch(r"[\w-]{1,20}", number) or number.casefold() in numbers:
                    raise ValueError(f"Row {label} needs distinct seat numbers. Use * to mark an unavailable seat.")
                numbers.add(number.casefold())
            row["blocks"].append(positions)
        seats += len(numbers)
        if seats > 5000:
            raise ValueError("A classroom layout can contain at most 5,000 seats.")
        rows[label.casefold()] = row
    if not rows:
        raise ValueError("Enter at least one row with seats.")
    return list(rows.values())


def format_rows(rows):
    return "\n".join(row["label"] + ": " + " | ".join(" ".join(block) for block in row["blocks"])
                     for row in rows)


def eligible_seats(layout):
    if layout is None:
        return []
    if type(layout.empty_seats) is not int or not 0 <= layout.empty_seats <= 20:
        return []
    try:
        rows = parse_rows(format_rows(layout.rows))
    except (AttributeError, KeyError, TypeError, ValueError):
        return []
    if rows != layout.rows:
        return []
    seats = []
    for row in rows:
        for block in row["blocks"]:
            next_position = 0
            for position, seat in enumerate(block):
                if position >= next_position and not seat.endswith("*"):
                    seats.append((row["label"], seat))
                    next_position = position + layout.empty_seats + 1
    return seats


def exam_capacity(normal_capacity, layout):
    return min(normal_capacity, len(eligible_seats(layout)))


def peak_occupancy(intervals):
    """Count overlapping seats using half-open intervals."""
    changes = defaultdict(int)
    for start, end, seats in intervals:
        changes[start] += seats
        changes[end] -= seats
    current = maximum = 0
    for time in sorted(changes):
        current += changes[time]
        maximum = max(maximum, current)
    return maximum
