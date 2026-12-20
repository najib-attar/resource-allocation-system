"""Role predicates shared with PostgreSQL's reservation integrity checks."""

from sqlalchemy import func, select

from .persistence.models import Role, User


def student_role(user_id=User.id):
    return func.ras_has_student_role(user_id)


def research_assistant_role(user_id=User.id):
    return func.ras_has_research_assistant_role(user_id)


def has_role(session, user_id, role):
    if role == "Student":
        return session.scalar(select(student_role(user_id)))
    if role == "Research Assistant":
        return session.scalar(select(research_assistant_role(user_id)))
    return session.scalar(select(Role.name).join(User, User.primary_role_id == Role.id)
                          .where(User.id == user_id)) == role
