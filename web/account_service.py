"""Trusted provisioning, password verification and revocable user identity."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import re
import secrets

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from werkzeug.security import check_password_hash, generate_password_hash

from .persistence.models import LoggedOutSession, LoginAccount, Role, User
from .persistence.repository import PersistenceError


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


class AccountService:
    def __init__(self, database):
        self.database = database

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
        return Principal(user.id, user.name, role.name,
                         account.administrator or role.name == "Administrator", account.session_version,
                         is_research_assistant(role.name, user.assistant_type))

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
