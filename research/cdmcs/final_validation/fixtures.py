"""Deterministic public-archive reconstruction and synthetic study fixtures."""

from dataclasses import dataclass, replace
from itertools import accumulate
from random import Random

from .model import Event, Problem, Profile


DAY = 1440
RELATIONSHIPS = ((1, 1), (1, 4), (4, 1), (4, 4))
ORGANIZER_ROLES = ("Student", "Professor", "Research Assistant", "Staff")
INVITEE_ROLES = ("Professor", "Research Assistant", "Staff", "Student")


def roster(shape, optional=0):
    roles = tuple((f"{prefix}{index + 1}", sequence[index % len(sequence)])
        for prefix, number, sequence in (("a", shape[0], ORGANIZER_ROLES), ("b", shape[1], INVITEE_ROLES),
                                        ("o", optional, INVITEE_ROLES))
        for index in range(number))
    required = tuple(person for person, _ in roles if not person.startswith("o"))
    guests = tuple(person for person, _ in roles if person.startswith("o"))
    return roles, required, guests


def dates(day_count):
    return tuple(minute // DAY for minute in range(day_count * DAY + 1))


def rate_prefix(day_count, preferred, opening, closing, rates):
    good, off_hour, off_day = rates
    minute_cost = ((good if opening <= minute < closing else off_hour) if day in preferred else off_day
                   for day in range(day_count) for minute in range(DAY))
    return tuple(accumulate(minute_cost, initial=0))


def archive_problems():
    """Replay the documented RNG draw order and regenerate the exact archived instances."""
    rng = Random(42)
    days = dates(3)
    published = tuple((day * DAY + 540, day * DAY + 1020) for day in range(3))
    starts = tuple(start for opening, closing in published for start in range(opening, closing - 29, 15))
    for shape in RELATIONSHIPS:
        roles, required, optional = roster(shape)
        for density in (0.10, 0.30, 0.55):
            for trial in range(20):
                profiles = {}
                baseline = []
                for person in required:
                    count = rng.randint(1, 3)
                    preferred = set(rng.sample(range(3), count))
                    opening = rng.choice((540, 600, 660, 720, 780))
                    closing = opening + rng.choice((120, 180, 240))
                    for start_day, end_day in published:
                        for minute in range(start_day, end_day, 30):
                            if rng.random() < density:
                                baseline.append(Event(f"{person}-{minute}", minute, 30, (person,)))
                    target_gap = rng.choice((0, 15, 30, 60))
                    profiles[person] = Profile(rate_prefix(3, preferred, opening, closing, (1, 2, 4)),
                                               published, preferred_break=target_gap)
                identifier = f"archive-{shape[0]}-{shape[1]}-{density:.2f}-{trial:02}"
                problem = Problem(identifier, shape, roles, required, optional, (), starts, (), 30, days,
                                  profiles, tuple(baseline), delay_per_day=10)
                yield problem, {"density": density, "trial": trial, "seed": 42}


@dataclass(frozen=True)
class Parameters:
    days: int = 2
    resolution: int = 15
    duration: int = 30
    density: float = 0.25
    optional: int = 0
    flex: float = 0.50
    replacement_count: int = 4
    rates: tuple[int, int, int] = (1, 2, 4)
    preference_diversity: bool = True
    gap_weight: int = 1
    nearby_limit: int = 120
    delay: int = 10
    fixed_move: int = 25
    participant_move: int = 8
    room: bool = True


def random_problem(identifier, shape, seed, params=Parameters()):
    rng = Random(seed)
    roles, required, optional = roster(shape, params.optional)
    days = dates(params.days)
    published = tuple((day * DAY + 540, day * DAY + 1020) for day in range(params.days))
    starts = tuple(start for opening, _ in published
                   for start in range(opening, opening + 240 - params.duration + 1, params.resolution))
    replacements = tuple(published[(index // 8) % params.days][0] + 15 * (index % 8 + 15)
                         for index in range(min(params.replacement_count, params.days * 8)))
    profiles = {}
    baseline = []
    resources = ("classroom",) if params.room else ()
    for person, _ in roles:
        preferred = set(rng.sample(range(params.days), rng.randint(1, params.days)))
        opening = rng.choice((540, 600, 660, 720, 780))
        closing = opening + rng.choice((120, 180, 240))
        for start, end in published:
            for minute in range(start, end, 30):
                occupied = rng.random() < params.density
                flexible = rng.random() < params.flex
                if occupied:
                    baseline.append(Event(f"{person}-{minute}", minute, 30, (person,), flexible=flexible))
        gap = rng.choice((0, 15, 30, 60))
        if not params.preference_diversity:
            preferred, opening, closing, gap = {0}, 600, 780, 15
        profiles[person] = Profile(rate_prefix(params.days, preferred, opening, closing, params.rates),
                                  published, preferred_break=gap, gap_weight=params.gap_weight,
                                  nearby_limit=params.nearby_limit, exception_fee=35)
    if resources:
        baseline.append(Event("room-protected", 660, 30, resources=resources))
    problem = Problem(identifier, shape, roles, required, optional, resources, starts, replacements, params.duration,
        days, profiles, tuple(baseline), move_fixed_cost=params.fixed_move,
        move_participant_cost=params.participant_move, delay_per_day=params.delay)
    return problem


def relocation_witness(shape, scenario):
    roles, required, optional = roster(shape, optional=2)
    outside = "affected-ra"
    roles += ((outside, "Research Assistant"),)
    days = dates(2)
    profiles = {person: Profile(rate_prefix(2, {0}, 540, 720, (1, 2, 4)), ((540, 1020), (1980, 2460)))
                for person, _ in roles}
    people = (required[0], outside)
    block = Event("sole-blocking-meeting", 540, 120, people, ("classroom",), True)
    other = Event("fixed-lecture", 840, 60, (required[-1],))
    values = Problem(f"{scenario}-{shape[0]}-{shape[1]}", shape, roles, required, optional, ("classroom",),
        (540, 570, 600, 630), (660, 690, 720, 900, 990, 2800), 30, days, profiles, (block, other),
        move_fixed_cost=25, move_participant_cost=8, delay_per_day=10)
    if scenario == "protected":
        return replace(values, existing=(replace(block, flexible=False), other))
    if scenario == "no-replacement":
        return replace(values, replacements=(990, 2800))
    if scenario == "two-blockers":
        second = Event("second-blocker", 540, 120, (required[-1],), flexible=True)
        return replace(values, existing=(block, second, other))
    if scenario == "unresolved-required":
        return replace(values, unresolved=frozenset({required[-1]}))
    if scenario == "unresolved-optional":
        return replace(values, unresolved=frozenset({optional[-1]}))
    if scenario == "exception":
        profiles[outside] = replace(profiles[outside], published=((540, 660),), exceptions=((660, 1020),),
                                    exception_fee=40)
    if scenario == "resource-only":
        return replace(values, existing=(replace(block, people=()), other))
    return values


def boundary_problems():
    roles, people, optional = roster((1, 1))
    index = (0,) * 181
    profiles = {person: Profile(index, ((0, 180),), gap_weight=0) for person in people}
    tie = Problem("tie-boundaries", (1, 1), roles, people, optional, (), (150, 0, 60, 30), (), 30,
                  (0,) * 181, profiles, (Event("touching", 30, 30, (people[0],)),))
    zero_day = Event("blocks-earliest-day", 0, 30, (people[0],))
    profile = Profile((0,) * (2 * DAY + 1), ((0, 2 * DAY),), gap_weight=0)
    delay = replace(tie, id="blocked-delay-reference", starts=(DAY + 15, 0, DAY),
        days=dates(2), profiles={person: profile for person in people}, existing=(zero_day,), delay_per_day=17)
    touching_windows = replace(tie, id="separate-published-windows", starts=(10, 70),
        profiles={person: replace(profiles[person], published=((0, 30), (30, 180))) for person in people},
        existing=())
    return tie, delay, touching_windows


def matrix_problems(replicates=4):
    base = Parameters()
    scenarios = {
        "base": base, "sparse": replace(base, density=0.06), "dense": replace(base, density=0.70),
        "short": replace(base, duration=15), "long": replace(base, duration=90),
        "one-day": replace(base, days=1), "four-days": replace(base, days=4),
        "fine-grid": replace(base, resolution=5), "coarse-grid": replace(base, resolution=30),
        "optional-three": replace(base, optional=3), "same-preferences": replace(base, preference_diversity=False),
        "protected": replace(base, flex=0), "mostly-flexible": replace(base, flex=0.9),
        "few-replacements": replace(base, replacement_count=1),
        "more-replacements": replace(base, replacement_count=12), "expensive-move": replace(base, fixed_move=180),
    }
    for index, shape in enumerate(RELATIONSHIPS):
        for scenario, values in scenarios.items():
            for run in range(replicates):
                seed = 20261125 + 100 * index + run
                key = f"{scenario}-{shape[0]}-{shape[1]}-{run}"
                yield random_problem(key, shape, seed, values), scenario, seed, values
        for scenario in ("forced-move", "protected", "no-replacement", "two-blockers", "unresolved-required",
                         "unresolved-optional", "exception", "resource-only"):
            yield relocation_witness(shape, scenario), f"witness-{scenario}", None, None
    for problem in boundary_problems():
        yield problem, problem.id, None, None
