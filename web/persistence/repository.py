"""Database reads/writes and domain DTO mapping, without allocation algorithms."""

import hashlib
import json
import re
import uuid
from collections import defaultdict

from sqlalchemy import func, select, text, update

from .models import ApplicationState, BusySlot, ClassroomSeating, ExamDetails, OrganizationUnit, RequestHistory, RequestParticipant, RequestSlot, Resource, ResourceRequest, Role, User, UserRole
from ..classroom_seating import exam_capacity
from .models import Allocation, AllocationParticipant, AllocationRun, MeetingSuggestion, RequestDecision, SuggestionGroup
from .models import RequestEligibility, AllocationEligibility, Notification
from ..engine_gateway import validate_result


class PersistenceError(RuntimeError):
    pass


class StaleRun(PersistenceError):
    pass


class SubmissionConflict(PersistenceError):
    pass


def validate_unit_hierarchy(parents):
    """Validate a forest iteratively, including long chains and indirect cycles."""
    completed = set()
    for unit in parents:
        path = set()
        current = unit
        while current is not None and current not in completed:
            if current not in parents:
                raise PersistenceError("Organization hierarchy contains an unknown parent.")
            if current in path:
                raise PersistenceError("Organization hierarchy contains a cycle.")
            path.add(current)
            current = parents[current]
        completed.update(path)


def submission_fingerprint(item):
    payload = {key: item[key] for key in ("type", "requesterId", "spaceId", "participantCount", "slots")}
    payload.update({key: item.get(key, "") for key in ("title", "purpose", "requiredFeature", "requiredBuilding")})
    if item.get('facultyDeclaration'):
        payload['facultyDeclaration'] = item['facultyDeclaration']
    if item.get('courseSectionIds'):
        payload['courseSectionIds'] = item['courseSectionIds']
    if item["type"] == "CommitteeMeeting":
        payload["participants"] = [{"userId": entry["userId"], "role": entry.get("role") or "Participant"}
                                   for entry in item.get("participants", [])]
    if item["type"] == "Exam":
        payload["exam"] = {key: item["exam"].get(key, "") for key in ("courseCode", "courseName", "examType")}
        payload["exam"]["canSplitAcrossRooms"] = item["exam"]["canSplitAcrossRooms"]
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def validate_publication(result, snapshot):
    """Verify duplicated result projections agree; do not repeat scheduling rules."""
    validate_result(result, snapshot)
    if result["status"] != "success":
        raise PersistenceError("Cannot publish an unsuccessful engine result.")
    by_request = defaultdict(list)
    spaces = {item["id"]: item for item in snapshot["spaces"]}
    for item in result["allocations"]:
        space = spaces[item["spaceId"]]
        if any(item[key] != space[source] for key, source in
               (("spaceName", "name"), ("spaceType", "type"), ("building", "building"), ("spaceCapacity", "capacity"))):
            raise PersistenceError("Engine resource metadata disagrees with its input snapshot.")
        by_request[item["requestId"]].append(item)
    for decision in result["requestResults"]:
        allocations = by_request[decision["requestId"]]
        if (decision["allocationCount"] != len(allocations)
                or decision["allocationIds"] != [item["allocationId"] for item in allocations]
                or decision["allocatedSpaceIds"] != [item["spaceId"] for item in allocations]
                or decision["assignedParticipants"] != sum(item["assignedParticipants"] for item in allocations)
                or (decision["status"] == "Approved") != bool(allocations)):
            raise PersistenceError("Engine allocation summary disagrees with its allocation rows.")


PROFILE_FIELDS = {"email": "email", "status": "status", "studentNo": "student_no", "program": "program",
                  "yearLevel": "year_level", "title": "title", "officeRoom": "office_room",
                  "assistantType": "assistant_type", "jobTitle": "job_title", "adminLevel": "admin_level"}


def state_row(session, lock=False):
    query = select(ApplicationState).where(ApplicationState.id == 1)
    if lock:
        query = query.with_for_update()
    state = session.scalar(query)
    if state is None:
        raise PersistenceError("Database is not initialized; run Alembic migrations before using the application.")
    return state


