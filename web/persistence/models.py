"""Relational records for the existing weekly application, not C++ domain rules."""

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Computed, Date, DateTime, ForeignKey, ForeignKeyConstraint, Identity, Index, Integer, String, Text, UniqueConstraint, Uuid, func, text
from sqlalchemy.dialects.postgresql import ExcludeConstraint, JSONB, TSTZRANGE
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from .effective_schema import register_effective_publication


ROLES = ("Student", "TeachingAssistant", "Staff", "Instructor", "Administrator")
ACADEMIC_LEVELS = ("Undergraduate", "Master's", "PhD")
SUPERVISION_KINDS = ("Academic advising", "Graduation project", "Master's thesis", "PhD supervision")
SUPERVISION_STATES = ("Active", "Completed", "Archived")
STRATEGIES = ("greedy", "priority", "multi_room_exam_greedy", "multi_room_exam_best_fit", "shared_room_exam_best_fit")
REQUEST_TYPES = ("OneTime", "Recurring", "Exam", "CommitteeMeeting")
SPACE_TYPES = ("Classroom", "Laboratory", "MeetingRoom")


class Base(DeclarativeBase):
    pass


register_effective_publication(Base.metadata)


def allowed(column, values):
    return column + " IN (" + ",".join("'" + item + "'" for item in values) + ")"


def slot_checks():
    return (CheckConstraint("day BETWEEN 1 AND 7"),
            CheckConstraint("start_minutes >= 0 AND start_minutes < end_minutes AND end_minutes <= 1440"))


class Role(Base):
    __tablename__ = "role"
    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)


class OrganizationUnit(Base):
    __tablename__ = "organization_unit"
    __table_args__ = (CheckConstraint("parent_id IS NULL OR parent_id <> id"),)
    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True)
    unit_type: Mapped[str | None] = mapped_column(String(100))
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("organization_unit.id"), index=True)


class User(Base):
    __tablename__ = "university_user"
    __table_args__ = (CheckConstraint("id > 0"), CheckConstraint("year_level >= 0"), CheckConstraint("source_order > 0", name="ck_user_source_order"))
    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    source_order: Mapped[int] = mapped_column(Integer, unique=True)
    name: Mapped[str] = mapped_column(Text)
    primary_role_id: Mapped[int] = mapped_column(ForeignKey("role.id"), index=True)
    primary_unit_id: Mapped[int | None] = mapped_column(ForeignKey("organization_unit.id"), index=True)
    email: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(Text, default="active")
    student_no: Mapped[str] = mapped_column(Text, default="")
    program: Mapped[str] = mapped_column(Text, default="")
    year_level: Mapped[int] = mapped_column(Integer, default=0)
    title: Mapped[str] = mapped_column(Text, default="")
    office_room: Mapped[str] = mapped_column(Text, default="")
    assistant_type: Mapped[str] = mapped_column(Text, default="")
    job_title: Mapped[str] = mapped_column(Text, default="")
    admin_level: Mapped[str] = mapped_column(Text, default="")


Index("ix_university_user_meeting_name", func.lower(User.name).label("meeting_name"),
      postgresql_using="gin", postgresql_ops={"meeting_name": "public.gin_trgm_ops"})
Index("ix_university_user_meeting_email", func.lower(User.email))
Index("ix_university_user_student_no", User.student_no)


class UserAcademicProfile(Base):
    __tablename__ = "user_academic_profile"
    __table_args__ = (
        CheckConstraint("academic_level IN ('Undergraduate', 'Master''s', 'PhD')", name="ck_user_academic_level"),
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("university_user.id", ondelete="CASCADE"), primary_key=True)
    academic_level: Mapped[str] = mapped_column(String(13))


class UserRole(Base):
    __tablename__ = "user_role"
    __table_args__ = (UniqueConstraint("user_id", "ordinal"), CheckConstraint("ordinal > 0", name="ck_user_role_ordinal"))
    user_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), primary_key=True)
    role_id: Mapped[int] = mapped_column(ForeignKey("role.id"), primary_key=True, index=True)
    ordinal: Mapped[int] = mapped_column(Integer)


