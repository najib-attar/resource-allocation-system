"""Independent CP-SAT assignment, interval conflicts and optional relocation."""

from collections import defaultdict
from dataclasses import dataclass, replace
from time import perf_counter_ns

from ortools.sat.python import cp_model

from .model import FullCalendarScoring, Plan, Score, conflicts, permission_requests


@dataclass(frozen=True)
class CpResult:
    status: str
    score: Score | None
    stages: tuple[dict, ...]
    preparation_ns: int
    solve_ns: int
    feasible: frozenset[Plan] | None = None
    enumeration_status: str | None = None
    enumeration_ns: int | None = None


class AssignmentModel:
    def __init__(self, problem, *, relocate, gap_rule):
        self.model = model = cp_model.CpModel()
        self.starts = {start: model.new_bool_var(f"start_{start}") for start in problem.starts}
        self.moves = {}
        intervals = defaultdict(list)
        model.add_exactly_one(self.starts.values())
        requested = {start: problem.meeting(start) for start in self.starts}
        available = {start: event for start, event in requested.items() if permission_requests(problem, event) is not None}
        blocking = {start: [old for old in problem.existing if conflicts(event, old)]
                    for start, event in requested.items()}

        def add_interval(event, presence, name):
            interval = (model.new_fixed_size_interval_var(event.start, event.duration, name) if presence is None
                        else model.new_optional_fixed_size_interval_var(event.start, event.duration, presence, name))
            for key in event.keys:
                intervals[key].append(interval)

        for start, var in self.starts.items():
            if start in available:
                add_interval(available[start], var, f"meeting_{start}")
            else:
                model.add(var == 0)

        for old in problem.existing:
            relevant = [self.starts[start] for start in available if old in blocking[start]]
            choices = []
            if relocate and old.flexible and relevant:
                for minute in problem.replacements:
                    moved = replace(old, start=minute)
                    if moved.end > problem.horizon or permission_requests(problem, moved) is None:
                        continue
                    choice = self.moves[old.id, minute] = model.new_bool_var(f"move_{old.id}_{minute}")
                    model.add(choice <= sum(relevant))
                    add_interval(moved, choice, f"replacement_{old.id}_{minute}")
                    choices.append(choice)
            if choices:
                keep = model.new_bool_var(f"keep_{old.id}")
                model.add_exactly_one([keep, *choices])
                add_interval(old, keep, f"baseline_{old.id}")
            else:
                add_interval(old, None, f"baseline_{old.id}")
        model.add_at_most_one(self.moves.values())
        for calendar in intervals.values():
            model.add_no_overlap(calendar)

        scorer = FullCalendarScoring(problem, gap_rule=gap_rule)
        costs = []
        for start in available:
            blockers = blocking[start]
            if not blockers:
                costs.append((self.starts[start], scorer.score(Plan(start))))
            elif len(blockers) == 1:
                for (event_id, minute), move in self.moves.items():
                    if event_id == blockers[0].id:
                        joint = model.new_bool_var(f"pair_{start}_{event_id}_{minute}")
                        model.add(joint <= self.starts[start])
                        model.add(joint <= move)
                        model.add(joint >= self.starts[start] + move - 1)
                        costs.append((joint, scorer.score(Plan(start, event_id, minute))))
        costs.sort(key=lambda row: (row[1].plan.start, row[1].plan.moved_id, row[1].plan.replacement))
        variables = [present for present, _ in costs]
        self.scores = {row.plan: row for _, row in costs}
        self.objectives = {
            "total": cp_model.LinearExpr.weighted_sum(variables, [row.total for _, row in costs]),
            "burden": cp_model.LinearExpr.weighted_sum(variables, [row.burden for _, row in costs]),
            "tie": cp_model.LinearExpr.weighted_sum(variables, list(range(len(costs)))),
        }

    def decode(self, solver):
        start, = (minute for minute, var in self.starts.items() if solver.value(var))
        moving = [(event_id, minute) for (event_id, minute), var in self.moves.items() if solver.value(var)]
        return Plan(start, *moving[0]) if moving else Plan(start)


def _solver(seconds):
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = seconds
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = 42
    return solver


class _Enumeration(cp_model.CpSolverSolutionCallback):
    def __init__(self, assignments):
        super().__init__()
        self.assignments = assignments
        self.plans = set()

    def on_solution_callback(self):
        self.plans.add(self.assignments.decode(self))


def optimize(problem, *, relocate=True, fairness_first=False, gap_rule="cutoff", timeout=5.0, verify_set=False):
    if timeout <= 0:
        raise ValueError("Provide a positive solver time limit.")
    if problem.unresolved_required:
        return CpResult("UNRESOLVED_CALENDAR", None, (), 0, 0,
                        frozenset() if verify_set else None, "UNRESOLVED_CALENDAR" if verify_set else None)
    tick = perf_counter_ns()
    assignments = AssignmentModel(problem, relocate=relocate, gap_rule=gap_rule)
    model = assignments.model
    satisfaction = model.clone() if verify_set else None
    started = perf_counter_ns()
    preparation_ns = started - tick
    order = ("burden", "total", "tie") if fairness_first else ("total", "burden", "tie")
    stages = []
    winner = None
    status = "TIME_LIMIT"
    for name in order:
        remaining = timeout - (perf_counter_ns() - started) / 1e9
        if remaining <= 0:
            break
        objective = assignments.objectives[name]
        model.minimize(objective)
        solver = _solver(remaining)
        result = solver.solve(model)
        feasible = result in (cp_model.OPTIMAL, cp_model.FEASIBLE)
        value = solver.value(objective) if feasible else None
        bound = solver.best_objective_bound if feasible or result == cp_model.UNKNOWN else None
        gap = abs(value - bound) if feasible else None
        stages.append(dict(objective=name, status=solver.status_name(result), incumbent=value, bound=bound,
                           absolute_gap=gap, relative_gap=gap / max(1, abs(value)) if feasible else None,
                           seconds=solver.wall_time, branches=solver.num_branches, conflicts=solver.num_conflicts))
        if feasible:
            winner = assignments.scores[assignments.decode(solver)]
        if result != cp_model.OPTIMAL:
            status = solver.status_name(result) if result in (cp_model.INFEASIBLE, cp_model.MODEL_INVALID) else "TIME_LIMIT"
            break
        if name == order[-1]:
            status = "OPTIMAL"
        model.add(objective == value)
    solve_ns = perf_counter_ns() - started
    plans = enumeration_status = enumeration_ns = None
    if satisfaction is not None:
        enum = _Enumeration(assignments)
        solver = _solver(timeout)
        solver.parameters.enumerate_all_solutions = True
        tick = perf_counter_ns()
        result = solver.solve(satisfaction, enum)
        enumeration_ns = perf_counter_ns() - tick
        enumeration_status = solver.status_name(result)
        plans = frozenset(enum.plans)
    return CpResult(status, winner, tuple(stages), preparation_ns, solve_ns, plans, enumeration_status, enumeration_ns)
