"""Authenticated room forms and presentation; no scheduling or SQL in routes."""

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo
from flask import Blueprint, abort, g, jsonify, redirect, render_template, request, session, url_for
from .calendar_service import CalendarError, local_instant, university_zone
from .classroom_seating import format_rows
from .room_request_service import RoomRequestService, RoomRequestError
from .waiting_list_service import WaitingListService
from .recurrence import recurrence_fields
import uuid


def create_room_blueprint(database_provider, gateway_provider, strategy_provider):
    blueprint = Blueprint('rooms', __name__, url_prefix='/rooms')

    def service():
        return RoomRequestService(database_provider(),gateway_provider(),strategy_provider())

    def waiting():
        return WaitingListService(database_provider(), gateway_provider(), strategy_provider())

    def actor():
        return g.principal.user_id

    def requester():
        if not (g.principal.student or g.principal.role == 'Instructor'):
            abort(403,description='Only students and professors may organize room requests.')
        return actor()

    def integer(value):
        try:
            parsed=int(value)
            if not 1 <= parsed <= 2147483647:
                raise ValueError()
            return parsed
        except (TypeError,ValueError) as error:
            raise RoomRequestError('Enter valid positive identifiers, duration and attendee count.') from error

    def invitees():
        return [integer(x) for x in request.form.getlist('professorIds')]

    def fields():
        recurring=recurrence_fields(request.form)
        return {'category':request.form.get('category'),'purpose':request.form.get('purpose',''),
                'description':request.form.get('description',''),'club':request.form.get('club',''),
                'count':integer(request.form.get('count')),'duration':integer(request.form.get('duration')),
                'start':local_instant(request.form.get('start')) if not recurring else None,
                'recurrence':recurring,'features':request.form.getlist('features'),
                'faculty':integer(request.form['faculty']) if request.form.get('faculty') else None,
                'building':request.form.get('building',''),
                'participantIds':[integer(x) for x in request.form.getlist('participantIds')]}

    @blueprint.errorhandler(PermissionError)
    def unauthorized(error):
        if request.endpoint == 'rooms.candidates':
            return jsonify(error=str(error)),403
        return render_template('appointment_error.html',message=str(error)),403

    @blueprint.errorhandler(CalendarError)
    def invalid(error):
        if request.endpoint == 'rooms.candidates':
            return jsonify(error=str(error)),409
        return render_template('appointment_error.html',message=str(error)),409

    @blueprint.get('/')
    def index():
        items = service().list_for(actor())
        tab = request.args.get('tab', 'upcoming')
        def bucket(item):
            status = (item.get('status') or '').casefold()
            if status in {'completed', 'cancelled', 'rejected'} or 'completed' in status or 'cancel' in status or 'reject' in status:
                return 'history'
            if 'pending' in status or 'revision' in status or 'awaiting' in status:
                return 'pending'
            return 'upcoming'
        counts = {key: sum(bucket(item) == key for item in items) for key in ('upcoming', 'pending', 'history')}
        visible = [item for item in items if bucket(item) == tab] if tab in counts else items
        return render_template('room_requests.html',items=visible,counts=counts,tab=tab,zone=university_zone().key)

    def selected_date():
        try:
            day = date.fromisoformat(request.args.get('date', datetime.now(university_zone()).date().isoformat()))
            if not date(1970, 1, 1) <= day < date(2100, 1, 1):
                raise ValueError()
            return day
        except (ValueError, TypeError):
            raise RoomRequestError('Choose a valid room-calendar date.') from None

    @blueprint.get('/directory')
    def catalog():
        capacity = integer(request.args['capacity']) if request.args.get('capacity') else None
        selected = dict(category=request.args.get('category'), building=request.args.get('building'),
                        capacity=capacity, features=request.args.getlist('feature'))
        selected['faculty_id'] = integer(request.args['faculty']) if request.args.get('faculty') else None
        duration = selected_duration()
        directory, buildings = service().catalog(requester())
        faculties = sorted({(room['facultyId'], room['faculty']) for room in directory}, key=lambda row: row[1])
        searched = bool(selected['faculty_id'] or selected['building'])
        if request.args.get('search') and not searched:
            raise RoomRequestError('Choose a faculty or building.')
        day = selected_date()
        rooms = service().catalog(actor(), day=day, duration=duration, **selected)[0] if searched else []
        return render_template('room_catalog.html', rooms=rooms, buildings=buildings, directory=directory,
                               faculties=faculties, searched=searched, duration=duration,
                               selected=selected, day=day)

    def selected_duration():
        value = integer(request.args.get('duration', '60'))
        if value > 1440:
            raise RoomRequestError('Choose a duration from 1 to 1440 minutes.')
        return value

    @blueprint.get('/directory/<int:room_id>')
    def catalog_room(room_id):
        duration = selected_duration()
        room = service().catalog(requester(), room_id=room_id, day=selected_date(), duration=duration)
        week_days = room['week']
        local_zone = ZoneInfo(room['operatingHours']['timezone'])
        morning_slots = [(a, b) for a, b in room['slots'] if a.astimezone(local_zone).hour < 12]
        afternoon_slots = [(a, b) for a, b in room['slots'] if a.astimezone(local_zone).hour >= 12]
        return render_template('room_catalog_detail.html', room=room, slots=room['slots'], duration=duration,
                               week_days=week_days, morning_slots=morning_slots, afternoon_slots=afternoon_slots)

    @blueprint.get('/availability/<int:room_id>')
    def availability(room_id):
        try:
            day=date.fromisoformat(request.args.get('date',datetime.now(university_zone()).date().isoformat()))
        except (ValueError,TypeError) as error:
            raise RoomRequestError('Choose a valid room-calendar date.') from error
        return render_template('room_availability.html',calendar=service().availability(actor(),room_id,day))

    @blueprint.route('/new',methods=['GET','POST'])
    def new():
        requester()
        if request.method == 'POST':
            if request.form.get('action') == 'wait':
                key = waiting().join_room(actor(), fields(), invitees(), integer(request.form.get('waitingFaculty')),
                    request.form.get('policyVersion'), request.form.get('acceptWaiting') == 'yes', request.form.get('submission_key'))
                session["student_draft_completed"] = "room"
                return redirect(url_for('waiting.detail', entry_id=key))
            key=service().submit(actor(),fields(),invitees(),integer(request.form.get('roomId')),submission_key=request.form.get('submission_key'))
            session["student_draft_completed"] = "room"
            return redirect(url_for('rooms.detail',request_id=key))
        initial_start = request.args.get('start')
        initial_duration = selected_duration()
        day = selected_date()
        room = None
        if request.args.get('room'):
            room_id = integer(request.args['room'])
            if initial_start:
                room = service().catalog(actor(), room_id=room_id, day=day, duration=initial_duration)
                if not any(local_instant(initial_start) == start for start, _ in room['slots']):
                    raise RoomRequestError('That time is no longer available. Return to the room to choose another time.')
            else:
                room = service().catalog(actor(), room_id=room_id)
        return render_template('room_request_new.html',directory=service().directory(actor()),item=None, catalog_room=room,
                               waiting_policy=waiting().policy(), submission_key=uuid.uuid4().hex,
                               today=day.isoformat(), initial_start=initial_start,
                               initial_duration=initial_duration, zone=university_zone().key)

    @blueprint.post('/candidates')
    def candidates():
        requester()
        values = fields()
        if request.form.get('catalogRoom'):
            room = service().catalog(actor(), room_id=integer(request.form['catalogRoom']))
            values['catalogRoom'] = room['id']
        result=service().recommend(actor(),values,invitees())
        from .waiting_list_service import WaitingListService
        waiting_service=WaitingListService(database_provider(),gateway_provider(),strategy_provider())
        waiting_faculties=[]
        existing_waiting={}
        if not result.get('candidates') and not values.get('recurrence'):
            policy=waiting_service.policy()
            if policy.get('noticeMinutes') and policy.get('effectiveOfferMinutes'):
                waiting_faculties=waiting_service.room_waiting_faculties(actor(),values,invitees())
                for faculty_id in waiting_faculties:
                    existing=waiting_service.existing_room_queue(actor(),values,invitees(),faculty_id)
                    if existing: existing_waiting[str(faculty_id)]=existing
        result['waitingEligible']=bool(waiting_faculties)
        result['waitingFacultyIds']=waiting_faculties
        result['existingWaiting']={key:{'id':value['id'],'status':value['status']} for key,value in existing_waiting.items()}
        for group in ('candidates','alternatives'):
            for row in result[group]:
                row['localStart']=datetime.fromtimestamp(row['start'],timezone.utc).astimezone(university_zone()).strftime('%Y-%m-%dT%H:%M')
                row['localEnd']=datetime.fromtimestamp(row['end'],timezone.utc).astimezone(university_zone()).strftime('%Y-%m-%dT%H:%M')
        for row in result.get('occurrences',[]):
            row['localStart']=datetime.fromtimestamp(row['start'],university_zone()).strftime('%Y-%m-%d %H:%M')
            row['localEnd']=datetime.fromtimestamp(row['end'],university_zone()).strftime('%Y-%m-%d %H:%M')
        return jsonify(result)

    @blueprint.get('/<int:request_id>')
    def detail(request_id):
        item=service().detail(request_id,actor())
        return render_template('room_request_detail.html',item=item,zone=university_zone().key,
                               waiting=waiting().for_parent('room', request_id, actor()),
                               calendar_date=item['start'].astimezone(university_zone()).date().isoformat())

    @blueprint.route('/<int:request_id>/revise',methods=['GET','POST'])
    def revise(request_id):
        requester()
        item=service().detail(request_id,actor())
        if item['groupRoom']:
            raise RoomRequestError('Group meeting room requests keep their exact scope. Cancel and choose a new candidate.')
        if item['organizerId'] != actor() or item['status'] not in {'Pending Faculty Approval','Needs Revision','Rejected'}:
            raise RoomRequestError('Only a pending organizer request may be revised. Cancel confirmed events and create a new request.')
        if request.method == 'POST':
            service().submit(actor(),fields(),invitees(),integer(request.form.get('roomId')),request_id,integer(request.form.get('revision')))
            return redirect(url_for('rooms.detail',request_id=request_id))
        return render_template('room_request_new.html',directory=service().directory(actor()),item=item,
                               today=datetime.now(university_zone()).strftime('%Y-%m-%d'),zone=university_zone().key)

    @blueprint.post('/<int:request_id>/decision')
    def decision(request_id):
        value=request.form.get('decision')
        if value not in {'approve','reject'}:
            raise RoomRequestError('Choose approve or reject.')
        selected=[integer(k) for k in request.form.getlist('occurrenceIds')] if request.form.get('selectedDates') else None
        service().decide(request_id,actor(),integer(request.form.get('revision')),value == 'approve',request.form.get('reason',''),selected)
        return redirect(url_for('rooms.detail',request_id=request_id))

    @blueprint.post('/<int:request_id>/cancel')
    def cancel(request_id):
        service().cancel(request_id,actor(),integer(request.form.get('revision')))
        return redirect(url_for('rooms.detail',request_id=request_id))

    @blueprint.post('/<int:request_id>/occurrences/<int:occurrence_id>/cancel')
    def cancel_occurrence(request_id,occurrence_id):
        service().cancel_occurrence(request_id,actor(),integer(request.form.get('revision')),occurrence_id)
        return redirect(url_for('rooms.detail',request_id=request_id))

    @blueprint.post('/<int:request_id>/invitation')
    def invitation(request_id):
        value=request.form.get('response')
        if value not in {'accept','decline'}:
            raise RoomRequestError('Choose accept or decline.')
        service().respond(request_id,actor(),integer(request.form.get('revision')),value == 'accept')
        return redirect(url_for('rooms.detail',request_id=request_id))

    @blueprint.route('/configuration',methods=['GET','POST'])
    def configuration():
        hours_faculty = integer(request.args.get('hoursFaculty')) if request.args.get('hoursFaculty') else None
        directory=service().directory(actor(),configuration=True, operating_faculty=hours_faculty)
        if request.method == 'POST':
            action=request.form.get('action')
            if action == 'approver':
                service().configure_approver(actor(),integer(request.form.get('faculty')),integer(request.form.get('approver')))
            elif action == 'policy':
                try:
                    whitelist=[integer(x.strip()) for x in request.form.get('allowedUsers','').split(',') if x.strip()]
                except AttributeError as error:
                    raise RoomRequestError('Enter a comma-separated whitelist of university identifiers.') from error
                service().configure_room(actor(),integer(request.form.get('roomId')),integer(request.form.get('faculty')),
                    request.form.get('enabled') == 'yes',request.form.getlist('categories'),request.form.get('restricted') == 'yes',whitelist,
                    physical_meetings=request.form.get('physicalMeetings') == 'yes')
            elif action == 'operating_hours':
                faculty_value = request.form.get('facultyId', '').strip()
                service().configure_operating_hours(actor(), integer(faculty_value) if faculty_value else None, request.form)
            elif action == 'close':
                service().close_room(actor(),integer(request.form.get('roomId')),local_instant(request.form.get('start')),
                                     local_instant(request.form.get('end')),request.form.get('reason',''))
            elif action == 'reopen':
                service().reopen_room(actor(),integer(request.form.get('closureId')))
            else:
                raise RoomRequestError('Choose a supported room configuration action.')
            return redirect(url_for('rooms.configuration'))
        return render_template('room_configuration.html',directory=directory,zone=university_zone().key)

    @blueprint.route('/configuration/seating', methods=['GET', 'POST'])
    def seating():
        room_id = integer(request.args.get('roomId'))
        room, layout, capacity = service().seating(actor(), room_id)
        plan = format_rows(layout.rows) if layout else ""
        spacing = layout.empty_seats if layout else 1
        error = None
        if request.method == 'POST':
            plan = request.form.get('rows', '')
            spacing = request.form.get('emptySeats', '')
            try:
                try:
                    empty_seats = int(spacing)
                except ValueError as failure:
                    raise RoomRequestError('Choose 0–20 empty seats between students.') from failure
                service().configure_seating(actor(), room_id, plan, empty_seats)
                return redirect(url_for('rooms.seating', roomId=room_id))
            except RoomRequestError as failure:
                error = str(failure)
        return render_template('room_seating.html', room=room, layout=layout, normal_capacity=room.capacity,
                               capacity=capacity, plan=plan, spacing=spacing, error=error), 400 if error else 200

    @blueprint.after_request
    def private_directory(response):
        if request.endpoint in {'rooms.catalog', 'rooms.catalog_room', 'rooms.seating'}:
            response.headers['Cache-Control'] = 'private, no-store'
        return response

    return blueprint
