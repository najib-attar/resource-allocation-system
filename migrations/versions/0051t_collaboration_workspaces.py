"""Preserve official records and enable collaborative workspaces."""
import sqlalchemy as sa
from alembic import op

revision = "0051t"
down_revision = "0051s"
branch_labels = depends_on = None

KINDS = "'Academic advising', 'Graduation project', 'Master''s thesis', 'PhD supervision'"
EVENTS = "'Assigned','Revised','Started','Completed','Cancelled','Submitted','Feedback','Revision Requested'"


def checks(extended):
    for table, column, values in (
        ("supervision", "kind", KINDS + (", 'Research project'" if extended else "")),
        ("delegated_research_event", "kind", EVENTS + (", 'Progress update', 'Reply'" if extended else "")),
    ):
        name = f"ck_{table}_{column}"
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, f"{column} IN ({values})")


def upgrade():
    op.add_column("supervision", sa.Column("collaboration", sa.Boolean(), nullable=False, server_default=sa.false()))
    checks(True)
    op.create_table("delegated_task_attachment",
        sa.Column("event_id", sa.BigInteger(), sa.ForeignKey("delegated_research_event.id"), primary_key=True),
        sa.Column("filename", sa.String(120), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.CheckConstraint("octet_length(content) BETWEEN 1 AND 2097152", name="ck_delegated_attachment_size"))
    op.execute("""CREATE TRIGGER delegated_task_attachment_immutable BEFORE UPDATE OR DELETE ON delegated_task_attachment
                 FOR EACH ROW EXECUTE FUNCTION ras_research_audit_guard()""")


def downgrade():
    op.execute("LOCK TABLE supervision, supervision_proposal, delegated_task_attachment, delegated_research_event "
               "IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("""SELECT EXISTS (SELECT 1 FROM supervision WHERE collaboration)
        OR EXISTS (SELECT 1 FROM supervision_proposal WHERE payload @> '{"collaboration": true}')
        OR EXISTS (SELECT 1 FROM delegated_task_attachment)
        OR EXISTS (SELECT 1 FROM delegated_research_event WHERE kind IN ('Progress update', 'Reply'))""")):
        raise RuntimeError("Preserve collaboration history before downgrading.")
    op.drop_table("delegated_task_attachment")
    checks(False)
    op.drop_column("supervision", "collaboration")
