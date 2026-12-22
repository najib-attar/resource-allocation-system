"""Instructor-owned reads, submissions and revisions; no allocation authority."""
import re
from sqlalchemy import case, delete, exists, func, or_, select

from .persistence.models import (AcademicPeriod, AllocationRun, ClassroomSeating, ExamDetails,
    LegacyCalendarBinding, LoginAccount, OrganizationUnit, RequestHistory,
    RequestParticipant, RequestSlot, Resource, ResourceRequest, Role, User, RequestEligibility,
    AcademicRequestSection, Course, CourseSection, EligibilityEvent, RequestWithdrawal, ExamRevision,
    ExamSitting, TeachingAssignment)
from .persistence.repository import state_row, save_request_in_session
from .persistence.validation import DataValidationError, validate_request
from .course_request_scope import assigned_course
from .classroom_seating import exam_capacity
from .effective_publication import active_items, current, retirements

EFFECTIVE_STATUS = case((retirements.c.request_id.is_not(None), 'Retired'),
    else_=active_items.c.item['decision']['status'].as_string())
EFFECTIVE_REASON = active_items.c.item['decision']['rejectionReason'].as_string()



ACADEMIC_TYPES = {'Exam', 'OneTime', 'Recurring', 'CommitteeMeeting'}
STATUSES = {'Pending', 'Approved', 'Rejected', 'Cancelled', 'Withdrawn', 'Retired'}


class ProfessorRequestError(ValueError):
    pass