def slot_dict(item):
    return {"day": item.day, "startMinutes": item.start_minutes, "endMinutes": item.end_minutes}


def snapshot_from_session(session, strategy, run_id=None, *, for_allocation=True, with_requests=True):
    roles = {item.id: item.name for item in session.scalars(select(Role))}
    unit_records = list(session.scalars(select(OrganizationUnit)))
    validate_unit_hierarchy({item.id: item.parent_id for item in unit_records})
    units = {item.id: item.name for item in unit_records}
    assignments = defaultdict(list)
    for item in session.scalars(select(UserRole).order_by(UserRole.user_id, UserRole.ordinal)):
        assignments[item.user_id].append(roles[item.role_id])
    users = []
    for item in session.scalars(select(User).order_by(User.source_order)):
        users.append({"id": item.id, "name": item.name, "role": roles[item.primary_role_id],
                      "primaryUnit": units.get(item.primary_unit_id, ""), "assignedRoles": assignments[item.id],
                      **{key: getattr(item, column) for key, column in PROFILE_FIELDS.items()}})
    resources = []
    for item, layout in session.execute(select(Resource, ClassroomSeating).outerjoin(
            ClassroomSeating, ClassroomSeating.resource_id == Resource.id).order_by(Resource.source_order)):
        room = {"id": item.id, "name": item.name, "type": item.type, "capacity": item.capacity,
                "building": item.building, "available": item.available,
                "features": {key: getattr(item, key) for key in ("projector", "whiteboard", "computers")}}
        room["examCapacity"] = exam_capacity(item.capacity, layout) if item.type == "Classroom" else 0
        resources.append(room)
    query = select(ResourceRequest).order_by(ResourceRequest.submission_order)
    if for_allocation:
        from ..effective_publication import retirements
        query = query.where(ResourceRequest.id.not_in(select(retirements.c.request_id))).join(RequestEligibility, RequestEligibility.request_id == ResourceRequest.id).where(
            RequestEligibility.status == 'Eligible', RequestEligibility.reviewed_revision == ResourceRequest.revision)
    records = list(session.scalars(query)) if with_requests else []
    keys = [r.id for r in records]
    slots, participants = defaultdict(list), defaultdict(list)
    for item in session.scalars(select(RequestSlot).where(RequestSlot.request_id.in_(keys)).order_by(RequestSlot.request_id, RequestSlot.ordinal)):
        slots[item.request_id].append(slot_dict(item))
    for item in session.scalars(select(RequestParticipant).where(RequestParticipant.request_id.in_(keys)).order_by(RequestParticipant.request_id, RequestParticipant.ordinal)):
        participants[item.request_id].append({"userId": item.user_id, "role": item.role})
    exams = {item.request_id: item for item in session.scalars(select(ExamDetails).where(ExamDetails.request_id.in_(keys)))}
    requests = []
    for item in records:
        if (not slots[item.id] or len(slots[item.id]) > 10000
                or (item.type != "Recurring" and len(slots[item.id]) != 1)
                or (item.type == "Exam") != (item.id in exams)
                or (item.type != "CommitteeMeeting" and participants[item.id])):
            raise PersistenceError(f"Request {item.id} has inconsistent subtype records; repair its data before allocation.")
        request = {"id": item.id, "type": item.type, "requesterId": item.requester_id, "spaceId": item.resource_id,
                   "participantCount": item.participant_count, "title": item.title, "purpose": item.purpose,
                   "requiredFeature": item.required_feature, "requiredBuilding": item.required_building,
                   "slots": slots[item.id]}
        if item.type == "Exam":
            exam = exams[item.id]
            request["exam"] = {"courseCode": exam.course_code, "courseName": exam.course_name,
                               "examType": exam.exam_type, "canSplitAcrossRooms": exam.can_split}
        if item.type == "CommitteeMeeting":
            request["participants"] = participants[item.id]
        requests.append(request)
    busy = [{"userId": item.user_id, "reason": item.reason, "slot": slot_dict(item)}
            for item in session.scalars(select(BusySlot).order_by(BusySlot.source_order))]
    return {"protocolVersion": 1, "runId": run_id or uuid.uuid4().hex, "strategy": strategy,
            "users": users, "spaces": resources, "busySlots": busy, "requests": requests}


