"""Design witness only. It uses existing eligibility review to model changed engine inputs."""
from datetime import date
from uuid import uuid4

from sqlalchemy import select

from postgres_fixtures import ROOT
from test_professor_services import ProfessorFixture
from web.academic_eligibility import EligibilityService
from web.admin_dashboard_service import AdminDashboardService
from web.calendar_service import local_instant
from web.engine_gateway import EngineGateway
from web.notification_service import NotificationService
from web.persistence.models import ApplicationState, Resource
from web.room_calendar import academic_room_intervals
from web.university_calendar import UniversityCalendarService


class PublishedChangeBoundary(ProfessorFixture):
    def setUp(self):
        super().setUp()
        self.gateway = EngineGateway(ROOT)
        self.reviews = EligibilityService(self.database)
        with self.database.transaction() as session:
            for key, capacity in ((401, 20), (402, 22), (403, 34)):
                session.add(Resource(id=key, source_order=key, type="Classroom", capacity=capacity,
                                     name=f"Fictional room {key}", building="B2.1 witness"))

    def exam(self, actor, name, count):
        key = self.professors.submit(actor, dict(type="Exam", title=name, purpose="Synthetic design witness",
            spaceId=401, requiredBuilding="B2.1 witness", participantCount=count,
            slots=[dict(day=1, startMinutes=600, endMinutes=660)],
            exam=dict(courseCode=name, courseName=name, examType="Final", canSplitAcrossRooms=True)), uuid4().hex)
        self.review(actor, key)
        self.service.bind_legacy("Fictional design week", date(2030, 1, 7), date(2030, 1, 13), request_id=key)
        return key

    def review(self, actor, key, approve=True):
        record = self.professors.detail(actor, key)["item"]
        self.reviews.decide(6, key, record["revision"], record["reviewVersion"], approve,
                            "Isolated design witness eligibility review")

    def run_engine(self, publish=False):
        run, snapshot = self.repository.start_run()
        result, build = self.gateway.execute(snapshot)
        if publish:
            self.repository.publish_run(run, result, build)
        return run, result

    @staticmethod
    def placements(result):
        groups = {}
        for row in result["allocations"]:
            groups.setdefault(row["requestId"], []).append((row["spaceId"], row["assignedParticipants"]))
        return {key: sorted(rows) for key, rows in groups.items()}

    def assert_source_effective(self, source_run, actor, key, expected):
        detail = self.professors.detail(actor, key)["item"]
        self.assertEqual(sorted((row["resourceId"], row["assignedParticipants"]) for row in detail["allocations"]), expected)
        calendar = UniversityCalendarService(self.database).load(actor, view="week", day="2030-01-07",
            categories=["academic"], now=local_instant("2030-01-07T09:00"))
        item = next(event for event in calendar["events"] if event["url"].startswith(f"/calendar/academic/{key}?"))
        self.assertEqual(item["location"], "; ".join(f"Fictional room {room} - B2.1 witness" for room, _ in expected))
        history = AdminDashboardService(self.database).run_detail(6, source_run)
        self.assertTrue(history["active"])
        self.assertEqual(sorted(row["name"] for row in history["allocations"] if row["requestId"] == key),
                         [f"Fictional room {room}" for room, _ in expected])
        with self.database.transaction(read_only=True) as session:
            self.assertEqual(session.scalar(select(ApplicationState.active_run_id)), source_run)
            intervals, unresolved = academic_room_intervals(session, [401, 402, 403],
                local_instant("2030-01-07T09:00"), local_instant("2030-01-07T12:00"), source_run)
            self.assertFalse(unresolved)
            self.assertTrue(intervals)

    def test_omission_moves_an_unrelated_split_exam(self):
        self.repository.set_strategy("multi_room_exam_best_fit")
        target = self.exam(2, "Fictional target exam", 20)
        unrelated = self.exam(3, "Fictional split exam", 50)
        source_run, source = self.run_engine(publish=True)
        original = self.placements(source)
        self.assertEqual(original[target], [(401, 20)])
        self.assertEqual({room for room, _ in original[unrelated]}, {402, 403})

        # Test input perturbation via existing review, with no proposed lifecycle workflow.
        self.review(2, target, False)
        candidate_run, candidate = self.run_engine()
        proposed = self.placements(candidate)
        self.assertEqual(candidate["status"], "success")
        self.assertNotIn(target, proposed)
        self.assertEqual({room for room, _ in proposed[unrelated]}, {401, 403})
        self.assert_source_effective(source_run, 3, unrelated, original[unrelated])
        notices = NotificationService(self.database).inbox_page(3, kind="academic")["items"]
        self.assertEqual(len(notices), 1)
        self.assertIn(f"(run {source_run})", notices[0]["message"])
        print(f"Split: published {original[unrelated]}, candidate {proposed[unrelated]}, active {source_run}, draft {candidate_run}", flush=True)

    def test_omission_changes_an_unrelated_shared_room_group(self):
        self.repository.set_strategy("shared_room_exam_best_fit")
        target = self.exam(2, "Fictional shared target", 12)
        peer = self.exam(3, "Fictional shared peer", 5)
        unrelated = self.exam(3, "Fictional later exam", 12)
        source_run, source = self.run_engine(publish=True)
        original = self.placements(source)
        self.assertEqual(original[target], [(401, 12)])
        self.assertEqual(original[peer], [(401, 5)])
        self.assertEqual(original[unrelated], [(402, 12)])
        self.review(2, target, False)
        _, candidate = self.run_engine()
        proposed = self.placements(candidate)
        self.assertEqual(candidate["status"], "success")
        self.assertEqual(proposed[peer], [(401, 5)])
        self.assertEqual(proposed[unrelated], [(401, 12)])
        self.assert_source_effective(source_run, 3, unrelated, original[unrelated])
        print(f"Shared: published {original[unrelated]}, candidate {proposed[unrelated]}", flush=True)

    def test_successful_batch_can_reject_the_proposed_replacement(self):
        self.repository.set_strategy("multi_room_exam_best_fit")
        target = self.exam(2, "Fictional source exam", 20)
        source_run, source = self.run_engine(publish=True)
        self.review(2, target, False)
        replacement = self.exam(2, "Fictional rejected alternative", 1000)
        _, candidate = self.run_engine()
        self.assertEqual(candidate["status"], "success")
        self.assertEqual([(row["requestId"], row["status"]) for row in candidate["requestResults"]],
                         [(replacement, "Rejected")])
        self.assert_source_effective(source_run, 2, target, self.placements(source)[target])
