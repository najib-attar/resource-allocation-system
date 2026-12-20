"""Room configuration, allocation capacity and protection of published exams."""
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase

from auth_fixtures import authorized_client
from postgres_fixtures import ROOT
from test_professor_services import ProfessorFixture
from web import app as web_app
from web.classroom_seating import exam_capacity, format_rows, parse_rows
from web.engine_gateway import EngineGateway
from web.room_request_service import RoomRequestError


class SeatingLayoutTests(TestCase):
    def test_aisles_reset_spacing_and_unavailable_seats_keep_their_position(self):
        plan = "A: 1 2* 3 | 4 5 6\nB: 1* 2 3 4"
        rows = parse_rows(plan)
        self.assertEqual(format_rows(rows), plan)
        self.assertEqual(exam_capacity(10, SimpleNamespace(rows=rows, empty_seats=1)), 6)
        self.assertEqual(exam_capacity(10, SimpleNamespace(rows=rows, empty_seats=0)), 8)
        self.assertEqual(exam_capacity(5, SimpleNamespace(rows=rows, empty_seats=0)), 5)
        self.assertEqual(exam_capacity(10, None), 0)
        self.assertEqual(exam_capacity(10, SimpleNamespace(rows=[{"label": "A"}], empty_seats=1)), 0)
        with self.assertRaises(ValueError):
            parse_rows("A: 1 2 | 1*")
        with self.assertRaises(ValueError):
            parse_rows("A: 1 |")

    def test_all_native_exam_strategies_apply_configured_capacity(self):
        room = dict(id=31, name="Classroom A", type="Classroom", capacity=8, examCapacity=4, available=True,
                    features=dict(projector=False, whiteboard=False, computers=False))
        request = dict(id=1, type="Exam", requesterId=1, spaceId=31, participantCount=5,
                       slots=[dict(day=1, startMinutes=600, endMinutes=660)],
                       exam=dict(courseCode="TEST", courseName="Methods", examType="Final", canSplitAcrossRooms=True))
        snapshot = dict(protocolVersion=1, runId="exam-layout", users=[dict(id=1, name="Instructor", role="Instructor")],
                        spaces=[room, dict(room, id=32, name="Classroom B", examCapacity=3)],
                        busySlots=[], requests=[request])
        gateway = EngineGateway(ROOT, allow_unbound_allocations=True)
        for strategy in ("greedy", "priority", "multi_room_exam_greedy", "multi_room_exam_best_fit",
                         "shared_room_exam_best_fit"):
            with self.subTest(strategy=strategy):
                result, _ = gateway.execute(dict(snapshot, strategy=strategy))
                self.assertEqual(result["status"], "success")
                self.assertEqual(result["requestResults"][0]["status"],
                                 "Rejected" if strategy in ("greedy", "priority") else "Approved")
                for row in result["allocations"]:
                    self.assertLessEqual(row["assignedParticipants"], row["spaceExamCapacity"])
        shared = deepcopy(snapshot)
        shared["spaces"] = [room]
        shared["strategy"] = "shared_room_exam_best_fit"
        shared["requests"] = [dict(request, participantCount=3), dict(request, id=2, participantCount=2)]
        result, _ = gateway.execute(shared)
        self.assertEqual(sum(row["assignedParticipants"] for row in result["allocations"]), 3)
        for strategy in ("multi_room_exam_best_fit", "shared_room_exam_best_fit"):
            with self.subTest(unconfigured=strategy):
                result, _ = gateway.execute(dict(snapshot, strategy=strategy, spaces=[dict(room, examCapacity=0)]))
                self.assertEqual(result["requestResults"][0]["status"], "Rejected")


class ClassroomSeatingTests(ProfessorFixture):
    def test_seating_is_admin_only_and_exam_capacity_survives_publication(self):
        path = "/rooms/configuration/seating?roomId=302"
        settings = {"rows": "A: 1 2* 3 4 | 5 6 7 8", "emptySeats": "1"}
        staff = authorized_client(web_app.app, 7)
        self.assertEqual(staff.get(path).status_code, 403)
        self.assertEqual(staff.post(path, data=settings).status_code, 403)
        admin = authorized_client(web_app.app, 6)
        self.assertIn(b'name="emptySeats" type="number" min="0" max="20" value="1"', admin.get(path).data)
        self.assertEqual(admin.post(path, data=settings).status_code, 302)
        page = admin.get(path)
        self.assertIn(b"Normal capacity 8", page.data)
        self.assertIn(b"Exam capacity 4", page.data)
        self.assertIn(b"Unavailable", page.data)
        resources = admin.get("/administration/resources")
        self.assertEqual(resources.status_code, 200, resources.data)
        self.assertIn(b"Exam capacity", resources.data)
        self.assertIn(path.encode(), resources.data)
        supported = self.academic_request("Exam", participantCount=4)
        too_large = self.academic_request("Exam", participantCount=5, day=2)
        lecture = self.academic_request("OneTime", participantCount=8, day=3)
        self.publish()
        _, document, _ = self.repository.read_view()
        decisions = {row["requestId"]: row["status"] for row in document["result"]["requestResults"]}
        self.assertEqual(decisions, {supported: "Approved", too_large: "Rejected", lecture: "Approved"})
        result = {row["requestId"]: row for row in document["result"]["allocations"]}
        self.assertEqual((result[supported]["spaceCapacity"], result[supported]["spaceExamCapacity"]), (8, 4))
        with self.assertRaisesRegex(RoomRequestError, "existing exam allocation"):
            self.rooms.configure_seating(6, 302, settings["rows"], 4)
