"""Trusted provisioning, password verification and revocable user identity."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import re
import secrets

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from werkzeug.security import check_password_hash, generate_password_hash

from .persistence.models import ACADEMIC_LEVELS, LoggedOutSession, LoginAccount, OrganizationUnit, Role, User, UserAcademicProfile, UserRole
from .persistence.repository import PersistenceError
from .role_access import research_assistant_role, student_role


DUMMY_HASH = generate_password_hash(secrets.token_urlsafe(32), method="scrypt")
RESEARCH_ASSISTANT_TYPES = ("research assistant", "research and teaching")


def is_research_assistant(role, assistant_type):
    """The engine's assistant role covers distinct university profile types."""
    return role == "TeachingAssistant" and " ".join((assistant_type or "").casefold().split()) in RESEARCH_ASSISTANT_TYPES


@dataclass(frozen=True)
class Principal:
    user_id: int
    name: str
    role: str
    administrator: bool
    session_version: int
    research_assistant: bool = False
    student_number: str = ""
    additional_student_role: bool = False
    academic_level: str | None = None
    faculty_name: str = ""
    department_name: str = ""
    admin_level: str = ""
    primary_unit_name: str = ""
    primary_unit_type: str = ""

    @property
    def student(self):
        return self.role == "Student" or self.additional_student_role

    @property
    def dual_academic_portals(self):
        return self.student and self.research_assistant and not self.administrator


