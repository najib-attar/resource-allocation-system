"""Staff workspace. Mutations remain with room, equipment and feedback blueprints."""
from flask import Blueprint, g, render_template, request

from .notification_routes import add_notification_urls
from .persistence.models import FEEDBACK_PRIORITIES, FEEDBACK_STATES
from .staff_service import OPERATIONS, StaffPortal


def create_staff_blueprint(database_provider):
    blueprint = Blueprint('staff', __name__, url_prefix='/staff')

    @blueprint.after_request
    def private(response):
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    @blueprint.errorhandler(ValueError)
    @blueprint.errorhandler(PermissionError)
    def error_response(error):
        status = 403 if isinstance(error, PermissionError) else 400
        return render_template('workspace_error.html', message=str(error), status=status,
                               recovery=('staff.home', 'Staff Home')), status

    def service():
        return StaffPortal(database_provider())

    def filters():
        try:
            page = int(request.args.get('page', '1'))
        except ValueError as error:
            raise ValueError('Choose a valid page number.') from error
        return request.args.get('q', '').strip(), page

    @blueprint.get('/')
    def home():
        view = service().home(g.principal.user_id)
        add_notification_urls(view['inbox'])
        return render_template('staff_home.html', home=view)

    @blueprint.get('/operations')
    def operations():
        term, page = filters()
        view = service().operations(g.principal.user_id, request.args.get('tab', 'rooms'), term,
                                    request.args.get('status', ''), request.args.get('recurrence', ''), page)
        return render_template('staff_operations.html', view=view, tabs=OPERATIONS)

    @blueprint.get('/issues')
    def issues():
        term, page = filters()
        view = service().issues(g.principal.user_id, term, request.args.get('status', 'open'),
                               request.args.get('priority', ''), request.args.get('kind', ''), page)
        return render_template('staff_issues.html', view=view, statuses=FEEDBACK_STATES, priorities=FEEDBACK_PRIORITIES)

    return blueprint
