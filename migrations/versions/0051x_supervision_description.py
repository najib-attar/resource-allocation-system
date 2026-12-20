"""Store supervision objectives separately from shared notes."""
from alembic import op
import sqlalchemy as sa

revision = "0051x"
down_revision = "0051w"
branch_labels = depends_on = None


def upgrade():
    op.add_column("supervision", sa.Column("description", sa.String(4000), nullable=False, server_default=""))


def downgrade():
    op.drop_column("supervision", "description")