class Supervision(Base):
    __tablename__ = "supervision"
    __table_args__ = (
        CheckConstraint("kind IN ('Academic advising', 'Graduation project', 'Master''s thesis', 'PhD supervision', 'Research project')",
                        name="ck_supervision_kind"),
        CheckConstraint("char_length(btrim(title)) > 0 AND revision > 0", name="ck_supervision_content"),
        CheckConstraint(
            "(status = 'Active' AND completed_at IS NULL AND archived_at IS NULL) OR "
            "(status = 'Completed' AND completed_at IS NOT NULL AND archived_at IS NULL) OR "
            "(status = 'Archived' AND archived_at IS NOT NULL)",
            name="ck_supervision_lifecycle"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    kind: Mapped[str] = mapped_column(String(24))
    collaboration: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    primary_advisor_id: Mapped[int | None] = mapped_column(ForeignKey("university_user.id"))
    description: Mapped[str] = mapped_column(String(4000), server_default="")
    title: Mapped[str] = mapped_column(String(160))
    notes: Mapped[str] = mapped_column(String(4000), server_default="")
    status: Mapped[str] = mapped_column(String(12), server_default="Active")
    revision: Mapped[int] = mapped_column(Integer, server_default="1")
    created_by: Mapped[int] = mapped_column(ForeignKey("university_user.id"), index=True)
    updated_by: Mapped[int] = mapped_column(ForeignKey("university_user.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SupervisionMember(Base):
    __tablename__ = "supervision_member"
    __table_args__ = (
        CheckConstraint("side IN ('student', 'supervisor')", name="ck_supervision_member_side"),
    )

    supervision_id: Mapped[int] = mapped_column(ForeignKey("supervision.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), primary_key=True, index=True)
    side: Mapped[str] = mapped_column(String(10))


class SupervisionFile(Base):
    __tablename__ = "supervision_file"
    __table_args__ = (CheckConstraint("octet_length(content) BETWEEN 1 AND 2097152",
                                      name="ck_supervision_file_size"),)
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    supervision_id: Mapped[int] = mapped_column(ForeignKey("supervision.id"), index=True)
    uploaded_by: Mapped[int] = mapped_column(ForeignKey("university_user.id"))
    filename: Mapped[str] = mapped_column(String(120))
    content: Mapped[bytes] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SupervisionProposal(Base):
    __tablename__ = "supervision_proposal"
    __table_args__ = (
        CheckConstraint("action IN ('register', 'roster', 'complete')", name="ck_supervision_proposal_action"),
        CheckConstraint("status IN ('Pending', 'Approved', 'Rejected', 'Declined')", name="ck_supervision_proposal_status"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    supervision_id: Mapped[int | None] = mapped_column(ForeignKey("supervision.id"), index=True)
    proposer_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"))
    action: Mapped[str] = mapped_column(String(12))
    payload: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(12), server_default="Pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SupervisionAudit(Base):
    __tablename__ = "supervision_audit"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    supervision_id: Mapped[int | None] = mapped_column(ForeignKey("supervision.id"), index=True)
    proposal_id: Mapped[int | None] = mapped_column(ForeignKey("supervision_proposal.id"), index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"))
    action: Mapped[str] = mapped_column(String(16))
    snapshot: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ResearchTask(Base):
    __tablename__ = "research_task"
    __table_args__ = (
        CheckConstraint("char_length(btrim(title)) > 0", name="ck_research_task_title"),
        CheckConstraint("revision > 0", name="ck_research_task_revision"),
    )
    owner_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), primary_key=True)
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    title: Mapped[str] = mapped_column(String(160))
    due_date: Mapped[date | None] = mapped_column(Date)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revision: Mapped[int] = mapped_column(Integer, server_default="1")


DELEGATED_STATES = ("Pending", "In Progress", "Completed", "Cancelled")
DELEGATED_EVENTS = ("Assigned", "Revised", "Started", "Completed", "Cancelled")
ACADEMIC_TASK_STATES = ("Submitted", "Revision Requested")
ACADEMIC_TASK_EVENTS = ("Submitted", "Feedback", "Revision Requested", "Progress update", "Reply")


class ResearchAssociation(Base):
    __tablename__ = "research_association"
    __table_args__ = (
        CheckConstraint("professor_id <> assistant_id", name="ck_research_association_parties"),
        CheckConstraint("(revoked_by IS NULL) = (revoked_at IS NULL)", name="ck_research_association_revocation"),
        Index("uq_research_association_active", "professor_id", "assistant_id", unique=True,
              postgresql_where=text("revoked_at IS NULL")),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    professor_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"))
    assistant_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), index=True)
    created_by: Mapped[int] = mapped_column(ForeignKey("university_user.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_by: Mapped[int | None] = mapped_column(ForeignKey("university_user.id"), index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DelegatedResearchTask(Base):
    __tablename__ = "delegated_research_task"
    __table_args__ = (
        UniqueConstraint("association_id", "submission_key"),
        UniqueConstraint("supervision_id", "submission_key"),
        CheckConstraint("num_nonnulls(association_id, supervision_id) = 1", name="ck_delegated_task_context"),
        CheckConstraint(allowed("status", DELEGATED_STATES) + " OR (supervision_id IS NOT NULL AND "
                        + allowed("status", ACADEMIC_TASK_STATES) + ")", name="ck_delegated_research_task_status"),
        CheckConstraint("revision > 0 AND char_length(btrim(title)) > 0 AND char_length(btrim(description)) BETWEEN 1 AND 4000",
                        name="ck_delegated_research_task_values"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    association_id: Mapped[int | None] = mapped_column(ForeignKey("research_association.id"))
    supervision_id: Mapped[int | None] = mapped_column(ForeignKey("supervision.id"))
    submission_key: Mapped[UUID] = mapped_column(Uuid)
    title: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text)
    due_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), server_default="Pending")
    revision: Mapped[int] = mapped_column(Integer, server_default="1")


class DelegatedTaskAssignee(Base):
    __tablename__ = "delegated_task_assignee"
    task_id: Mapped[int] = mapped_column(ForeignKey("delegated_research_task.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), primary_key=True, index=True)


class DelegatedTaskAttachment(Base):
    __tablename__ = "delegated_task_attachment"
    __table_args__ = (CheckConstraint("octet_length(content) BETWEEN 1 AND 2097152",
                                     name="ck_delegated_attachment_size"),)
    event_id: Mapped[int] = mapped_column(ForeignKey("delegated_research_event.id"), primary_key=True)
    filename: Mapped[str] = mapped_column(String(120))
    content: Mapped[bytes] = mapped_column()


class DelegatedResearchEvent(Base):
    __tablename__ = "delegated_research_event"
    __table_args__ = (
        UniqueConstraint("task_id", "revision"),
        CheckConstraint(allowed("kind", DELEGATED_EVENTS + ACADEMIC_TASK_EVENTS), name="ck_delegated_research_event_kind"),
        CheckConstraint("revision > 0", name="ck_delegated_research_event_revision"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("delegated_research_task.id"))
    revision: Mapped[int] = mapped_column(Integer)
    actor_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    snapshot: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Resource(Base):
    __tablename__ = "resource"
    __table_args__ = (CheckConstraint("id > 0 AND capacity > 0"), CheckConstraint(allowed("type", SPACE_TYPES)), CheckConstraint("source_order > 0", name="ck_resource_source_order"))
    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    source_order: Mapped[int] = mapped_column(Integer, unique=True)
    type: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(Text)
    capacity: Mapped[int] = mapped_column(Integer)
    building: Mapped[str] = mapped_column(Text, default="")
    projector: Mapped[bool] = mapped_column(Boolean, default=False)
    whiteboard: Mapped[bool] = mapped_column(Boolean, default=False)
    computers: Mapped[bool] = mapped_column(Boolean, default=False)
    available: Mapped[bool] = mapped_column(Boolean, default=True)


class ClassroomSeating(Base):
    __tablename__ = "classroom_seating"
    __table_args__ = (
        CheckConstraint("empty_seats BETWEEN 0 AND 20", name="ck_classroom_seating_spacing"),
        CheckConstraint("jsonb_typeof(rows) = 'array' AND jsonb_array_length(rows) BETWEEN 1 AND 200",
                        name="ck_classroom_seating_rows"),
    )
    resource_id: Mapped[int] = mapped_column(ForeignKey("resource.id", ondelete="CASCADE"), primary_key=True)
    rows: Mapped[list] = mapped_column(JSONB)
    empty_seats: Mapped[int] = mapped_column(Integer, server_default="1")


class ResourceRequest(Base):
    __tablename__ = "resource_request"
    __table_args__ = (CheckConstraint("id > 0 AND participant_count > 0 AND revision > 0"), CheckConstraint(allowed("type", REQUEST_TYPES)), CheckConstraint("submission_order > 0", name="ck_request_submission_order"),
                      CheckConstraint("(submission_key IS NULL AND submission_fingerprint IS NULL) OR (submission_key IS NOT NULL AND submission_fingerprint IS NOT NULL AND submission_key ~ '^[0-9a-f]{32}$' AND submission_fingerprint ~ '^[0-9a-f]{64}$')", name="ck_submission_identity"),
                      CheckConstraint("NOT calendar_public OR type <> 'CommitteeMeeting'", name="ck_calendar_public_request_type"))
    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    submission_order: Mapped[int] = mapped_column(BigInteger, Identity(), unique=True)
    type: Mapped[str] = mapped_column(String(30))
    requester_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), index=True)
    resource_id: Mapped[int] = mapped_column(ForeignKey("resource.id"), index=True)
    participant_count: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(Text, default="")
    purpose: Mapped[str] = mapped_column(Text, default="")
    required_feature: Mapped[str] = mapped_column(Text, default="")
    required_building: Mapped[str] = mapped_column(Text, default="")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    submission_key: Mapped[str | None] = mapped_column(String(32), unique=True)
    submission_fingerprint: Mapped[str | None] = mapped_column(String(64))
    calendar_public: Mapped[bool] = mapped_column(Boolean, server_default="false")
    academic_instructor_id: Mapped[int | None] = mapped_column(ForeignKey("university_user.id"), index=True)
    faculty_declaration: Mapped[str] = mapped_column(Text, server_default="")


ELIGIBILITY_STATES = ('Pending Eligibility Review', 'Eligible', 'Eligibility Rejected')
ELIGIBILITY_ORIGINS = ('Legacy', 'Repository', 'Import', 'Demo', 'Professor', 'Administration')


class RequestEligibility(Base):
    __tablename__ = 'request_eligibility'
    __table_args__ = (
        CheckConstraint(allowed('status', ELIGIBILITY_STATES), name='ck_eligibility_status'),
        CheckConstraint(allowed('origin', ELIGIBILITY_ORIGINS), name='ck_eligibility_origin'),
        CheckConstraint('version >= 0', name='ck_eligibility_version'),
        CheckConstraint("origin <> 'Professor' OR submitted_by IS NOT NULL", name='ck_eligibility_submitter'),
        CheckConstraint("(status = 'Pending Eligibility Review' AND reviewed_revision IS NULL AND reviewer_id IS NULL AND decided_at IS NULL) OR "
            "(status <> 'Pending Eligibility Review' AND reviewed_revision > 0 AND reviewer_id IS NOT NULL AND decided_at IS NOT NULL AND length(btrim(reason)) BETWEEN 1 AND 2000)", name='ck_eligibility_decision'))
    request_id: Mapped[int] = mapped_column(ForeignKey('resource_request.id'), primary_key=True)
    origin: Mapped[str] = mapped_column(String(24), server_default='Repository')
    submitted_by: Mapped[int | None] = mapped_column(ForeignKey('university_user.id'), index=True)
    legacy_revision: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(40), server_default='Pending Eligibility Review', index=True)
    version: Mapped[int] = mapped_column(Integer, server_default='0')
    reviewed_revision: Mapped[int | None] = mapped_column(Integer)
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey('university_user.id'), index=True)
    reason: Mapped[str] = mapped_column(Text, server_default='')
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EligibilityEvent(Base):
    __tablename__ = 'eligibility_event'
    __table_args__ = (UniqueConstraint('request_id', 'version', name='uq_eligibility_event_version'),)
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey('resource_request.id'), index=True)
    version: Mapped[int] = mapped_column(Integer)
    request_revision: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(40))
    origin: Mapped[str] = mapped_column(String(24))
    actor_id: Mapped[int | None] = mapped_column(ForeignKey('university_user.id'), index=True)
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AllocationEligibility(Base):
    __tablename__ = 'allocation_eligibility'
    run_id: Mapped[int] = mapped_column(ForeignKey('allocation_run.id'), primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey('resource_request.id'), primary_key=True, index=True)
    request_revision: Mapped[int] = mapped_column(Integer)
    eligibility_version: Mapped[int] = mapped_column(Integer)


class RequestSlot(Base):
    __tablename__ = "request_slot"
    __table_args__ = (*slot_checks(), CheckConstraint("ordinal > 0", name="ck_request_slot_ordinal"))
    request_id: Mapped[int] = mapped_column(ForeignKey("resource_request.id"), primary_key=True)
    ordinal: Mapped[int] = mapped_column(Integer, primary_key=True)
    day: Mapped[int] = mapped_column(Integer)
    start_minutes: Mapped[int] = mapped_column(Integer)
    end_minutes: Mapped[int] = mapped_column(Integer)


class ExamDetails(Base):
    __tablename__ = "exam_details"
    request_id: Mapped[int] = mapped_column(ForeignKey("resource_request.id"), primary_key=True)
    course_code: Mapped[str] = mapped_column(Text, default="")
    course_name: Mapped[str] = mapped_column(Text, default="")
    exam_type: Mapped[str] = mapped_column(Text, default="")
    can_split: Mapped[bool] = mapped_column(Boolean, default=False)


class RequestParticipant(Base):
    __tablename__ = "request_participant"
    __table_args__ = (UniqueConstraint("request_id", "ordinal"), CheckConstraint("ordinal > 0", name="ck_request_participant_ordinal"))
    request_id: Mapped[int] = mapped_column(ForeignKey("resource_request.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), primary_key=True, index=True)
    ordinal: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(Text, default="Participant")


class BusySlot(Base):
    __tablename__ = "busy_slot"
    __table_args__ = (*slot_checks(), CheckConstraint("source_order > 0", name="ck_busy_source_order"))
    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), index=True)
    source_order: Mapped[int] = mapped_column(Integer, unique=True)
    day: Mapped[int] = mapped_column(Integer)
    start_minutes: Mapped[int] = mapped_column(Integer)
    end_minutes: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(Text, default="")


class AllocationRun(Base):
    __tablename__ = "allocation_run"
    __table_args__ = (CheckConstraint(allowed("status", ("running", "success", "failed", "superseded"))), CheckConstraint(allowed("strategy", STRATEGIES)), CheckConstraint("input_revision >= 0", name="ck_run_input_revision"))
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    correlation_id: Mapped[str] = mapped_column(String(32), unique=True)
    input_revision: Mapped[int] = mapped_column(BigInteger)
    strategy: Mapped[str] = mapped_column(String(50))
    status: Mapped[str] = mapped_column(String(20), default="running", index=True)
    snapshot: Mapped[dict] = mapped_column(JSONB)
    build: Mapped[dict] = mapped_column(JSONB, default=dict)
    engine_version: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ApplicationState(Base):
    __tablename__ = "application_state"
    __table_args__ = (CheckConstraint("id = 1 AND input_revision >= 0"), CheckConstraint(allowed("strategy", STRATEGIES)),
                      CheckConstraint("waiting_notice_minutes > 0", name="ck_waiting_notice"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    input_revision: Mapped[int] = mapped_column(BigInteger, default=0)
    strategy: Mapped[str] = mapped_column(String(50), default="greedy")
    active_run_id: Mapped[int | None] = mapped_column(ForeignKey("allocation_run.id"))
    active_publication_id: Mapped[int | None] = mapped_column(ForeignKey("effective_publication.id"), deferred=True)
    calendar_revision: Mapped[int] = mapped_column(BigInteger, server_default="0")
    waiting_notice_minutes: Mapped[int | None] = mapped_column(Integer)
    recurring_limits: Mapped[dict] = mapped_column(JSONB, server_default="'{}'::jsonb")
    reservation_priorities: Mapped[list] = mapped_column(JSONB, server_default="'[]'::jsonb")
    operating_hours: Mapped[dict] = mapped_column(JSONB, server_default="'{}'::jsonb")


class RequestDecision(Base):
    __tablename__ = "request_decision"
    __table_args__ = (CheckConstraint(allowed("status", ("Approved", "Rejected"))),
                      UniqueConstraint("run_id", "ordinal", name="uq_decision_order"), CheckConstraint("ordinal > 0", name="ck_decision_ordinal"))
    run_id: Mapped[int] = mapped_column(ForeignKey("allocation_run.id"), primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("resource_request.id"), primary_key=True, index=True)
    ordinal: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict] = mapped_column(JSONB)


class Allocation(Base):
    __tablename__ = "allocation"
    __table_args__ = (ForeignKeyConstraint(["run_id", "request_id"], ["request_decision.run_id", "request_decision.request_id"]),
                      UniqueConstraint("run_id", "engine_id"), CheckConstraint("assigned_participants > 0"), *slot_checks(),
                      Index("ix_allocation_decision", "run_id", "request_id"), CheckConstraint("engine_id >= 0", name="ck_allocation_engine_id"))
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    run_id: Mapped[int] = mapped_column(BigInteger)
    request_id: Mapped[int] = mapped_column(Integer, index=True)
    engine_id: Mapped[int] = mapped_column(Integer)
    resource_id: Mapped[int] = mapped_column(ForeignKey("resource.id"), index=True)
    day: Mapped[int] = mapped_column(Integer)
    start_minutes: Mapped[int] = mapped_column(Integer)
    end_minutes: Mapped[int] = mapped_column(Integer)
    assigned_participants: Mapped[int] = mapped_column(Integer)


class AllocationParticipant(Base):
    __tablename__ = "allocation_participant"
    __table_args__ = (CheckConstraint("ordinal >= 0", name="ck_allocation_participant_ordinal"),)
    allocation_id: Mapped[int] = mapped_column(ForeignKey("allocation.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), primary_key=True, index=True)
    ordinal: Mapped[int] = mapped_column(Integer, server_default="0")


class SuggestionGroup(Base):
    __tablename__ = "suggestion_group"
    __table_args__ = (ForeignKeyConstraint(["run_id", "request_id"], ["request_decision.run_id", "request_decision.request_id"]),
                      UniqueConstraint("run_id", "ordinal", name="uq_suggestion_group_order"), CheckConstraint("ordinal > 0", name="ck_suggestion_group_ordinal"))
    run_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    request_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ordinal: Mapped[int] = mapped_column(Integer)


class MeetingSuggestion(Base):
    __tablename__ = "meeting_suggestion"
    __table_args__ = (ForeignKeyConstraint(["run_id", "request_id"], ["suggestion_group.run_id", "suggestion_group.request_id"]), *slot_checks(),
                      CheckConstraint("rank > 0 AND score >= 0 AND time_distance >= 0 AND day_distance >= 0 AND conflict_count >= 0", name="ck_suggestion_scores"))
    run_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    request_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    rank: Mapped[int] = mapped_column(Integer, primary_key=True)
    resource_id: Mapped[int] = mapped_column(ForeignKey("resource.id"), index=True)
    day: Mapped[int] = mapped_column(Integer)
    start_minutes: Mapped[int] = mapped_column(Integer)
    end_minutes: Mapped[int] = mapped_column(Integer)
    score: Mapped[int] = mapped_column(Integer)
    time_distance: Mapped[int] = mapped_column(Integer)
    day_distance: Mapped[int] = mapped_column(Integer)
    conflict_count: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(Text)


class RequestHistory(Base):
    __tablename__ = "request_history"
    __table_args__ = (Index("uq_request_history_publication", "run_id", "request_id", unique=True,
                            postgresql_where=text("kind = 'publication'")),)
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("resource_request.id"), index=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("allocation_run.id"), index=True)
    kind: Mapped[str] = mapped_column(String(30))
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RequestWithdrawal(Base):
    __tablename__ = "request_withdrawal"
    __table_args__ = (CheckConstraint("request_revision > 0", name="ck_request_withdrawal_revision"),)
    request_id: Mapped[int] = mapped_column(ForeignKey("resource_request.id"), primary_key=True)
    request_revision: Mapped[int] = mapped_column(Integer)


class AcademicRequestSection(Base):
    __tablename__ = "academic_request_section"
    request_id: Mapped[int] = mapped_column(ForeignKey("resource_request.id"), primary_key=True)
    section_id: Mapped[int] = mapped_column(ForeignKey("course_section.id"), primary_key=True, index=True)


class SchedulingPreferenceRevision(Base):
    __tablename__ = "scheduling_preference_revision"
    __table_args__ = (
        CheckConstraint("revision > 0 AND contract_version > 0", name="ck_preference_revision"),
        CheckConstraint("status IN ('configured','deactivated')", name="ck_preference_status"),
        CheckConstraint("(status = 'deactivated' AND timezone IS NULL AND effective_from IS NULL AND effective_until IS NULL "
                        "AND preferred_weekdays IS NULL AND preferred_windows IS NULL AND gap_indifferent IS NULL AND desired_gap_minutes IS NULL) OR "
                        "(status = 'configured' AND timezone IS NOT NULL AND effective_from IS NOT NULL AND effective_until IS NOT NULL "
                        "AND preferred_weekdays IS NOT NULL AND preferred_windows IS NOT NULL AND gap_indifferent IS NOT NULL "
                        "AND ((gap_indifferent AND desired_gap_minutes IS NULL) OR (NOT gap_indifferent AND desired_gap_minutes IS NOT NULL)))",
                        name="ck_preference_shape"),
        CheckConstraint("octet_length(timezone) BETWEEN 1 AND 256", name="ck_preference_timezone"),
        CheckConstraint("effective_from >= DATE '1970-01-01' AND effective_from <= effective_until AND effective_until < DATE '2100-01-01'",
                        name="ck_preference_dates"),
        CheckConstraint("jsonb_typeof(preferred_weekdays) = 'array' AND jsonb_array_length(preferred_weekdays) <= 7 "
                        "AND '[1,2,3,4,5,6,7]'::jsonb @> preferred_weekdays", name="ck_preference_weekdays"),
        CheckConstraint("jsonb_typeof(preferred_windows) = 'array' AND jsonb_array_length(preferred_windows) <= 64 "
                        "AND octet_length(preferred_windows::text) <= 16384", name="ck_preference_windows"),
        CheckConstraint("desired_gap_minutes BETWEEN 0 AND 1440", name="ck_preference_gap"),
    )
    owner_id: Mapped[int] = mapped_column(ForeignKey("university_user.id", ondelete="RESTRICT"), primary_key=True)
    revision: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    contract_version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20))
    timezone: Mapped[str | None] = mapped_column(String(256))
    effective_from: Mapped[date | None] = mapped_column(Date)
    effective_until: Mapped[date | None] = mapped_column(Date)
    preferred_weekdays: Mapped[list | None] = mapped_column(JSONB(none_as_null=True))
    preferred_windows: Mapped[list | None] = mapped_column(JSONB(none_as_null=True))
    gap_indifferent: Mapped[bool | None] = mapped_column(Boolean)
    desired_gap_minutes: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())


class SchedulingCostPolicyAuthorityRevision(Base):
    __tablename__ = 'scheduling_cost_policy_authority_revision'
    __table_args__ = (
        CheckConstraint("capability IN ('propose','approve','audit')", name='ck_cost_authority_capability'),
        CheckConstraint("decision IN ('Granted','Revoked')", name='ck_cost_authority_decision'),
        CheckConstraint('revision > 0', name='ck_cost_authority_revision'),
        CheckConstraint("isfinite(effective_from) AND isfinite(effective_until) AND effective_from < effective_until", name='ck_cost_authority_effective'),
        CheckConstraint('length(btrim(reason)) BETWEEN 1 AND 2000', name='ck_cost_authority_reason'),
        CheckConstraint('octet_length(authorization_ref) BETWEEN 1 AND 256 AND length(btrim(authorization_ref)) > 0', name='ck_cost_authority_reference'),
    )
    user_id: Mapped[int] = mapped_column(ForeignKey('university_user.id', ondelete='RESTRICT'), primary_key=True)
    capability: Mapped[str] = mapped_column(String(16), primary_key=True)
    revision: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    decision: Mapped[str] = mapped_column(String(12))
    actor_id: Mapped[int] = mapped_column(ForeignKey('university_user.id', ondelete='RESTRICT'), index=True)
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    effective_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str] = mapped_column(Text)
    authorization_ref: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())


class SchedulingCostPolicyRevision(Base):
    __tablename__ = 'scheduling_cost_policy_revision'
    __table_args__ = (
        Index('ix_cost_revision_proposer', 'proposer_id', 'proposer_capability', 'proposer_authority_revision'),
        ForeignKeyConstraint(('proposer_id', 'proposer_capability', 'proposer_authority_revision'),
            ('scheduling_cost_policy_authority_revision.user_id', 'scheduling_cost_policy_authority_revision.capability',
             'scheduling_cost_policy_authority_revision.revision'), ondelete='RESTRICT'),
        CheckConstraint("policy_id = 'university' AND revision > 0", name='ck_cost_policy_identity'),
        CheckConstraint("contract_version = 1 AND objective_version = 1 AND engine_operation = 'cdmcs_schedule_v1' "
            "AND objective_model = 'V15_restricted_one_blocking_move' AND rate_model = 'weekday_window_tiers_v1'", name='ck_cost_policy_model'),
        CheckConstraint("proposer_capability = 'propose' AND proposer_authority_revision > 0", name='ck_cost_policy_proposer'),
        CheckConstraint("isfinite(effective_from) AND isfinite(effective_until) AND effective_from >= TIMESTAMPTZ '1970-01-01 00:00:00+00' "
            "AND effective_until < TIMESTAMPTZ '2100-01-01 00:00:00+00' AND effective_from < effective_until", name='ck_cost_policy_effective'),
        CheckConstraint('preferred_rate BETWEEN 0 AND outside_window_rate AND outside_window_rate <= outside_day_rate AND outside_day_rate <= 100000000', name='ck_cost_policy_rates'),
        CheckConstraint('gap_weight BETWEEN 0 AND 100000 AND nearby_limit BETWEEN 0 AND 10080', name='ck_cost_policy_gap'),
        CheckConstraint('exception_fee BETWEEN 0 AND 10000000 AND move_fixed_cost BETWEEN 0 AND 10000000 '
                        'AND move_participant_cost BETWEEN 0 AND 10000000 AND delay_per_day BETWEEN 0 AND 10000000', name='ck_cost_policy_fees'),
        CheckConstraint("content_digest ~ '^[0-9a-f]{64}$'", name='ck_cost_policy_digest'),
        *(CheckConstraint(f'octet_length({key}) BETWEEN 1 AND 256 AND length(btrim({key})) > 0', name='ck_cost_policy_' + key)
          for key in ('timezone', 'cost_unit', 'calibration_ref', 'provenance_ref')),
        CheckConstraint("provenance_type = 'institutional_policy'", name='ck_cost_policy_provenance'),
    )
    policy_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    revision: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    contract_version: Mapped[int] = mapped_column(Integer)
    objective_version: Mapped[int] = mapped_column(Integer)
    engine_operation: Mapped[str] = mapped_column(String(32))
    objective_model: Mapped[str] = mapped_column(String(64))
    rate_model: Mapped[str] = mapped_column(String(64))
    timezone: Mapped[str] = mapped_column(String(256))
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    effective_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cost_unit: Mapped[str] = mapped_column(Text)
    calibration_ref: Mapped[str] = mapped_column(Text)
    provenance_type: Mapped[str] = mapped_column(String(32))
    provenance_ref: Mapped[str] = mapped_column(Text)
    content_digest: Mapped[str] = mapped_column(String(64))
    preferred_rate: Mapped[int] = mapped_column(Integer)
    outside_window_rate: Mapped[int] = mapped_column(Integer)
    outside_day_rate: Mapped[int] = mapped_column(Integer)
    gap_weight: Mapped[int] = mapped_column(Integer)
    nearby_limit: Mapped[int] = mapped_column(Integer)
    exception_fee: Mapped[int] = mapped_column(Integer)
    move_fixed_cost: Mapped[int] = mapped_column(Integer)
    move_participant_cost: Mapped[int] = mapped_column(Integer)
    delay_per_day: Mapped[int] = mapped_column(Integer)
    proposer_id: Mapped[int] = mapped_column(ForeignKey('university_user.id', ondelete='RESTRICT'))
    proposer_capability: Mapped[str] = mapped_column(String(16))
    proposer_authority_revision: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())


