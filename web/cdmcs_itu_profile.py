"""Live ownership evidence for the existing, locally owned İTÜ database."""

from dataclasses import dataclass, field
from datetime import datetime
import json
from pathlib import Path
import secrets

from sqlalchemy import text
from sqlalchemy.engine import URL

from .persistence.database import DatabaseConfigurationError


ITU_DATABASE = "ras_itu_demo"
ITU_USER = "ras_demo"


@dataclass(frozen=True, repr=False)
class ItuOwnership:
    url: URL
    data: Path
    port: int
    profile_id: str = field(repr=False)
    settings_path: Path = field(repr=False)
    process: tuple[str, str, str] = field(repr=False)
    started: datetime = field(repr=False)

    def check_files(self):
        try:
            marker_path = self.data / "local-demo-owner"
            pid_path = self.data / "postmaster.pid"
            settings = json.loads(self.settings_path.read_text(encoding="utf-8"))
            marker = marker_path.read_text(encoding="utf-8")
            process = tuple(pid_path.read_text(encoding="utf-8").splitlines()[:3])
            valid = (self.data.name == "postgres-data" and self.data.resolve() == self.data
                     and self.settings_path.resolve() == self.settings_path and self.settings_path.parent == self.data.parent
                     and not marker_path.is_symlink() and not pid_path.is_symlink()
                     and settings.get("dataset") == "itu" and settings.get("seeded") is True
                     and settings.get("databaseName") == ITU_DATABASE and settings.get("postgresUser") == ITU_USER
                     and settings.get("postgresPort") == self.port
                     and secrets.compare_digest(str(settings.get("profileId", "")), self.profile_id)
                     and secrets.compare_digest(marker, self.profile_id) and process == self.process)
        except (OSError, ValueError, TypeError, AttributeError):
            valid = False
        if not valid:
            raise DatabaseConfigurationError("The owned İTÜ profile or PostgreSQL process changed.")

    def check_database(self, session):
        current = session.execute(text("""
            SELECT current_database(), inet_server_port(), current_setting('data_directory')
        """)).one()
        if (current[0] != ITU_DATABASE or current[1] != self.port
                or Path(current[2]).resolve() != self.data):
            raise DatabaseConfigurationError("The connected database is not the owned İTÜ profile.")
