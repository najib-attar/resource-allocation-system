"""Core metadata for SQL-written effective publication tables.

Views and procedural protections are owned by migration 0051o.
"""

from sqlalchemy import BigInteger, CheckConstraint, Column, DateTime, ForeignKey, Identity, Index, Integer, Table, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB

EFFECTIVE_TABLES = frozenset({
    'effective_publication', 'academic_change', 'academic_change_event', 'academic_candidate', 'academic_retirement',
})


def register_effective_publication(metadata):
    publication = Table(
        'effective_publication', metadata,
        Column('id', BigInteger, Identity(), primary_key=True),
        Column('parent_id', BigInteger, ForeignKey('effective_publication.id')),
        Column('ordinary_run_id', BigInteger, ForeignKey('allocation_run.id'), nullable=False),
        Column('items', JSONB, nullable=False),
        Column('cause', Text, nullable=False),
        Column('created_at', DateTime(timezone=True), nullable=False, server_default=func.now()),
        CheckConstraint("jsonb_typeof(items) = 'object'"),
        CheckConstraint("cause IN ('backfill', 'allocation', 'binding', 'metadata', 'cancellation', 'replacement')"),
        Index('ix_effective_ordinary_run', 'ordinary_run_id'),
        Index('ix_effective_publication_parent_id', 'parent_id'),
    )
    change = Table(
        'academic_change', metadata,
        Column('id', BigInteger, Identity(), primary_key=True),
        Column('publication_id', BigInteger, ForeignKey(publication.c.id), nullable=False),
        Column('request_id', Integer, ForeignKey('resource_request.id'), nullable=False),
        Column('request_revision', Integer, nullable=False),
        Column('eligibility_version', Integer, nullable=False),
        Column('owner_id', Integer, ForeignKey('university_user.id'), nullable=False),
        Column('kind', Text, nullable=False),
        Column('reason', Text, nullable=False),
        Column('proposed', JSONB),
        Column('bindings', JSONB),
        Column('replacement_id', Integer, unique=True),
        Column('status', Text, nullable=False, server_default=text("'Submitted'")),
        Column('revision', Integer, nullable=False, server_default=text('1')),
        Column('reviewer_id', Integer, ForeignKey('university_user.id')),
        CheckConstraint("kind IN ('cancel', 'replace')"),
        CheckConstraint("length(btrim(reason)) BETWEEN 1 AND 2000"),
        CheckConstraint("status IN ('Submitted', 'Approved', 'Rejected', 'Candidate ready', 'Unsuccessful', 'Effective', 'Stale')"),
        CheckConstraint('revision > 0'),
        CheckConstraint('reviewer_id IS NULL OR reviewer_id <> owner_id'),
        CheckConstraint("(kind = 'replace') = (proposed IS NOT NULL AND bindings IS NOT NULL AND replacement_id IS NOT NULL)"),
        Index('uq_academic_change_open', 'publication_id', 'request_id', unique=True,
              postgresql_where=text("status IN ('Submitted', 'Approved', 'Candidate ready')")),
        Index('ix_academic_change_owner_id', 'owner_id'),
        Index('ix_academic_change_request_id', 'request_id'),
        Index('ix_academic_change_reviewer_id', 'reviewer_id'),
    )
    Table(
        'academic_change_event', metadata,
        Column('id', BigInteger, Identity(), primary_key=True),
        Column('change_id', BigInteger, ForeignKey(change.c.id), nullable=False),
        Column('revision', Integer, nullable=False),
        Column('status', Text, nullable=False),
        Column('actor_id', Integer, ForeignKey('university_user.id'), nullable=False),
        Column('reason', Text, nullable=False),
        Column('created_at', DateTime(timezone=True), nullable=False, server_default=func.now()),
        UniqueConstraint('change_id', 'revision'),
        Index('ix_academic_change_event_actor_id', 'actor_id'),
    )
    Table(
        'academic_candidate', metadata,
        Column('change_id', BigInteger, ForeignKey(change.c.id), primary_key=True),
        Column('approval_revision', Integer, nullable=False),
        Column('calendar_revision', BigInteger, nullable=False),
        Column('input_revision', BigInteger, nullable=False),
        Column('snapshot', JSONB, nullable=False),
        Column('digest', Text, nullable=False),
        Column('result', JSONB),
        Column('build', JSONB),
        Column('error', Text),
        Column('created_at', DateTime(timezone=True), nullable=False, server_default=func.now()),
        CheckConstraint("digest ~ '^[0-9a-f]{64}$'"),
        CheckConstraint('(result IS NULL) = (build IS NULL)'),
        CheckConstraint('result IS NOT NULL OR error IS NOT NULL'),
    )
    Table(
        'academic_retirement', metadata,
        Column('request_id', Integer, ForeignKey('resource_request.id'), primary_key=True),
        Column('change_id', BigInteger, ForeignKey(change.c.id), nullable=False, unique=True),
        Column('publication_id', BigInteger, ForeignKey(publication.c.id), nullable=False),
        Index('ix_academic_retirement_publication_id', 'publication_id'),
    )