def insert_request(session, request, explicit_order=None):
    record = ResourceRequest(type=request["type"], requester_id=request["requesterId"],
                             resource_id=request["spaceId"], participant_count=request["participantCount"],
                             title=request.get("title", ""), purpose=request.get("purpose", ""),
                             required_feature=request.get("requiredFeature", ""), required_building=request.get("requiredBuilding", ""),
                             faculty_declaration=request.get('facultyDeclaration',''))
    if "id" in request:
        record.id = request["id"]
    if explicit_order is not None:
        record.submission_order = explicit_order
    session.add(record)
    session.flush()
    for ordinal, slot in enumerate(request["slots"], 1):
        session.add(RequestSlot(request_id=record.id, ordinal=ordinal, day=slot["day"],
                                start_minutes=slot["startMinutes"], end_minutes=slot["endMinutes"]))
    for ordinal, participant in enumerate(request.get("participants", []), 1):
        session.add(RequestParticipant(request_id=record.id, user_id=participant["userId"], ordinal=ordinal,
                                       role=participant.get("role") or "Participant"))
    if request["type"] == "Exam":
        exam = request["exam"]
        session.add(ExamDetails(request_id=record.id, course_code=exam.get("courseCode", ""),
                                course_name=exam.get("courseName", ""), exam_type=exam.get("examType", ""),
                                can_split=exam["canSplitAcrossRooms"]))
    return record


def save_request_in_session(session, request, submission_key=None):
    """Shared insertion contract; callers own authorization and the transaction."""
    from .validation import validate_request
    state = state_row(session, lock=True)
    if submission_key is not None and (not isinstance(submission_key, str) or not re.fullmatch(r"[0-9a-f]{32}", submission_key)):
        raise PersistenceError("Invalid submission key; reopen the form and retry.")
    validate_request(request, set(session.scalars(select(User.id))), set(session.scalars(select(Resource.id))))
    fingerprint = submission_fingerprint(request) if submission_key else None
    if submission_key:
        previous = session.scalar(select(ResourceRequest).where(ResourceRequest.submission_key == submission_key))
        if previous is not None:
            if previous.submission_fingerprint != fingerprint:
                raise SubmissionConflict("Submission key was already used for different request content. Open a new form.")
            return previous.id
    record = insert_request(session, request)
    record.submission_key, record.submission_fingerprint = submission_key, fingerprint
    session.add(RequestHistory(request_id=record.id, kind="saved", message="Request saved; pending eligibility review. No resource reserved."))
    session.flush()
    session.expire(state, ['input_revision'])
    return record.id


