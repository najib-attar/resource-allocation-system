"""Allow a supervision to designate a primary advisor."""
from alembic import op
import sqlalchemy as sa

revision = "0051w"
down_revision = "0051v"
branch_labels = depends_on = None


def upgrade():
    op.add_column("supervision", sa.Column("primary_advisor_id", sa.Integer,
        sa.ForeignKey("university_user.id", name="fk_supervision_primary_advisor"), nullable=True))


def downgrade():
    op.drop_column("supervision", "primary_advisor_id")
