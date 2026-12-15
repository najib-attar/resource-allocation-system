from pathlib import Path
from unittest import TestCase
from xml.etree import ElementTree

from scripts.generate_database_diagrams import artifacts
from web.persistence.models import Base

ROOT = Path(__file__).resolve().parent.parent


class DatabaseDiagramTests(TestCase):
    def test_diagram_sources_and_catalog_match_all_actual_tables(self):
        for name, expected in artifacts().items():
            self.assertEqual((ROOT / "docs/architecture" / name).read_text(encoding="utf-8"), expected)
        physical = artifacts()["database-er-physical.mmd"]
        self.assertIn("    alembic_version {", physical)
        self.assertTrue({'effective_publication', 'academic_change', 'academic_change_event',
                         'academic_candidate', 'academic_retirement'} <= set(Base.metadata.tables))
        for table in Base.metadata.tables.values():
            self.assertIn("    " + table.name + " {", physical)
            self.assertTrue(all(column.name in physical for column in table.columns))
        rendered = ' '.join(ElementTree.parse(ROOT / 'docs/architecture/database-er-physical.svg').getroot().itertext())
        self.assertNotIn('\\l', rendered)
        for table in Base.metadata.tables.values():
            self.assertIn(table.name, rendered)
            self.assertTrue(all(column.name in rendered for column in table.columns))
        meeting = artifacts()["group-meeting-er.mmd"]
        self.assertIn("student_room_request o|--o{ group_meeting : room_request_id", meeting)
        self.assertIn("group_meeting_event o|--o{ notification : group_meeting_event_id", meeting)
        self.assertIn("group_meeting ||--o{ group_meeting_reschedule : meeting_id", meeting)
        self.assertIn("group_meeting_reschedule ||--o{ group_meeting_reschedule_decision : proposal_id", meeting)
