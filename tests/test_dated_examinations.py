"""Dated examination approval, generation and university calendar conflicts."""
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from re import search
from types import SimpleNamespace
from unittest import TestCase, mock
from uuid import uuid4

from flask import Blueprint, Flask, g
from sqlalchemy import select

from auth_fixtures import authorized_client
from test_course_pages import CoursePageTests
from test_professor_services import ProfessorFixture
from web import app as web_app
from web.exam_seating import assign_seating
from web.calendar_service import local_instant
from web.examination_service import ExamAvailability, ExaminationService, _best_rooms
from web.examination_routes import _register_seating
from web.exam_seating_pdf import seating_pdf
from web.notification_service import NotificationService
from web.admin_dashboard_service import AdminDashboardService
from web.professor_service import ProfessorService
from web.persistence.models import (AcademicPeriod, CalendarBlock, Course, Enrollment, ExamSeat, ExamSitting,
    ExamRevision, Resource, RoomPolicy, TeachingAssignment, User)


class ExaminationBestFitTests(TestCase):
    def test_fixed_time_can_offer_multiple_room_combinations(self):
        self.assertEqual(_best_rooms(((1, 12), (2, 6), (3, 5), (4, 4)), 10, 3),
                         [[(1, 12)], [(2, 6), (4, 4)], [(2, 6), (3, 5)]])

    def test_preferred_faculty_capacity_is_used_before_shared_external_capacity(self):
        owned_room_first = _best_rooms(((1, 70), (2, 55)), 50, 3, preferred={1})
        shared_room_required = _best_rooms(((1, 30), (2, 60)), 50, 3, preferred={1})
        self.assertEqual(owned_room_first[0], [(1, 70)])
        self.assertEqual(shared_room_required[0], [(1, 30), (2, 60)])


class ExaminationRoomPolicyTests(TestCase):
    def test_only_owned_or_policy_shared_exam_classrooms_are_available(self):
        rooms = [SimpleNamespace(id=identity, type="Classroom", available=True, name=name,
                                 capacity=4, projector=False, whiteboard=False, computers=False)
                 for identity, name in ((1, "Faculty room"), (2, "Shared room"),
                                        (3, "Restricted room"), (4, "BBB Konferans Salonu"))]
        policies = [SimpleNamespace(resource_id=room.id, faculty_id=1 if room.id in (1, 4) else 2,
                                    enabled=True, restricted=room.id == 3, categories=["lecture"])
                    for room in rooms]
        layouts = [SimpleNamespace(resource_id=room.id, empty_seats=0,
                                   rows=[{"label": "A", "blocks": [["1", "2", "3", "4"]]}])
                   for room in rooms]

        class Session:
            def __init__(self):
                self.scalar_calls = 0

            def scalars(self, statement):
                if "classroom_seating" in str(statement).casefold():
                    return layouts
                return []

            def execute(self, statement):
                query = str(statement).casefold()
                if "room_policy" in query:
                    return [(room, policy) for room, policy in zip(rooms, policies)]
                if "room_access" in query:
                    return [(3, 10)]  # Student 11 is not authorized for the restricted room.
                return []

        start = datetime(2030, 1, 15, 10, tzinfo=timezone.utc)
        with mock.patch("web.examination_service.legacy_intervals", return_value=([], set())), \
                mock.patch("web.examination_service.room_usage_intervals", return_value=([], set())):
            availability = ExamAvailability(Session(), start, start + timedelta(hours=1), {10, 11}, faculty_id=1)
            free = availability.free(start, start + timedelta(hours=1), {10, 11}, False)
            self.assertEqual({room for room, _ in free}, {1, 2})
            options = availability.options([(start, start + timedelta(hours=1))], {10, 11}, 2, limit=3)
        self.assertEqual(options[0]["rooms"][0]["id"], 1)


