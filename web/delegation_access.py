"""Current party scope shared by delegation and the Inbox."""

from sqlalchemy import func, select

from .account_service import RESEARCH_ASSISTANT_TYPES
from .persistence.models import LoginAccount, ResearchAssociation, Role, User


def eligible_people(side):
    query = select(User.id, User.name).join(Role, Role.id == User.primary_role_id).join(
        LoginAccount, LoginAccount.user_id == User.id).where(
        LoginAccount.enabled.is_(True), func.lower(User.status) == "active")
    if side == "professor":
        return query.where(Role.name == "Instructor")
    subtype = func.btrim(func.regexp_replace(func.lower(User.assistant_type), r"[[:space:]]+", " ", "g"))
    return query.where(Role.name == "TeachingAssistant", subtype.in_(RESEARCH_ASSISTANT_TYPES))


def visible_associations():
    """Correlatable predicates on ResearchAssociation."""
    return (ResearchAssociation.revoked_at.is_(None),
            ResearchAssociation.professor_id.in_(eligible_people("professor").with_only_columns(User.id)),
            ResearchAssociation.assistant_id.in_(eligible_people("assistant").with_only_columns(User.id)))


def require_party(session, actor, side, *, lock=False):
    if type(actor) is not int or not 1 <= actor <= 2147483647:
        raise PermissionError("An active account of the required role is needed.")
    query = eligible_people(side).where(User.id == actor)
    if lock:
        query = query.with_for_update(read=True, of=(User, LoginAccount, Role))
    row = session.execute(query).one_or_none()
    if row is None:
        raise PermissionError("An active account of the required role is needed.")
    return row
