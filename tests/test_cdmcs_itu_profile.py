import json
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock

from sqlalchemy.engine import URL

from web.cdmcs_itu_profile import ItuOwnership
from web.persistence.database import DatabaseConfigurationError


class ItuOwnershipTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve() / "itu-bbf-fall-2026"
        self.data = self.root / "postgres-data"
        self.data.mkdir(parents=True)
        self.settings_path = self.root / "settings.json"
        self.profile_id = "a" * 32
        self.settings_path.write_text(json.dumps({
            "dataset": "itu", "seeded": True, "databaseName": "ras_itu_demo", "postgresUser": "ras_demo",
            "postgresPort": 55546, "profileId": self.profile_id,
        }), encoding="utf-8")
        (self.data / "local-demo-owner").write_text(self.profile_id, encoding="utf-8")
        (self.data / "postmaster.pid").write_text(f"1234\n{self.data}\n5678\n55546\n", encoding="utf-8")
        self.ownership = ItuOwnership(URL.create("postgresql+psycopg", username="ras_demo", host="127.0.0.1",
            port=55546, database="ras_itu_demo"), self.data, 55546, self.profile_id, self.settings_path,
            ("1234", str(self.data), "5678"), datetime.now(timezone.utc))

    def test_owned_settings_marker_and_process_must_match(self):
        self.ownership.check_files()
        (self.data / "local-demo-owner").write_text("different", encoding="utf-8")
        with self.assertRaisesRegex(DatabaseConfigurationError, "owned İTÜ profile"):
            self.ownership.check_files()

    def test_database_identity_is_scoped_to_the_itu_profile(self):
        session = MagicMock()
        session.execute.return_value.one.return_value = ("ras_itu_demo", 55546, str(self.data))
        self.ownership.check_database(session)
        session.execute.return_value.one.return_value = ("resource_allocation", 55546, str(self.data))
        with self.assertRaisesRegex(DatabaseConfigurationError, "not the owned İTÜ profile"):
            self.ownership.check_database(session)