class ExaminationPdfTests(TestCase):
    def test_pending_owner_detail_renders_future_edit_context(self):
        exam = SimpleNamespace(id=7, exam_type="Midterm", start_at=datetime.now(timezone.utc) + timedelta(days=3),
            end_at=datetime.now(timezone.utc) + timedelta(days=3, hours=1), owner_id=13, plan_id=None,
            status="Pending", publication_revision=0)
        course = SimpleNamespace(code="BBF 231E", title="Sayısal Devreler")

        class Service:
            def __init__(self, database):
                pass

            def coordination_context(self, actor, identity):
                return None

            def seating(self, actor, identity, *, administration=False):
                return exam, course, [], True, ["12345"]

            def seating_allocation_status(self, exam, rooms):
                return {"requires_update": False, "roster_mismatch": False, "shortage": 0,
                        "current_enrollment": 1, "usable_exam_seats": 1, "valid_layout": True}

        app = Flask(__name__)
        app.secret_key = "isolated-pending-exam-detail-test"
        blueprint = Blueprint("professor", __name__)
        _register_seating(blueprint, lambda: None, administration=False)
        app.register_blueprint(blueprint)

        @app.before_request
        def identify_fixture_actor():
            g.principal = SimpleNamespace(user_id=13)

        with mock.patch("web.examination_routes.ExaminationService", Service), \
                mock.patch("web.examination_routes.render_template", return_value="rendered") as render:
            response = app.test_client().get("/examinations/sittings/7?tab=seating")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, b"rendered")
        self.assertTrue(render.call_args.kwargs["owner_editable"])

    def test_multroom_turkish_metadata_and_saved_seat_details_generate_a_pdf(self):
        rooms = [
            {"id": 1, "name": "K01 Derslik Şişli", "rows": [{"label": "A", "blocks": [[
                {"number": "1", "student": {"id": 1, "number": "150260001", "name": "Ayşe Öğrenci"},
                 "unavailable": False, "reserved": False},
                {"number": "2", "student": None, "unavailable": True, "reserved": False}]]}]},
            {"id": 2, "name": "Z-19", "rows": [{"label": "B", "blocks": [[
                {"number": "3", "student": {"id": 2, "number": "150260002", "name": "Çağrı Şahin"},
                 "unavailable": False, "reserved": False}]]}]},
        ]
        output = seating_pdf("BBF 231E — Öğrenci Ayşe · Midterm", rooms,
            crns=("12345", "12346"), exam_time="22.12.2026 · 14:00–15:30 (Europe/Istanbul)", locale="tr")
        self.assertTrue(output.getvalue().startswith(b"%PDF-"))
        self.assertGreater(len(output.getvalue()), 1000)
        from reportlab.pdfbase import pdfmetrics
        face = pdfmetrics.getFont("ExamSeating").face
        self.assertTrue(all(ord(char) in face.charWidths for char in "ğşİıöüÇ"))

    def test_existing_seating_download_route_returns_the_generated_pdf(self):
        rooms = [{"id": 1, "name": "K01 Derslik Şişli", "rows": [{"label": "A", "blocks": [[
            {"number": "1", "student": {"id": 1, "number": "150260001", "name": "Ayşe Öğrenci"},
             "unavailable": False, "reserved": False},
            {"number": "2", "student": None, "unavailable": True, "reserved": False}]]}]},
            {"id": 2, "name": "Z-19", "rows": [{"label": "B", "blocks": [[
            {"number": "3", "student": {"id": 2, "number": "150260002", "name": "Çağrı Şahin"},
             "unavailable": False, "reserved": False}]]}]}]
        exam = SimpleNamespace(id=7, exam_type="Midterm",
            start_at=datetime(2030, 1, 15, 7, tzinfo=timezone.utc),
            end_at=datetime(2030, 1, 15, 8, 30, tzinfo=timezone.utc))
        course = SimpleNamespace(code="BBF 231E", title="Sayısal Devreler")

        class Service:
            def __init__(self, database):
                pass

            def coordination_context(self, actor, identity):
                return None

            def validate_seating_export(self, exam, rooms):
                return None

            def seating(self, actor, identity, *, administration=False):
                return exam, course, rooms, True, ["12345", "12346"]

            def seating_allocation_status(self, exam, rooms):
                return {"requires_update": False, "roster_mismatch": False, "shortage": 0,
                        "current_enrollment": 2, "usable_exam_seats": 2, "valid_layout": True}

            def validate_seating_export_status(self, status):
                if status["roster_mismatch"]:
                    raise ValueError(message)

        app = Flask(__name__)
        app.secret_key = "isolated-pdf-download-test"
        blueprint = Blueprint("professor", __name__)
        _register_seating(blueprint, lambda: None, administration=False)
        app.register_blueprint(blueprint)
        @app.before_request
        def identify_fixture_actor():
            g.principal = SimpleNamespace(user_id=2)
        with mock.patch("web.examination_routes.ExaminationService", Service):
            response = app.test_client().get("/examinations/sittings/7?format=pdf")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/pdf")
        self.assertIn("attachment", response.headers["Content-Disposition"])
        self.assertTrue(response.data.startswith(b"%PDF-"))

    def test_stale_roster_pdf_returns_localized_action_instead_of_a_download(self):
        exam = SimpleNamespace(id=7, exam_type="Midterm",
            start_at=datetime(2030, 1, 15, 7, tzinfo=timezone.utc),
            end_at=datetime(2030, 1, 15, 8, 30, tzinfo=timezone.utc), owner_id=13, plan_id=None,
            status="Pending", publication_revision=0)
        course = SimpleNamespace(code="BLG 231E", title="Sayısal Devreler")
        rooms = [{"id": 1, "name": "K01 Derslik", "rows": [{"label": "A", "blocks": [[
            {"number": "1", "student": None, "unavailable": False, "reserved": False}]]}]}]
        message = ("Current enrollment no longer matches this seating plan. Update room allocation and "
                   "regenerate seating before downloading the PDF.")

        class Service:
            def __init__(self, database):
                pass

            def coordination_context(self, actor, identity):
                return None

            def seating(self, actor, identity, *, administration=False):
                return exam, course, rooms, False, ["12345"]

            def seating_allocation_status(self, exam, rooms):
                return {"requires_update": True, "roster_mismatch": True, "shortage": 0,
                        "current_enrollment": 90, "usable_exam_seats": 60, "valid_layout": True}

            def validate_seating_export_status(self, status):
                if status["roster_mismatch"]:
                    raise ValueError(message)

        app = Flask(__name__)
        app.secret_key = "isolated-stale-seating-test"
        blueprint = Blueprint("professor", __name__)
        _register_seating(blueprint, lambda: None, administration=False)
        app.register_blueprint(blueprint)

        @app.before_request
        def identify_fixture_actor():
            g.principal = SimpleNamespace(user_id=13)

        client = app.test_client()
        client.set_cookie("campusflow_language", "tr")
        with mock.patch("web.examination_routes.ExaminationService", Service), \
                mock.patch("web.examination_routes.render_template", return_value="updated seating required") as render:
            response = client.get("/examinations/sittings/7?format=pdf")
        self.assertEqual(response.status_code, 409)
        self.assertNotEqual(response.mimetype, "application/pdf")
        self.assertIn("Güncel öğrenci kayıtları", render.call_args.kwargs["error"])
        self.assertFalse(render.call_args.kwargs["pdf_valid"])


