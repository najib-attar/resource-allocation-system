"""Authenticated notification presentation; identity always comes from the session."""

from datetime import datetime
from flask import Blueprint, g, jsonify, redirect, render_template, request, url_for
from .calendar_service import university_zone
from .notification_service import NotificationService


def add_notification_urls(inbox):
    destinations = {
        'appointment': ('appointments.detail', 'appointment_id'),
        'room': ('rooms.detail', 'request_id'),
        'equipment': ('equipment.detail', 'request_id'),
        'feedback': ('feedback.detail', 'report_id'),
        'eligibility': ('professor.page', 'request_id'),
        'academic': ('professor.page', 'request_id'),
        'group_meeting': ('group_meetings.detail', 'meeting_id'),
        'exam': ('student.examination', 'identity'),
    }
    for item in inbox['items']:
        if item['kind'] == 'delegation':
            workspace = 'professor' if g.principal.role == 'Instructor' else 'research_assistant'
            endpoint, parameter = f'{workspace}.delegated_task', 'task_id'
        elif item['kind'] in {'supervision_task', 'supervision', 'supervision_proposal'}:
            workspace = ('professor' if g.principal.role == 'Instructor' else
                         'student' if g.principal.student else 'research_assistant')
            view, parameter = {'supervision_task': ('task', 'task_id'), 'supervision': ('detail', 'key'),
                               'supervision_proposal': ('proposal', 'key')}[item['kind']]
            endpoint = f'{workspace}.supervision_{view}'
        elif item['kind'] == 'exam' and g.principal.administrator:
            endpoint, parameter = 'administration.exam_detail', 'identity'
        elif item['kind'] == 'exam' and g.principal.role == 'Instructor':
            endpoint, parameter = 'professor.exam_detail', 'identity'
        else:
            endpoint, parameter = destinations[item['kind']]
        arguments = {parameter: item['subject_id']}
        if item.get('waiting_entry_id') is not None:
            endpoint, arguments = 'waiting.detail', {'entry_id': item['waiting_entry_id']}
        if item['kind'] == 'eligibility':
            arguments['_anchor'] = f"eligibility-review-{item['review_version']}"
        elif item['kind'] == 'academic':
            arguments['_anchor'] = f"academic-history-{item['review_version']}"
        elif item['kind'] in {'delegation', 'supervision_task'}:
            arguments['_anchor'] = f"task-revision-{item['review_version']}"
        item['url'] = url_for(endpoint, **arguments)
    return inbox


def create_notification_blueprint(database_provider):
    blueprint = Blueprint('notifications', __name__, url_prefix='/notifications')

    def inbox(limit=20):
        return add_notification_urls(NotificationService(database_provider()).inbox(g.principal.user_id, limit))

    @blueprint.errorhandler(PermissionError)
    def private(error):
        return jsonify(error=str(error)), 403

    @blueprint.errorhandler(ValueError)
    def invalid(error):
        if request.endpoint == 'notifications.index':
            return render_template('workspace_error.html', status=400, message=str(error),
                recovery=('notifications.index', 'Inbox')), 400, {'Cache-Control': 'no-store'}
        return jsonify(error=str(error)), 400

    @blueprint.get('/')
    def index():
        raw = request.args.get('before')
        try:
            before = int(raw) if raw is not None else None
        except ValueError as error:
            raise ValueError('This page of Inbox history is unavailable.') from error
        service = NotificationService(database_provider())
        result = add_notification_urls(service.inbox_page(g.principal.user_id,
            kind=request.args.get('kind', 'all'), read_state=request.args.get('state', 'all'), before=before))
        zone = university_zone()
        for item in result['items']:
            item['display_date'] = item['created_at'].astimezone(zone).date()
        return render_template('notifications.html', inbox=result, kinds=result['kinds'],
            today=datetime.now(zone).date()), 200, {'Cache-Control': 'no-store'}

    @blueprint.get('/feed')
    def feed():
        result = inbox()
        response = jsonify(html=render_template('components/_notification_items.html', inbox=result),
                           unreadCount=result['unreadCount'], throughId=result['throughId'])
        response.headers['Cache-Control'] = 'no-store'
        return response

    @blueprint.post('/read')
    def read():
        raw = request.form.get('id') if 'id' in request.form else request.form.get('throughId')
        try:
            key = int(raw)
        except (TypeError, ValueError) as error:
            raise ValueError('Invalid notification identifier.') from error
        service = NotificationService(database_provider())
        filters = {}
        if 'id' in request.form:
            service.mark_read(g.principal.user_id, notification_id=key)
        else:
            filters = {name: request.form[name] for name in ('kind', 'state') if name in request.form}
            service.mark_read(g.principal.user_id, through_id=key,
                kind=filters.get('kind', 'all'), read_state=filters.get('state', 'all'))
        if request.headers.get('Accept') == 'application/json':
            return jsonify(status='success')
        return redirect(url_for('notifications.index', **filters))

    return blueprint
