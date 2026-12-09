"""Private course linking, withdrawal and authoritative publication notices."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from uuid import uuid4

from sqlalchemy import select

from auth_fixtures import authorized_client
from postgres_fixtures import ROOT
import test_course_pages
from test_professor_services import ProfessorFixture
from web import app as web_app
from web.academic_eligibility import EligibilityError, EligibilityService
from web.engine_gateway import EngineGateway
from web.notification_service import NotificationService
from web.persistence.models import AcademicPeriod, Course, CourseSection, Enrollment, Notification, TeachingAssignment
from web.persistence.repository import PersistenceError, StaleRun


class ProfessorAcademicLifecycleTests(ProfessorFixture):
    def create(self, kind="OneTime", **changes):
        item = dict(type=kind, spaceId=302, participantCount=5, title="Fictional B2 request",
                    purpose="Disposable verification", slots=[dict(day=2, startMinutes=600, endMinutes=660)])
        if kind == "Exam":
            item["exam"] = dict(courseCode="MANUAL", courseName="Manual declaration",
                                examType="Midterm", canSplitAcrossRooms=True)
        return self.professors.submit(2, {**item, **changes}, uuid4().hex)

    def decide(self, key):
        item = self.professors.detail(2, key)["item"]
        EligibilityService(self.database).decide(6, key, item["revision"], item["reviewVersion"],
                                                 True, "Confirmed eligibility in disposable fixture.")

    def test_withdrawal_wins_against_inflight_run_and_stale_review(self):
        key = self.create()
        self.decide(key)
        item = self.professors.detail(2, key)["item"]
        run, snapshot = self.repository.start_run()
        result, build = EngineGateway(ROOT).execute(snapshot)
        endpoint = f"/professor/requests/{key}/withdraw"
        self.assertEqual(authorized_client(web_app.app, 3).post(endpoint, data={"revision": 1}).status_code, 403)
        self.assertEqual(self.client.post(endpoint, data={"revision": 2}).status_code, 400)
        self.assertEqual(self.client.post(endpoint, data={"revision": 1}).status_code, 303)
        with self.assertRaises(StaleRun):
            self.repository.publish_run(run, result, build)
        with self.assertRaises(EligibilityError):
            EligibilityService(self.database).decide(6, key, 1, item["reviewVersion"], True, "Stale")
        self.assertEqual(self.repository.snapshot()["requests"], [])
        withdrawn = self.professors.detail(2, key)["item"]
        self.assertEqual((withdrawn["status"], withdrawn["withdrawnRevision"]), ("Withdrawn", 1))
        self.assertEqual(withdrawn["history"][-1]["kind"], "withdrawal")
        self.assertFalse(withdrawn["canRevise"])
        self.assertEqual(len(NotificationService(self.database).inbox_page(2, kind="academic")["items"]), 0)

    def test_pending_withdrawal_and_eligibility_race_is_serialized(self):
        key = self.create()
        item = self.professors.detail(2, key)["item"]

        def review():
            try:
                EligibilityService(self.database).decide(6, key, 1, item["reviewVersion"], True, "Concurrent")
            except EligibilityError:
                return "stale"
            return "eligible"

        with ThreadPoolExecutor(2) as pool:
            withdrawal = pool.submit(self.professors.withdraw, 2, key, 1)
            review_result = pool.submit(review)
            withdrawal.result()
            self.assertIn(review_result.result(), ("stale", "eligible"))
        self.assertEqual(self.repository.snapshot()["requests"], [])
        self.assertEqual(self.professors.detail(2, key)["item"]["status"], "Withdrawn")

    def test_publication_notice_is_private_deduplicated_and_separate_from_eligibility(self):
        key = self.create()
        self.decide(key)
        inbox = NotificationService(self.database)
        self.assertEqual([item["kind"] for item in inbox.inbox(2)["items"]], ["eligibility"])
        run, snapshot = self.repository.start_run()
        result, build = EngineGateway(ROOT).execute(snapshot)
        self.assertEqual(inbox.inbox_page(2, kind="academic")["items"], [])
        self.repository.publish_run(run, result, build)
        with self.assertRaises(PersistenceError):
            self.repository.publish_run(run, result, build)
        entries = inbox.inbox_page(2, kind="academic")["items"]
        self.assertEqual(len(entries), 1)
        self.assertIn("Resource allocation published for request revision 1", entries[0]["message"])
        self.assertEqual(entries[0]["subject_id"], key)
        self.assertEqual(inbox.inbox_page(3, kind="academic")["items"], [])
        self.assertIn(b"academic-history-", self.client.get("/notifications/?kind=academic").data)
        self.assertEqual(self.client.post(f"/professor/requests/{key}/withdraw", data={"revision": 1}).status_code, 400)
        self.assertEqual(self.professors.detail(2, key)["item"]["status"], "Approved")
        with self.database.transaction(read_only=True) as session:
            self.assertEqual(len(list(session.scalars(select(Notification.id).where(
                Notification.academic_history_id.is_not(None))))), 1)

    def test_linked_course_scope_enrollment_and_manual_requests(self):
        with self.database.transaction() as session:
            course = Course(code="FIC 201", title="Fictional laboratory methods")
            term = AcademicPeriod(name="B2 teaching term", start_date=date(2030, 1, 1),
                                  end_date=date(2030, 1, 31), timezone="Europe/Istanbul")
            session.add_all([course, term])
            session.flush()
            rows = [test_course_pages.CoursePageTests.section(course, term, f"B2-{n}", "unpublished") for n in range(4)]
            session.add_all(rows)
            session.flush()
            first, second, missing, other = [row.id for row in rows]
            session.add_all(TeachingAssignment(section_id=section, ordinal=1, user_id=actor,
                published_name="Fictional teacher") for section, actor in
                ((first, 2), (second, 2), (missing, 2), (other, 3)))
            session.add_all(Enrollment(section_id=section, user_id=actor) for section, actor in
                ((first, 1), (first, 4), (second, 1), (second, 5), (other, 1)))
        sections = f"&sectionIds={first}&sectionIds={second}"
        exam = self.client.get("/professor/requests/new?courseAction=exam" + sections)
        self.assertEqual(exam.status_code, 200, exam.data)
        self.assertIn(b'Distinct participants across available enrollment records: 3', exam.data)
        self.assertIn(b'name="participantCount" min="1" max="2147483647" required value="3"', exam.data)
        lecture = self.client.get(f"/professor/requests/new?courseAction=lecture&sectionIds={missing}")
        self.assertIn(b'Enrollment records unavailable', lecture.data)
        self.assertIn(b'name="participantCount" min="1" max="2147483647" required value=""', lecture.data)
        self.assertEqual(self.client.get(f"/professor/requests/new?courseAction=exam&sectionIds={other}").status_code, 403)
        with self.assertRaises(PermissionError):
            self.create("Exam", courseSectionIds=[other])
        linked = self.create("Exam", courseSectionIds=[first, second], participantCount=7)
        teaching = self.create(courseSectionIds=[missing], title="Fictional additional lecture")
        manual = self.create("Exam")
        self.assertEqual(self.professors.detail(2, manual)["item"]["linkedSections"], [])
        detail = self.professors.detail(2, linked)["item"]
        self.assertEqual(detail["participantCount"], 7)
        self.assertEqual(detail["examDeclaration"]["courseCode"], "FIC 201")
        self.assertEqual([section["id"] for section in detail["linkedSections"]], [first, second])
        course_page = self.client.get("/courses/mine?date=2030-01-07").data
        self.assertIn(f'/professor/requests/{teaching}"'.encode(), course_page)
        self.assertNotIn(f'/professor/requests/{manual}"'.encode(), course_page)
        self.assertNotIn(b"CRN B2-3", course_page)