class AccountService:
    def __init__(self, database):
        self.database = database

    def set_academic_level(self, user_id, level):
        if level is not None and level not in ACADEMIC_LEVELS:
            raise PersistenceError("Choose Undergraduate, Master's, PhD, or an unspecified level.")
        with self.database.transaction() as session:
            user = session.get(User, user_id, with_for_update=True)
            if user is None:
                raise PersistenceError("Academic classification requires an existing university identity.")
            profile = session.get(UserAcademicProfile, user_id)
            if level is None:
                if profile is not None:
                    session.delete(profile)
            elif profile is None:
                session.add(UserAcademicProfile(user_id=user_id, academic_level=level))
            else:
                profile.academic_level = level

    def set_secondary_academic_role(self, user_id, role, *, granted):
        """Trusted operator action for a previously authorized role decision."""
        counterpart = {"Student": "TeachingAssistant", "TeachingAssistant": "Student"}.get(role)
        if counterpart is None:
            raise PersistenceError("Only secondary Student and Research Assistant access can be managed here.")
        with self.database.transaction() as session:
            user = session.get(User, user_id, with_for_update=True)
            role_id = session.scalar(select(Role.id).where(Role.name == role))
            if user is None or role_id is None:
                raise PersistenceError("Choose an existing university identity and role.")
            assignment = session.get(UserRole, (user_id, role_id))
            if not granted:
                if assignment is not None:
                    session.delete(assignment)
                return
            primary = session.get(Role, user.primary_role_id).name
            if primary != counterpart or (role == "TeachingAssistant"
                    and not is_research_assistant(role, user.assistant_type)):
                raise PersistenceError("The identity must already have the matching primary role and research profile.")
            if assignment is None:
                ordinal = session.scalar(select(func.max(UserRole.ordinal)).where(UserRole.user_id == user_id)) or 0
                session.add(UserRole(user_id=user_id, role_id=role_id, ordinal=ordinal + 1))

    def provision(self, user_id, username, password, administrator=False, reset=False):
        username = username.strip().casefold() if isinstance(username, str) else ""
        if not re.fullmatch(r"[a-z0-9_.-]{3,100}", username):
            raise PersistenceError("Username must contain 3-100 letters, digits, dots, hyphens or underscores.")
        if not isinstance(password, str) or not 12 <= len(password) <= 256:
            raise PersistenceError("Use a password of 12-256 characters.")
        password_hash = generate_password_hash(password, method="scrypt")
        with self.database.transaction() as session:
            user = session.get(User, user_id)
            if user is None:
                raise PersistenceError("Provision an account only for an existing university user.")
            account = session.get(LoginAccount, user_id, with_for_update=True)
            if account is None and reset:
                raise PersistenceError("No account exists to reset. Provision it without the reset option first.")
            if account is not None and not reset:
                raise PersistenceError("An account already exists; password replacement requires an explicit reset.")
            if account is None:
                account = LoginAccount(user_id=user_id, username=username)
                session.add(account)
            account.username, account.password_hash = username, password_hash
            account.enabled, account.administrator = True, bool(administrator)
            account.failed_attempts, account.locked_until = 0, None
            if reset:
                account.session_version += 1

    def _principal(self, session, account, *, refresh=False):
        user = session.get(User, account.user_id, populate_existing=refresh)
        if not account.enabled or user is None or user.status.casefold() != "active":
            return None
        role = session.get(Role, user.primary_role_id, populate_existing=refresh)
        student, research_assistant, academic_level = session.execute(
            select(student_role(), research_assistant_role(), UserAcademicProfile.academic_level).select_from(User)
            .outerjoin(UserAcademicProfile, UserAcademicProfile.user_id == User.id)
            .where(User.id == user.id)).one()
        faculty_name, department_name = "", ""
        scope_level = (user.admin_level or "").strip().casefold()
        scope_root = session.get(OrganizationUnit, user.primary_unit_id) if user.primary_unit_id else None
        scoped_admin = (role.name == "Administrator" and scope_root is not None and
            ((scope_level == "university" and (scope_root.unit_type or "").strip().casefold() == "university") or
             (scope_level in ("faculty", "department") and
              (scope_root.unit_type or "").strip().casefold() == scope_level)))
        unit_id = user.primary_unit_id
        visited_units = set()
        for _ in range(5):
            if unit_id is None or unit_id in visited_units:
                break
            visited_units.add(unit_id)
            unit = session.get(OrganizationUnit, unit_id)
            if unit is None:
                break
            unit_type = (unit.unit_type or "").strip().casefold()
            if unit_type == "faculty" and not faculty_name:
                faculty_name = unit.name
            elif unit_type == "department" and not department_name:
                department_name = unit.name
            unit_id = unit.parent_id
        return Principal(user.id, user.name, role.name,
                         account.administrator or scoped_admin, account.session_version,
                         research_assistant, student_number=user.student_no if student else "",
                         additional_student_role=student and role.name != "Student", academic_level=academic_level,
                         faculty_name=faculty_name, department_name=department_name,
                         admin_level=user.admin_level or "",
                         primary_unit_name=scope_root.name if scope_root else "",
                         primary_unit_type=scope_root.unit_type if scope_root else "")

    def authenticate(self, username, password):
        username = username.strip().casefold() if isinstance(username, str) else ""
        if not isinstance(password, str) or len(password) > 256:
            return None
        now = datetime.now(timezone.utc)
        with self.database.transaction() as session:
            account = session.scalar(select(LoginAccount).where(LoginAccount.username == username).with_for_update())
            if account is None:
                check_password_hash(DUMMY_HASH, password)
                return None
            if account.locked_until is not None and account.locked_until > now:
                return None
            if not check_password_hash(account.password_hash, password):
                account.failed_attempts += 1
                if account.failed_attempts >= 5:
                    account.locked_until = now + timedelta(minutes=5)
                    account.failed_attempts = 0
                return None
            account.failed_attempts, account.locked_until = 0, None
            return self._principal(session, account)

    def identity(self, user_id, version, *, session=None, session_token=None):
        """Read persisted identity in the caller's clean transaction without owning it."""
        if type(user_id) is not int or type(version) is not int:
            return None
        if session_token is not None and not self._valid_session_token(session_token):
            return None
        if session is None:
            with self.database.transaction(read_only=True) as owned:
                return self.identity(user_id, version, session=owned, session_token=session_token)
        with session.no_autoflush:
            if not session.is_active or session.new or session.dirty or session.deleted:
                return None
            # A clean identity map may still contain objects from an older transaction.
            account = session.get(LoginAccount, user_id, populate_existing=True)
            if account is None or account.session_version != version:
                return None
            if session_token is not None and session.get(LoggedOutSession,
                    (user_id, version, self._session_digest(session_token)), populate_existing=True) is not None:
                return None
            return self._principal(session, account, refresh=True)

    @staticmethod
    def _valid_session_token(token):
        return isinstance(token, str) and re.fullmatch(r'[A-Za-z0-9_-]{32,128}', token) is not None

    @staticmethod
    def _session_digest(token):
        # The existing random CSRF nonce uniquely identifies a signed login.
        # Persist only its digest; neither cookies nor CSRF secrets are stored.
        return hashlib.sha256(token.encode('ascii')).hexdigest()

    def revoke_session(self, user_id, version, token):
        """Commit one login's denial before clearing its browser cookie; idempotent."""
        if (type(user_id) is not int or type(version) is not int or user_id <= 0 or version <= 0
                or not self._valid_session_token(token)):
            raise PersistenceError('Invalid session identity. Sign in again.')
        with self.database.transaction() as session:
            # Serialize with global account reset/revocation, not other users.
            session.get(LoginAccount, user_id, with_for_update=True)
            # A concurrent global reset can already have invalidated this login;
            # retain its denial even if the account is later reprovisioned.
            session.execute(insert(LoggedOutSession).values(user_id=user_id, session_version=version,
                token_digest=self._session_digest(token)).on_conflict_do_nothing())

    def revoke(self, user_id):
        with self.database.transaction() as session:
            account = session.get(LoginAccount, user_id, with_for_update=True)
            if account is not None:
                account.session_version += 1
