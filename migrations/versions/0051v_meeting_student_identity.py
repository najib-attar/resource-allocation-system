"""Index exact student-number matches for meeting invitations."""
from alembic import op

revision = "0051v"
down_revision = "0051u"
branch_labels = depends_on = None


def upgrade():
    op.create_index("ix_university_user_student_no", "university_user", ["student_no"])


def downgrade():
    op.drop_index("ix_university_user_student_no", table_name="university_user")