class Repository:
    def __init__(self, database):
        self.database = database

    def snapshot(self):
        from ..academic_eligibility import AllocationInput, assert_legacy_reviewed
        with self.database.transaction(read_only=True) as session:
            state = state_row(session)
            assert_legacy_reviewed(session)
            return AllocationInput(snapshot_from_session(session, state.strategy), self.database, state.input_revision)

    def save_request(self, request, submission_key=None, actor=None):
        with self.database.transaction() as session:
            if actor is not None:
                from ..academic_eligibility import administrator, require_unit_scope
                scope = administrator(session,actor)
            key=save_request_in_session(session, request, submission_key)
            if actor is not None and not scope.global_access:
                owner_unit = session.scalar(select(User.primary_unit_id).where(
                    User.id == session.get(ResourceRequest, key).requester_id))
                require_unit_scope(scope, owner_unit)
            meta=session.get(RequestEligibility,key)
            if actor is not None and meta.origin=='Repository' and meta.version==0:
                meta.origin,meta.submitted_by='Administration',actor
                meta.version+=1
            return key

    def set_strategy(self, strategy):
        from .models import STRATEGIES
        if strategy not in STRATEGIES or strategy == "multi_room_exam_greedy":
            raise PersistenceError("Unknown allocation strategy.")
        with self.database.transaction() as session:
            state = state_row(session, lock=True)
            if state.strategy != strategy:
                state.strategy = strategy
                state.input_revision += 1

    def start_run(self):
        from ..academic_eligibility import AllocationInput, assert_legacy_reviewed
        with self.database.transaction() as session:
            state = state_row(session, lock=True)
            assert_legacy_reviewed(session)
            snapshot = snapshot_from_session(session, state.strategy)
            run = AllocationRun(correlation_id=snapshot["runId"], input_revision=state.input_revision,
                                strategy=state.strategy, snapshot=snapshot)
            session.add(run)
            session.flush()
            for row, eligibility in session.execute(select(ResourceRequest, RequestEligibility).join(
                    RequestEligibility, RequestEligibility.request_id == ResourceRequest.id).where(
                    ResourceRequest.id.in_([r['id'] for r in snapshot['requests']]))):
                session.add(AllocationEligibility(run_id=run.id, request_id=row.id,
                    request_revision=row.revision, eligibility_version=eligibility.version))
            return run.id, AllocationInput(snapshot, self.database, state.input_revision)

    def fail_run(self, run_id, message, superseded=False):
        with self.database.transaction() as session:
            session.execute(update(AllocationRun).where(AllocationRun.id == run_id, AllocationRun.status == "running")
                            .values(status="superseded" if superseded else "failed", error=message))

    def publish_run(self, run_id, result, build):
        with self.database.transaction() as session:
            state = state_row(session, lock=True)
            run = session.get(AllocationRun, run_id)
            if run is None or run.status != "running":
                raise PersistenceError("Allocation run is missing or already completed.")
            if state.input_revision != run.input_revision:
                raise StaleRun("Inputs changed, including eligibility decisions. Retry allocation; previous results remain active.")
            from ..academic_eligibility import assert_legacy_reviewed
            assert_legacy_reviewed(session)
            current = snapshot_from_session(session, run.strategy, run.correlation_id)
            if current != run.snapshot:
                raise StaleRun('Allocation input no longer matches current eligible revisions.')
            proof = {p.request_id:(p.request_revision,p.eligibility_version) for p in session.scalars(
                select(AllocationEligibility).where(AllocationEligibility.run_id == run.id))}
            from ..effective_publication import retirements
            eligible = {r.id:(r.revision,e.version) for r,e in session.execute(select(ResourceRequest,RequestEligibility)
                .join(RequestEligibility,RequestEligibility.request_id == ResourceRequest.id)
                .where(RequestEligibility.status == 'Eligible', RequestEligibility.reviewed_revision == ResourceRequest.revision,
                       ResourceRequest.id.not_in(select(retirements.c.request_id))))}
            if proof != eligible:
                raise StaleRun('Allocation eligibility proof is missing or stale.')
            if state.active_run_id is not None and state.active_run_id > run.id:
                raise StaleRun("A newer allocation run is already active. This older run was not published.")
            validate_publication(result, run.snapshot)
            self._store_publication(session, state, run, result, build)
            outcomes = {item["requestId"]: item["status"] for item in result["requestResults"]}
            notices = []
            for key, owner in session.execute(select(ResourceRequest.id, ResourceRequest.requester_id)
                    .join(RequestEligibility, RequestEligibility.request_id == ResourceRequest.id)
                    .where(ResourceRequest.id.in_(outcomes), RequestEligibility.origin == "Professor",
                           RequestEligibility.submitted_by == ResourceRequest.requester_id)):
                revision, _ = proof[key]
                outcome = ("Resource allocation published" if outcomes[key] == "Approved"
                           else "Published allocation run did not assign a resource")
                history = RequestHistory(request_id=key, run_id=run.id, kind="publication",
                    message=f"{outcome} for request revision {revision} (run {run.id}).")
                notices.append((owner, history))
                session.add(history)
            session.flush()
            session.add_all(Notification(recipient_id=owner, academic_history_id=history.id)
                            for owner, history in notices)

    def _store_publication(self, session, state, run, result, build):
        run_id = run.id
        for ordinal, item in enumerate(result["requestResults"], 1):
            session.add(RequestDecision(run_id=run.id, request_id=item["requestId"], ordinal=ordinal,
                                        status=item["status"], reason=item["rejectionReason"], payload=item))
            session.add(RequestHistory(request_id=item["requestId"], run_id=run.id, kind="decision",
                                       message=item["status"] + (": " + item["rejectionReason"] if item["rejectionReason"] else "")))
        session.flush()
        allocation_records = []
        for item in result["allocations"]:
            slot = item["slot"]
            allocation = Allocation(run_id=run.id, request_id=item["requestId"], engine_id=item["allocationId"],
                                    resource_id=item["spaceId"], day=slot["day"], start_minutes=slot["startMinutes"],
                                    end_minutes=slot["endMinutes"], assigned_participants=item["assignedParticipants"])
            allocation_records.append(allocation)
        session.add_all(allocation_records)
        session.flush()
        for item, allocation in zip(result["allocations"], allocation_records):
            for ordinal, uid in enumerate(item["requiredParticipantIds"], 1):
                session.add(AllocationParticipant(allocation_id=allocation.id, user_id=uid, ordinal=ordinal))
        for ordinal, group in enumerate(result["suggestions"], 1):
            session.add(SuggestionGroup(run_id=run.id, request_id=group["requestId"], ordinal=ordinal))
        session.flush()
        for group in result["suggestions"]:
            for rank, item in enumerate(group["items"], 1):
                slot = item["slot"]
                session.add(MeetingSuggestion(run_id=run.id, request_id=group["requestId"], rank=rank,
                                               resource_id=item["spaceId"], day=slot["day"], start_minutes=slot["startMinutes"],
                                               end_minutes=slot["endMinutes"], score=item["score"], time_distance=item["timeDistanceMinutes"],
                                               day_distance=item["dayDistance"], conflict_count=item["conflictCount"], reason=item["reason"]))
        session.flush()
        run.status, run.build, run.engine_version = "success", build, result["engineVersion"]
        # Changing the validated native pointer captures the effective snapshot in the database.
        session.flush()
        state.active_run_id = run.id
        state.calendar_revision += 1
        session.flush()
        assert_effective_protection(session)

    def read_view(self):
        with self.database.transaction(read_only=True) as session:
            state = state_row(session)
            from ..academic_eligibility import PresentationInput
            snapshot = PresentationInput(snapshot_from_session(session, state.strategy, for_allocation=False))
            document = None
            if state.active_run_id is not None:
                run = session.get(AllocationRun, state.active_run_id)
                if run is None or run.status != "success":
                    raise PersistenceError("Active allocation run is inconsistent; refusing stale-file fallback.")
                document = {"snapshot": run.snapshot, "result": result_from_session(session, run), "build": run.build}
                validate_publication(document["result"], document["snapshot"])
                from ..effective_publication import current
                effective = current(session)
                if effective:
                    document["effective"] = effective_result_view(snapshot, document["result"], effective)
            return snapshot, document, state.active_run_id