class SchedulingCostPolicyEvent(Base):
    __tablename__ = 'scheduling_cost_policy_event'
    __table_args__ = (
        Index('ix_cost_event_actor', 'actor_id', 'actor_capability', 'authority_revision'),
        Index('ix_cost_event_policy', 'policy_id', 'policy_revision'),
        ForeignKeyConstraint(('policy_id', 'policy_revision'),
            ('scheduling_cost_policy_revision.policy_id', 'scheduling_cost_policy_revision.revision'), ondelete='RESTRICT'),
        ForeignKeyConstraint(('actor_id', 'actor_capability', 'authority_revision'),
            ('scheduling_cost_policy_authority_revision.user_id', 'scheduling_cost_policy_authority_revision.capability',
             'scheduling_cost_policy_authority_revision.revision'), ondelete='RESTRICT'),
        CheckConstraint("event_type IN ('Approved','Rejected','Activated','Deactivated')", name='ck_cost_event_type'),
        CheckConstraint("actor_capability = 'approve' AND authority_revision > 0 AND head_version > 0", name='ck_cost_event_actor'),
        CheckConstraint("(event_type IN ('Approved','Rejected') AND preceding_event_id IS NULL) OR "
                        "(event_type IN ('Activated','Deactivated') AND preceding_event_id IS NOT NULL)", name='ck_cost_event_link'),
        CheckConstraint('length(btrim(reason)) BETWEEN 1 AND 2000', name='ck_cost_event_reason'),
        UniqueConstraint('head_version', name='uq_cost_event_head'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    policy_id: Mapped[str] = mapped_column(String(32))
    policy_revision: Mapped[int] = mapped_column(BigInteger)
    event_type: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[int] = mapped_column(ForeignKey('university_user.id', ondelete='RESTRICT'))
    actor_capability: Mapped[str] = mapped_column(String(16))
    authority_revision: Mapped[int] = mapped_column(BigInteger)
    head_version: Mapped[int] = mapped_column(BigInteger)
    preceding_event_id: Mapped[int | None] = mapped_column(ForeignKey('scheduling_cost_policy_event.id', ondelete='RESTRICT'), index=True)
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())


class SchedulingCostPolicyHead(Base):
    __tablename__ = 'scheduling_cost_policy_head'
    __table_args__ = (CheckConstraint('id = 1 AND version >= 0', name='ck_cost_head_identity'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version: Mapped[int] = mapped_column(BigInteger)
    active_event_id: Mapped[int | None] = mapped_column(ForeignKey('scheduling_cost_policy_event.id', ondelete='RESTRICT'), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())


class LoginAccount(Base):
    __tablename__ = "login_account"
    __table_args__ = (CheckConstraint("failed_attempts >= 0 AND session_version > 0"),)
    user_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), primary_key=True)
    username: Mapped[str] = mapped_column(String(100), unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    administrator: Mapped[bool] = mapped_column(Boolean, default=False)
    session_version: Mapped[int] = mapped_column(Integer, default=1)
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LoggedOutSession(Base):
    """Durable denial of one signed browser session, including late responses."""
    __tablename__ = "logged_out_session"
    __table_args__ = (
        CheckConstraint("session_version > 0", name="ck_logout_session_version"),
        CheckConstraint("token_digest ~ '^[0-9a-f]{64}$'", name="ck_logout_token_digest"),
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), primary_key=True)
    session_version: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    logged_out_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AcademicPeriod(Base):
    __tablename__ = "academic_period"
    __table_args__ = (CheckConstraint("start_date <= end_date"),)
    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    timezone: Mapped[str] = mapped_column(String(100))
    is_semester: Mapped[bool] = mapped_column(Boolean, server_default='false')


class CourseImport(Base):
    __tablename__ = "course_import"
    academic_period_id: Mapped[int] = mapped_column(ForeignKey("academic_period.id"), primary_key=True)
    source_sha256: Mapped[str] = mapped_column(String(64))
    supplement_sha256: Mapped[str | None] = mapped_column(String(64))
    provenance: Mapped[dict] = mapped_column(JSONB)
    report: Mapped[dict] = mapped_column(JSONB)


class Course(Base):
    __tablename__ = "course"
    __table_args__ = (CheckConstraint("length(btrim(code)) > 0 AND length(btrim(title)) > 0", name="ck_course_identity"),)
    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True)
    title: Mapped[str] = mapped_column(Text)


