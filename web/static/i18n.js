(() => {
    'use strict';

    const translate = (value) => window.CampusFlowI18n?.t(value) ?? value;
    const translateSafeLabels = (root = document) => {
        root.querySelectorAll?.('.profile-copy small, .account-menu-panel small, .status, .status-pill, .status-badge, .calendar-state, [data-status-label], [role="status"], [role="alert"], [aria-live="polite"], .form-message, .service-notice')
            .forEach((element) => {
                const value = element.textContent.trim();
                const replacement = translate(value);
                if (replacement !== value) element.textContent = replacement;
            });
        root.querySelectorAll?.('select[name*="status" i] option, select[name="state"] option, select[name="kind"] option, select[name*="role" i] option, select[name*="strategy" i] option, select[name*="type" i] option, select[name*="day" i] option, select[name*="purpose" i] option')
            .forEach((option) => { option.textContent = translate(option.textContent.trim()); });
        const accountLabel = document.querySelector('.account-menu summary[aria-label^="Account menu for "]');
        if (accountLabel && window.CampusFlowI18n?.locale === 'tr') {
            accountLabel.setAttribute('aria-label', `Hesap menüsü: ${accountLabel.querySelector('.profile-copy strong')?.textContent.trim() || ''}`);
        }
        const pageTitle = document.querySelector('title');
        if (pageTitle && window.CampusFlowI18n?.locale === 'tr') {
            const suffix = ' | CampusFlow';
            if (pageTitle.textContent.endsWith(suffix)) {
                const title = pageTitle.textContent.slice(0, -suffix.length);
                const translated = translate(title);
                if (translated !== title) pageTitle.textContent = `${translated}${suffix}`;
            }
        }
    };

    const draftKey = () => `campusflow-language-draft:${location.pathname}${location.search}`;
    const controls = () => [...document.querySelectorAll('form:not(.cf-language-switcher) input, form:not(.cf-language-switcher) textarea, form:not(.cf-language-switcher) select')]
        .filter((control) => control.name && !['hidden', 'password', 'file', 'submit', 'button', 'reset'].includes(control.type));

    const saveDrafts = () => {
        const values = controls().map((control, index) => ({
            index,
            value: control.type === 'checkbox' || control.type === 'radio'
                ? control.checked
                : control.multiple
                    ? [...control.options].filter((option) => option.selected).map((option) => option.value)
                    : control.value,
            checked: control.type === 'checkbox' || control.type === 'radio'
        }));
        try { sessionStorage.setItem(draftKey(), JSON.stringify(values)); } catch (_) { /* Storage may be disabled. */ }
    };

    const restoreDrafts = () => {
        let values;
        try {
            const saved = sessionStorage.getItem(draftKey());
            if (!saved) return;
            values = JSON.parse(saved);
            sessionStorage.removeItem(draftKey());
        } catch (_) { return; }
        const fields = controls();
        for (const saved of values) {
            const control = fields[saved.index];
            if (!control) continue;
            if (saved.checked) control.checked = Boolean(saved.value);
            else if (control.multiple && Array.isArray(saved.value)) {
                [...control.options].forEach((option) => { option.selected = saved.value.includes(option.value); });
            } else control.value = saved.value;
            control.dispatchEvent(new Event('change', { bubbles: true }));
        }
    };

    document.addEventListener('submit', (event) => {
        if (event.target instanceof HTMLFormElement && event.target.matches('.cf-language-switcher')) {
            const next = event.target.querySelector('input[name="next"]');
            if (next) next.value = window.location.pathname + window.location.search + window.location.hash;
            saveDrafts();
        }
    });
    restoreDrafts();
    translateSafeLabels();
    new MutationObserver((changes) => {
        for (const change of changes) {
            if (change.type === 'childList') change.addedNodes.forEach((node) => {
                if (node.nodeType === Node.ELEMENT_NODE) translateSafeLabels(node);
            });
            else if (change.type === 'characterData') translateSafeLabels(change.target.parentElement);
        }
    }).observe(document.documentElement, {childList: true, subtree: true, characterData: true});
})();
