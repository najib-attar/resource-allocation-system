"""Administrative read pages; authoritative service routes retain all mutations."""
from flask import Blueprint, g, redirect, render_template, request, url_for

from .admin_dashboard_service import AdminDashboardService
from .admin_management_service import AdministrationManagement
from .research_assistant_service import ResearchTaskError
from .research_delegation_routes import form_number
from .research_delegation_service import ResearchAssociationService


def create_administration_blueprint(database_provider):
    blueprint = Blueprint('administration', __name__, url_prefix='/administration')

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