class DatedExaminationTests(ProfessorFixture):
    def test_room_policy_is_enforced_for_exam_search_submission_revision_and_approval(self):
        with self.database.transaction() as session:
            professor = session.get(User, 2)
            term = AcademicPeriod(name="Exam room policy term", start_date=date(2030, 1, 1),
                                  end_date=date(2030, 1, 31), timezone="Europe/Istanbul")
            course = Course(code="EXAM POLICY", title="Room policy validation")
            session.add_all([term, course,
                Resource(id=304, source_order=304, type="Classroom", name="BBB Konferans Salonu",
                         capacity=8, building="BBB", available=True),
                Resource(id=305, source_order=305, type="Classroom", name="Faculty exam room",
                         capacity=8, building="BBB", available=True),
                Resource(id=306, source_order=306, type="Classroom", name="Restricted shared room",
                         capacity=8, building="BBB", available=True)])
            session.flush()
            section = CoursePageTests.section(course, term, "EP1", "unpublished")
            session.add(section)
            session.flush()
            session.add_all([Enrollment(section_id=section.id, user_id=1),
                TeachingAssignment(section_id=section.id, ordinal=1, user_id=professor.id,
                                   published_name=professor.name)])
            section_id = section.id
        self.rooms.configure_room(6, 304, self.faculty, True, ["lecture"])
        self.rooms.configure_room(6, 305, self.faculty, True, ["lecture"])
        self.rooms.configure_room(6, 306, self.other_faculty, True, ["lecture"], restricted=True,
                                  allowed_users=[2])
        for room in (302, 304, 305, 306):
            self.rooms.configure_seating(6, room, "A: 1 2 3 4", 1)

        service = ExaminationService(self.database)
        start = local_instant(datetime(2030, 1, 15, 10))
        course_info, options = service.professor_search(2, [section_id], 60, "Midterm", date(2030, 1, 15),
                                                         date(2030, 1, 15), start.timetz().replace(tzinfo=None), "")
        self.assertEqual(course_info["code"], "EXAM POLICY")
        self.assertTrue(options)
        self.assertTrue(all({room["id"] for room in option["rooms"]} == {305} for option in options))

        for room_id in (304, 306):
            with self.subTest(ineligible_room=room_id), self.assertRaises(ValueError):
                service.submit(2, [section_id], 60, "Midterm", start, [room_id], "", str(uuid4()))

        service.submit(2, [section_id], 60, "Midterm", start, [302], "", str(uuid4()))
        with self.database.transaction(read_only=True) as session:
            exam = session.scalar(select(ExamSitting).join(Course, Course.id == ExamSitting.course_id)
                                  .where(Course.code == "EXAM POLICY"))
            identity = exam.id
        with self.assertRaises(ValueError):
            service.edit_owned(2, identity, 0, [section_id], 60, "Final", start + timedelta(hours=1), [304])
        service.edit_owned(2, identity, 0, [section_id], 60, "Final", start + timedelta(hours=1), [302])
        with self.database.transaction() as session:
            session.get(RoomPolicy, 302).enabled = False
        with self.assertRaises(ValueError):
            service.decide(6, identity, True, 1)

    def test_multiple_crns_deduplicate_students_check_each_conflict_and_preserve_multiroom_submission(self):
        with self.database.transaction() as session:
            professor = session.get(User, 2)
            term = AcademicPeriod(name="Multi-section exam term", start_date=date(2030, 1, 1),
                                  end_date=date(2030, 1, 31), timezone="Europe/Istanbul")
            course = Course(code="EXAM MULTI", title="Multi-section methods")
            session.add_all([term, course])
            session.flush()
            sections = [CoursePageTests.section(course, term, f"M{i}", "unpublished") for i in (1, 2)]
            session.add_all(sections)
            session.flush()
            for section in sections:
                session.add(TeachingAssignment(section_id=section.id, ordinal=1, user_id=professor.id,
                                               published_name=professor.name))
            session.add_all([Enrollment(section_id=sections[0].id, user_id=uid) for uid in (1, 4)] +
                            [Enrollment(section_id=sections[1].id, user_id=uid) for uid in (1, 5)])
            session.get(Resource, 302).capacity = 2
            session.add(Resource(id=304, source_order=304, type="Classroom", name="Second exam room",
                                 capacity=2, building="Science", available=True))
            conflict_start = local_instant(datetime(2030, 1, 15, 10))
            session.add(CalendarBlock(user_id=5, start_at=conflict_start,
                end_at=conflict_start + timedelta(hours=1), reason="Existing student commitment"))
        self.rooms.configure_seating(6, 302, "A: 1 2 3 4*", 1)
        self.rooms.configure_seating(6, 304, "A: 1 2 3 4*", 1)
        ids = [section.id for section in sections]
        enrollment_url = "/professor/examinations/enrollment?" + "&".join(
            [*(f"sectionIds={identity}" for identity in ids), *(f"visibleSectionIds={identity}" for identity in ids)])
        enrollment = self.client.get(enrollment_url).get_json()
        self.assertEqual(enrollment["selectedCount"], 3)
        self.assertEqual(enrollment["sections"], 2)
        self.assertEqual(enrollment["sectionCounts"], {str(ids[0]): 2, str(ids[1]): 2})
        search_data = dict(action="search", sectionIds=ids, first="2030-01-15", mode="fixed", fixed="10:00",
                           duration=60, examType="Midterm")
        blocked = self.client.post("/professor/examinations", data=search_data)
        self.assertIn(b"No conflict-free classrooms", blocked.data)
        with self.database.transaction() as session:
            session.query(CalendarBlock).filter(CalendarBlock.user_id == 5).delete()
        result = self.client.post("/professor/examinations", data=search_data)
        self.assertEqual(result.status_code, 200, result.data)
        self.assertIn(b"Second exam room", result.data)
        self.assertIn(b"2 rooms", result.data)
        self.assertNotIn(b"unused exam seats", result.data)
        ticket = search(rb'name="option" value="([^"]+)"', result.data).group(1).decode()
        self.assertEqual(self.client.post("/professor/examinations", data={"action": "submit", "option": ticket}).status_code, 302)
        with self.database.transaction(read_only=True) as session:
            exam = session.scalar(select(ExamSitting).where(ExamSitting.status == "Pending"))
            self.assertEqual(exam.section_ids, sorted(ids))
            self.assertEqual(set(exam.people), {1, 2, 4, 5})
            # The PDF detail route selects the complete ExamSitting model. Keep
            # this migration-backed field covered to catch a stale live schema.
            self.assertEqual(exam.coordination_consents, [])
            self.assertEqual({room["id"] for room in exam.rooms}, {302, 304})
            self.assertEqual(sum(room["seats"] for room in exam.rooms), 3)
            sitting_id = exam.id
            positions = {(seat.resource_id, seat.seat_number) for seat in session.scalars(
                select(ExamSeat).where(ExamSeat.sitting_id == sitting_id))}
            self.assertEqual(positions, {(302, "1"), (302, "3"), (304, "1")})
        requests = ProfessorService(self.database).list_for(2, status="Pending")
        self.assertEqual(requests["total"], 1)
        self.assertEqual(requests["items"][0]["source"], "dated_exam")
        self.assertEqual(requests["items"][0]["id"], sitting_id)
        self.assertIn(b"EXAM MULTI", self.client.get("/professor/requests").data)
        self.assertNotIn(b"My examinations", self.client.get("/professor/examinations").data)
        admin = authorized_client(web_app.app, 6)
        self.assertIn(b"EXAM MULTI", admin.get("/administration/examinations").data)
        with mock.patch("web.exam_seating.SystemRandom") as random:
            random.return_value.shuffle.side_effect = lambda cohort: cohort.reverse()
            seating_url = f"/professor/examinations/sittings/{sitting_id}?tab=seating"
            self.assertEqual(self.client.post(seating_url, data={"action": "regenerate"}).status_code, 302)
        with self.database.transaction(read_only=True) as session:
            shuffled = {seat.student_id: (seat.resource_id, seat.seat_number) for seat in session.scalars(
                select(ExamSeat).where(ExamSeat.sitting_id == sitting_id))}
            self.assertEqual(set(shuffled.values()), {(302, "1"), (302, "3"), (304, "1")})
            self.assertEqual(shuffled[5], (302, "1"))
            self.assertEqual(shuffled[4], (302, "3"))
            self.assertEqual(shuffled[1], (304, "1"))
        exported = {}
        with mock.patch("web.examination_routes.seating_pdf",
                        side_effect=lambda title, rooms, **details:
                        (exported.update(title=title, rooms=rooms, **details), BytesIO(b"%PDF-test"))[1]):
            response = self.client.get(f"/professor/examinations/sittings/{sitting_id}?format=pdf")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(exported["crns"], tuple(sorted(section.crn for section in sections)))
        self.assertIn("15.01.2030", exported["exam_time"])
        pdf_positions = {seat["student"]["id"]: (room["id"], seat["number"])
                         for room in exported["rooms"] for row in room["rows"]
                         for block in row["blocks"] for seat in block if seat["student"]}
        self.assertEqual(pdf_positions, shuffled)
        self.assertTrue(all(seat["unavailable"] for room in exported["rooms"] for row in room["rows"]
                            for block in row["blocks"] for seat in block if seat["number"] == "4"))
        pdf = self.client.get(f"/professor/examinations/sittings/{sitting_id}?format=pdf")
        self.assertEqual(pdf.mimetype, "application/pdf")
        self.assertTrue(pdf.data.startswith(b"%PDF-"))
        self.assertEqual(admin.post("/administration/examinations", data={"action": "approve", "sitting": sitting_id,
            "revision": 0}).status_code, 302)
        self.assertEqual(ProfessorService(self.database).list_for(2, status="Approved")["total"], 1)
        with self.database.transaction(read_only=True) as session:
            approved = session.get(ExamSitting, sitting_id)
            self.assertEqual(approved.section_ids, sorted(ids))
            self.assertEqual(set(approved.people), {1, 2, 4, 5})
            self.assertEqual({room["id"] for room in approved.rooms}, {302, 304})
            course_id = approved.course_id
        with self.database.transaction() as session:
            for status in ("Rejected", "Cancelled"):
                session.add(ExamSitting(faculty_id=self.faculty, course_id=course_id, owner_id=2,
                    exam_type="Quiz", duration=60, requirements="", section_ids=sorted(ids),
                    people=[1, 2, 4, 5], rooms=[], status=status, shared=False, locked=False))
        history = ProfessorService(self.database).list_for(2, status="History", request_type="Exam")
        self.assertEqual(history["total"], 2)
        self.assertEqual({item["status"] for item in history["items"]}, {"Rejected", "Cancelled"})

    def test_cross_instructor_sections_require_consent_before_faculty_approval(self):
        self.rooms.configure_seating(6, 302, "A: 1 2 3 4 5 6", 1)
        with self.database.transaction() as session:
            term = AcademicPeriod(name="Coordinated exam term", start_date=date(2030, 1, 1),
                                  end_date=date(2030, 1, 31), timezone="Europe/Istanbul")
            course = Course(code="BLG COORD", title="Coordinated course")
            session.add_all([term, course])
            session.flush()
            first = CoursePageTests.section(course, term, "12476", "scheduled")
            second = CoursePageTests.section(course, term, "12477", "scheduled")
            session.add_all([first, second])
            session.flush()
            session.add_all([TeachingAssignment(section_id=first.id, ordinal=1, user_id=2, published_name="Feza Buzluca"),
                TeachingAssignment(section_id=second.id, ordinal=1, user_id=3, published_name="Sanem Kabadayı")])
            session.add_all([Enrollment(section_id=first.id, user_id=1), Enrollment(section_id=first.id, user_id=4),
                Enrollment(section_id=second.id, user_id=1), Enrollment(section_id=second.id, user_id=5)])
        ids = [first.id, second.id]
        summary = ExaminationService(self.database).enrollment_summary(2, ids, ids)
        self.assertEqual(summary[1], 3)
        self.assertEqual(ExaminationService(self.database).section_instructors(2, ids)[second.id], "Sanem Kabadayı")
        start = local_instant(datetime(2030, 1, 15, 10))
        examination = ExaminationService(self.database)
        option = examination.professor_search(2, ids, 60, "Midterm", date(2030, 1, 15),
                                               date(2030, 1, 15), start.timetz().replace(tzinfo=None), "")[1]
        self.assertTrue(option)
        exam_id = str(uuid4())
        examination.submit(2, ids, 60, "Midterm", start, [302], "", exam_id)
        with self.database.transaction(read_only=True) as session:
            exam = session.scalar(select(ExamSitting).where(ExamSitting.submission_key == exam_id))
            identity, revision = exam.id, exam.publication_revision
            self.assertEqual(exam.section_ids, sorted(ids))
            self.assertEqual(set(exam.people), {1, 2, 3, 4, 5})
            self.assertEqual(exam.coordination_consents, [{"instructor_id": 3, "status": "Pending"}])
        admin = authorized_client(web_app.app, 6)
        self.assertEqual(admin.post("/administration/examinations", data={"action": "approve",
            "sitting": identity, "revision": revision}).status_code, 400)
        examination.respond_coordination(3, identity, True)
        with self.database.transaction(read_only=True) as session:
            revision = session.get(ExamSitting, identity).publication_revision
        self.assertEqual(admin.post("/administration/examinations", data={"action": "approve",
            "sitting": identity, "revision": revision}).status_code, 302)
        with self.database.transaction(read_only=True) as session:
            approved = session.get(ExamSitting, identity)
            self.assertEqual(approved.status, "Approved")
            self.assertEqual(approved.section_ids, sorted(ids))
            self.assertEqual(set(approved.people), {1, 2, 3, 4, 5})

    def test_professor_edit_cancel_and_approved_revision_lifecycle(self):
        self.rooms.configure_seating(6, 302, "A: 1 2 3 4", 1)
        with self.database.transaction() as session:
            professor = session.get(User, 2)
            term = AcademicPeriod(name="Owner exam change term", start_date=date(2030, 1, 1),
                                  end_date=date(2030, 1, 31), timezone="Europe/Istanbul")
            course = Course(code="EXAM CHANGE", title="Examination lifecycle")
            session.add_all([term, course])
            session.flush()
            section = CoursePageTests.section(course, term, "EC1", "unpublished")
            session.add(section)
            session.flush()
            session.add_all([Enrollment(section_id=section.id, user_id=1),
                TeachingAssignment(section_id=section.id, ordinal=1, user_id=professor.id,
                                   published_name=professor.name)])
            start = local_instant(datetime(2030, 1, 15, 10))
            exam = ExamSitting(faculty_id=self.faculty, course_id=course.id, owner_id=professor.id,
                exam_type="Midterm", duration=60, requirements="", section_ids=[section.id], people=[1, 2],
                rooms=[dict(id=302, name="Study Studio", seats=1)], start_at=start,
                end_at=start + timedelta(hours=1), status="Pending", shared=False, locked=False,
                submission_key="e" * 32)
            session.add(exam)
            session.flush()
            identity, section_id = exam.id, section.id
            assign_seating(session, exam, {1})
        service = ExaminationService(self.database)
        with self.database.transaction() as session:
            session.add(Enrollment(section_id=section_id, user_id=4))
        current, _, rooms, _, _ = service.seating(2, identity)
        allocation = service.seating_allocation_status(current, rooms)
        self.assertTrue(allocation["roster_mismatch"])
        self.assertEqual(allocation["current_enrollment"], 2)
        self.assertEqual(service.reallocate_owned(2, identity, 0), "pending")
        with self.database.transaction(read_only=True) as session:
            reallocated = session.get(ExamSitting, identity)
            self.assertEqual((reallocated.status, reallocated.publication_revision), ("Pending", 1))
            self.assertEqual(sum(room["seats"] for room in reallocated.rooms), 2)
            self.assertEqual({seat.student_id for seat in session.scalars(
                select(ExamSeat).where(ExamSeat.sitting_id == identity))}, {1, 4})
        revised_start = local_instant(datetime(2030, 1, 15, 11))
        service.edit_owned(2, identity, 1, [section_id], 60, "Final", revised_start, [302])
        with self.database.transaction(read_only=True) as session:
            current = session.get(ExamSitting, identity)
            self.assertEqual((current.status, current.publication_revision, current.start_at),
                             ("Pending", 2, revised_start))
        with self.assertRaises(ValueError):
            service.decide(6, identity, True, 0)
        service.decide(6, identity, True, 2)
        proposed_start = local_instant(datetime(2030, 1, 15, 12))
        service.edit_owned(2, identity, 3, [section_id], 90, "Final", proposed_start, [302])
        with self.database.transaction(read_only=True) as session:
            current = session.get(ExamSitting, identity)
            change = session.scalar(select(ExamRevision).where(ExamRevision.sitting_id == identity))
            self.assertEqual(current.start_at, revised_start)
            self.assertEqual(current.duration, 60)
            self.assertEqual(change.status, "Pending")
            change_id = change.id
        pending_requests = ProfessorService(self.database).list_for(2, request_type="Exam", status="Pending")
        self.assertTrue(any(item["source"] == "dated_exam_revision" and item["id"] == identity
                            for item in pending_requests["items"]))
        self.assertEqual(len(service.pending_revisions(6)), 1)
        service.decide_revision(6, change_id, True)
        with self.database.transaction(read_only=True) as session:
            current = session.get(ExamSitting, identity)
            change = session.get(ExamRevision, change_id)
            self.assertEqual((current.status, current.start_at, current.duration), ("Approved", proposed_start, 90))
            self.assertEqual(change.status, "Approved")
            self.assertEqual(session.get(ExamSeat, (identity, 1)).resource_id, 302)
            revision = current.publication_revision
        service.withdraw_owned(2, identity, revision)
        with self.database.transaction(read_only=True) as session:
            self.assertEqual(session.get(ExamSitting, identity).status, "Cancelled")

    def test_shared_sittings_allocate_distinct_physical_seats(self):
        self.rooms.configure_seating(6, 302, "A: 1 2 3", 1)
        with self.database.transaction() as session:
            course = Course(code="SHARED", title="Shared room")
            session.add(course)
            session.flush()
            start = datetime(2030, 1, 18, 9, tzinfo=timezone.utc)
            exams = [ExamSitting(faculty_id=self.faculty, course_id=course.id, owner_id=2, exam_type="Final",
                duration=60, requirements="", section_ids=[], people=[student],
                rooms=[{"id": 302, "name": "Shared classroom", "seats": 1}],
                start_at=start, end_at=start + timedelta(hours=1), status="Approved", shared=True, locked=False)
                for student in (1, 7)]
            session.add_all(exams)
            assign_seating(session, exams[0], {1})
            assign_seating(session, exams[1], {7})
            session.flush()
            seats = session.scalars(select(ExamSeat).where(ExamSeat.sitting_id.in_([exam.id for exam in exams]))).all()
            self.assertEqual({seat.seat_number for seat in seats}, {"1", "3"})

    def test_professor_options_and_faculty_timetable_share_the_calendar(self):
        with self.database.transaction() as session:
            professor = session.get(User, 2)
            term = AcademicPeriod(name="Exam course term", start_date=date(2030,1,1),
                                  end_date=date(2030,1,31), timezone="Europe/Istanbul")
            courses = [Course(code=f"EXAM {i}", title=f"Methods {i}") for i in (1,2)]
            session.add_all([term, *courses])
            session.flush()
            sections = [CoursePageTests.section(course, term, f"X{i}", "unpublished")
                        for i, course in enumerate(courses)]
            session.add_all(sections)
            session.flush()
            section_ids = [section.id for section in sections]
            faculty = self.faculty
            for section in sections:
                session.add(Enrollment(section_id=section.id, user_id=1))
                session.add(TeachingAssignment(section_id=section.id, ordinal=1, user_id=professor.id,
                                               published_name=professor.name))
        search_fields = dict(
            action="search", sectionIds=section_ids[0], first="2030-01-15", mode="day",
            duration=60, examType="Final")
        self.assertIn(b"No conflict-free classrooms",
                      self.client.post("/professor/examinations", data=search_fields).data)
        self.rooms.configure_seating(6, 302, "A: 1 2 3", 1)
        options = self.client.post("/professor/examinations", data=search_fields)
        self.assertEqual(options.status_code, 200, options.data)
        self.assertEqual(options.data.count(b"Submit for approval"),3)
        ticket = search(rb'name="option" value="([^"]+)"', options.data).group(1).decode()
        request = self.client.post("/professor/examinations", data=dict(action="submit", option=ticket))
        self.assertEqual(request.status_code, 302, request.data)
        with self.database.transaction(read_only=True) as session:
            proposed = session.scalar(select(ExamSitting).where(ExamSitting.status=="Pending"))
            sitting_id = proposed.id
        admin_inbox = authorized_client(web_app.app, 6).get("/notifications/")
        self.assertEqual(admin_inbox.status_code, 200)
        self.assertIn(b"New examination approval request", admin_inbox.data)
        self.assertIn(f"/administration/examinations/sittings/{sitting_id}".encode(), admin_inbox.data)
        self.assertEqual(AdminDashboardService(self.database).load(6)["queues"]["examinations"]["count"], 1)
        seating_url = f"/professor/examinations/sittings/{sitting_id}"
        personal_url = f"/student/examinations/{sitting_id}"
        student = authorized_client(web_app.app, 1)
        self.assertEqual(student.get(personal_url).status_code, 404)
        page = self.client.get(seating_url + "?tab=seating&student=1")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Student search results", page.data)
        self.assertIn(b"Lecturer's desk", page.data)
        self.assertTrue(self.client.get(seating_url + "?format=pdf").data.startswith(b"%PDF-"))
        self.assertEqual(self.client.post(seating_url, data={"action": "regenerate"}).status_code, 302)
        self.assertEqual(self.client.post(seating_url, data={
            "action": "move", "student": 1, "room": 302, "row": "A", "seat": 2}).status_code, 400)
        self.assertEqual(self.client.post(seating_url, data={
            "action": "move", "student": 1, "room": 302, "row": "A", "seat": 3}).status_code, 302)
        self.assertIn(authorized_client(web_app.app, 1).get(seating_url + "?format=pdf").status_code, (302, 403))
        admin = authorized_client(web_app.app, 6)
        approval = admin.post("/administration/examinations", data=dict(action="approve",sitting=sitting_id,revision=0))
        self.assertEqual(approval.status_code, 302, approval.data)
        with self.database.transaction(read_only=True) as session:
            self.assertEqual(session.get(ExamSeat, (sitting_id, 1)).seat_number, "3")
        self.assertEqual(self.client.post(seating_url, data={"action": "regenerate"}).status_code, 400)
        personal = student.get(personal_url)
        self.assertEqual(personal.status_code, 200)
        self.assertIn(b"Row A", personal.data)
        self.assertIn(b"Your seat", personal.data)
        self.assertIn(b"Examination seating assigned", student.get("/notifications/").data)
        professor_notifications = NotificationService(self.database).inbox(2)["items"]
        self.assertIn("Your examination was approved", [item["message"] for item in professor_notifications])
        other = self.client.post("/professor/examinations", data=dict(
            action="search", sectionIds=section_ids[1], first="2030-01-15", mode="fixed", fixed="09:00",
            duration=60, examType="Final"))
        self.assertIn(b"No conflict-free classrooms", other.data)
        calendar = authorized_client(web_app.app, 1).get("/calendar/?view=day&date=2030-01-15")
        self.assertIn(b"EXAM 1", calendar.data)
        self.assertIn(personal_url.encode(), calendar.data)
        change_url = f"/administration/examinations/sittings/{sitting_id}"
        change = dict(action="reschedule", revision=1, start="2030-01-17T10:00", rooms="302")
        self.assertEqual(admin.post(change_url, data=change).status_code, 302)
        self.assertEqual(admin.post(change_url, data=change).status_code, 400)
        self.assertNotIn(personal_url.encode(), student.get("/calendar/?view=day&date=2030-01-15").data)
        self.assertIn(personal_url.encode(), student.get("/calendar/?view=day&date=2030-01-17").data)
        for _ in range(2):
            self.assertEqual(admin.post(change_url, data=dict(action="cancel", revision=2)).status_code, 302)
        self.assertIn(b"Examination cancelled", student.get(personal_url).data)
        self.assertNotIn(personal_url.encode(), student.get("/calendar/?view=day&date=2030-01-17").data)
        items = NotificationService(self.database).inbox(1)["items"]
        self.assertEqual(len([item for item in items if item["kind"] == "exam" and item["subject_id"] == sitting_id]), 3)

        created = admin.post("/administration/examinations", data=dict(
            action="create", faculty=faculty, title="Faculty midterms", first="2030-01-16",last="2030-01-16",
            duration=60, examType="Midterm", sectionIds=section_ids))
        self.assertEqual(created.status_code,302,created.data)
        page = created.location
        self.assertEqual(admin.post(page,data=dict(action="generate")).status_code,302)
        plan_id=int(page.rsplit("/",1)[1])
        service=ExaminationService(self.database)
        _, planned=service.plan(6,plan_id)
        first,second=(row for row,_ in planned)
        self.assertEqual(first.end_at,second.start_at)
        faculty_seating = f"/professor/examinations/sittings/{first.id}"
        self.assertEqual(self.client.get(faculty_seating).status_code, 403)
        self.assertEqual(admin.post(page,data=dict(action="lock",sitting=first.id)).status_code,302)
        self.assertEqual(admin.post(page,data=dict(action="generate")).status_code,302)
        self.assertEqual(service.plan(6,plan_id)[1][0][0].start_at,first.start_at)
        self.assertEqual(admin.post(page,data=dict(action="publish")).status_code,302)
        plan,planned=service.plan(6,plan_id)
        self.assertTrue(plan.published)
        self.assertTrue(all(row.status=="Approved" for row,_ in planned))
        self.assertIn(faculty_seating.encode(), self.client.get("/professor/examinations").data)
        self.assertEqual(self.client.get(faculty_seating + "?tab=seating").status_code, 200)
        with self.database.transaction(read_only=True) as session:
            self.assertTrue(all(session.get(ExamSeat, (row.id, 1)) is not None for row, _ in planned))
