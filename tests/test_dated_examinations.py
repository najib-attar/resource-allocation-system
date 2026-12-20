"""Dated examination approval, generation and university calendar conflicts."""
from datetime import date, datetime, timedelta, timezone
from re import search
from unittest import TestCase

from sqlalchemy import select

from auth_fixtures import authorized_client
from test_course_pages import CoursePageTests
from test_professor_services import ProfessorFixture
from web import app as web_app
from web.exam_seating import assign_seating
from web.examination_service import ExaminationService, _best_rooms
from web.notification_service import NotificationService
from web.persistence.models import AcademicPeriod, Course, Enrollment, ExamSeat, ExamSitting, TeachingAssignment, User


class ExaminationBestFitTests(TestCase):
    def test_fixed_time_can_offer_multiple_room_combinations(self):
        self.assertEqual(_best_rooms(((1, 12), (2, 6), (3, 5), (4, 4)), 10, 3),
                         [[(1, 12)], [(2, 6), (4, 4)], [(2, 6), (3, 5)]])


class DatedExaminationTests(ProfessorFixture):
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
        approval = admin.post("/administration/examinations", data=dict(action="approve",sitting=sitting_id))
        self.assertEqual(approval.status_code, 302, approval.data)
        with self.database.transaction(read_only=True) as session:
            self.assertEqual(session.get(ExamSeat, (sitting_id, 1)).seat_number, "3")
        self.assertEqual(self.client.post(seating_url, data={"action": "regenerate"}).status_code, 400)
        personal = student.get(personal_url)
        self.assertEqual(personal.status_code, 200)
        self.assertIn(b"Row A", personal.data)
        self.assertIn(b"Your seat", personal.data)
        self.assertIn(b"Examination seating assigned", student.get("/notifications/").data)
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
