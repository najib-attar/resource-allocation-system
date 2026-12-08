"""Early failure gates for the dedicated persistent faculty launcher."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts import run_cdmcs_faculty as launcher
from web.cdmcs_faculty_profile import FACULTY_DATABASE, FACULTY_USER, MANIFEST, profile_manifest
from web.persistence.cdmcs_faculty_data import verified_academic_sources
from web.persistence.database import DatabaseConfigurationError


class FacultyProfileGateTests(TestCase):
    def test_profile_name_cannot_redirect_to_the_existing_itu_profile(self):
        for unsafe in ("../local-demos/itu-bbf-fall-2026", "x/y", "C:\\folder"):
            with self.subTest(value=unsafe), self.assertRaises(ValueError):
                launcher.profile_path(unsafe)

    def test_owned_url_cannot_use_itu_database_or_its_default_port(self):
        settings = {"postgres_password": "fictional-test"}
        with self.assertRaises(ValueError):
            launcher._url(55546, settings)
        url = launcher._url(55548, settings)
        self.assertEqual((url.host, url.database, url.username), ("127.0.0.1", FACULTY_DATABASE, FACULTY_USER))

    def test_interrupted_profile_and_unapproved_manifest_are_refused(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            with self.assertRaisesRegex(ValueError, "incomplete"):
                launcher._completed(directory)
            (directory / MANIFEST).write_text('{"kind":"university-local-demo","version":1}', encoding="utf-8")
            with self.assertRaises(DatabaseConfigurationError):
                profile_manifest(directory)

    def test_missing_and_altered_academic_files_fail_before_import(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            with self.assertRaisesRegex(ValueError, r"roster.json.*schedule.json"):
                with verified_academic_sources(directory):
                    self.fail("An incomplete input was accepted")
            (directory / "roster.json").write_text("{}", encoding="utf-8")
            with patch("web.persistence.cdmcs_faculty_data.ACADEMIC_INPUTS", {"roster.json": "0" * 64}):
                with self.assertRaisesRegex(ValueError, "checksum"), verified_academic_sources(directory):
                    self.fail("An altered input was accepted")
