(() => {
    'use strict';
    const form = document.getElementById('equipment-borrow-form');
    if (!form) return;
    const faculty = form.querySelector('[data-equipment-faculty-filter]');
    const category = form.querySelector('[data-equipment-category-filter]');
    const search = form.querySelector('[data-equipment-search]');
    const filterStatus = form.querySelector('[data-equipment-filter-status]');
    const empty = form.querySelector('[data-equipment-empty]');
    const cards = [...form.querySelectorAll('[data-equipment-entry]')];
    const basket = form.querySelector('[data-basket]');
    const summary = basket.querySelector('ul');
    const total = basket.querySelector('[data-basket-total]');
    const period = basket.querySelector('[data-basket-period]');
    const resultBox = basket.querySelector('[data-availability-result]');
    const message = basket.querySelector('[data-availability-message]');
    const counts = basket.querySelector('[data-availability-counts]');
    const alternatives = basket.querySelector('[data-availability-alternatives]');
    const submit = basket.querySelector('[data-availability-submit]');
    const waitingSection=basket.querySelector('[data-equipment-waiting]');
    const waitingSubmit=basket.querySelector('[data-waiting-submit]');
    const waitingConsent=form.querySelector('[name=acceptWaiting]');
    const existingWaiting=basket.querySelector('[data-existing-waiting]');
    const labels = basket.dataset;
    let waitingAllowed=false;
    const csrf = form.querySelector('[name=csrf_token]').value;
    let timer = 0, revision = 0, controller;
    let lastPeriod = form.elements.start.value + "|" + form.elements.due.value;

    function chosen() {
        return [...form.querySelectorAll('input[name^="qty_"]')]
            .filter(input => !input.disabled && input.validity.valid && Number(input.value) > 0);
    }
    function refreshFilters() {
        let visible = 0;
        for (const card of cards) {
            const matches = (!faculty.value || card.dataset.equipmentFaculty === faculty.value)
                && (!category.value || card.dataset.equipmentCategory === category.value)
                && (!search.value.trim() || card.textContent.toLocaleLowerCase().includes(search.value.trim().toLocaleLowerCase()));
            card.hidden = !matches;
            card.querySelector('input[name^=qty_]').disabled = Boolean(faculty.value && card.dataset.equipmentFaculty !== faculty.value);
            if (matches) visible++;
        }
        filterStatus.textContent = visible + (visible === 1 ? ' ' + filterStatus.dataset.oneLabel : ' ' + filterStatus.dataset.manyLabel);
        empty.hidden = visible !== 0;
    }
    function refreshBasket() {
        const items = chosen();
        summary.replaceChildren();
        items.forEach(input => {
            const line = document.createElement('li');
            line.textContent = input.value + ' × ' + input.closest('article').querySelector('h3').textContent.trim();
            summary.append(line);
        });
        total.textContent = items.length ? items.length + ' ' + (items.length === 1 ? labels.labelOne : labels.labelMany) : labels.labelNone;
        period.textContent = form.elements.start.value && form.elements.due.value
            ? new Intl.DateTimeFormat(document.documentElement.lang || 'en', {
                dateStyle: 'medium', timeStyle: 'short', timeZone: form.dataset.timeZone
              }).formatRange(new Date(form.elements.start.value), new Date(form.elements.due.value)) : '';
    }
    function invalidate() {
        revision++;
        if (controller) controller.abort();
        resultBox.hidden = true;
        submit.disabled = true;
        waitingAllowed=false;
        waitingSection.hidden=true;
        waitingSubmit.disabled=true;
        existingWaiting.hidden=true;
        existingWaiting.replaceChildren();
    }
    function schedulePreview() {
        clearTimeout(timer);
        invalidate();
        refreshBasket();
        const periodKey = form.elements.start.value + "|" + form.elements.due.value;
        if (periodKey !== lastPeriod) {
            cards.forEach(card => { card.querySelector('[data-period-availability]').textContent = '—'; });
            lastPeriod = periodKey;
        }
        const items = chosen();
        if (!items.length || !faculty.value || !form.elements.start.value || !form.elements.due.value
            || !form.elements.purpose.value.trim()) return;
        if (![faculty,form.elements.start,form.elements.due,form.elements.purpose].every(field => field.checkValidity())) return;
        if (form.elements.reservationMode.value === 'weekly') {
            const seriesFields = ['academicPeriod','recurrenceStart','recurrenceEnd','recurrenceTime'];
            if (seriesFields.some(name => !form.elements[name].value)
                || !form.querySelector('[name=recurrenceDays]:checked')) return;
        }
        resultBox.hidden = false;
        message.textContent = labels.labelChecking;
        counts.textContent = '';
        alternatives.hidden = true;
        alternatives.replaceChildren();
        items.forEach(input => { input.closest('article').querySelector('[data-period-availability]').textContent = '…'; });
        const current = ++revision;
        timer = window.setTimeout(async () => {
            controller = new AbortController();
            try {
                const response = await fetch(form.dataset.availabilityUrl, {
                    method: 'POST', body: new FormData(form), credentials: 'same-origin', cache: 'no-store',
                    headers: {'X-CSRF-Token':csrf,'Accept':'application/json'}, signal:controller.signal
                });
                const data = await response.json();
                if (current !== revision) return;
                if (!response.ok) throw new Error(data.error || labels.labelError);
                const byId = new Map(data.items.map(item => [String(item.typeId), item]));
                cards.forEach(card => {
                    const input=card.querySelector('input[name^=qty_]');
                    const row=byId.get(input.name.slice(4));
                    if (row) card.querySelector('[data-period-availability]').textContent=row.availableQuantity;
                });
                resultBox.hidden=false;
                message.textContent=data.feasible?labels.labelAvailable:labels.labelUnavailable;
                counts.textContent=data.availableUnits+' '+labels.labelAvailableUnits+' · '+data.requestedUnits+' '+labels.labelRequestedUnits;
                alternatives.replaceChildren();
                if (!data.feasible) {
                    data.alternatives.forEach(value => { const li=document.createElement('li');li.textContent=value;alternatives.append(li); });
                    data.alternativePeriods.forEach(value => {
                        const range=new Intl.DateTimeFormat(document.documentElement.lang||'en',{dateStyle:'medium',timeStyle:'short',timeZone:form.dataset.timeZone})
                            .formatRange(new Date(value.startAt),new Date(value.endAt));
                        const li=document.createElement('li');li.textContent=range;alternatives.append(li);
                    });
                    alternatives.hidden=alternatives.childElementCount===0;
                } else alternatives.hidden=true;
                submit.disabled=!data.feasible;
                waitingAllowed=Boolean(data.waitingEligible&&!data.feasible);
                waitingSection.hidden=data.feasible||(!waitingAllowed&&!data.existingWaiting);
                existingWaiting.hidden=!data.existingWaiting;
                existingWaiting.replaceChildren();
                if(data.existingWaiting){
                    existingWaiting.append(document.createTextNode(labels.labelWaitingStatus+' '+(labels['status'+data.existingWaiting.status.replace(/\s+/g,'')]||data.existingWaiting.status)+' '));
                    const link=document.createElement('a');
                    link.href=form.dataset.waitingDetailPrefix.replace(/0$/,String(data.existingWaiting.id));
                    link.textContent=labels.labelViewWaiting;
                    existingWaiting.append(link);
                }
                waitingSubmit.hidden=Boolean(data.existingWaiting);
                waitingSubmit.disabled=!waitingAllowed||Boolean(data.existingWaiting)||!waitingConsent.checked;
            } catch (error) {
                if (error.name==='AbortError'||current!==revision)return;
                resultBox.hidden=false;message.textContent=labels.labelError;counts.textContent='';submit.disabled=true;
                waitingAllowed=false;waitingSection.hidden=true;waitingSubmit.disabled=true;
            }
        },400);
    }
    form.addEventListener('click',event=>{
        const button=event.target.closest('[data-quantity-step]');
        if(!button)return;
        const input=button.closest('.quantity-stepper').querySelector('input[type=number]');
        input.value=Math.max(0,Math.min(1000,Number(input.value||0)+Number(button.dataset.quantityStep)));
        input.dispatchEvent(new Event('input',{bubbles:true}));input.dispatchEvent(new Event('change',{bubbles:true}));
    });
    form.addEventListener('input',event=>{
        const name=event.target.name||'';
        if(name.startsWith('qty_')||['start','due','purpose','reservationMode','academicPeriod','approvalMode','recurrenceStart','recurrenceEnd','recurrenceTime','recurrenceDays'].includes(name))schedulePreview();
        if(event.target===search)refreshFilters();
    });
    form.addEventListener('change',event=>{
        if([faculty,category].includes(event.target))refreshFilters();
        if([faculty,form.elements.start,form.elements.due,form.elements.reservationMode,form.elements.academicPeriod,
            form.elements.approvalMode,form.elements.recurrenceStart,form.elements.recurrenceEnd,form.elements.recurrenceTime].includes(event.target)
            || event.target.name==='recurrenceDays')schedulePreview();
    });
    form.addEventListener('submit',event=>{
        if((event.submitter?.value==='submit'&&submit.disabled)||(event.submitter?.value==='wait'&&waitingSubmit.disabled))event.preventDefault();
    });
    waitingConsent.addEventListener('change',()=>{waitingSubmit.disabled=!waitingAllowed||!waitingConsent.checked||!existingWaiting.hidden;});
    faculty.addEventListener('change',refreshFilters);category.addEventListener('change',refreshFilters);search.addEventListener('input',refreshFilters);
    refreshFilters();refreshBasket();submit.disabled=true;schedulePreview();
})();
