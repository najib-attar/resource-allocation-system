"""Index foreign keys added by delegation and effective publication."""
from alembic import op

revision = "0051p"
down_revision = "0051o"
branch_labels = None
depends_on = None

REFERENCES = (
    ("research_association", "created_by"),
    ("research_association", "revoked_by"),
    ("delegated_research_event", "actor_id"),
    ("effective_publication", "parent_id"),
    ("academic_change", "owner_id"),
    ("academic_change", "request_id"),
    ("academic_change", "reviewer_id"),
    ("academic_change_event", "actor_id"),
    ("academic_retirement", "publication_id"),
)


def upgrade():
    for table, column in REFERENCES:
        op.create_index(f"ix_{table}_{column}", table, [column])


def downgrade():
    for table, column in reversed(REFERENCES):
        op.drop_index(f"ix_{table}_{column}", table_name=table)