class CourseSection(Base):
    __tablename__ = "course_section"
    __table_args__ = (UniqueConstraint("academic_period_id", "crn"),
        CheckConstraint("quota IS NULL OR quota >= 0", name="ck_course_section_quota"),
        CheckConstraint("source_kind IN ('archive','obs')", name="ck_course_section_source"),
        CheckConstraint("publication_status IN ('scheduled','unpublished')", name="ck_course_section_status"),
    )
    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    course_id: Mapped[int] = mapped_column(ForeignKey("course.id"), index=True)
    academic_period_id: Mapped[int] = mapped_column(ForeignKey("academic_period.id"))
    crn: Mapped[str] = mapped_column(String(24))
    published_title: Mapped[str] = mapped_column(Text)
    branch: Mapped[str] = mapped_column(String(24))
    academic_level: Mapped[str] = mapped_column(String(12))
    instruction_method: Mapped[str] = mapped_column(Text)
    quota: Mapped[int | None] = mapped_column(Integer)
    source_kind: Mapped[str] = mapped_column(String(12))
    source_url: Mapped[str] = mapped_column(Text)
    publication_status: Mapped[str] = mapped_column(String(20))
    published_schedule: Mapped[dict] = mapped_column(JSONB)
    excluded_dates: Mapped[list] = mapped_column(JSONB)


class TeachingAssignment(Base):
    __tablename__ = "teaching_assignment"
    __table_args__ = (
        CheckConstraint("ordinal > 0 AND length(btrim(published_name)) > 0", name="ck_teaching_assignment_identity"),
    )
    section_id: Mapped[int] = mapped_column(ForeignKey("course_section.id"), primary_key=True)
    ordinal: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("university_user.id"), index=True)
    published_name: Mapped[str] = mapped_column(Text)


class CourseSession(Base):
    __tablename__ = "course_session"
    __table_args__ = (
        UniqueConstraint("section_id", "ordinal"),
        CheckConstraint("ordinal > 0 AND day BETWEEN 1 AND 7 AND start_minutes >= 0 "
                        "AND start_minutes < end_minutes AND end_minutes <= 1440", name="ck_course_session_time"),
    )
    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    section_id: Mapped[int] = mapped_column(ForeignKey("course_section.id"))
    ordinal: Mapped[int] = mapped_column(Integer)
    resource_id: Mapped[int | None] = mapped_column(ForeignKey("resource.id"), index=True)
    building_code: Mapped[str | None] = mapped_column(Text)
    room_code: Mapped[str | None] = mapped_column(Text)
    day: Mapped[int] = mapped_column(Integer)
    start_minutes: Mapped[int] = mapped_column(Integer)
    end_minutes: Mapped[int] = mapped_column(Integer)
    published_day: Mapped[str | None] = mapped_column(Text)
    published_start: Mapped[str | None] = mapped_column(String(5))
    published_end: Mapped[str | None] = mapped_column(String(5))
    published_building: Mapped[str | None] = mapped_column(Text)
    published_room: Mapped[str | None] = mapped_column(Text)
    valid_until: Mapped[date | None] = mapped_column(Date)