def effective_result_view(snapshot, ordinary_result, effective):
    """Presentation rows assembled from the effective set; never persist as native output."""
    items = list(effective["items"].values())
    requests = [item["request"] for item in items]
    ordinary_ids = [fragment["allocationId"] for item in items if item["nativeRun"] for fragment in item["fragments"]]
    next_id = max(ordinary_ids, default=0) + 1
    exam_capacities = {row["allocationId"]: row["spaceExamCapacity"]
                       for row in ordinary_result["allocations"] if "spaceExamCapacity" in row}
    fragments = []
    for item in items:
        for fragment in item["fragments"]:
            if item["candidate"]:
                fragments.append(dict(fragment, allocationId=next_id))
                next_id += 1
            elif fragment["allocationId"] in exam_capacities:
                fragments.append(dict(fragment, spaceExamCapacity=exam_capacities[fragment["allocationId"]]))
            else:
                fragments.append(fragment)
    fragments.sort(key=lambda fragment: fragment["allocationId"])
    decisions = [item["decision"] for item in items]
    rejected = {item["requestId"] for item in decisions if item["status"] == "Rejected"}
    return {"snapshot": dict(snapshot, runId=ordinary_result["runId"], requests=requests), "projection": {
        "allocations": fragments, "requestResults": decisions,
        "suggestions": [item for item in ordinary_result["suggestions"] if item["requestId"] in rejected]}}


