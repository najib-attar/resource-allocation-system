"""Seed repeatable operational scenarios in the owner-verified İTÜ K26 demo."""
import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, text, update

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.import_itu_pack import LEVEL, load, organization
from scripts.run_itu_cdmcs import existing_postgres, inspect_database, profile_settings, required_revisions, serving_lock
from scripts.setup_local_demo import connection_url
from web.academic_eligibility import EligibilityService
from web.appointment_service import AppointmentService
from web.engine_gateway import EngineGateway
from web.equipment_service import EquipmentService
from web.persistence import models as m
from web.persistence.database import Database
from web.professor_service import ProfessorService
from web.research_delegation_service import ResearchDelegationService
from web.room_request_service import RoomRequestService
from web.supervision_tasks import SupervisionTasks

ZONE = ZoneInfo("Europe/Istanbul")
SCENARIOS = (
    ("Methods consultation", "pending"),
    ("Literature review", "approve"),
    ("Research scope discussion", "reject"),
    ("Draft feedback", "cancel"),
    ("Milestone planning", "reschedule"),
    ("Data collection review", "approve"),
    ("Results interpretation", "reject"),
    ("Final presentation planning", "approve"),
)
PREFIX = "K26 Operations"


def key(slot, index, kind):
    return uuid5(NAMESPACE_URL, f"itu_pack/K26/operations-v1/{slot}/{index}/{kind}")


def clock(day, hour, minute=0):
    return datetime.combine(day, time(hour, minute), ZONE)


def weekdays(start, count):
    days = []
    while len(days) < count:
        if start.weekday() < 5:
            days.append(start)
        start += timedelta(days=1)
    return days


def backup(directory, pg_bin, settings):
    directory.mkdir(exist_ok=True)
    target = directory / f"before-operations-{datetime.now():%Y%m%d-%H%M%S}.dump"
    command = [str(pg_bin/"pg_dump.exe"), "--no-password", "--format=custom", "--file", str(target),
               "--dbname", "ras_itu_demo", "--username", settings["postgresUser"], "--port", "55546",
               "--host", "127.0.0.1"]
    subprocess.run(command, check=True, env=dict(os.environ, PGPASSWORD=settings["postgresPassword"]))
    subprocess.run([str(pg_bin/"pg_restore.exe"), "--list", str(target)], check=True, stdout=subprocess.DEVNULL)
    return target


