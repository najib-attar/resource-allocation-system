"""Owner-scoped academic intake and tracking; independent of appointments."""
import uuid
from datetime import date, datetime
from flask import Blueprint, abort, current_app, g, jsonify, redirect, render_template, request, url_for
from sqlalchemy.exc import SQLAlchemyError

from .persistence.database import DatabaseBusy
from .persistence.repository import PersistenceError, SubmissionConflict
from .professor_service import ProfessorRequestError, ProfessorService
from .input_validation import integer, parse_time_slots
from .engine_gateway import EngineIntegrationError
from .professor_dashboard_service import ProfessorDashboardService
from .professor_activity_service import ProfessorActivityService
from .notification_routes import add_notification_urls
from .calendar_service import CalendarError, university_zone
from .course_service import CourseService
from .professor_availability import read_availability
from .research_assistant_service import ResearchTaskError
from .research_delegation_routes import register_delegation_routes
from .academic_change_service import AcademicChangeService, ChangeError
from .persistence.validation import DataValidationError
from .supervision_routes import register_supervision_routes
from .examination_routes import register_professor_examinations
from .examination_service import ExaminationService


def create_professor_blueprint(database_provider):
    blueprint = Blueprint('professor', __name__, url_prefix='/professor')
    register_delegation_routes(blueprint, database_provider, "professor")
    register_supervision_routes(blueprint, database_provider, "supervisor")
    register_professor_examinations(blueprint, database_provider)

    @blueprint.errorhandler(ResearchTaskError)
    def invalid_delegation(error):
        return render_template('workspace_error.html', message=str(error), status=error.status,
            recovery=('professor.delegated_tasks', 'Delegated Tasks')), error.status

    @blueprint.app_template_filter('recorded_time')
    def recorded_time(value):
        return datetime.fromisoformat(value).astimezone(university_zone()).strftime('%d %b %Y, %H:%M')+' ('+university_zone().key+')'

    @blueprint.after_request
    def private(response):
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    @blueprint.errorhandler(PermissionError)
    def forbidden(error):
        return failure(str(error),403)

    @blueprint.errorhandler(ProfessorRequestError)
    @blueprint.errorhandler(ChangeError)
    @blueprint.errorhandler(DataValidationError)
    def invalid(error):
        return failure(str(error),400)

    @blueprint.errorhandler(SubmissionConflict)
    def conflict(error):
        return failure(str(error),409)

    @blueprint.errorhandler(DatabaseBusy)
    @blueprint.errorhandler(PersistenceError)
    @blueprint.errorhandler(SQLAlchemyError)
    def unavailable(error):
        return failure('Academic request data is temporarily unavailable.',503)

    def failure(message,status):
        if request.path.startswith('/professor/academic-requests'):
            return jsonify(error=message),status
        recovery = {
            'professor.home': ('professor.home', 'Professor Home'),
            'professor.availability': ('professor.availability', 'My Availability'),
            'professor.activity': ('professor.activity', 'My Activity'),
        }.get(request.endpoint, ('professor.pages', 'academic requests'))
        return render_template('workspace_error.html',message=message,status=status,
            recovery=recovery),status

    @blueprint.errorhandler(CalendarError)
    def invalid_calendar(error):
        return failure(str(error),400)

    def number(name, default):
        try:
            return int(request.args.get(name, default))
        except (TypeError, ValueError) as error:
            raise ProfessorRequestError('Use integer pagination values.') from error

    @blueprint.get('/')
    def home():
        dashboard = ProfessorDashboardService(database_provider()).load(
            g.principal.user_id, week=request.args.get('week'), month=request.args.get('month'))
        add_notification_urls(dashboard['inbox'])
        return render_template('professor_home.html', home=dashboard)

    @blueprint.get('/activity')
    def activity():
        view = ProfessorActivityService(database_provider()).load(g.principal.user_id,
            kind=request.args.get('kind', ''), group=request.args.get('status', ''), page=number('page', 1))
        return render_template('professor_activity.html', view=view, activity_endpoint='professor.activity')

    @blueprint.get('/availability')
    def availability():
        section = request.args.get('section', 'overview')
        if section in ('general', 'preferences'):
            if current_app.jinja_env.globals.get('group_meetings_enabled'):
                return redirect(url_for('group_meeting_preferences.index', section=section))
            return render_template('professor_availability.html', availability_section=section)
        if section != 'overview':
            abort(404)
        with database_provider().transaction(read_only=True) as session:
            overview = read_availability(session, g.principal.user_id, request.args.get('week'),
                meeting_settings=current_app.jinja_env.globals.get('group_meetings_enabled', False))
        return render_template('professor_availability.html', availability_section=section, overview=overview)

    @blueprint.get('/academic-requests')
    def academic_requests():
        return jsonify(ProfessorService(database_provider()).list_for(g.principal.user_id,
            request.args.get('type', ''), request.args.get('status', ''),
            number('limit', 50), number('offset', 0)))

    @blueprint.get('/academic-requests/<int:request_id>')
    def academic_request(request_id):
        return jsonify(ProfessorService(database_provider()).detail(g.principal.user_id, request_id))

    def service():
        return ProfessorService(database_provider())

    def selected_sections(values):
        return [integer(value, 'section', 1) for value in values.getlist('sectionIds')]

    @blueprint.get('/courses/sections/<int:section_id>')
    def section_roster(section_id):
        course, section, term, students = CourseService(database_provider()).roster(g.principal.user_id, section_id)
        return render_template('courses/roster.html', course=course, section=section, term=term, students=students)

    def form_values(kind, enrollment_exam):
        if any(name in request.form for name in ('userId','requesterId','reviewerId','eligibilityStatus')):
            raise ProfessorRequestError('Identity and eligibility decisions are assigned by the server.')
        form=request.form
        try:
            slots=parse_time_slots(form.get('timeData','') if kind=='Recurring' else
                f"{form.get('day','')}-{form.get('startTime','')}-{form.get('endTime','')}")
            values=dict(type=kind,spaceId=integer(form.get('spaceId'),'resource',1),
                slots=slots,
                title=form.get('title',''),purpose=form.get('purpose',''),facultyDeclaration=form.get('facultyDeclaration',''),
                requiredFeature=form.get('requiredFeature',''),requiredBuilding=form.get('requiredBuilding',''))
            if not enrollment_exam:
                values['participantCount'] = integer(form.get('participantCount'),'participant count',1)
            if kind=='Exam':
                if form.get('canSplitAcrossRooms') not in ('true','false'):
                    raise ProfessorRequestError('Choose whether the examination may split across rooms.')
                values['exam']=dict(courseCode=form.get('courseCode',''),courseName=form.get('courseName',''),
                    examType=form.get('examType',''),canSplitAcrossRooms=form['canSplitAcrossRooms']=='true')
            if kind=='CommitteeMeeting':
                values['participants']=[dict(userId=integer(value,'participant',1),
                    role=form.get('participantRole_'+value,'Participant')) for value in form.getlist('requiredParticipantIds')]
            if 'sectionIds' in form:
                values['courseSectionIds'] = selected_sections(form)
            return values
        except EngineIntegrationError as error:
            raise ProfessorRequestError(str(error)) from error

    @blueprint.post('/academic-requests')
    def submit_api():
        payload=request.get_json(silent=True)
        if not isinstance(payload,dict):raise ProfessorRequestError('Send an academic request JSON object.')
        values=dict(payload)
        key=values.pop('submissionKey',None)
        result=service().submit(g.principal.user_id,values,key)
        return jsonify(service().detail(g.principal.user_id,result)),201

    @blueprint.get('/requests')
    def pages():
        status = request.args.get('status','')
        current = service()
        data = current.list_for(g.principal.user_id, request.args.get('type',''), status,
                                number('limit',50), number('offset',0))
        counts = {key: current.list_for(g.principal.user_id, status=key, limit=1)['total']
                  for key in ('Pending','Approved','History')}
        return render_template('professor_requests.html', data=data, counts=counts)

    @blueprint.get('/requests/<int:request_id>')
    def page(request_id):
        data = service().detail(g.principal.user_id, request_id)
        changes = AcademicChangeService(database_provider()).list_for(g.principal.user_id, request_id=request_id)
        return render_template('professor_request.html', data=data, changes=changes[:25])

    @blueprint.get('/requests/committee-candidates')
    def committee_candidates():
        def key(name):
            value = request.args.get(name, '')
            return integer(value, name, 1) if value else None
        result = service().committee_candidates(g.principal.user_id, faculty=key('faculty'),
            department=key('department'), role=request.args.get('role',''),
            query=request.args.get('query',''), page=key('page') or 1)
        return jsonify(result), 200, {'Cache-Control': 'private, no-store'}

    @blueprint.route('/requests/<int:request_id>/published-change', methods=['GET', 'POST'])
    def propose_change(request_id):
        actor = g.principal.user_id
        item = service().detail(actor, request_id)['item']
        if not item['canPropose']:
            raise ChangeError('Choose an active published reservation.')
        if request.method == 'GET':
            return render_template('professor_published_change.html', item=item, resources=service().directory(actor)['resources'])
        kind = request.form.get('kind')
        changes, dates = {}, None
        try:
            if kind == 'replace':
                if request.form.get('timeData'):
                    changes['slots'] = parse_time_slots(request.form['timeData'])
                if request.form.get('spaceId'):
                    changes['spaceId'] = integer(request.form['spaceId'], 'resource', 1)
                if request.form.get('participantCount') and not (item['type'] == 'Exam' and item['linkedSections']):
                    changes['participantCount'] = integer(request.form['participantCount'], 'participant count', 1)
                if request.form.get('first') or request.form.get('last'):
                    dates = (date.fromisoformat(request.form.get('first', '')),
                             date.fromisoformat(request.form.get('last', '')))
            version = integer(request.form.get('publication'), 'publication', 1)
            revision = integer(request.form.get('revision'), 'revision', 1)
        except (EngineIntegrationError, ValueError) as error:
            raise ChangeError('Enter valid weekly slots, dates, and current publication and request versions.') from error
        key = AcademicChangeService(database_provider()).propose(actor, request_id, version, revision, kind,
            request.form.get('reason', ''), changes, dates)
        return redirect(url_for('professor.published_change', key=key), code=303)

    @blueprint.get('/published-changes/<int:key>')
    def published_change(key):
        try:
            view = AcademicChangeService(database_provider()).detail(g.principal.user_id, key)
        except LookupError:
            abort(404)
        return render_template('academic_change.html', administrative=False, **view)

    @blueprint.post('/requests/<int:request_id>/withdraw')
    def withdraw(request_id):
        try:
            revision = integer(request.form.get('revision'), 'revision', 1)
        except EngineIntegrationError as error:
            raise ProfessorRequestError(str(error)) from error
        service().withdraw(g.principal.user_id, request_id, revision)
        return redirect(url_for('professor.page', request_id=request_id), code=303)

    @blueprint.route('/requests/new',methods=['GET','POST'])
    @blueprint.route('/requests/<int:request_id>/revise',methods=['GET','POST'])
    def form(request_id=None):
        item=service().detail(g.principal.user_id,request_id)['item'] if request_id else None
        if item and not item['canRevise']:
            raise ProfessorRequestError('Published reservations are read-only. A replacement workflow requires separate approval.')
        values=request.form.to_dict() if request.method=='POST' else {}
        if item and request.method=='GET':
            values['timeData']=';'.join(f"{s['day']}-{s['startMinutes']//60:02d}:{s['startMinutes']%60:02d}-{s['endMinutes']//60:02d}:{s['endMinutes']%60:02d}" for s in item['slots'])
            for person in item['participants']:
                values['participantRole_'+str(person['id'])]=person['declaredRole']
        kind=values.get('requestType',request.args.get('type',item['type'] if item else 'OneTime'))
        course = None
        course_action = request.args.get('courseAction')
        try:
            if item and item['linkedSections']:
                course = service().course_context(g.principal.user_id, [row['id'] for row in item['linkedSections']])
            elif course_action or 'sectionIds' in request.args or 'sectionIds' in request.form:
                if item:
                    raise ProfessorRequestError('A manual request cannot be linked through revision.')
                sections = selected_sections(request.form if request.method == 'POST' else request.args)
                course = service().course_context(g.principal.user_id, sections)
        except EngineIntegrationError as failure:
            raise ProfessorRequestError(str(failure)) from failure
        if course_action:
            actions = {'exam': ('Exam', 'Exam'), 'lecture': ('OneTime', 'Additional lecture'),
                       'lab': ('OneTime', 'Laboratory session')}
            if item or course_action not in actions or course is None:
                raise ProfessorRequestError('Choose an exam, additional lecture or laboratory session for your course.')
            kind, label = actions[course_action]
            if request.method == 'GET':
                values.update(title=f"{course['code']} · {label}", courseCode=course['code'], courseName=course['title'])
                if all(row['enrollment'] is not None for row in course['sections']):
                    values['participantCount'] = course['recordedParticipants']
        if kind not in {'Exam','OneTime','Recurring','CommitteeMeeting'}:
            raise ProfessorRequestError('Choose a supported academic request type.')
        if kind == 'Exam' and not item and not course:
            if request.method == 'GET':
                return redirect(url_for('courses.mine', _anchor='teaching-assignments'))
            raise ProfessorRequestError('Select assigned course sections from My Courses to request an examination.')
        enrollment_exam = kind == 'Exam' and course is not None
        teaching_sections = (ExaminationService(database_provider()).professor_courses(g.principal.user_id)[0]
                             if not item and kind in {'OneTime', 'Recurring'} else [])
        selected_ids = {int(value) for value in request.form.getlist('requiredParticipantIds') if value.isdecimal()} if request.method == 'POST' else (
            {person['id'] for person in item['participants']} if item else set())
        directory = service().directory(g.principal.user_id, selected_ids)
        committee_units = service().committee_directory(g.principal.user_id) if kind == 'CommitteeMeeting' else []
        selected_people = [person for person in directory['participants'] if person['id'] in selected_ids]
        if course_action == 'lab':
            directory['resources'] = [row for row in directory['resources'] if row['type'] == 'Laboratory']
        error=None
        if request.method=='POST':
            try:
                revision=integer(request.form.get('revision'),'revision',1) if item else None
                submitted = form_values(kind, enrollment_exam)
                if course_action == 'lab' and not any(row['id'] == submitted['spaceId'] for row in directory['resources']):
                    raise ProfessorRequestError('Choose a configured laboratory for this request.')
                result=service().submit(g.principal.user_id,submitted,request.form.get('submissionKey'),request_id,revision)
                return redirect(url_for('professor.page',request_id=result))
            except (ProfessorRequestError,EngineIntegrationError,SubmissionConflict) as failure:
                error=str(failure)
        return render_template('professor_request_form.html',directory=directory,
            kind=kind,item=item,values=values,error=error,course=course,enrollment_exam=enrollment_exam,
            teaching_sections=teaching_sections,
            committee_units=committee_units, selected_people=selected_people,
            submission_key=values.get('submissionKey') or uuid.uuid4().hex),400 if error else 200

    return blueprint
