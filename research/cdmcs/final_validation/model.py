"""A finite participant-set problem and an independent full-calendar scorer."""

from dataclasses import asdict, dataclass, replace
from itertools import combinations


@dataclass(frozen=True)
class Event:
    id: str
    start: int
    duration: int
    people: tuple[str, ...] = ()
    resources: tuple[str, ...] = ()
    flexible: bool = False

    @property
    def end(self):
        return self.start + self.duration

    @property
    def keys(self):
        return tuple(("person", key) for key in self.people) + tuple(("resource", key) for key in self.resources)


@dataclass(frozen=True)
class Profile:
    rate_prefix: tuple[int, ...]
    published: tuple[tuple[int, int], ...]
    exceptions: tuple[tuple[int, int], ...] = ()
    preferred_break: int = 15
    gap_weight: int = 1
    nearby_limit: int = 120
    exception_fee: int = 0


@dataclass(frozen=True)
class Problem:
    id: str
    relationship: tuple[int, int]
    roles: tuple[tuple[str, str], ...]
    required: tuple[str, ...]
    optional: tuple[str, ...]
    resources: tuple[str, ...]
    starts: tuple[int, ...]
    replacements: tuple[int, ...]
    duration: int
    days: tuple[int, ...]
    profiles: dict[str, Profile]
    existing: tuple[Event, ...] = ()
    unresolved: frozenset[str] = frozenset()
    move_fixed_cost: int = 0
    move_participant_cost: int = 0
    delay_per_day: int = 0

    @property
    def horizon(self):
        return len(self.days) - 1

    @property
    def unresolved_required(self):
        return self.unresolved.intersection(self.required)

    def meeting(self, start):
        return Event("NEW", start, self.duration, self.required, self.resources)

    def validate(self):
        if not self.required or sum(self.relationship) != len(self.required) or not self.starts or self.duration <= 0:
            raise ValueError("Expected one meeting with finite starts and a nonempty participant set.")
        if (len(set(self.required + self.optional)) != len(self.required + self.optional)
                or len(set(self.resources)) != len(self.resources)
                or len(set(self.starts)) != len(self.starts) or len(set(self.replacements)) != len(self.replacements)):
            raise ValueError("Participant, resource and time sets must be distinct.")
        if (any(not 0 <= start <= self.horizon - self.duration for start in self.starts)
                or any(not 0 <= start < self.horizon for start in self.replacements)):
            raise ValueError("A proposed start is outside the finite horizon.")
        if (len({event.id for event in self.existing}) != len(self.existing)
                or any(event.id == "NEW" or not event.keys or event.duration <= 0
                       or not 0 <= event.start < event.end <= self.horizon for event in self.existing)
                or any(conflicts(left, right) for left, right in combinations(self.existing, 2))):
            raise ValueError("Expected a conflict-free baseline with valid commitment identities.")
        people = set(self.required + self.optional)
        people.update(person for event in self.existing for person in event.people)
        if not people <= self.profiles.keys() or not self.unresolved <= people:
            raise ValueError("Calendar profiles must cover the fixture's participant set.")
        if (any(a > b for a, b in zip(self.days, self.days[1:]))
                or any(len(profile.rate_prefix) != len(self.days) for profile in self.profiles.values())):
            raise ValueError("Expected an explicit common local date and rate for every minute.")

    def native_request(self, *, starts=None, replacements=None, limit=100):
        """Pass elapsed UTC-minute coordinates to the existing research contract."""
        return {
            "operation": "cdmcs_schedule_v1", "horizon_minutes": self.horizon, "duration": self.duration,
            "candidate_starts": self.starts if starts is None else starts,
            "replacement_starts": self.replacements if replacements is None else replacements,
            "required_people": self.required, "required_resources": self.resources,
            "existing": [asdict(event) for event in self.existing],
            "profiles": {person: asdict(profile) for person, profile in self.profiles.items()},
            "local_day_index": self.days, "unresolved_people": sorted(self.unresolved),
            "move_fixed_cost": self.move_fixed_cost, "move_participant_cost": self.move_participant_cost,
            "delay_per_day": self.delay_per_day, "limit": limit,
        }


@dataclass(frozen=True)
class Plan:
    start: int
    moved_id: str = ""
    replacement: int = -1


@dataclass(frozen=True)
class Score:
    plan: Plan
    total: int
    burden: int
    calendar_delta: int
    exception_cost: int
    disruption: int
    delay: int
    days_until: int
    minutes_until: int
    new_exceptions: tuple[str, ...]
    moved_exceptions: tuple[str, ...]
    move_approvals: tuple[str, ...]
    optional_free: int
    optional_unknown: int

    def cost_key(self):
        return self.total, self.burden, self.plan.start, self.plan.moved_id, self.plan.replacement

    def fairness_key(self):
        return self.burden, self.total, self.plan.start, self.plan.moved_id, self.plan.replacement


def conflicts(left, right):
    return left.start < right.end and right.start < left.end and bool(set(left.keys).intersection(right.keys))