class Enrollment(Base):
    __tablename__ = "enrollment"
    section_id: Mapped[int] = mapped_column(ForeignKey("course_section.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), primary_key=True, index=True)


class LegacyCalendarBinding(Base):
    __tablename__ = "legacy_calendar_binding"
    __table_args__ = (
        CheckConstraint("(busy_slot_id IS NULL) <> (request_id IS NULL)"),
        UniqueConstraint("period_id", "busy_slot_id"), UniqueConstraint("period_id", "request_id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    period_id: Mapped[int] = mapped_column(ForeignKey("academic_period.id"), index=True)
    busy_slot_id: Mapped[int | None] = mapped_column(ForeignKey("busy_slot.id"), index=True)
    request_id: Mapped[int | None] = mapped_column(ForeignKey("resource_request.id"), index=True)
    week_start: Mapped[date | None] = mapped_column(Date)
    excluded_dates: Mapped[list] = mapped_column(JSONB, default=list)


class ProfessorAvailability(Base):
    __tablename__ = "professor_availability"
    __table_args__ = (*slot_checks(), CheckConstraint("valid_from <= valid_until"))
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), index=True)
    day: Mapped[int] = mapped_column(Integer)
    start_minutes: Mapped[int] = mapped_column(Integer)
    end_minutes: Mapped[int] = mapped_column(Integer)
    valid_from: Mapped[date] = mapped_column(Date)
    valid_until: Mapped[date] = mapped_column(Date)
    timezone: Mapped[str] = mapped_column(String(100))
    excluded_dates: Mapped[list] = mapped_column(JSONB, default=list)


class CalendarBlock(Base):
    __tablename__ = "calendar_block"
    __table_args__ = (CheckConstraint("start_at < end_at"), Index("ix_calendar_block_user_start", "user_id", "start_at"))
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"))
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str] = mapped_column(Text, default="")


class Appointment(Base):
    __tablename__ = "appointment"
    supervision_id: Mapped[int | None] = mapped_column(ForeignKey("supervision.id"), index=True)
    __table_args__ = (
        CheckConstraint("revision > 0 AND duration_minutes > 0 AND start_at < end_at"),
        CheckConstraint("end_at = start_at + duration_minutes * interval '1 minute'"),
        CheckConstraint(allowed("status", ("Pending Approval", "Declined", "Confirmed", "Cancelled"))),
        Index("ix_appointment_organizer_start", "organizer_id", "start_at"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    organizer_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"))
    purpose: Mapped[str] = mapped_column(Text)
    duration_minutes: Mapped[int] = mapped_column(Integer)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revision: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(30), default="Pending Approval")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AppointmentProfessor(Base):
    __tablename__ = "appointment_professor"
    __table_args__ = (CheckConstraint(allowed("decision", ("Pending", "Approved", "Declined"))), CheckConstraint("revision > 0"))
    appointment_id: Mapped[int] = mapped_column(ForeignKey("appointment.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), primary_key=True, index=True)
    revision: Mapped[int] = mapped_column(Integer)
    decision: Mapped[str] = mapped_column(String(20), default="Pending")


class AppointmentInvitation(Base):
    __tablename__ = "appointment_invitation"
    __table_args__ = (CheckConstraint(allowed("status", ("Invited", "Declined"))),)
    appointment_id: Mapped[int] = mapped_column(ForeignKey("appointment.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), primary_key=True, index=True)
    status: Mapped[str] = mapped_column(String(20), default="Invited")


class AppointmentCommitment(Base):
    __tablename__ = "appointment_commitment"
    __table_args__ = (
        CheckConstraint("start_at < end_at"),
        ExcludeConstraint(("user_id", "="), ("period", "&&"), using="gist", name="ex_appointment_person_overlap"),
    )
    appointment_id: Mapped[int] = mapped_column(ForeignKey("appointment.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), primary_key=True)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    period: Mapped[object] = mapped_column(TSTZRANGE, Computed("tstzrange(start_at, end_at, '[)')", persisted=True))


class AppointmentEvent(Base):
    __tablename__ = "appointment_event"
    __table_args__ = (CheckConstraint("revision > 0"),)
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    appointment_id: Mapped[int] = mapped_column(ForeignKey("appointment.id"), index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


ROOM_CATEGORIES = ("study", "meeting", "lecture", "club", "other")
ROOM_REQUEST_STATES = ("Pending Faculty Approval", "Needs Revision", "Rejected", "Confirmed", "Cancelled")


class FacultyRoomApprover(Base):
    __tablename__ = "faculty_room_approver"
    faculty_id: Mapped[int] = mapped_column(ForeignKey("organization_unit.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("login_account.user_id"), index=True)


class RoomPolicy(Base):
    __tablename__ = "room_policy"
    __table_args__ = (CheckConstraint("jsonb_typeof(categories) = 'array' AND jsonb_array_length(categories) <= 5 "
        "AND (jsonb_array_length(categories) > 0 OR physical_meetings IS TRUE) "
        "AND '[\"study\",\"meeting\",\"lecture\",\"club\",\"other\"]'::jsonb @> categories",
        name="ck_room_policy_activity_categories"),)
    resource_id: Mapped[int] = mapped_column(ForeignKey("resource.id"), primary_key=True)
    faculty_id: Mapped[int] = mapped_column(ForeignKey("organization_unit.id"), index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    restricted: Mapped[bool] = mapped_column(Boolean, default=False)
    categories: Mapped[list] = mapped_column(JSONB, default=lambda: list(ROOM_CATEGORIES))
    physical_meetings: Mapped[bool | None] = mapped_column(Boolean)


class RoomAccess(Base):
    __tablename__ = "room_access"
    resource_id: Mapped[int] = mapped_column(ForeignKey("room_policy.resource_id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), primary_key=True, index=True)


class RoomClosure(Base):
    __tablename__ = "room_closure"
    __table_args__ = (CheckConstraint("start_at < end_at"), Index("ix_room_closure_resource_start", "resource_id", "start_at"))
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    resource_id: Mapped[int] = mapped_column(ForeignKey("resource.id"))
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str] = mapped_column(Text, default="")


class StudentRoomRequest(Base):
    __tablename__ = "student_room_request"
    __table_args__ = (CheckConstraint(allowed("category", ROOM_CATEGORIES)), CheckConstraint(allowed("status", ROOM_REQUEST_STATES)),
                      CheckConstraint("revision > 0 AND attendee_count > 0 AND duration_minutes BETWEEN 1 AND 1440 AND start_at < end_at"),
                      CheckConstraint("end_at = start_at + duration_minutes * interval '1 minute'"),
                      CheckConstraint("jsonb_typeof(required_features) = 'array' AND '[\"projector\",\"whiteboard\",\"computers\"]'::jsonb @> required_features"),
                      CheckConstraint("status <> 'Confirmed' OR (approved_revision IS NOT NULL AND approved_revision = revision AND approved_by IS NOT NULL AND approved_by = approver_id)"),
                      CheckConstraint("num_nonnulls(replacement_meeting_id, replacement_source_revision) = 0 OR "
                                      "(num_nonnulls(replacement_meeting_id, replacement_source_revision) = 2 "
                                      "AND replacement_source_revision > 0 AND group_participant_ids IS NOT NULL)",
                                      name="ck_room_replacement_scope"),
                      Index("ix_student_room_organizer_start", "organizer_id", "start_at"), Index("ix_student_room_approver_status", "approver_id", "status"))
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    organizer_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"))
    priority: Mapped[int] = mapped_column(Integer, server_default='0')
    resource_id: Mapped[int] = mapped_column(ForeignKey("resource.id"), index=True)
    faculty_id: Mapped[int] = mapped_column(ForeignKey("organization_unit.id"), index=True)
    approver_id: Mapped[int] = mapped_column(ForeignKey("login_account.user_id"))
    category: Mapped[str] = mapped_column(String(30))
    purpose: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, default="")
    club_affiliation: Mapped[str] = mapped_column(Text, default="")
    attendee_count: Mapped[int] = mapped_column(Integer)
    required_features: Mapped[list] = mapped_column(JSONB, default=list)
    preferred_faculty_id: Mapped[int | None] = mapped_column(ForeignKey("organization_unit.id"), index=True)
    preferred_building: Mapped[str] = mapped_column(Text, default="")
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    duration_minutes: Mapped[int] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(30), default="Pending Faculty Approval")
    approved_revision: Mapped[int | None] = mapped_column(Integer)
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("login_account.user_id"), index=True)
    explanation: Mapped[str] = mapped_column(Text, default="")
    group_participant_ids: Mapped[list | None] = mapped_column(JSONB(none_as_null=True))
    group_submission_key: Mapped[str | None] = mapped_column(String(64), unique=True)
    replacement_meeting_id: Mapped[int | None] = mapped_column(
        ForeignKey("group_meeting.id", name="fk_room_replacement_meeting", use_alter=True), index=True)
    replacement_source_revision: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RoomInvitation(Base):
    __tablename__ = "room_invitation"
    __table_args__ = (CheckConstraint(allowed("status", ("Invited", "Accepted", "Declined"))), CheckConstraint("revision > 0"))
    request_id: Mapped[int] = mapped_column(ForeignKey("student_room_request.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), primary_key=True, index=True)
    revision: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="Invited")


class RoomReservation(Base):
    __tablename__ = "room_reservation"
    __table_args__ = (CheckConstraint("start_at < end_at"), ExcludeConstraint(("resource_id", "="), ("period", "&&"), using="gist", name="ex_student_room_overlap"))
    request_id: Mapped[int] = mapped_column(ForeignKey("student_room_request.id"), primary_key=True)
    resource_id: Mapped[int] = mapped_column(ForeignKey("resource.id"), index=True)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    occurrence_id: Mapped[int | None] = mapped_column(ForeignKey("reservation_occurrence.id"), unique=True)
    period: Mapped[object] = mapped_column(TSTZRANGE, Computed("tstzrange(start_at, end_at, '[)')", persisted=True))


class RoomOrganizerCommitment(Base):
    __tablename__ = "room_organizer_commitment"
    __table_args__ = (CheckConstraint("start_at < end_at"), ExcludeConstraint(("user_id", "="), ("period", "&&"), using="gist", name="ex_room_organizer_overlap"))
    request_id: Mapped[int] = mapped_column(ForeignKey("student_room_request.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), index=True)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    occurrence_id: Mapped[int | None] = mapped_column(ForeignKey("reservation_occurrence.id"), unique=True)
    period: Mapped[object] = mapped_column(TSTZRANGE, Computed("tstzrange(start_at, end_at, '[)')", persisted=True))


class RoomEvent(Base):
    __tablename__ = "room_event"
    __table_args__ = (CheckConstraint("revision > 0"),)
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("student_room_request.id"), index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GroupMeetingAvailability(Base):
    __tablename__ = "group_meeting_availability"
    __table_args__ = (
        CheckConstraint("revision > 0 AND valid_from <= valid_until"),
        CheckConstraint("jsonb_typeof(windows) = 'array' AND jsonb_array_length(windows) <= 28"),
    )
    owner_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer)
    valid_from: Mapped[date] = mapped_column(Date)
    valid_until: Mapped[date] = mapped_column(Date)
    windows: Mapped[list] = mapped_column(JSONB)
    allow_relocation: Mapped[bool] = mapped_column(Boolean, default=False)


class GroupMeeting(Base):
    __tablename__ = "group_meeting"
    supervision_id: Mapped[int | None] = mapped_column(ForeignKey("supervision.id"), index=True)
    __table_args__ = (
        CheckConstraint(allowed("status", ("Pending Approval", "Confirmed", "Declined", "Cancelled"))),
        CheckConstraint("revision > 0 AND end_at > start_at AND end_at - start_at <= interval '120 minutes'"),
        CheckConstraint("(location_mode = 'online' AND room_request_id IS NULL) OR "
                        "(location_mode = 'physical' AND room_request_id IS NOT NULL AND NOT flexible)"),
        CheckConstraint("jsonb_typeof(required_features) = 'array' AND "
                        "'[\"projector\",\"whiteboard\",\"computers\"]'::jsonb @> required_features"),
        CheckConstraint("num_nonnulls(move_target_id, move_target_revision, move_start_at) IN (0, 3) AND "
                        "(move_target_id IS NULL OR (move_target_id <> id AND location_mode = 'online' AND move_target_revision > 0))"),
        Index("uq_group_meeting_active_room", "room_request_id", unique=True,
              postgresql_where=text("room_request_id IS NOT NULL AND status IN ('Pending Approval', 'Confirmed')")),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    organizer_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), index=True)
    purpose: Mapped[str] = mapped_column(Text)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revision: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(30), default="Pending Approval")
    location_mode: Mapped[str] = mapped_column(String(10))
    join_url: Mapped[str | None] = mapped_column(String(512))
    room_request_id: Mapped[int | None] = mapped_column(ForeignKey("student_room_request.id"))
    required_features: Mapped[list] = mapped_column(JSONB, default=list)
    flexible: Mapped[bool] = mapped_column(Boolean, default=False)
    move_target_id: Mapped[int | None] = mapped_column(ForeignKey("group_meeting.id"), index=True)
    move_target_revision: Mapped[int | None] = mapped_column(Integer)
    move_start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    submission_key: Mapped[str | None] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GroupMeetingParticipant(Base):
    __tablename__ = "group_meeting_participant"
    __table_args__ = (
        CheckConstraint("revision > 0"),
        CheckConstraint("((side = 'host' OR side = 'guest') AND decision IN ('Pending', 'Approved', 'Declined')) "
                        "OR (side = 'optional' AND decision IN ('Invited', 'Accepted', 'Declined'))"),
    )
    meeting_id: Mapped[int] = mapped_column(ForeignKey("group_meeting.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), primary_key=True, index=True)
    revision: Mapped[int] = mapped_column(Integer)
    side: Mapped[str] = mapped_column(String(10))
    decision: Mapped[str] = mapped_column(String(10))


class GroupMeetingCommitment(Base):
    __tablename__ = "group_meeting_commitment"
    __table_args__ = (
        ForeignKeyConstraint(("meeting_id", "user_id"), ("group_meeting_participant.meeting_id", "group_meeting_participant.user_id")),
        CheckConstraint("start_at < end_at"),
        ExcludeConstraint(("user_id", "="), ("period", "&&"), using="gist", name="ex_group_meeting_person_overlap"),
    )
    meeting_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    period: Mapped[object] = mapped_column(TSTZRANGE, Computed("tstzrange(start_at, end_at, '[)')", persisted=True))


class GroupMeetingConsent(Base):
    __tablename__ = "group_meeting_consent"
    __table_args__ = (CheckConstraint("revision > 0"), CheckConstraint(allowed("decision", ("Pending", "Approved", "Declined"))))
    meeting_id: Mapped[int] = mapped_column(ForeignKey("group_meeting.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), primary_key=True, index=True)
    revision: Mapped[int] = mapped_column(Integer)
    decision: Mapped[str] = mapped_column(String(10))


class GroupMeetingReschedule(Base):
    __tablename__ = "group_meeting_reschedule"
    __table_args__ = (
        CheckConstraint(allowed("status", ("Pending Approval", "Applied", "Declined", "Withdrawn", "Superseded"))),
        CheckConstraint("source_revision > 0 AND original_start_at < original_end_at AND "
                        "start_at <> original_start_at AND end_at - start_at = original_end_at - original_start_at"),
        CheckConstraint("(original_room_request_id IS NULL) = (room_request_id IS NULL)"),
        CheckConstraint("(status = 'Pending Approval') = (resolved_at IS NULL)"),
        Index("uq_group_reschedule_pending", "meeting_id", unique=True,
              postgresql_where=text("status = 'Pending Approval'")),
        Index("uq_group_reschedule_applied", "meeting_id", "source_revision", unique=True,
              postgresql_where=text("status = 'Applied'")),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    meeting_id: Mapped[int] = mapped_column(ForeignKey("group_meeting.id"), index=True)
    source_revision: Mapped[int] = mapped_column(Integer)
    original_start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    original_end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    original_room_request_id: Mapped[int | None] = mapped_column(ForeignKey("student_room_request.id"), index=True)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    room_request_id: Mapped[int | None] = mapped_column(ForeignKey("student_room_request.id"), index=True)
    status: Mapped[str] = mapped_column(String(20))
    submission_key: Mapped[str | None] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GroupMeetingRescheduleDecision(Base):
    __tablename__ = "group_meeting_reschedule_decision"
    __table_args__ = (
        CheckConstraint(allowed("decision", ("Pending", "Approved", "Declined"))),
        CheckConstraint("(decision = 'Pending') = (decided_at IS NULL)"),
    )
    proposal_id: Mapped[int] = mapped_column(ForeignKey("group_meeting_reschedule.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), primary_key=True, index=True)
    decision: Mapped[str] = mapped_column(String(10))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GroupMeetingEvent(Base):
    __tablename__ = "group_meeting_event"
    __table_args__ = (CheckConstraint("revision > 0"),)
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    meeting_id: Mapped[int] = mapped_column(ForeignKey("group_meeting.id"), index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Notification(Base):
    __tablename__ = "notification"
    __table_args__ = (
        CheckConstraint("num_nonnulls(appointment_event_id, room_event_id, equipment_event_id, feedback_event_id, eligibility_event_id, group_meeting_event_id, academic_history_id, delegated_research_event_id, supervision_audit_id, exam_event_id) = 1", name="ck_notification_source"),
        UniqueConstraint("recipient_id", "appointment_event_id"),
        UniqueConstraint("recipient_id", "room_event_id"),
        UniqueConstraint("recipient_id", "equipment_event_id"),
        UniqueConstraint("recipient_id", "feedback_event_id"),
        UniqueConstraint("recipient_id", "eligibility_event_id"),
        UniqueConstraint("recipient_id", "group_meeting_event_id", name="uq_notification_group_meeting_event"),
        UniqueConstraint("recipient_id", "academic_history_id"),
        UniqueConstraint("recipient_id", "delegated_research_event_id"),
        UniqueConstraint("recipient_id", "supervision_audit_id", name="uq_notification_supervision_audit"),
        UniqueConstraint("recipient_id", "exam_event_id", name="uq_notification_exam_event"),
        Index("ix_notification_recipient_read_id", "recipient_id", "read_at", "id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    recipient_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"))
    appointment_event_id: Mapped[int | None] = mapped_column(ForeignKey("appointment_event.id"), index=True)
    room_event_id: Mapped[int | None] = mapped_column(ForeignKey("room_event.id"), index=True)
    equipment_event_id: Mapped[int | None] = mapped_column(ForeignKey("equipment_event.id"), index=True)
    feedback_event_id: Mapped[int | None] = mapped_column(ForeignKey("feedback_event.id"), index=True)
    eligibility_event_id: Mapped[int | None] = mapped_column(ForeignKey("eligibility_event.id"), index=True)
    group_meeting_event_id: Mapped[int | None] = mapped_column(ForeignKey("group_meeting_event.id"), index=True)
    academic_history_id: Mapped[int | None] = mapped_column(ForeignKey("request_history.id"), index=True)
    delegated_research_event_id: Mapped[int | None] = mapped_column(ForeignKey("delegated_research_event.id"), index=True)
    supervision_audit_id: Mapped[int | None] = mapped_column(ForeignKey("supervision_audit.id"), index=True)
    exam_event_id: Mapped[int | None] = mapped_column(ForeignKey("exam_event.id"), index=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


EQUIPMENT_CONDITIONS = ('usable', 'maintenance', 'damaged', 'missing', 'lost', 'retired')
BORROW_STATES = ('Pending Approval', 'Approved', 'Rejected', 'Borrowed', 'Partially Returned', 'Returned', 'Cancelled')


class EquipmentCategory(Base):
    __tablename__ = 'equipment_category'
    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(String(150), unique=True)


class EquipmentCustodian(Base):
    __tablename__ = 'equipment_custodian'
    faculty_id: Mapped[int] = mapped_column(ForeignKey('organization_unit.id'), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('login_account.user_id'), index=True)


class EquipmentType(Base):
    __tablename__ = 'equipment_type'
    __table_args__ = (UniqueConstraint('id', 'faculty_id'), CheckConstraint('max_loan_days BETWEEN 1 AND 365'),
                      CheckConstraint("jsonb_typeof(specifications) = 'object' AND jsonb_typeof(eligible_faculty_ids) = 'array'"))
    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    faculty_id: Mapped[int] = mapped_column(ForeignKey('organization_unit.id'), index=True)
    category_id: Mapped[int] = mapped_column(ForeignKey('equipment_category.id'), index=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default='')
    specifications: Mapped[dict] = mapped_column(JSONB, default=dict)
    max_loan_days: Mapped[int] = mapped_column(Integer)
    eligible_faculty_ids: Mapped[list] = mapped_column(JSONB, default=list)
    pickup_instructions: Mapped[str] = mapped_column(Text, default='')
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class EquipmentUnit(Base):
    __tablename__ = 'equipment_unit'
    __table_args__ = (UniqueConstraint('id', 'type_id'), CheckConstraint(allowed('condition', EQUIPMENT_CONDITIONS)))
    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    type_id: Mapped[int] = mapped_column(ForeignKey('equipment_type.id'), index=True)
    asset_tag: Mapped[str] = mapped_column(String(150), unique=True)
    condition: Mapped[str] = mapped_column(String(20), default='usable')
    notes: Mapped[str] = mapped_column(Text, default='')


class BorrowRequest(Base):
    __tablename__ = 'borrow_request'
    priority: Mapped[int] = mapped_column(Integer, server_default='0')
    __table_args__ = (UniqueConstraint('id', 'faculty_id'), UniqueConstraint('borrower_id', 'submission_key'),
                      CheckConstraint(allowed('status', BORROW_STATES)), CheckConstraint('start_at < due_at'),
                      CheckConstraint("submission_key ~ '^[0-9a-f]{32}$' AND submission_fingerprint ~ '^[0-9a-f]{64}$'"),
                      Index('ix_borrow_faculty_status', 'faculty_id', 'status'))
    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    borrower_id: Mapped[int] = mapped_column(ForeignKey('university_user.id'), index=True)
    faculty_id: Mapped[int] = mapped_column(ForeignKey('organization_unit.id'))
    purpose: Mapped[str] = mapped_column(Text)
    notes: Mapped[str] = mapped_column(Text, default='')
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(30), default='Pending Approval')
    submission_key: Mapped[str] = mapped_column(String(32))
    submission_fingerprint: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BorrowItem(Base):
    __tablename__ = 'borrow_item'
    __table_args__ = (ForeignKeyConstraint(['request_id', 'faculty_id'], ['borrow_request.id', 'borrow_request.faculty_id']),
                      ForeignKeyConstraint(['type_id', 'faculty_id'], ['equipment_type.id', 'equipment_type.faculty_id']),
                      UniqueConstraint('request_id', 'type_id'), UniqueConstraint('id', 'type_id'),
                      Index('ix_borrow_item_request_faculty', 'request_id', 'faculty_id'),
                      Index('ix_borrow_item_type_faculty', 'type_id', 'faculty_id'),
                      CheckConstraint("quantity BETWEEN 1 AND 1000 AND jsonb_typeof(specifications) = 'object'"))
    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    request_id: Mapped[int] = mapped_column(Integer)
    faculty_id: Mapped[int] = mapped_column(Integer, index=True)
    type_id: Mapped[int] = mapped_column(Integer)
    quantity: Mapped[int] = mapped_column(Integer)
    specifications: Mapped[dict] = mapped_column(JSONB, default=dict)


class EquipmentReservation(Base):
    __tablename__ = 'equipment_reservation'
    __table_args__ = (ForeignKeyConstraint(['item_id', 'type_id'], ['borrow_item.id', 'borrow_item.type_id']),
                      ForeignKeyConstraint(['unit_id', 'type_id'], ['equipment_unit.id', 'equipment_unit.type_id']),
                      CheckConstraint('start_at < due_at'),
                      CheckConstraint('returned_at IS NULL OR (handed_at IS NOT NULL AND returned_at >= handed_at AND released)'),
                      CheckConstraint('handed_at IS NULL OR (handed_by IS NOT NULL AND handover_condition IS NOT NULL)'),
                      CheckConstraint('returned_at IS NULL OR (received_by IS NOT NULL AND return_condition IS NOT NULL)'),
                      CheckConstraint('NOT released OR handed_at IS NULL OR returned_at IS NOT NULL', name='ck_equipment_physical_release'),
                      Index('ix_equipment_reservation_item_type', 'item_id', 'type_id'),
                      Index('ix_equipment_reservation_unit_type', 'unit_id', 'type_id'),
                      Index('uq_equipment_outstanding_unit', 'unit_id', unique=True, postgresql_where='handed_at IS NOT NULL AND returned_at IS NULL'),
                      ExcludeConstraint(('unit_id', '='), ('period', '&&'), where="NOT released", using='gist', name='ex_equipment_overlap'))
    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    item_id: Mapped[int] = mapped_column(Integer)
    occurrence_id: Mapped[int | None] = mapped_column(ForeignKey('reservation_occurrence.id'), index=True)
    type_id: Mapped[int] = mapped_column(Integer, index=True)
    unit_id: Mapped[int] = mapped_column(Integer)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    period: Mapped[object] = mapped_column(TSTZRANGE, Computed("tstzrange(start_at, due_at, '[)')", persisted=True))
    released: Mapped[bool] = mapped_column(Boolean, default=False)
    handed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    handed_by: Mapped[int | None] = mapped_column(ForeignKey('login_account.user_id'), index=True)
    handover_condition: Mapped[str | None] = mapped_column(Text)
    returned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    received_by: Mapped[int | None] = mapped_column(ForeignKey('login_account.user_id'), index=True)
    return_condition: Mapped[str | None] = mapped_column(Text)


class BorrowExtension(Base):
    __tablename__ = 'borrow_extension'
    __table_args__ = (CheckConstraint(allowed('status', ('Pending', 'Approved', 'Rejected'))),
                      Index('uq_pending_borrow_extension', 'request_id', unique=True, postgresql_where="status = 'Pending'"))
    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey('borrow_request.id'), index=True)
    occurrence_id: Mapped[int | None] = mapped_column(ForeignKey('reservation_occurrence.id'), index=True)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20), default='Pending')
    reason: Mapped[str] = mapped_column(Text)
    decided_by: Mapped[int | None] = mapped_column(ForeignKey('login_account.user_id'), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EquipmentEvent(Base):
    __tablename__ = 'equipment_event'
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    faculty_id: Mapped[int] = mapped_column(ForeignKey('organization_unit.id'), index=True)
    request_id: Mapped[int | None] = mapped_column(ForeignKey('borrow_request.id'), index=True)
    unit_id: Mapped[int | None] = mapped_column(ForeignKey('equipment_unit.id'), index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey('university_user.id'), index=True)
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


WAITING_ACTIVE = ('Pending Review', 'Preapproved')
WAITING_STATES = (*WAITING_ACTIVE, 'Assigned', 'Rejected', 'Cancelled', 'Expired', 'Ineligible')


class WaitingListEntry(Base):
    """Queue metadata only; the linked room/borrowing request owns requirements."""
    __tablename__ = 'waiting_list_entry'
    __table_args__ = (
        CheckConstraint('num_nonnulls(room_request_id, borrow_request_id) = 1', name='ck_waiting_parent'),
        CheckConstraint(allowed('status', WAITING_STATES), name='ck_waiting_status'),
        CheckConstraint("submission_key ~ '^[0-9a-f]{32}$' AND fingerprint ~ '^[0-9a-f]{64}$' AND queue_key ~ '^[0-9a-f]{64}$'", name='ck_waiting_keys'),
        CheckConstraint("length(policy_version) > 0 AND (notice_minutes IS NULL OR notice_minutes > 0)", name='ck_waiting_consent'),
        CheckConstraint("status NOT IN ('Preapproved','Assigned') OR (approved_by IS NOT NULL AND approved_at IS NOT NULL)", name='ck_waiting_approval'),
        UniqueConstraint('owner_id', 'submission_key'),
        Index('ix_waiting_faculty_status_id', 'faculty_id', 'status', 'id'),
        Index('ix_waiting_queue_status_id', 'queue_key', 'status', 'id'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    room_request_id: Mapped[int | None] = mapped_column(ForeignKey('student_room_request.id'), unique=True)
    borrow_request_id: Mapped[int | None] = mapped_column(ForeignKey('borrow_request.id'), unique=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey('university_user.id'), index=True)
    faculty_id: Mapped[int] = mapped_column(ForeignKey('organization_unit.id'))
    submission_key: Mapped[str] = mapped_column(String(32))
    fingerprint: Mapped[str] = mapped_column(String(64))
    queue_key: Mapped[str] = mapped_column(String(64))
    policy_version: Mapped[str] = mapped_column(String(100))
    accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())
    notice_minutes: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default='Pending Review')
    approved_by: Mapped[int | None] = mapped_column(ForeignKey('login_account.user_id'), index=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    top_three_notified: Mapped[bool] = mapped_column(Boolean, default=False)
    first_notified: Mapped[bool] = mapped_column(Boolean, default=False)
    explanation: Mapped[str] = mapped_column(Text, default='Awaiting responsible staff review; no resource is reserved.')


class WaitingOffer(Base):
    __tablename__ = 'waiting_offer'
    __table_args__ = (
        CheckConstraint(allowed('status', ('Open', 'Accepted', 'Declined', 'Expired', 'Invalidated')),
                        name='ck_waiting_offer_status'),
        CheckConstraint('created_at < deadline', name='ck_waiting_offer_deadline'),
        Index('ix_waiting_offer_status_deadline', 'status', 'deadline'),
    )
    entry_id: Mapped[int] = mapped_column(ForeignKey('waiting_list_entry.id'), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20))
    resource_label: Mapped[str] = mapped_column(Text)


class WaitingResourceHold(Base):
    __tablename__ = 'waiting_resource_hold'
    __table_args__ = (
        CheckConstraint('num_nonnulls(room_id, unit_id) = 1 AND start_at < end_at',
                        name='ck_waiting_hold_resource'),
        ExcludeConstraint(('room_id', '='), ('period', '&&'), where='room_id IS NOT NULL',
                          name='ex_waiting_room_hold', using='gist'),
        ExcludeConstraint(('unit_id', '='), ('period', '&&'), where='unit_id IS NOT NULL',
                          name='ex_waiting_unit_hold', using='gist'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    offer_id: Mapped[int] = mapped_column(ForeignKey('waiting_offer.entry_id'), index=True)
    room_id: Mapped[int | None] = mapped_column(ForeignKey('resource.id'))
    unit_id: Mapped[int | None] = mapped_column(ForeignKey('equipment_unit.id'))
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    period: Mapped[object] = mapped_column(TSTZRANGE, Computed("tstzrange(start_at, end_at, '[)')", persisted=True))


class ReminderDelivery(Base):
    __tablename__ = 'reminder_delivery'
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    delivered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


FEEDBACK_CATEGORIES = ('problem', 'improvement', 'general')
FEEDBACK_STATES = ('Submitted', 'Under Review', 'Resolved', 'Closed')
FEEDBACK_PRIORITIES = ('low', 'normal', 'high', 'urgent')


class ResourceFeedback(Base):
    __tablename__ = 'resource_feedback'
    __table_args__ = (
        CheckConstraint('(room_request_id IS NOT NULL AND room_resource_id IS NOT NULL AND room_revision IS NOT NULL AND room_revision > 0 AND equipment_reservation_id IS NULL) OR (room_request_id IS NULL AND room_resource_id IS NULL AND room_revision IS NULL AND equipment_reservation_id IS NOT NULL)', name='ck_feedback_usage'),
        CheckConstraint(allowed('category', FEEDBACK_CATEGORIES)),
        CheckConstraint(allowed('status', FEEDBACK_STATES)),
        CheckConstraint(allowed('priority', FEEDBACK_PRIORITIES)),
        CheckConstraint("length(btrim(description)) BETWEEN 1 AND 4000 AND length(response) <= 4000 AND revision > 0"),
        CheckConstraint("submission_key ~ '^[0-9a-f]{32}$' AND fingerprint ~ '^[0-9a-f]{64}$'"),
        UniqueConstraint('reporter_id', 'submission_key'),
        Index('ix_feedback_faculty_status', 'faculty_id', 'status', 'id'),
        Index('ix_feedback_reporter_created', 'reporter_id', 'created_at', 'id'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    room_request_id: Mapped[int | None] = mapped_column(ForeignKey('student_room_request.id'), index=True)
    room_resource_id: Mapped[int | None] = mapped_column(ForeignKey('resource.id'), index=True)
    room_revision: Mapped[int | None] = mapped_column(Integer)
    equipment_reservation_id: Mapped[int | None] = mapped_column(ForeignKey('equipment_reservation.id'), index=True)
    reporter_id: Mapped[int] = mapped_column(ForeignKey('university_user.id'))
    faculty_id: Mapped[int] = mapped_column(ForeignKey('organization_unit.id'))
    assigned_to_id: Mapped[int] = mapped_column(ForeignKey('login_account.user_id'), index=True)
    category: Mapped[str] = mapped_column(String(20))
    description: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default='Submitted')
    priority: Mapped[str] = mapped_column(String(10), default='normal')
    response: Mapped[str] = mapped_column(Text, default='')
    revision: Mapped[int] = mapped_column(Integer, default=1)
    submission_key: Mapped[str] = mapped_column(String(32))
    fingerprint: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())


class FeedbackEvent(Base):
    __tablename__ = 'feedback_event'
    __table_args__ = (
        UniqueConstraint('report_id', 'action_key'), UniqueConstraint('report_id', 'revision'),
        CheckConstraint("revision > 0 AND length(btrim(message)) BETWEEN 1 AND 4500"),
        CheckConstraint(allowed('status', FEEDBACK_STATES)),
        CheckConstraint("action_key ~ '^[0-9a-f]{32}$' AND fingerprint ~ '^[0-9a-f]{64}$'"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    report_id: Mapped[int] = mapped_column(ForeignKey('resource_feedback.id'), index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey('university_user.id'), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20))
    message: Mapped[str] = mapped_column(Text)
    action_key: Mapped[str] = mapped_column(String(32))
    fingerprint: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())


class ReservationSeries(Base):
    __tablename__ = 'reservation_series'
    __table_args__ = (
        CheckConstraint('num_nonnulls(room_request_id, borrow_request_id) = 1'),
        CheckConstraint("start_date <= end_date AND end_date-start_date <= 730 AND start_minutes BETWEEN 0 AND 1439 AND duration_minutes BETWEEN 1 AND 525600"),
        CheckConstraint("jsonb_typeof(weekdays) = 'array' AND jsonb_array_length(weekdays) BETWEEN 1 AND 7 AND '[1,2,3,4,5,6,7]'::jsonb @> weekdays"),
        CheckConstraint("submission_key ~ '^[0-9a-f]{32}$' AND fingerprint ~ '^[0-9a-f]{64}$'"),
        CheckConstraint("approval_mode IN ('all','partial')", name='ck_series_approval_mode'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    room_request_id: Mapped[int | None] = mapped_column(ForeignKey('student_room_request.id'), unique=True)
    borrow_request_id: Mapped[int | None] = mapped_column(ForeignKey('borrow_request.id'), unique=True)
    period_id: Mapped[int | None] = mapped_column(ForeignKey('academic_period.id'), index=True)
    approval_mode: Mapped[str] = mapped_column(String(10), server_default='all')
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    start_minutes: Mapped[int] = mapped_column(Integer)
    duration_minutes: Mapped[int] = mapped_column(Integer)
    weekdays: Mapped[list] = mapped_column(JSONB)
    timezone: Mapped[str] = mapped_column(String(64))
    submission_key: Mapped[str] = mapped_column(String(32), unique=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())


class ReservationOccurrence(Base):
    __tablename__ = 'reservation_occurrence'
    __table_args__ = (
        UniqueConstraint('series_id', 'ordinal'),
        CheckConstraint("ordinal BETWEEN 1 AND 366 AND start_at < end_at AND status IN ('Proposed','Unavailable','Rejected','Reserved','Completed','Cancelled')"),
        ExcludeConstraint(('series_id', '='), ('period', '&&'), using='gist', name='ex_series_self_overlap'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    series_id: Mapped[int] = mapped_column(ForeignKey('reservation_series.id'), index=True)
    ordinal: Mapped[int] = mapped_column(Integer)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    period: Mapped[object] = mapped_column(TSTZRANGE, Computed("tstzrange(start_at, end_at, '[)')", persisted=True))
    status: Mapped[str] = mapped_column(String(12), default='Proposed')
    explanation: Mapped[str] = mapped_column(Text, server_default="''")
    decided_by: Mapped[int | None] = mapped_column(ForeignKey('login_account.user_id'), index=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReservationPriorityOverride(Base):
    """One immutable audit record for either existing resource-request workflow."""
    __tablename__ = 'reservation_priority_override'
    __table_args__ = (
        CheckConstraint('num_nonnulls(room_request_id, borrow_request_id) = 1'),
        CheckConstraint('original_priority >= 0 AND selected_priority >= 0 AND original_priority <> selected_priority'),
        CheckConstraint('length(btrim(reason)) BETWEEN 1 AND 2000'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    room_request_id: Mapped[int | None] = mapped_column(ForeignKey('student_room_request.id'), index=True)
    borrow_request_id: Mapped[int | None] = mapped_column(ForeignKey('borrow_request.id'), index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey('login_account.user_id'), index=True)
    original_priority: Mapped[int] = mapped_column(Integer)
    selected_priority: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())
    transaction_id: Mapped[int] = mapped_column(BigInteger, server_default=func.txid_current())


class ExamPlan(Base):
    __tablename__ = "exam_plan"
    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    faculty_id: Mapped[int] = mapped_column(ForeignKey("organization_unit.id"))
    title: Mapped[str] = mapped_column(String(160))
    settings: Mapped[dict] = mapped_column(JSONB)
    published: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))


class ExamSitting(Base):
    __tablename__ = "exam_sitting"
    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("exam_plan.id"), index=True)
    faculty_id: Mapped[int] = mapped_column(ForeignKey("organization_unit.id"))
    course_id: Mapped[int] = mapped_column(ForeignKey("course.id"))
    owner_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), index=True)
    exam_type: Mapped[str] = mapped_column(String(12))
    duration: Mapped[int] = mapped_column(Integer)
    requirements: Mapped[str] = mapped_column(String(2000))
    section_ids: Mapped[list] = mapped_column(JSONB)
    people: Mapped[list] = mapped_column(JSONB)
    rooms: Mapped[list] = mapped_column(JSONB)
    start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(12))
    shared: Mapped[bool] = mapped_column(Boolean)
    locked: Mapped[bool] = mapped_column(Boolean)
    submission_key: Mapped[str | None] = mapped_column(String(36), unique=True)
    seat_layouts: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    publication_revision: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    coordination_consents: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))


class ExamEvent(Base):
    __tablename__ = "exam_event"
    __table_args__ = (UniqueConstraint("sitting_id", "revision", name="uq_exam_event_revision"),)
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    sitting_id: Mapped[int] = mapped_column(ForeignKey("exam_sitting.id"))
    actor_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"))
    revision: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(12))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ExamRevision(Base):
    """A professor's proposed change to a published examination."""
    __tablename__ = "exam_revision"
    __table_args__ = (CheckConstraint("status IN ('Pending','Approved','Rejected','Withdrawn')",
                                      name="ck_exam_revision_status"),
                      CheckConstraint("base_revision >= 0", name="ck_exam_revision_base_revision"))
    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    sitting_id: Mapped[int] = mapped_column(ForeignKey("exam_sitting.id"), index=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), index=True)
    base_revision: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(12), server_default="Pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ExamSeat(Base):
    __tablename__ = "exam_seat"
    __table_args__ = (UniqueConstraint("sitting_id", "resource_id", "row_label", "seat_number"),)
    sitting_id: Mapped[int] = mapped_column(ForeignKey("exam_sitting.id", ondelete="CASCADE"), primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("university_user.id"), primary_key=True)
    resource_id: Mapped[int] = mapped_column(ForeignKey("resource.id"))
    row_label: Mapped[str] = mapped_column(String(20))
    seat_number: Mapped[str] = mapped_column(String(20))