class Operations:
    def __init__(self, db, data, report_dir):
        self.db = db
        self.data = data
        self.out = report_dir
        gateway = EngineGateway(ROOT, timeout=45)
        self.appointments = AppointmentService(db, gateway)
        self.rooms = RoomRequestService(db, gateway)
        self.equipment = EquipmentService(db, gateway)
        self.academic = ProfessorService(db)
        self.eligibility = EligibilityService(db)
        self.tasks = SupervisionTasks(db)
        self.delegation = ResearchDelegationService(db)
        self.added = Counter()
        self.errors = []
        self.return_queue = []

    def open(self):
        with self.db.transaction(read_only=True) as session:
            self.paths, self.faculty, self.programs = organization(session)
            self.people = {email.split("@")[0].upper(): uid for uid, email in session.execute(
                select(m.User.id, m.User.email).join(m.LoginAccount, m.LoginAccount.user_id == m.User.id)
                .where(m.User.email.like("k26-%@itu.example.invalid"), m.LoginAccount.enabled.is_(True),
                       m.User.status == "active"))}
        self.admin = self.people["K26-WORKFLOW-ADMIN"]
        self.faculty_slots = {}
        for slot, owner in self.faculty.items():
            if owner is not None:
                self.faculty_slots.setdefault(owner, slot)
        if len(self.faculty_slots) != 13:
            raise ValueError("Expected a login cohort in each of the 13 existing faculties.")
        plan = self.out/"operations-plan.json"
        if plan.exists():
            saved = json.loads(plan.read_text(encoding="utf-8"))
        else:
            start = datetime.now(ZONE) + timedelta(minutes=4)
            saved = {"days": [day.isoformat() for day in weekdays(start.date()+timedelta(days=1), 8)],
                     "pickup_window": start.replace(second=0,microsecond=0).isoformat()}
            plan.write_text(json.dumps(saved, indent=2), encoding="utf-8")
        self.days = [date.fromisoformat(day) for day in saved["days"]]
        self.pickup = datetime.fromisoformat(saved["pickup_window"])

    def programs_only(self):
        staged = {row["email"]:row for row in self.data["university_user"] if row["program"]}
        missing = Counter()
        mappings = defaultdict(list)
        with self.db.transaction() as session:
            for identity, email, department in session.execute(select(m.User.id, m.User.email, m.User.primary_unit_id)
                    .where(m.User.email.like("k26-%@itu.example.invalid"), m.User.program=="")):
                source = staged.get(email)
                if source is None:
                    continue
                _, slot, label = source["program"].split("@")
                level = LEVEL[label]
                mapped = self.programs.get((slot, level))
                if mapped and department == self.paths[slot]["unit_id"]:
                    mappings[mapped[1]].append(identity)
                else:
                    missing[f"{slot} {level}"] += 1
            for program, ids in mappings.items():
                n = session.execute(update(m.User).where(m.User.id.in_(ids), m.User.program=="")
                    .values(program=program)).rowcount
                self.added["program_fields"] += n
        self.missing = missing

    def sample(self, slot, label, action):
        try:
            action()
        except Exception as error:
            self.errors.append({"slot": slot, "case": label, "error": str(error)})
            print(f"{slot} {label}: {error}", flush=True)

    def actors(self, slot):
        return {role: self.people[f"K26-{slot[1:]}-{external}"] for role, external in
                (("advisor","P-0000"), ("reviewer","P-0001"), ("staff","T-0000"), ("assistant","A-0000"),
                 ("undergrad","S-0000"), ("masters","S-0640"), ("doctorate","S-0760"))}

    def resources(self, faculty, slot):
        with self.db.transaction(read_only=True) as session:
            rooms = session.scalars(select(m.Resource.id).join(m.RoomPolicy, m.RoomPolicy.resource_id == m.Resource.id)
                .where(m.RoomPolicy.faculty_id == faculty, m.RoomPolicy.enabled.is_(True),
                       m.Resource.building == "K"+slot[1:], m.Resource.type == "Classroom",
                       m.Resource.capacity >= 40).order_by(m.Resource.id).limit(2)).all()
            types = session.scalars(select(m.EquipmentType.id).where(m.EquipmentType.faculty_id == faculty,
                m.EquipmentType.enabled.is_(True), m.EquipmentType.name.like(f"%({slot})"))
                .order_by(m.EquipmentType.id).limit(8)).all()
        if len(rooms) < 2 or len(types) < 8:
            raise ValueError(f"{slot} lacks the imported room and equipment inventory.")
        return rooms, types

    def managers(self, faculty, staff):
        with self.db.transaction(read_only=True) as session:
            approver = session.get(m.FacultyRoomApprover, faculty)
            custodian = session.get(m.EquipmentCustodian, faculty)
        if approver is None:
            self.rooms.configure_approver(self.admin, faculty, staff)
            room_actor = staff
        else:
            room_actor = approver.user_id
        if custodian is None:
            self.equipment.assign_custodian(self.admin, faculty, staff)
            equipment_actor = staff
        else:
            equipment_actor = custodian.user_id
        return room_actor, equipment_actor

    def meeting(self, faculty, slot, i, people):
        name, state = SCENARIOS[i]
        is_group = i % 2 == 1
        student = people[("masters", "doctorate", "undergrad")[i % 3]]
        advisor = people["advisor"]
        professors = [advisor, people["reviewer"]] if is_group else [advisor]
        optional = [people["assistant"]] if is_group else []
        label = f"{PREFIX} · {slot}-{i+1:02} · {name}"
        with self.db.transaction(read_only=True) as session:
            prior = session.scalar(select(m.Appointment.id).where(m.Appointment.organizer_id==student,
                m.Appointment.purpose==label))
            membership = (session.execute(select(m.Supervision.id, m.SupervisionMember.user_id)
                .join(m.SupervisionMember, m.SupervisionMember.supervision_id == m.Supervision.id)
                .where(m.SupervisionMember.side == "supervisor",
                    m.Supervision.notes == f"Dataset reference: itu_pack/K26/{slot}-SUP{(0 if i%3==0 else 120):03}"))
                .one_or_none() if not is_group and i%3 != 2 else None)
        if prior is not None:
            return
        relationship = membership.id if membership else None
        if membership:
            advisor = membership.user_id
            professors = [advisor]
        day = self.days[i]
        for professor in professors:
            with self.db.transaction(read_only=True) as session:
                available=session.scalar(select(m.ProfessorAvailability.id).where(
                    m.ProfessorAvailability.user_id==professor,m.ProfessorAvailability.day==day.isoweekday(),
                    m.ProfessorAvailability.valid_from<=day,m.ProfessorAvailability.valid_until>=day,
                    m.ProfessorAvailability.start_minutes<=960,m.ProfessorAvailability.end_minutes>=1020))
            if available is None:
                self.appointments.publish_hours(professor,day.isoweekday(),960,1020,day,day)
        identity=self.appointments.submit(student,professors,optional,label,30,clock(day,16),faculty,
                                          deduplicate=True,supervision_id=relationship)
        self.added["group_appointments" if is_group else "individual_appointments"]+=1
        rev=1
        if state=="reschedule":
            self.appointments.reschedule(identity,student,rev,clock(day,16,30))
            self.added["rescheduled_appointments"]+=1
            rev+=1
            state="approve"
        if state=="approve":
            for professor in professors:
                self.appointments.decide(identity,professor,rev,True)
        elif state=="reject":
            self.appointments.decide(identity,advisor,rev,False)
        elif state=="cancel":
            self.appointments.cancel(identity,student,rev)

    def reserve(self, faculty, slot, i, people, resource, approver):
        name,state=SCENARIOS[i]
        student=people["undergrad"]
        purpose=f"{PREFIX} · {slot}-{i+1:02} · Classroom for {name.lower()}"
        with self.db.transaction(read_only=True) as session:
            if session.scalar(select(m.StudentRoomRequest.id).where(
                    m.StudentRoomRequest.organizer_id==student,m.StudentRoomRequest.purpose==purpose)):
                return
        start = clock(self.days[i],18,30) if i == 0 else clock(self.days[i],17)
        values=dict(start=start, duration=60, count=12+i, category="study",
            purpose=purpose,features=["whiteboard"],faculty=faculty,
            participantIds=[people["masters"]],description="Small-group coursework or project preparation.")
        identity=self.rooms.submit(student,values,[],resource)
        self.added["classroom_requests"]+=1
        if state=="cancel":
            self.rooms.cancel(identity,student,1)
        elif approver in self.people.values() and state in ("approve","reject","reschedule"):
            self.rooms.decide(identity,approver,1,state!="reject",
                "The proposed room is available and meets the session requirements." if state!="reject"
                else "The proposed activity requires a documented access and attendance plan.")

    def borrow(self, faculty, slot, i, people, equipment_type, custodian):
        identity_key=key(slot,i,"equipment").hex
        borrower=people[("undergrad","masters","assistant","doctorate")[i%4]]
        with self.db.transaction(read_only=True) as session:
            prior=session.scalar(select(m.BorrowRequest).where(m.BorrowRequest.borrower_id==borrower,
                m.BorrowRequest.submission_key==identity_key))
        if prior is not None:
            if i == 0 and prior.status in ("Approved","Borrowed") and custodian in self.people.values():
                self.return_queue.append((slot,custodian,borrower,prior.id))
            return
        state=SCENARIOS[i][1]
        start=self.pickup if i==0 else clock(self.days[i],11)
        if start <= datetime.now(ZONE):
            start = datetime.now(ZONE).replace(second=0, microsecond=0)+timedelta(minutes=2)
        due=start+timedelta(hours=6 if i==0 else 27)
        purposes=("Instrument orientation and short bench trial","Prototype calibration","Lab measurements",
                  "Calibration exercise","Field observation kit","Course demonstration","Independent experiment",
                  "Final presentation capture")
        identity=self.equipment.submit(borrower,faculty,[{"typeId":equipment_type,"quantity":1}],
            start,due,f"{PREFIX} · {slot}-{i+1:02} · {purposes[i]}",
            "Collect the assigned unit at the faculty desk and complete a condition check.",identity_key)
        self.added["equipment_requests"]+=1
        if i==0 and custodian in self.people.values():
            self.equipment.decide(custodian,identity,True,"Short in-lab trial and same-day return approved.")
            self.return_queue.append((slot,custodian,borrower,identity))
        elif state=="cancel":
            self.equipment.cancel(borrower,identity)
        elif custodian in self.people.values() and state in ("approve","reject","reschedule"):
            self.equipment.decide(custodian,identity,state!="reject",
                "Inventory and safety induction verified." if state!="reject"
                else "The applicant needs the department safety induction for this equipment.")

    def withdrawal_or_review(self, person, i, identity):
        state=SCENARIOS[i][1]
        if state=="cancel":
            self.academic.withdraw(person,identity,1)
        elif state in ("approve","reject","reschedule"):
            item=self.eligibility.detail(self.admin,identity)
            self.eligibility.decide(self.admin,identity,item["revision"],item["reviewVersion"],state!="reject",
                "Course assignment, cohort size and requested facilities verified." if state!="reject"
                else "Provide an updated activity plan and assessment requirements.")

    def request(self, slot, i, people, resource):
        identity_key=key(slot,i,"academic").hex
        person=people["advisor"] if i%2==0 else people["reviewer"]
        with self.db.transaction(read_only=True) as session:
            if session.scalar(select(m.ResourceRequest.id).where(m.ResourceRequest.submission_key==identity_key)):
                return
            courses=session.execute(select(m.CourseSection.id,m.Course.code,m.Course.title).join(
                m.Course,m.Course.id==m.CourseSection.course_id).join(m.TeachingAssignment,
                m.TeachingAssignment.section_id==m.CourseSection.id).where(m.TeachingAssignment.user_id==person,
                m.CourseSection.published_schedule["package"].astext=="itu_pack/K26")
                .order_by(m.CourseSection.id)).all()
        exam=i%2==0
        section,code,title=courses[(i//2)%len(courses)]
        suffix="Written final examination" if exam else "Coursework consultation and demonstration"
        values=dict(type="Exam" if exam else "OneTime",spaceId=resource,participantCount=40,
            title=f"{PREFIX} · {slot}-{i+1:02} · {suffix} ({code})",
            purpose="Provide an accessible room for the rostered section and prepare supervised materials.",
            slots=[dict(day=self.days[i].isoweekday(),startMinutes=1080+(i//5)*60,endMinutes=1140+(i//5)*60)],
            courseSectionIds=[section])
        if exam:
            values["exam"]=dict(courseCode=code,courseName=title,examType="Final",canSplitAcrossRooms=False)
        identity=self.academic.submit(person,values,identity_key)
        self.added["exam_requests" if exam else "other_academic_requests"]+=1
        self.withdrawal_or_review(person,i,identity)

    def submit_task(self, slot, i, people):
        actor=people["advisor"]
        student=people["masters"] if i%2==0 else people["doctorate"]
        related=f"Dataset reference: itu_pack/K26/{slot}-SUP{(0 if i%2==0 else 120):03}"
        task_key=key(slot,i,"supervision")
        with self.db.transaction(read_only=True) as session:
            relationship=session.execute(select(m.Supervision.id,m.SupervisionMember.user_id)
                .join(m.SupervisionMember, m.SupervisionMember.supervision_id==m.Supervision.id)
                .where(m.Supervision.notes==related,m.SupervisionMember.side=="supervisor")).one()
            actor=relationship.user_id
            assigned=session.scalar(select(m.DelegatedResearchTask).where(m.DelegatedResearchTask.supervision_id==relationship.id,
                m.DelegatedResearchTask.submission_key==task_key))
        if assigned is not None:
            return
        name,state=SCENARIOS[i]
        identity=self.tasks.assign(actor,relationship.id,task_key,name,
            "Submit a concise methods note, a list of supporting references, and the next research milestone.",
            (self.days[i]+timedelta(days=4)).isoformat(),[student])
        self.added["academic_tasks"]+=1
        if state=="cancel":
            self.tasks.update(actor,"supervisor",relationship.id,identity,1,"cancel")
        elif state!="pending":
            self.tasks.update(student,"student",relationship.id,identity,1,"submit",
                "I completed a draft and reviewed the supporting sources. The revised timeline is ready for feedback.")
            self.added["task_submissions"]+=1
            if state in ("approve","reject","reschedule"):
                self.tasks.update(actor,"supervisor",relationship.id,identity,2,
                    "approve" if state=="approve" else "revision",
                    "Keep the source log and quantify the selection criteria in the next draft.")
                if state=="reschedule":
                    self.tasks.update(student,"student",relationship.id,identity,3,"submit",
                        "The revision includes explicit selection criteria and a revised milestone table.")
                    self.added["task_submissions"]+=1

    def delegate(self, slot, i, people):
        advisor, assistant = people["advisor"], people["assistant"]
        assignment = key(slot,i,"delegation")
        with self.db.transaction(read_only=True) as session:
            association = session.scalar(select(m.ResearchAssociation.id).where(
                m.ResearchAssociation.professor_id==advisor,m.ResearchAssociation.assistant_id==assistant,
                m.ResearchAssociation.revoked_at.is_(None)))
            if session.scalar(select(m.DelegatedResearchTask.id).where(
                    m.DelegatedResearchTask.association_id==association,
                    m.DelegatedResearchTask.submission_key==assignment)):
                return
        name,state=SCENARIOS[i]
        identity=self.delegation.assign(advisor,association,assignment,name,
            "Organize the project references and record reproducible notes for the next research meeting.",
            (self.days[i]+timedelta(days=4)).isoformat())
        self.added["delegated_tasks"]+=1
        if state=="cancel":
            self.delegation.update(advisor,"professor",identity,1,"cancel")
        elif state in ("approve","reschedule","reject"):
            self.delegation.update(assistant,"assistant",identity,1,"start")
            if state=="approve":
                self.delegation.update(assistant,"assistant",identity,2,"complete")

    def returns(self):
        for slot,custodian,borrower,identity in self.return_queue:
            def inspect_loan():
                with self.db.transaction(read_only=True) as session:
                    loan=session.get(m.BorrowRequest,identity)
                    units=session.scalars(select(m.EquipmentReservation.unit_id).join(m.BorrowItem,
                        m.BorrowItem.id==m.EquipmentReservation.item_id).where(m.BorrowItem.request_id==identity,
                        m.EquipmentReservation.released.is_(False))).all()
                if loan.status=="Approved":
                    if datetime.now(ZONE) < loan.start_at:
                        return
                    self.equipment.handover(custodian,identity,"Custodian verified the test unit at pickup.")
                if loan.status in ("Approved","Borrowed"):
                    self.equipment.intend_return(borrower,identity)
                    self.equipment.return_units(custodian,identity,list(units),"usable",
                                                "Checked against the custody record at return.")
                    self.added["equipment_returns"]+=1
            self.sample(slot,"equipment return",inspect_loan)

    def snapshot(self):
        tables=(m.User,m.LoginAccount,m.Appointment,m.AppointmentEvent,m.AppointmentCommitment,
                m.StudentRoomRequest,m.RoomReservation,m.RoomEvent,m.BorrowRequest,m.EquipmentEvent,
                m.ResourceRequest,m.RequestHistory,m.EligibilityEvent,m.DelegatedResearchTask,m.DelegatedResearchEvent,
                m.Supervision,m.SupervisionAudit,m.Notification)
        with self.db.transaction(read_only=True) as session:
            return {model.__tablename__:session.scalar(select(func.count()).select_from(model)) for model in tables}

    def run(self):
        self.open()
        original=self.snapshot()
        self.programs_only()
        for faculty,slot in self.faculty_slots.items():
            people=self.actors(slot)
            room_ids,types=self.resources(faculty,slot)
            approver,custodian=self.managers(faculty,people["staff"])
            for i in range(len(SCENARIOS)):
                operations=(
                    ("meeting",lambda: self.meeting(faculty,slot,i,people)),
                    ("room",lambda: self.reserve(faculty,slot,i,people,room_ids[0],approver)),
                    ("equipment",lambda: self.borrow(faculty,slot,i,people,types[i],custodian)),
                    ("academic",lambda: self.request(slot,i,people,room_ids[1])),
                    ("supervision",lambda: self.submit_task(slot,i,people)),
                    ("delegated",lambda: self.delegate(slot,i,people)),
                )
                for kind,job in operations:
                    self.sample(slot,f"{kind} {i+1}",job)
            print(f"{slot} faculty complete, {sum(self.added.values()):,} actions, {len(self.errors)} errors",flush=True)
        self.returns()
        final=self.snapshot()
        assert original["university_user"]==final["university_user"]
        assert original["login_account"]==final["login_account"]
        with self.db.transaction(read_only=True) as session:
            capacity = session.scalar(text("""
                SELECT count(*) FROM student_room_request q JOIN resource r ON r.id=q.resource_id
                 WHERE q.purpose LIKE 'K26 Operations%' AND q.attendee_count>r.capacity
            """))
            overlaps=session.scalar(text("""
                SELECT count(*) FROM room_reservation a JOIN student_room_request q ON q.id=a.request_id
                  JOIN room_reservation b ON b.resource_id=a.resource_id AND b.request_id<>a.request_id AND b.period && a.period
                 WHERE q.purpose LIKE 'K26 Operations%'
            """))
            statuses={}
            for model, purpose in ((m.Appointment,m.Appointment.purpose),(m.StudentRoomRequest,m.StudentRoomRequest.purpose),
                                    (m.BorrowRequest,m.BorrowRequest.purpose)):
                statuses[model.__tablename__]=dict(session.execute(select(model.status,func.count())
                    .where(purpose.like(PREFIX+"%")).group_by(model.status)).all())
        assert not capacity and not overlaps
        return {"added":dict(self.added),"table_changes":{t:n-original[t] for t,n in final.items() if n!=original[t]},
                "database_totals":final,"scenario_statuses":statuses,"unresolved_programs":dict(self.missing),
                "non_faculty_departments":[slot for slot,owner in self.faculty.items() if owner is None],
                "errors":self.errors,"room_capacity_violations":capacity,"overlapping_room_reservations":overlaps}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive",type=Path)
    parser.add_argument("--state-dir",type=Path,required=True)
    parser.add_argument("--postgres-bin",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    args=parser.parse_args()
    path=args.state_dir.resolve()
    settings_path,settings=profile_settings(path)
    db=Database(connection_url(settings),lock_timeout=30)
    args.out.mkdir(exist_ok=True)
    data=load(args.archive)
    first=args.out/"operations.json"
    with serving_lock(path), existing_postgres(path,args.postgres_bin):
        if inspect_database(db,settings_path,settings)!=required_revisions():
            raise ValueError("Expected the upgraded owned İTÜ demo.")
        if not first.exists():
            saved=backup(args.out/"private-backups",args.postgres_bin,settings)
            print(f"Verified backup {saved.name}.",flush=True)
        report=Operations(db,data,args.out).run()
        result=args.out/("operations-rerun.json" if first.exists() else "operations.json")
        result.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
        print(json.dumps(report["added"],ensure_ascii=False),flush=True)
    db.dispose()


if __name__=="__main__":
    main()
