"""Persistent identity and process evidence for the local fictional faculty profile."""

from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import secrets

from sqlalchemy import select, text
from sqlalchemy.engine import URL

from .persistence.cdmcs_faculty_data import ACADEMIC_INPUTS, directory_rows
from .persistence.database import DatabaseConfigurationError
from .persistence.itu_course_inputs import TERM_END, TERM_START, TIMEZONE
from .persistence.itu_courses import COURSE_SEED
from .persistence.models import AcademicPeriod, CourseImport


FACULTY_DATABASE = "ras_cdmcs_faculty"
FACULTY_USER = "cdmcs_faculty_owner"
PROFILE_KIND = "campus-space-fictional-faculty"
MANIFEST = "faculty-profile.json"
OWNER_MARKER = "cdmcs-faculty-owner"
TERM = [TERM_START.isoformat(), TERM_END.isoformat(), TIMEZONE]
_LABELS = {"Student": "Student", "Instructor": "Instructor", "TeachingAssistant": "Research Assistant",
           "Staff": "Staff", "Administrator": "Administrator"}


def _matches(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def profile_manifest(directory):
    path = directory / MANIFEST
    raw = path.read_bytes()
    value = json.loads(raw)
    if (type(value) is not dict or value.get("kind") != PROFILE_KIND or type(value.get("version")) is not int
            or value["version"] != 1
            or value.get("academic_inputs") != ACADEMIC_INPUTS or value.get("term") != TERM
            or not _matches(r"[0-9a-f]{64}", value.get("profile_id"))
            or not _matches(r"[0-9a-f]{64}", value.get("native_sha256"))
            or not _matches(r"[0-9]{10,24}", value.get("system_id"))
            or not isinstance(value.get("roster"), list) or len(value["roster"]) != 239
            or type(value.get("postgres_port")) is not int or not 1 <= value["postgres_port"] <= 65535):
        raise DatabaseConfigurationError("The completed fictional faculty manifest is invalid.")
    for expected, row in enumerate(value["roster"], 1):
        if (type(row) is not list or len(row) != 7 or type(row[0]) is not int or row[0] != expected
                or not isinstance(row[2], str) or row[2] not in _LABELS
                or row[1] != f"Fictional {_LABELS[row[2]]} {expected:03d}"
                or row[5] not in (None, f"faculty-demo-{expected:03d}")
                or row[6] is not (None if row[5] is None else row[2] == "Administrator")):
            raise DatabaseConfigurationError("The manifest contains an invalid fictional identity.")
    if sum(row[5] is not None for row in value["roster"]) != 220:
        raise DatabaseConfigurationError("The manifest does not contain the approved sign-in directory.")
    return value, sha256(raw).hexdigest()


@dataclass(frozen=True, repr=False)
class FacultyOwnership:
    url: URL
    data: Path
    process: tuple[str, str, str]
    started: datetime
    manifest: dict = field(repr=False)
    digest: str

    def check_files(self):
        try:
            marker = (self.data / OWNER_MARKER).read_text(encoding="ascii")
            process = (self.data / "postmaster.pid").read_text(encoding="utf-8").splitlines()[:3]
            manifest, digest = profile_manifest(self.data.parent)
            valid = (self.data.resolve() == self.data and secrets.compare_digest(self.manifest["profile_id"], marker)
                     and tuple(process) == self.process and manifest == self.manifest and digest == self.digest)
        except (OSError, ValueError, TypeError):
            valid = False
        if not valid:
            raise DatabaseConfigurationError("The fictional profile ownership or PostgreSQL process changed.")

    def check_database(self, session):
        identity = session.execute(text("""
            SELECT system_identifier::text, shobj_description(d.oid, 'pg_database'),
                   current_setting('listen_addresses')
            FROM pg_control_system(), pg_database d WHERE d.datname = current_database()
        """)).one()
        if tuple(identity) != (self.manifest["system_id"], f"{PROFILE_KIND}:{self.digest}", "127.0.0.1"):
            raise DatabaseConfigurationError("The database is not the provisioned fictional faculty profile.")
        term = session.execute(select(AcademicPeriod.start_date, AcademicPeriod.end_date,
            AcademicPeriod.timezone, CourseImport.source_sha256, CourseImport.supplement_sha256)
            .join(CourseImport, CourseImport.academic_period_id == AcademicPeriod.id)
            .where(AcademicPeriod.is_semester)).one_or_none()
        if (term is None or [term[0].isoformat(), term[1].isoformat(), term[2]] != TERM
                or tuple(term[3:]) != (ACADEMIC_INPUTS[COURSE_SEED], ACADEMIC_INPUTS["course_room_schedule.json"])):
            raise DatabaseConfigurationError("The faculty academic record provenance changed.")
        if directory_rows(session) != self.manifest["roster"]:
            raise DatabaseConfigurationError("The faculty fictional identity mapping changed.")
