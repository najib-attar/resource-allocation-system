"""Administrative read pages; authoritative service routes retain all mutations."""
from pathlib import Path

from flask import Blueprint, current_app, g, redirect, render_template, request, url_for
from sqlalchemy.exc import SQLAlchemyError

from .admin_dashboard_service import AdminDashboardService
from .admin_management_service import AdministrationManagement
from .research_assistant_service import ResearchTaskError
from .research_delegation_routes import form_number
from .research_delegation_service import ResearchAssociationService
from .academic_change_service import AcademicChangeService
from .engine_gateway import EngineGateway
from .persistence.repository import PersistenceError
from .supervision_routes import register_supervision_routes
from .examination_routes import register_administration_examinations


def create_administration_blueprint(database_provider):
    blueprint = Blueprint('administration', __name__, url_prefix='/administration')
    register_supervision_routes(blueprint, database_provider, "administration")
    register_administration_examinations(blueprint, database_provider)

    @blueprint.after_request
    def private(response):
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    @blueprint.errorhandler(ValueError)
    def invalid(error):
        return render_template('administration/error.html', message=str(error)), 400

    @blueprint.errorhandler(LookupError)
    def missing(error):
        return render_template('administration/error.html', message=str(error)), 404

    @blueprint.errorhandler(PermissionError)
    def forbidden(error):
        return render_template('administration/error.html', message=str(error)), 403

    @blueprint.get('/')
    def home():
        return render_template('administration/home.html', home=AdminDashboardService(database_provider()).load(
            g.principal.user_id, request.args.get('queue', 'all')))

    def management(method, default_tab, filter_name):
        term = request.args.get('q', '').strip()
        if len(term) > 120:
            raise ValueError('Enter a search of up to 120 characters.')
        try:
            page = int(request.args.get('page', '1'))
        except ValueError as error:
            raise ValueError('Choose a valid management page.') from error
        tab, selected = request.args.get('tab', default_tab), request.args.get(filter_name, '')
        service = AdministrationManagement(database_provider())
        view = getattr(service, method)(g.principal.user_id, tab, term, selected, page)
        return render_template(f'administration/{method}.html', view=view, tab=tab, term=term, selected=selected)

    @blueprint.get('/resources')
    def resources():
        return management('resources', 'spaces', 'kind')

    @blueprint.get('/directory')
    def directory():
        return management('directory', 'people', 'role')

    @blueprint.get('/academic')
    def academic():
        return management('academic', 'sections', 'kind')

    @blueprint.get('/academic/changes')
    def academic_changes():
        page = form_number(request.args, 'page', 1)
        proposals = AcademicChangeService(database_provider()).list_for(g.principal.user_id, page=page)
        return render_template('administration/academic_changes.html', proposals=proposals[:25],
                               page=page, has_next=len(proposals) > 25 and page < 10000)

    @blueprint.route('/academic/changes/<int:key>', methods=['GET', 'POST'])
    def academic_change(key):
        gateway = EngineGateway(Path(__file__).resolve().parent.parent, current_app.config['BACKEND_TIMEOUT'],
                                current_app.logger)
        service = AcademicChangeService(database_provider(), gateway)
        actor = g.principal.user_id
        if request.method == 'POST':
            revision = form_number(request.form, 'revision')
            action = request.form.get('action')
            try:
                if action in ('approve', 'reject'):
                    service.decide(actor, key, revision, action == 'approve', request.form.get('reason', ''))
                elif action == 'run':
                    service.run_candidate(actor, key, revision)
                elif action == 'activate':
                    service.activate(actor, key, revision)
                else:
                    raise ValueError('Choose an academic publication action.')
            except PersistenceError as error:
                return render_template('administration/error.html', message=str(error)), 409
            except SQLAlchemyError:
                return render_template('administration/error.html',
                    message='The change could not be saved. Reopen the proposal to check its current state.'), 409
            return redirect(url_for('administration.academic_change', key=key), code=303)
        return render_template('academic_change.html', administrative=True, **service.detail(actor, key, administrative=True))

    @blueprint.get('/runs/<int:run_id>')
    def run(run_id):
        try:
            page = int(request.args.get('page', '1'))
            allocation_page = int(request.args.get('allocation_page', '1'))
        except ValueError as error:
            raise ValueError('Choose a valid history page.') from error
        return render_template('administration/run.html', run=AdminDashboardService(database_provider()).run_detail(
            g.principal.user_id, run_id, page, allocation_page))

    @blueprint.get('/reports')
    def reports():
        run_page = request.args.get('run_page')
        if run_page is not None:
            try:
                run_page = int(run_page)
            except ValueError as error:
                raise ValueError('Choose a valid allocation history page.') from error
        return render_template('administration/reports.html', report=AdminDashboardService(database_provider()).report(
            g.principal.user_id, request.args.get('domain', 'allocation'),
            request.args.get('start'), request.args.get('end'), run_page=run_page))

    @blueprint.route('/research-associations', methods=['GET', 'POST'])
    def research_associations():
        service = ResearchAssociationService(database_provider())
        error = None
        if request.method == 'POST':
            try:
                action = request.form.get('action')
                if action == 'create':
                    service.create(g.principal.user_id, form_number(request.form, 'professor_id'),
                                   form_number(request.form, 'assistant_id'))
                elif action == 'revoke':
                    service.revoke(g.principal.user_id, form_number(request.form, 'association_id'))
                else:
                    raise ResearchTaskError('Choose a supported association action.')
                return redirect(url_for('administration.research_associations'), code=303)
            except ResearchTaskError as failure:
                error = failure
        return render_template('administration/research_associations.html',
            directory=service.directory(g.principal.user_id), error=error), error.status if error else 200

    return blueprint