def permission_requests(problem, event):
    """A single containing window is required. Exceptions remain proposals."""
    permission = []
    for person in event.people:
        profile = problem.profiles[person]
        if person in problem.unresolved:
            return None
        if any(start <= event.start and event.end <= end for start, end in profile.published):
            continue
        if not any(start <= event.start and event.end <= end for start, end in profile.exceptions):
            return None
        permission.append(person)
    return tuple(permission)


def calendar_cost(events, profile, days, *, gap_rule="cutoff"):
    ordered = sorted(events, key=lambda item: (item.start, item.id))
    rates = sum(profile.rate_prefix[event.end] - profile.rate_prefix[event.start] for event in ordered)
    gaps = 0
    for left, right in zip(ordered, ordered[1:]):
        distance = right.start - left.end
        if days[left.start] != days[right.start]:
            continue
        deviation = abs(distance - profile.preferred_break)
        if gap_rule == "cutoff":
            penalty = deviation if distance <= profile.nearby_limit else 0
        elif gap_rule == "tapered":
            # Integer taper to zero over a separate 30-minute transition band.
            width = 30
            remainder = max(0, profile.nearby_limit + width - distance)
            penalty = deviation * min(width, remainder) // width
        else:
            raise ValueError("Unknown research gap rule.")
        gaps += profile.gap_weight * penalty
    return rates + gaps


class FullCalendarScoring:
    def __init__(self, problem, *, gap_rule="cutoff"):
        self.problem = problem
        self.gap_rule = gap_rule
        self.baseline = {person: tuple(event for event in problem.existing if person in event.people)
                         for person in problem.profiles}
        self.before = {person: self.cost(person, events) for person, events in self.baseline.items()}
        self.commitments = {event.id: event for event in problem.existing}
        self.first_day = problem.days[min(problem.starts)]

    def cost(self, person, events):
        return calendar_cost(events, self.problem.profiles[person], self.problem.days, gap_rule=self.gap_rule)

    def score(self, plan):
        """Recompute complete changed personal calendars. No native delta/index code is used."""
        problem = self.problem
        new = problem.meeting(plan.start)
        moved = replace(self.commitments[plan.moved_id], start=plan.replacement) if plan.moved_id else None
        new_exceptions = permission_requests(problem, new)
        moved_exceptions = permission_requests(problem, moved) if moved else ()
        if new_exceptions is None or moved_exceptions is None:
            raise ValueError("A scored arrangement requires published or requestable windows.")
        approvals = moved.people if moved else ()
        personal = []
        raw_delta = 0
        exception_total = 0
        for person in set(new.people + approvals):
            after = [event for event in self.baseline[person] if event.id != plan.moved_id]
            if person in new.people:
                after.append(new)
            if person in approvals:
                after.append(moved)
            delta = self.cost(person, after) - self.before[person]
            fee = problem.profiles[person].exception_fee * ((person in new_exceptions) + (person in moved_exceptions))
            raw_delta += delta
            exception_total += fee
            personal.append(delta + fee + (problem.move_participant_cost if person in approvals else 0))
        days_until = problem.days[plan.start] - self.first_day
        delay = problem.delay_per_day * days_until
        disruption = problem.move_fixed_cost + problem.move_participant_cost * len(approvals) if moved else 0
        optional_unknown = len(problem.unresolved.intersection(problem.optional))
        optional_free = 0
        for person in set(problem.optional) - problem.unresolved:
            guest = Event("OPTIONAL", new.start, new.duration, (person,))
            existing = [event for event in self.baseline[person] if event.id != plan.moved_id]
            if person in approvals:
                existing.append(moved)
            optional_free += permission_requests(problem, guest) == () and not any(
                conflicts(guest, event) for event in existing)
        return Score(plan, raw_delta + exception_total + disruption + delay, max([0, *personal]),
                     raw_delta, exception_total, disruption, delay, days_until, plan.start - min(problem.starts), new_exceptions,
                     moved_exceptions, approvals, optional_free, optional_unknown)


def candidate_plans(problem, *, relocate=True, replacement_budget=None):
    """Enumerate new placements and permissible replacement times against the full baseline."""
    if problem.unresolved_required:
        return
    replacements = sorted(problem.replacements)[:replacement_budget]
    for start in sorted(problem.starts):
        new = problem.meeting(start)
        if permission_requests(problem, new) is None:
            continue
        blockers = [event for event in problem.existing if conflicts(new, event)]
        if not blockers:
            yield Plan(start)
            continue
        if not relocate or len(blockers) != 1 or not blockers[0].flexible:
            continue
        old = blockers[0]
        for minute in replacements:
            moved = replace(old, start=minute)
            if (moved.end <= problem.horizon and permission_requests(problem, moved) is not None
                    and not conflicts(new, moved)
                    and not any(conflicts(moved, other) for other in problem.existing if other.id != old.id)):
                yield Plan(start, old.id, minute)


def exhaustive(problem, *, relocate=True, gap_rule="cutoff", replacement_budget=None):
    scorer = FullCalendarScoring(problem, gap_rule=gap_rule)
    return sorted((scorer.score(plan) for plan in candidate_plans(problem, relocate=relocate,
        replacement_budget=replacement_budget)), key=Score.cost_key)
