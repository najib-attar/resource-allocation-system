(() => {
    const controls = document.querySelector('[data-participant-controls]');
    if (!controls) return;

    const form = controls.closest('form');
    const name = controls.querySelector('[data-name-filter]');
    const role = controls.querySelector('[data-role-filter]');
    const unit = controls.querySelector('[data-unit-filter]');
    const status = controls.querySelector('[data-participant-status]');
    const filterStatus = controls.querySelector('[data-filter-status]');
    const selection = controls.querySelector('[data-participant-selection]');
    const sections = [...form.querySelectorAll('[data-participant-section]')];
    const choices = sections.flatMap(section => [...section.querySelectorAll('[data-name]')].map(label => ({
        section, label, checkbox: label.querySelector('input')
    })));

    for (const [filter, field] of [[role, 'role'], [unit, 'unit']]) {
        const values = new Set(choices.map(({label}) => label.dataset[field]).filter(Boolean));
        for (const value of [...values].sort((a, b) => a.localeCompare(b))) filter.add(new Option(value, value));
    }

    const normalize = value => value.toLocaleLowerCase().normalize('NFD').replace(/\p{M}/gu, '');

    function updateSelection() {
        const checked = choices.filter(({checkbox}) => checkbox.checked);
        const selected = new Set(checked.map(({checkbox}) => checkbox.value));
        const total = checked.length + 1;
        status.textContent = `${total} of 8 participants, including you.${total >= 8 ? ' Remove someone to add another person.' : ''}`;
        for (const {checkbox} of choices) {
            checkbox.disabled = !checkbox.checked && (total >= 8 || selected.has(checkbox.value));
        }
        selection.replaceChildren(...checked.map(({label, checkbox, section}) => {
            const row = document.createElement('li');
            const remove = document.createElement('button');
            remove.type = 'button';
            remove.className = 'button-secondary';
            remove.textContent = 'Remove';
            remove.setAttribute('aria-label', `Remove ${label.dataset.name} from ${section.dataset.participantSection}`);
            remove.onclick = () => {
                checkbox.checked = false;
                updateSelection();
                name.focus();
            };
            row.append(`${label.dataset.name} · ${section.dataset.participantSection} `, remove);
            return row;
        }));
        for (const section of sections) {
            const count = checked.filter(choice => choice.section === section).length;
            section.querySelector('summary').textContent =
                `Choose ${section.dataset.participantSection.toLowerCase()} (${count} selected)`;
        }
    }

    function filterChoices() {
        const query = normalize(name.value.trim());
        const visible = new Set();
        const matches = new Set();
        for (const {section, label, checkbox} of choices) {
            label.hidden = !normalize(label.dataset.name).includes(query)
                || Boolean(role.value && label.dataset.role !== role.value)
                || Boolean(unit.value && label.dataset.unit !== unit.value);
            if (!label.hidden) {
                visible.add(section);
                matches.add(checkbox.value);
            }
        }
        for (const section of sections) section.querySelector('[data-no-participants]').hidden = visible.has(section);
        filterStatus.textContent = query || role.value || unit.value
            ? `${matches.size} matching ${matches.size === 1 ? 'person' : 'people'}.` : '';
    }

    for (const {checkbox} of choices) checkbox.addEventListener('change', updateSelection);
    name.addEventListener('input', filterChoices);
    role.addEventListener('change', filterChoices);
    unit.addEventListener('change', filterChoices);
    updateSelection();
    controls.hidden = false;
})();