class ProfessorService:
    def __init__(self, database):
        self.database = database

    def _instructor(self, session, actor):
        if type(actor) is not int or actor <= 0 or session.scalar(select(User.id)
                .join(Role, Role.id == User.primary_role_id)
                .join(LoginAccount, LoginAccount.user_id == User.id)
                .where(User.id == actor, Role.name == 'Instructor',
                       func.lower(User.status) == 'active', LoginAccount.enabled.is_(True))) is None:
            raise PermissionError('An active Instructor account is required.')

    def _publication(self, session):
        state = state_row(session)
        run = session.execute(select(AllocationRun.id, AllocationRun.input_revision)
            .where(AllocationRun.id == state.active_run_id, AllocationRun.status == 'success')).first()
        return (run.id if run else None), bool(run and run.input_revision != state.input_revision)

    def _query(self, actor, run_id):
        return (select(ResourceRequest, Resource, EFFECTIVE_STATUS, EFFECTIVE_REASON, RequestEligibility,
            RequestWithdrawal.request_revision).join(Resource,
            Resource.id == ResourceRequest.resource_id).join(RequestEligibility,
            RequestEligibility.request_id == ResourceRequest.id).outerjoin(active_items,
            active_items.c.request_id == ResourceRequest.id).outerjoin(retirements,
            retirements.c.request_id == ResourceRequest.id)
            .outerjoin(RequestWithdrawal, RequestWithdrawal.request_id == ResourceRequest.id)
            .where(ResourceRequest.requester_id == actor, ResourceRequest.type.in_(ACADEMIC_TYPES)))

    def _summary(self, row, resource, status, reason, eligibility, withdrawn_revision):
        return dict(id=row.id, type=row.type, title=row.title, purpose=row.purpose,
            participantCount=row.participant_count, revision=row.revision,
            status='Withdrawn' if withdrawn_revision is not None else status or 'Pending',
            withdrawnRevision=withdrawn_revision,
            requestedResource=dict(id=resource.id, name=resource.name),
            decision=dict(status=status, reason=reason) if status else None,
            eligibilityStatus=eligibility.status,eligibilityReason=eligibility.reason,
            reviewVersion=eligibility.version,reviewedRevision=eligibility.reviewed_revision,
            origin=eligibility.origin,facultyDeclaration=row.faculty_declaration)

    def _context(self, run_id, changed):
        return dict(publicationId=run_id, inputsChangedSincePublication=changed,
            eligibilityReviewSupported=True, creationEnabled=True,
            academicNotificationsSupported=True,
            warnings=[
                'Pending is an allocation state. Eligibility review and calendar publication are separate.',
                'Eligibility approval does not reserve resources or guarantee an allocation.',
                'Course and activity metadata are declarations, not verified teaching affiliations.',
                *(['Inputs have changed since the active allocation publication.'] if changed else [])])

    def list_for(self, actor, request_type='', status='', limit=25, offset=0):
        if request_type and request_type not in ACADEMIC_TYPES:
            raise ProfessorRequestError('Choose Exam, OneTime, Recurring or CommitteeMeeting.')
        if status and status not in STATUSES | {'History'}:
            raise ProfessorRequestError('Choose Pending, Approved, Rejected or Withdrawn.')
        if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or not 0 <= offset <= 2147483647:
            raise ProfessorRequestError('Use a limit from 1 to 100 and a nonnegative offset.')
        with self.database.transaction(read_only=True) as session:
            self._instructor(session, actor)
            run_id, changed = self._publication(session)
            query = self._query(actor, run_id)
            if request_type:
                query = query.where(ResourceRequest.type == request_type)
            if status:
                effective = case((RequestWithdrawal.request_id.is_not(None), 'Withdrawn'),
                    else_=func.coalesce(EFFECTIVE_STATUS, 'Pending'))
                query = query.where(effective.in_(('Rejected', 'Withdrawn', 'Retired')) if status == 'History'
                                    else effective == status)
            request_total = session.scalar(select(func.count()).select_from(query.subquery()))
            request_rows = session.execute(query.order_by(ResourceRequest.submission_order.desc())
                .limit(limit + offset)).all()

            assigned_sections = list(session.scalars(select(TeachingAssignment.section_id)
                .where(TeachingAssignment.user_id == actor)))
            section_scope = ExamSitting.section_ids.contained_by(assigned_sections)
            exam_query = (select(ExamSitting, Course).join(Course, Course.id == ExamSitting.course_id)
                          .where(or_(
                              (ExamSitting.owner_id == actor) & ExamSitting.plan_id.is_(None) & section_scope,
                              ExamSitting.plan_id.is_not(None) & ExamSitting.status.in_(('Approved', 'Cancelled')) &
                              ExamSitting.people.contains([actor]) & section_scope)))
            if request_type not in ('', 'Exam'):
                exam_query = exam_query.where(False)
            elif status == 'Pending':
                exam_query = exam_query.where(ExamSitting.status == 'Pending')
            elif status == 'Approved':
                exam_query = exam_query.where(ExamSitting.status == 'Approved')
            elif status == 'History':
                exam_query = exam_query.where(ExamSitting.status.in_(('Rejected', 'Cancelled')))
            elif status in ('Rejected', 'Withdrawn', 'Retired'):
                exam_query = exam_query.where(ExamSitting.status == status)
            exam_total = session.scalar(select(func.count()).select_from(exam_query.subquery()))
            exam_rows = session.execute(exam_query.order_by(ExamSitting.id.desc()).limit(limit + offset)).all()

            revision_query = (select(ExamRevision, ExamSitting, Course).join(ExamSitting,
                ExamSitting.id == ExamRevision.sitting_id).join(Course, Course.id == ExamSitting.course_id)
                .where(ExamRevision.owner_id == actor, ExamSitting.status == 'Approved', section_scope))
            if request_type not in ('', 'Exam'):
                revision_query = revision_query.where(False)
            if status == 'Pending':
                revision_query = revision_query.where(ExamRevision.status == 'Pending')
            elif status == 'History':
                revision_query = revision_query.where(ExamRevision.status.in_(('Rejected', 'Withdrawn')))
            elif status in ('Rejected', 'Withdrawn'):
                revision_query = revision_query.where(ExamRevision.status == status)
            elif status in ('Approved', 'Cancelled', 'Retired'):
                revision_query = revision_query.where(False)
            else:
                revision_query = revision_query.where(ExamRevision.status.in_(('Pending', 'Rejected', 'Withdrawn')))
            revision_total = session.scalar(select(func.count()).select_from(revision_query.subquery()))
            revision_rows = session.execute(revision_query.order_by(ExamRevision.id.desc())
                .limit(limit + offset)).all()

            merged = [(record[0].submission_order, 0, self._summary(*record)) for record in request_rows]
            for exam, course in exam_rows:
                rooms = ', '.join(room['name'] for room in exam.rooms)
                merged.append((exam.id, 1, dict(id=exam.id, source='dated_exam', type='Exam',
                    title=f'{course.code} · {exam.exam_type}', purpose='', participantCount=len(exam.people),
                    revision=1, status=exam.status, withdrawnRevision=None,
                    requestedResource=dict(id=None, name=rooms or 'No classroom allocated'),
                    decision=None, eligibilityStatus=None, eligibilityReason='', reviewVersion=0,
                    reviewedRevision=0, origin='Dated examination', facultyDeclaration='')))
            for change, exam, course in revision_rows:
                proposed_rooms = ', '.join(room['name'] for room in change.payload['rooms'])
                merged.append((change.id, 2, dict(id=exam.id, source='dated_exam_revision', type='Exam',
                    title=f'{course.code} · {exam.exam_type} revision', purpose='',
                    participantCount=len(change.payload['section_ids']), revision=change.base_revision,
                    status=change.status, withdrawnRevision=None,
                    requestedResource=dict(id=None, name=proposed_rooms or 'No classroom allocated'),
                    decision=None, eligibilityStatus=None, eligibilityReason='', reviewVersion=0,
                    reviewedRevision=0, origin='Examination revision', facultyDeclaration='')))
            merged.sort(key=lambda record: (record[0], record[1]), reverse=True)
            items = [item for _, _, item in merged[offset:offset + limit]]
            total = request_total + exam_total + revision_total
            return dict(items=items, total=total, limit=limit, offset=offset,
                        **self._context(run_id, changed))

    def detail(self, actor, key):
        if type(key) is not int or not 0 < key <= 2147483647:
            raise ProfessorRequestError('Choose a valid academic request.')
        with self.database.transaction(read_only=True) as session:
            self._instructor(session, actor)
            run_id, changed = self._publication(session)
            record = session.execute(self._query(actor, run_id).where(ResourceRequest.id == key)).first()
            if record is None:
                raise PermissionError('This academic request is unavailable or private.')
            row, resource, status, reason, eligibility, withdrawn = record
            item = self._summary(*record)
            item.update(requiredFeature=row.required_feature, requiredBuilding=row.required_building,
                slots=[dict(day=s.day, startMinutes=s.start_minutes, endMinutes=s.end_minutes)
                       for s in session.scalars(select(RequestSlot).where(RequestSlot.request_id == key)
                                               .order_by(RequestSlot.ordinal))])
            exam = session.get(ExamDetails, key)
            item['examDeclaration'] = dict(courseCode=exam.course_code, courseName=exam.course_name,
                examType=exam.exam_type, canSplitAcrossRooms=exam.can_split) if exam else None
            item['participants'] = [dict(id=person.id, name=person.name, declaredRole=participant.role)
                for participant, person in session.execute(select(RequestParticipant, User).join(User,
                    User.id == RequestParticipant.user_id).where(RequestParticipant.request_id == key)
                    .order_by(RequestParticipant.ordinal))]
            published = session.scalar(select(active_items.c.item).where(active_items.c.request_id == key))
            item['allocations'] = [dict(resourceId=a['spaceId'], resourceName=a['spaceName'],
                building=a['building'], **a['slot'], assignedParticipants=a['assignedParticipants'])
                for a in published['fragments']] if published else []
            item['canPropose'] = bool(item['allocations'])
            item['effectivePublicationId'] = published_version['id'] if (published_version := current(session)) else None
            item['history'] = [dict(id=h.id, kind=h.kind, message=h.message, createdAt=h.created_at.isoformat())
                for h in session.scalars(select(RequestHistory).where(RequestHistory.request_id == key)
                                        .order_by(RequestHistory.created_at, RequestHistory.id))]
            item['academicBindings'] = [dict(period=period.name, startDate=period.start_date.isoformat(),
                endDate=period.end_date.isoformat(), timezone=period.timezone,
                weekStart=binding.week_start.isoformat() if binding.week_start else None,
                excludedDates=binding.excluded_dates)
                for binding, period in session.execute(select(LegacyCalendarBinding, AcademicPeriod)
                    .join(AcademicPeriod, AcademicPeriod.id == LegacyCalendarBinding.period_id)
                    .where(LegacyCalendarBinding.request_id == key).order_by(LegacyCalendarBinding.id))]
            if published:
                item['academicBindings'] = published['bindings']
            item['calendarPublic'] = published['public'] if published else row.calendar_public
            item['canRevise'] = withdrawn is None and published is None and status != 'Retired'
            item['canWithdraw'] = item['canRevise'] and eligibility.status in ('Pending Eligibility Review', 'Eligible')
            item['linkedSections'] = [dict(id=section.id, crn=section.crn, code=course.code, title=course.title)
                for section, course in session.execute(select(CourseSection, Course)
                    .join(Course, Course.id == CourseSection.course_id).join(AcademicRequestSection,
                        AcademicRequestSection.section_id == CourseSection.id)
                    .where(AcademicRequestSection.request_id == key).order_by(CourseSection.id))]
            item['eligibilityHistory'] = [dict(version=e.version,revision=e.request_revision,status=e.status,
                reason=e.reason,actorId=e.actor_id,createdAt=e.created_at.isoformat()) for e in session.scalars(
                    select(EligibilityEvent).where(EligibilityEvent.request_id == key).order_by(EligibilityEvent.version))]
            item['instructorAttribution'] = row.academic_instructor_id
            item['calendarNote'] = ('Weekly allocations do not establish dated commitments without explicit '
                'academic bindings. Calendar publication and instructor attribution remain administrative metadata.')
            return dict(item=item, **self._context(run_id, changed))

    def directory(self, actor, participant_ids=()):
        with self.database.transaction(read_only=True) as session:
            self._instructor(session,actor)
            user = session.get(User, actor)
            unit_id, faculty_name, seen = user.primary_unit_id, '', set()
            while unit_id and unit_id not in seen:
                seen.add(unit_id)
                unit = session.get(OrganizationUnit, unit_id)
                if unit is None:
                    break
                if unit.unit_type == 'Faculty':
                    faculty_name = unit.name
                    break
                unit_id = unit.parent_id
            return dict(facultyName=faculty_name, resources=[dict(id=r.id,name=r.name,type=r.type,capacity=r.capacity,building=r.building,
                examCapacity=exam_capacity(r.capacity, layout),
                available=r.available,features=[label for key,label in [('projector','Projector'),
                    ('whiteboard','Whiteboard'),('computers','Computers')] if getattr(r,key)])
                for r, layout in session.execute(select(Resource, ClassroomSeating).outerjoin(
                    ClassroomSeating, ClassroomSeating.resource_id == Resource.id).order_by(Resource.source_order))],
                participants=[dict(id=u.id,name=u.name) for u in session.scalars(select(User).where(
                    User.id.in_(participant_ids)).order_by(User.source_order))] if participant_ids else [])

    def committee_directory(self, actor):
        with self.database.transaction(read_only=True) as session:
            self._instructor(session, actor)
            units = list(session.scalars(select(OrganizationUnit).order_by(OrganizationUnit.name)))
            return [{'id': unit.id, 'name': unit.name, 'type': unit.unit_type,
                     'parent': unit.parent_id} for unit in units if unit.unit_type in {'Faculty', 'Department'}]

    def committee_candidates(self, actor, faculty=None, department=None, role='', query='', page=1):
        allowed = {'Instructor', 'TeachingAssistant', 'Staff', 'Administrator'}
        if role and role not in allowed or type(page) is not int or not 1 <= page <= 100:
            raise ProfessorRequestError('Choose a valid committee role and results page.')
        query = (query or '').strip()[:100]
        with self.database.transaction(read_only=True) as session:
            self._instructor(session, actor)
            if not faculty and not query:
                return {'people': [], 'hasNext': False, 'page': page}
            units = {unit.id: unit for unit in session.scalars(select(OrganizationUnit))}
            scopes = {}
            for key in units:
                current, seen, found_faculty, found_department = key, set(), None, None
                while current in units and current not in seen:
                    seen.add(current)
                    unit = units[current]
                    if unit.unit_type == 'Department' and found_department is None:
                        found_department = current
                    if unit.unit_type == 'Faculty':
                        found_faculty = current
                        break
                    current = unit.parent_id
                scopes[key] = (found_faculty, found_department)
            if faculty and (faculty not in units or units[faculty].unit_type != 'Faculty'):
                raise ProfessorRequestError('Choose an available faculty.')
            if department and (department not in units or scopes[department] != (faculty, department)):
                raise ProfessorRequestError('Choose a department within the faculty.')
            statement = select(User.id, User.name, Role.name).join(Role, Role.id == User.primary_role_id).join(
                LoginAccount, LoginAccount.user_id == User.id).where(
                func.lower(User.status) == 'active', LoginAccount.enabled.is_(True),
                Role.name.in_(allowed), User.id != actor)
            if role:
                statement = statement.where(Role.name == role)
            if faculty:
                scope_ids = [key for key, scope in scopes.items() if scope[0] == faculty and
                             (department is None or scope[1] == department)]
                statement = statement.where(User.primary_unit_id.in_(scope_ids))
            if query:
                statement = statement.where(or_(User.name.ilike('%' + query.replace('%', '\\%').replace('_', '\\_') + '%', escape='\\'),
                    User.id == int(query) if query.isdecimal() else False))
            rows = session.execute(statement.order_by(User.name, User.id).offset((page-1)*20).limit(21)).all()
            return {'people': [{'id': key, 'name': name, 'role': role_name} for key,name,role_name in rows[:20]],
                    'hasNext': len(rows) > 20, 'page': page}

    def course_context(self, actor, section_ids):
        with self.database.transaction(read_only=True) as session:
            self._instructor(session, actor)
            try:
                return assigned_course(session, actor, section_ids)
            except ValueError as error:
                raise ProfessorRequestError(str(error)) from error

    def withdraw(self, actor, key, revision):
        with self.database.transaction() as session:
            state = state_row(session, True)
            self._instructor(session, actor)
            row = session.get(ResourceRequest, key, with_for_update=True)
            if row is None or row.requester_id != actor or row.type not in ACADEMIC_TYPES:
                raise PermissionError('This academic request is unavailable or private.')
            if row.revision != revision or session.get(RequestWithdrawal, key):
                raise ProfessorRequestError('The request changed or was already withdrawn.')
            published = session.scalar(select(active_items.c.request_id).where(active_items.c.request_id == key))
            if published is not None or session.scalar(select(retirements.c.request_id).where(retirements.c.request_id == key)) is not None:
                raise ProfessorRequestError('Published or retired requests cannot be withdrawn.')
            if session.get(RequestEligibility, key).status not in ('Pending Eligibility Review', 'Eligible'):
                raise ProfessorRequestError('Only pending or eligible unpublished requests can be withdrawn.')
            session.add(RequestWithdrawal(request_id=key, request_revision=revision))

    def submit(self, actor, values, submission_key=None, key=None, revision=None):
        if not isinstance(values,dict) or set(values)-{'type','spaceId','participantCount','title','purpose','slots',
                'requiredFeature','requiredBuilding','facultyDeclaration','exam','participants','courseSectionIds'}:
            raise ProfessorRequestError('Use supported academic request fields; identity and review decisions come from the server.')
        if not isinstance(submission_key,str) or not re.fullmatch('[0-9a-f]{32}',submission_key):
            raise ProfessorRequestError('Use a valid submission key. Refresh the form.')
        if 'participants' in values and not isinstance(values['participants'],list):
            raise ProfessorRequestError('Participants must be a list of required committee participants.')
        with self.database.transaction() as session:
            state = state_row(session,True)
            self._instructor(session,actor)
            item = dict(values,requesterId=actor)
            linked = []
            row = None
            if key is not None:
                if type(key) is not int or type(revision) is not int:
                    raise ProfessorRequestError('A current request revision is required.')
                row = session.scalar(select(ResourceRequest).where(ResourceRequest.id == key,
                    ResourceRequest.requester_id == actor).with_for_update())
                if row is None:
                    raise PermissionError('This academic request is unavailable or private.')
                if row.revision != revision:
                    raise ProfessorRequestError('The request changed. Refresh before revising.')
                if session.get(RequestWithdrawal, key):
                    raise ProfessorRequestError('Withdrawn requests are preserved as history.')
                if (session.scalar(select(active_items.c.request_id).where(active_items.c.request_id == key)) is not None
                        or session.scalar(select(retirements.c.request_id).where(retirements.c.request_id == key)) is not None):
                    raise ProfessorRequestError('Requests included in the active publication are read-only, even after eligibility changes. An authorized replacement publication must occur before revision.')
                linked = list(session.scalars(select(AcademicRequestSection.section_id)
                    .where(AcademicRequestSection.request_id == key).order_by(AcademicRequestSection.section_id)))
                if 'courseSectionIds' in item and item['courseSectionIds'] != linked:
                    raise ProfessorRequestError('A declaration revision preserves its original course sections.')
            if 'courseSectionIds' in item or linked:
                try:
                    course = assigned_course(session, actor, item.get('courseSectionIds', linked), lock=True)
                except ValueError as error:
                    raise ProfessorRequestError(str(error)) from error
                if item['type'] not in ('Exam', 'OneTime', 'Recurring'):
                    raise ProfessorRequestError('Choose an exam or teaching request for linked course sections.')
                item['courseSectionIds'] = course['sectionIds']
                if item['type'] == 'Exam':
                    if not isinstance(item.get('exam'), dict):
                        raise ProfessorRequestError('Enter the examination declaration.')
                    item['exam'] = dict(item.get('exam', {}), courseCode=course['code'], courseName=course['title'])
                    if not course['recordedParticipants']:
                        raise ProfessorRequestError('The selected sections have no recorded enrollments for an examination.')
                    item['participantCount'] = course['recordedParticipants']
            for field,maximum in (('title',500),('purpose',2000),('facultyDeclaration',500)):
                value=item.get(field,'')
                if not isinstance(value,str) or len(value.strip())>maximum or (field!='facultyDeclaration' and not value.strip()):
                    raise ProfessorRequestError(f'Enter a valid {field} (maximum {maximum} characters).')
                item[field]=value.strip()
            try:
                validate_request(item,set(session.scalars(select(User.id))),set(session.scalars(select(Resource.id))))
            except DataValidationError as error:
                raise ProfessorRequestError(str(error)) from error
            if item['type']=='Exam':
                exam=item['exam']
                if any(not exam.get(k,'').strip() or len(exam[k])>500 for k in ('courseCode','courseName')) or exam.get('examType') not in {'Midterm','Final','Quiz','General'}:
                    raise ProfessorRequestError('Exam requests require declared course code/name and a supported exam type.')
            if item['type']=='CommitteeMeeting':
                people=item.get('participants',[])
                eligible=set(session.scalars(select(User.id).join(Role, Role.id == User.primary_role_id)
                    .join(LoginAccount, LoginAccount.user_id == User.id).where(
                    func.lower(User.status)=='active', LoginAccount.enabled.is_(True),
                    Role.name.in_(('Instructor','TeachingAssistant','Staff','Administrator')))))
                if not people or any(p['userId'] not in eligible or p['userId'] == actor or
                        len(p.get('role',''))>100 for p in people):
                    raise ProfessorRequestError('Select at least one active eligible academic or staff participant.')
            if row is None:
                prior=session.scalar(select(ResourceRequest).where(ResourceRequest.submission_key==submission_key))
                if prior is not None:
                    meta=session.get(RequestEligibility,prior.id)
                    if prior.requester_id!=actor or meta.origin!='Professor' or meta.submitted_by!=actor:
                        raise PermissionError('This submission key is unavailable.')
                result=save_request_in_session(session,item,submission_key)
                meta=session.get(RequestEligibility,result)
                if prior is None:
                    meta.origin,meta.submitted_by='Professor',actor
                    meta.version+=1
                    session.add_all(AcademicRequestSection(request_id=result, section_id=section)
                                    for section in item.get('courseSectionIds', []))
                return result
            for field,attribute in (('type','type'),('spaceId','resource_id'),('participantCount','participant_count'),
                    ('title','title'),('purpose','purpose'),('facultyDeclaration','faculty_declaration'),
                    ('requiredFeature','required_feature'),('requiredBuilding','required_building')):
                setattr(row,attribute,item.get(field,''))
            row.revision+=1
            session.flush()
            for model in (RequestSlot,RequestParticipant,ExamDetails):
                session.execute(delete(model).where(model.request_id==key))
            for ordinal,slot in enumerate(item['slots'],1):
                session.add(RequestSlot(request_id=key,ordinal=ordinal,day=slot['day'],start_minutes=slot['startMinutes'],end_minutes=slot['endMinutes']))
            if item['type']=='Exam':
                exam=item['exam']
                session.add(ExamDetails(request_id=key,course_code=exam['courseCode'],course_name=exam['courseName'],exam_type=exam['examType'],can_split=exam['canSplitAcrossRooms']))
            for ordinal,p in enumerate(item.get('participants',[]),1):
                session.add(RequestParticipant(request_id=key,ordinal=ordinal,user_id=p['userId'],role=p.get('role') or 'Participant'))
            session.add(RequestHistory(request_id=key,kind='revision',message=f'Revised by Instructor {actor}; eligibility review required again.'))
            return key