def assert_effective_protection(session):
    from ..calendar_service import COMMITMENT_MODELS, assert_commitments_compatible, legacy_intervals
    from ..room_calendar import assert_room_publication
    from ..teaching_calendar import assert_teaching_participants_compatible
    commitments = [row for model in COMMITMENT_MODELS for row in session.scalars(select(model))]
    if commitments:
        intervals, unresolved = legacy_intervals(session, {row.user_id for row in commitments},
            min(row.start_at for row in commitments), max(row.end_at for row in commitments))
        if unresolved:
            raise PersistenceError("University commitments have unresolved dates for confirmed participants. Configure explicit bindings before publishing.")
        assert_commitments_compatible(session, intervals)
    assert_room_publication(session)
    assert_teaching_participants_compatible(session)


def result_from_session(session, run):
    spaces = {item["id"]: item for item in run.snapshot["spaces"]}
    configured = any("examCapacity" in item for item in spaces.values())
    allocations = list(session.scalars(select(Allocation).where(Allocation.run_id == run.id).order_by(Allocation.engine_id)))
    participants = defaultdict(list)
    if allocations:
        for item in session.scalars(select(AllocationParticipant).where(AllocationParticipant.allocation_id.in_([a.id for a in allocations]))
                                   .order_by(AllocationParticipant.allocation_id, AllocationParticipant.ordinal)):
            participants[item.allocation_id].append(item.user_id)
    allocation_results = []
    for item in allocations:
        space = spaces[item.resource_id]
        allocation_results.append({"allocationId": item.engine_id, "requestId": item.request_id, "spaceId": item.resource_id,
                                   "spaceName": space["name"], "spaceType": space["type"], "building": space["building"],
                                   "spaceCapacity": space["capacity"], "slot": slot_dict(item),
                                   "assignedParticipants": item.assigned_participants, "requiredParticipantIds": participants[item.id]})
        if "examCapacity" in space:
            allocation_results[-1]["spaceExamCapacity"] = space["examCapacity"]
    suggestions = defaultdict(list)
    for item in session.scalars(select(MeetingSuggestion).where(MeetingSuggestion.run_id == run.id)
                               .order_by(MeetingSuggestion.request_id, MeetingSuggestion.rank)):
        suggestions[item.request_id].append({"spaceId": item.resource_id, "slot": slot_dict(item), "score": item.score,
                                             "timeDistanceMinutes": item.time_distance, "dayDistance": item.day_distance,
                                             "conflictCount": item.conflict_count, "reason": item.reason})
    groups = session.scalars(select(SuggestionGroup).where(SuggestionGroup.run_id == run.id).order_by(SuggestionGroup.ordinal))
    decisions = list(session.scalars(select(RequestDecision).where(RequestDecision.run_id == run.id).order_by(RequestDecision.ordinal)))
    if any(not isinstance(item.payload, dict) or item.payload.get("status") != item.status
           or item.payload.get("rejectionReason") != item.reason for item in decisions):
        raise PersistenceError("Stored decision projections are inconsistent; refusing publication view.")
    return {"protocolVersion": 1, "engineVersion": run.engine_version, "runId": run.correlation_id, "strategy": run.strategy,
            **({"examCapacitySupported": True} if configured else {}),
            "status": "success", "errors": [], "allocations": allocation_results,
            "requestResults": [item.payload for item in decisions],
            "suggestions": [{"requestId": group.request_id, "items": suggestions[group.request_id]} for group in groups]}


def advance_identity(session, model, column="id"):
    sequence = session.scalar(select(func.pg_get_serial_sequence(model.__tablename__, column)))
    last = session.scalar(select(func.max(getattr(model, column)))) or 0
    session.execute(text("SELECT setval(CAST(:sequence AS regclass), :value, :used)"),
                    {"sequence": sequence, "value": max(last, 1), "used": bool(last)})
