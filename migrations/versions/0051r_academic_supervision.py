"""Add official supervision relationships and their participants."""

import sqlalchemy as sa
from alembic import op

revision = "0051r"
down_revision = "0051q"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "supervision",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("title", sa.String(160), nullable=False),
        sa.Column("notes", sa.String(4000), nullable=False, server_default=""),
        sa.Column("status", sa.String(12), nullable=False, server_default="Active"),
        sa.Column("revision", sa.Integer, nullable=False, server_default="1"),
        sa.Column("created_by", sa.Integer, sa.ForeignKey("university_user.id"), nullable=False),
        sa.Column("updated_by", sa.Integer, sa.ForeignKey("university_user.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("kind IN ('Academic advising', 'Graduation project', 'Master''s thesis', 'PhD supervision')",
                           name="ck_supervision_kind"),
        sa.CheckConstraint("char_length(btrim(title)) > 0 AND revision > 0", name="ck_supervision_content"),
        sa.CheckConstraint(
            "(status = 'Active' AND completed_at IS NULL AND archived_at IS NULL) OR "
            "(status = 'Completed' AND completed_at IS NOT NULL AND archived_at IS NULL) OR "
            "(status = 'Archived' AND archived_at IS NOT NULL)",
            name="ck_supervision_lifecycle"),
    )
    op.create_index("ix_supervision_created_by", "supervision", ["created_by"])
    op.create_index("ix_supervision_updated_by", "supervision", ["updated_by"])
    op.create_table(
        "supervision_member",
        sa.Column("supervision_id", sa.BigInteger, sa.ForeignKey("supervision.id"), primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("university_user.id"), primary_key=True),
        sa.Column("side", sa.String(10), nullable=False),
        sa.CheckConstraint("side IN ('student', 'supervisor')", name="ck_supervision_member_side"),
    )
    op.create_index("ix_supervision_member_user_id", "supervision_member", ["user_id"])


def downgrade():
    op.execute("LOCK TABLE supervision, supervision_member IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM supervision)")):
        raise RuntimeError("Preserve official supervision records before downgrading.")
    op.drop_table("supervision_member")
    op.drop_table("supervision")
