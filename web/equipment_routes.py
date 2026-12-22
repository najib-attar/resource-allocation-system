"""Equipment forms and shared-layout presentation; services enforce authority."""
from datetime import datetime, timedelta, timezone
import json
import uuid

from flask import Blueprint, current_app, g, jsonify, redirect, render_template, request, session, url_for
from itsdangerous import BadSignature,URLSafeSerializer
from .calendar_service import CalendarError, local_instant, university_zone
from .equipment_service import EquipmentError, EquipmentService
from .waiting_list_service import WaitingListService
from .recurrence import recurrence_fields
from .recurring_records import submission_fingerprint


def create_equipment_blueprint(database_provider, gateway_provider):
    blueprint = Blueprint('equipment', __name__, url_prefix='/equipment')

    def service():
        return EquipmentService(database_provider(), gateway_provider())

    def waiting():
        return WaitingListService(database_provider(), gateway_provider())

    def actor():
        return g.principal.user_id

    def integer(value):
        try:
            number = int(value)
            if not 1 <= number <= 2147483647:
                raise ValueError()
            return number
        except (ValueError, TypeError) as error:
            raise EquipmentError('Enter positive identifiers and quantities.') from error

    def specifications(value):
        try:
            return json.loads(value or '{}')
        except (ValueError, TypeError) as error:
            raise EquipmentError('Specifications must be a valid JSON object of text values.') from error

    @blueprint.errorhandler(PermissionError)
    def forbidden(error):
        return render_template('equipment_error.html', message=str(error)), 403

    @blueprint.errorhandler(CalendarError)
    def invalid(error):
        return render_template('equipment_error.html', message=str(error)), 409

    @blueprint.get('/')
    def index():
        items = service().list_for(actor())
        tab = request.args.get('tab', 'active')
        def bucket(item):
            status = (item.get('status') or '').casefold()
            if any(value in status for value in ('completed', 'returned', 'cancelled', 'rejected')):
                return 'history'
            if 'pending' in status or 'awaiting' in status:
                return 'pending'
            return 'active'
        counts = {key: sum(bucket(item) == key for item in items) for key in ('active', 'pending', 'history')}
        visible = [item for item in items if bucket(item) == tab] if tab in counts else items
        return render_template('equipment_requests.html', items=visible, counts=counts, tab=tab, directory=service().directory(actor()))

    @blueprint.post('/catalog/availability')
    def availability_preview():
        source=request.form
        try:
            faculty=integer(source.get('faculty'))
            start=local_instant(source.get('start'))
            due=local_instant(source.get('due'))
            items=[{'typeId':integer(key[4:]),'quantity':integer(value),
                    'specifications':specifications(source.get('spec_'+key[4:],'{}'))}
                   for key,value in source.items() if key.startswith('qty_') and value not in {'','0'}]
            if not items:
                return jsonify(feasible=False,error='Select at least one equipment item.'),400
            result=service().recommend(actor(),faculty,items,start,due,recurrence_fields(source))
            requested={item['typeId']:item['quantity'] for item in items}
            lines=[{'typeId':item['typeId'],'availableQuantity':item['availableQuantity'],
                    'requestedQuantity':requested[item['typeId']],
                    'available':item['reasonCode']=='AVAILABLE'} for item in result['items']]
            alternative_ids={key for item in result['items'] for key in item['alternativeTypeIds']}
            names={item['id']:item['name'] for item in service().browse(actor())}
            alternatives=[names[key] for key in sorted(alternative_ids) if key in names]
            periods=[{'startAt':datetime.fromtimestamp(period['start'],timezone.utc).astimezone(university_zone()).isoformat(),
                      'endAt':datetime.fromtimestamp(period['end'],timezone.utc).astimezone(university_zone()).isoformat()}
                     for period in result['alternativePeriods']]
            from .waiting_list_service import WaitingListService
            queue={'kind':'equipment','faculty':faculty,'items':service()._items(items),'start':start,'due':due}
            waiting_service=waiting()
            existing=waiting_service.existing_for_queue(actor(),'equipment',queue) if not result['feasible'] and not recurrence_fields(source) else None
            directory=service().directory(actor())
            faculty_row=next((row for row in directory.get('faculties',[]) if row.get('id')==faculty),{})
            reviewer=faculty_row.get('custodianId')
            waiting_policy=waiting_service.policy()
            waiting_eligible=(not result['feasible'] and not recurrence_fields(source) and bool(reviewer)
                and bool(waiting_policy['noticeMinutes']) and bool(waiting_policy['effectiveOfferMinutes'])
                and all(item['reasonCode'] in {'AVAILABLE','INSUFFICIENT_QUANTITY'} for item in result['items']))
            response=jsonify(feasible=result['feasible'],items=lines,requestedUnits=sum(requested.values()),
                             availableUnits=sum(line['availableQuantity'] for line in lines),
                             alternatives=alternatives,alternativePeriods=periods,
                             waitingEligible=waiting_eligible,existingWaiting=({'id':existing['id'],'status':existing['status']} if existing else None))
            response.headers['Cache-Control']='no-store'
            return response
        except PermissionError:
            return jsonify(feasible=False,error='This equipment catalog is unavailable for your account.'),403
        except (CalendarError,EquipmentError,ValueError,TypeError):
            return jsonify(feasible=False,error='Check the selected faculty, dates and quantities.'),400

    @blueprint.route('/catalog', methods=['GET', 'POST'])
    def catalog():
        source = request.form if request.method == 'POST' else request.args
        default_start = (datetime.now(university_zone())+timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
        start_text = source.get('start', default_start.strftime('%Y-%m-%dT%H:%M'))
        due_text = source.get('due', (default_start+timedelta(days=3)).strftime('%Y-%m-%dT%H:%M'))
        start, due = local_instant(start_text), local_instant(due_text)
        recurring=recurrence_fields(source)
        search = source.get('catalogSearch', '').strip()[:120]
        category_filter = source.get('catalogCategory', '').strip()[:120]
        faculty_filter = integer(source['faculty']) if source.get('faculty') else None
        rows = service().catalog(actor(), start, due)
        categories = sorted({row['category'] for row in rows})
        searched = True
        result = None
        preview_token=None
        if request.method == 'POST':
            action=source.get('action')
            items = [{'typeId': integer(key[4:]), 'quantity': integer(value),
                      'specifications': specifications(source.get('spec_'+key[4:], '{}'))}
                     for key, value in source.items() if key.startswith('qty_') and value not in {'', '0'}]
            faculty = integer(source.get('faculty')) if action in {'recommend','submit','wait'} else None
            signer=URLSafeSerializer(current_app.secret_key,salt='recurring-equipment-preview')
            digest=submission_fingerprint({k:source.getlist(k) for k in source if k not in {'csrf_token','action','previewToken'}})
            reviewed=False
            if recurring and source.get('previewToken'):
                try:reviewed=signer.loads(source['previewToken'])==digest
                except BadSignature:pass
            if action == 'recommend':
                result = service().recommend(actor(), faculty, items, start, due,recurring)
                if recurring and (result['feasible'] or (recurring['approvalMode']=='partial' and any(p['feasible'] for p in result['occurrences']))):preview_token=signer.dumps(digest)
                for period in result['alternativePeriods']:
                    period['startAt'] = datetime.fromtimestamp(period['start'], timezone.utc)
                    period['endAt'] = datetime.fromtimestamp(period['end'], timezone.utc)
                for period in result.get('occurrences',[]):
                    period['startAt']=datetime.fromtimestamp(period['start'],timezone.utc)
                    period['endAt']=datetime.fromtimestamp(period['end'],timezone.utc)
            elif action == 'submit':
                key = service().submit(actor(), faculty, items, start, due, source.get('purpose', ''), source.get('notes', ''), source.get('submission_key'),recurring)
                session["student_draft_completed"] = "equipment"
                return redirect(url_for('equipment.detail', request_id=key))
            elif action == 'availability':
                pass
            elif source.get('action') == 'wait':
                if recurring:raise EquipmentError('A recurring series cannot join independent waiting lists. Review unavailable dates and revise the whole proposal.')
                key = waiting().join_equipment(actor(), faculty, items, start, due, source.get('purpose', ''), source.get('notes', ''),
                    source.get('policyVersion'), source.get('acceptWaiting') == 'yes', source.get('submission_key'))
                session["student_draft_completed"] = "equipment"
                return redirect(url_for('waiting.detail', entry_id=key))
            else:
                raise EquipmentError('Choose check availability or submit.')
        alternatives = {}
        if result:
            alternative_ids = {key for item in result['items'] for key in item['alternativeTypeIds']}
            if alternative_ids:
                alternatives = {item['id']: item['name'] for item in service().browse(actor())
                                if item['id'] in alternative_ids}
        return render_template('equipment_catalog.html', items=rows, categories=categories, alternatives=alternatives, directory=service().directory(actor()),
            waiting_policy=waiting().policy(),
            start=start_text, due=due_text, zone=university_zone().key, result=result,
            preview_token=preview_token, searched=searched, search=search, faculty_filter=faculty_filter, category_filter=category_filter,
            submission_key=source.get('submission_key') or uuid.uuid4().hex)

    @blueprint.get('/<int:request_id>')
    def detail(request_id):
        return render_template('equipment_detail.html', item=service().detail(actor(), request_id),
                               waiting=waiting().for_parent('equipment', request_id, actor()))

    @blueprint.post('/<int:request_id>/<action>')
    def transition(request_id, action):
        current = service()
        occurrence=integer(request.form['occurrenceId']) if request.form.get('occurrenceId') else None
        selected=[integer(k) for k in request.form.getlist('occurrenceIds')] if request.form.get('selectedDates') else None
        if action == 'approve':
            current.decide(actor(), request_id, True, request.form.get('reason', ''),selected)
        elif action == 'reject':
            current.decide(actor(), request_id, False, request.form.get('reason', ''),selected)
        elif action == 'decision':
            if request.form.get('decision') not in {'approve','reject'}:raise EquipmentError('Choose approve or reject.')
            current.decide(actor(),request_id,request.form['decision']=='approve',request.form.get('reason',''),selected)
        elif action == 'cancel':
            current.cancel(actor(), request_id)
        elif action == 'cancel-occurrence':
            if occurrence is None:raise EquipmentError('Choose a series occurrence.')
            current.cancel_occurrence(actor(),request_id,occurrence)
        elif action == 'handover':
            current.handover(actor(), request_id, request.form.get('condition', ''),occurrence)
        elif action == 'intend-return':
            current.intend_return(actor(), request_id)
        elif action == 'return':
            current.return_units(actor(), request_id, [integer(v) for v in request.form.getlist('unitIds')],
                request.form.get('condition'), request.form.get('notes', ''))
        elif action == 'extension':
            current.request_extension(actor(), request_id, local_instant(request.form.get('due')), request.form.get('reason', ''),occurrence)
        elif action in {'approve-extension', 'reject-extension'}:
            current.decide_extension(actor(), request_id, integer(request.form.get('extensionId')), action == 'approve-extension')
        else:
            return jsonify(error='Unknown borrowing operation.'), 404
        return redirect(url_for('equipment.detail', request_id=request_id))

    @blueprint.route('/inventory/<int:faculty_id>', methods=['GET', 'POST'])
    def inventory(faculty_id):
        current = service()
        # This read verifies current custodian authority even for malformed POST actions.
        current.inventory(actor(), faculty_id)
        if request.method == 'POST':
            action = request.form.get('action')
            if action == 'type':
                current.create_type(actor(), faculty_id, request.form.get('category'), request.form.get('name'),
                    request.form.get('description', ''), specifications(request.form.get('specifications')),
                    integer(request.form.get('max_days')), request.form.get('pickup', ''),
                    [integer(x) for x in request.form.getlist('eligible_faculties')])
            elif action == 'unit':
                current.add_unit(actor(), integer(request.form.get('type_id')), request.form.get('asset_tag'), request.form.get('condition', 'usable'))
            elif action == 'condition':
                current.set_condition(actor(), integer(request.form.get('unit_id')), request.form.get('condition'), request.form.get('notes', ''))
            elif action == 'policy':
                current.configure_type(actor(), integer(request.form.get('type_id')), request.form.get('enabled') == 'on', integer(request.form.get('max_days')))
            else:
                raise EquipmentError('Choose an inventory operation.')
            return redirect(url_for('equipment.inventory', faculty_id=faculty_id))
        return render_template('equipment_inventory.html', inventory=current.inventory(actor(), faculty_id),
                               faculty_id=faculty_id, directory=current.directory(actor()))

    @blueprint.route('/custodians', methods=['GET', 'POST'])
    def custodians():
        accounts = service().management_directory(actor())
        if request.method == 'POST':
            service().assign_custodian(actor(), integer(request.form.get('faculty')), integer(request.form.get('custodian')))
            return redirect(url_for('equipment.custodians'))
        return render_template('equipment_custodians.html', directory=service().directory(actor()), accounts=accounts)

    return blueprint
