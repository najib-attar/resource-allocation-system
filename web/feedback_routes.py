"""Shared feedback screens; services own permissions and state."""
import uuid
from flask import Blueprint, g, redirect, render_template, request, url_for
from .calendar_service import CalendarError
from .feedback_service import FeedbackError, FeedbackService
from .persistence.models import FEEDBACK_CATEGORIES, FEEDBACK_PRIORITIES, FEEDBACK_STATES


def create_feedback_blueprint(database_provider):
    blueprint = Blueprint('feedback', __name__, url_prefix='/feedback')

    def service():
        return FeedbackService(database_provider())

    def student_portal():
        return g.principal.student and not g.principal.administrator

    @blueprint.after_request
    def private_response(response):
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    def integer(value):
        try:
            result = int(value)
            if not 1 <= result <= 9223372036854775807:
                raise ValueError()
            return result
        except (TypeError, ValueError) as error:
            raise FeedbackError('Select valid resource and revision identifiers.') from error

    @blueprint.errorhandler(PermissionError)
    def forbidden(error):
        return render_template('appointment_error.html', message=str(error)), 403

    @blueprint.errorhandler(CalendarError)
    def invalid(error):
        return render_template('appointment_error.html', message=str(error)), 409

    @blueprint.route('/', methods=['GET', 'POST'])
    def index():
        current, actor = service(), g.principal.user_id
        if student_portal():
            error = None
            if request.method == 'POST':
                try:
                    kind, booking_id, resource_id = request.form.get('selection', '').split(':')
                    key = current.submit(actor, kind, integer(booking_id), integer(resource_id),
                        request.form.get('category'), request.form.get('description'), request.form.get('urgent') == 'yes',
                        request.form.get('submission_key'))
                except (ValueError, CalendarError) as failure:
                    error = str(failure) if isinstance(failure, CalendarError) else 'Choose an eligible reservation or loan.'
                else:
                    return redirect(url_for('feedback.index', submitted=key))
            receipt = current.receipt(integer(request.args['submitted']), actor) if request.args.get('submitted') else None
            return render_template('student_resource_reports.html', reports=current.receipts(actor),
                bookings=current.eligible_bookings(actor), submitted=receipt, error=error,
                submission_key=request.form.get('submission_key') or uuid.uuid4().hex), 409 if error else 200
        if request.method == 'POST':
            return '', 405
        managed = current.can_manage(actor)
        scope = request.args.get('scope', 'managed' if managed else 'mine')
        filters = {key:request.args.get(key, '') for key in ('status','category','kind','resource')}
        all_items = current.list_for(actor, scope)
        return render_template('feedback_list.html', items=current.list_for(actor, scope, **filters),
            resources={item['resourceKey']:item['resource'] for item in all_items}, filters=filters, scope=scope,
            managed=managed, states=FEEDBACK_STATES, categories=FEEDBACK_CATEGORIES), 200, {'Cache-Control':'private, no-store'}

    @blueprint.route('/new/<kind>/<int:booking_id>', methods=['GET','POST'])
    def new(kind, booking_id):
        current, actor = service(), g.principal.user_id
        context = current.context(kind, booking_id, actor)
        if request.method == 'POST':
            key = current.submit(actor, kind, booking_id, integer(request.form.get('resourceId')),
                request.form.get('category'), request.form.get('description'), request.form.get('urgent') == 'yes',
                request.form.get('submission_key'))
            return redirect(url_for('feedback.detail', report_id=key))
        return render_template('feedback_new.html', context=context, submission_key=uuid.uuid4().hex)

    @blueprint.get('/<int:report_id>')
    def detail(report_id):
        if student_portal():
            return render_template('student_resource_reports.html',
                receipt=service().receipt(report_id, g.principal.user_id))
        return render_template('feedback_detail.html', item=service().detail(report_id, g.principal.user_id),
            action_key=uuid.uuid4().hex, states=FEEDBACK_STATES, priorities=FEEDBACK_PRIORITIES), 200, {'Cache-Control':'private, no-store'}

    @blueprint.post('/<int:report_id>/update')
    def update(report_id):
        action = request.form.get('action')
        if action not in {'review','reply'}:
            raise FeedbackError('Choose staff review or reporter clarification.')
        service().update(report_id, g.principal.user_id, integer(request.form.get('revision')),
            request.form.get('status'), request.form.get('priority'), request.form.get('response'),
            request.form.get('action_key'), reply=action == 'reply')
        return redirect(url_for('feedback.detail', report_id=report_id))

    return blueprint
