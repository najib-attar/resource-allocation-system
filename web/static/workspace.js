"use strict";
(() => {
    for (const directory of document.querySelectorAll("[data-directory]")) {
        const search = directory.querySelector("[data-directory-search]");
        const status = directory.querySelector("[data-directory-status]");
        const rows = [...directory.querySelectorAll("[data-directory-entry]")];
        const normalized = value => value.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLocaleLowerCase();
        const contents = rows.map(row => normalized(row.textContent));
        search.closest("[data-directory-search-control]").hidden = false;
        function filter() {
            const query = normalized(search.value.trim());
            let visible = 0;
            rows.forEach((row, index) => {
                const filtered = !contents[index].includes(query);
                row.toggleAttribute("data-directory-filtered", filtered);
                if (!row.hidden && !filtered) visible += 1;
            });
            status.textContent = visible ? visible + (visible === 1 ? " match" : " matches") : "No matches. Try a different search.";
        }
        search.addEventListener("input", filter);
        directory.addEventListener("change", event => {
            if (event.target.matches("[data-directory-scope]")) queueMicrotask(filter);
        });
        filter();
    }

    for (const form of document.querySelectorAll("form[data-guide-form]")) {
        const panels = [...form.querySelectorAll("[data-guide-step]")];
        const progress = form.querySelector("[data-guide-progress]");
        const toolbar = form.querySelector("[data-guide-controls]");
        const previous = toolbar.querySelector("[data-guide-previous]");
        const next = toolbar.querySelector("[data-guide-next]");
        const message = form.querySelector("[data-guide-message]");
        const review = form.querySelector("[data-guide-review]");
        let step = 0;

        function value(name) {
            return form.elements.namedItem(name)?.value || "";
        }

        function selectedNames(name) {
            return [...form.querySelectorAll('input[type="checkbox"]:checked:not(:disabled)')]
                .filter(input => input.name === name)
                .map(input => input.closest("label")?.querySelector("strong")?.textContent.trim() || input.value)
                .join(", ");
        }

        function refreshReview() {
            if (!review) return;
            for (const field of review.querySelectorAll("[data-review-field]")) {
                const name = field.dataset.reviewField;
                const select = form.elements.namedItem(name);
                const choices = form.querySelectorAll('input[type="checkbox"]');
                const isCheckboxGroup = [...choices].some(input => input.name === name);
                const displayed = isCheckboxGroup ? selectedNames(name)
                    : select?.selectedOptions?.[0]?.textContent.trim() || value(name);
                field.textContent = displayed ? displayed.replace(/^(\d{4}-\d{2}-\d{2})T/, "$1 ") : "None";
            }
        }

        function show(index, focus = false) {
            step = index;
            panels.forEach((panel, current) => { panel.hidden = step !== current; });
            for (const [current, item] of [...progress.children].entries()) {
                if (step === current) item.setAttribute("aria-current", "step");
                else item.removeAttribute("aria-current");
            }
            message.textContent = "";
            previous.hidden = step === 0;
            next.hidden = step === panels.length - 1;
            refreshReview();
            form.dispatchEvent(new Event("workflow:step"));
            if (focus) {
                const heading = panels[step].querySelector("legend, h2");
                if (heading) {
                    heading.tabIndex = -1;
                    heading.focus();
                }
            }
        }

        function validateCurrent() {
            const panel = panels[step];
            for (const field of panel.querySelectorAll("input, select, textarea")) {
                if (field.willValidate && !field.reportValidity()) return false;
            }
            if (panel.hasAttribute("data-date-range")) {
                const first = form.elements.fromDate;
                const last = form.elements.untilDate;
                const days = (last.valueAsNumber - first.valueAsNumber) / 86400000 + 1;
                const maximum = Number(panel.dataset.maxDates);
                if (days < 1 || (maximum && days > maximum)) {
                    message.textContent = days < 1 ? "Choose a last date on or after the first date."
                        : "Choose up to " + maximum + " consecutive dates.";
                    last.focus();
                    return false;
                }
            }
            if (panel.dataset.requireSelection && !selectedNames(panel.dataset.requireSelection)) {
                message.textContent = panel.dataset.selectionHint;
                panel.querySelector("details summary")?.focus();
                return false;
            }
            if (panel.dataset.requireValue && !value(panel.dataset.requireValue)) {
                message.textContent = "Choose an available time or enter a proposal before continuing.";
                panel.querySelector("button")?.focus();
                return false;
            }
            return true;
        }

        for (const panel of panels) {
            const item = document.createElement("li");
            item.textContent = panel.dataset.guideStep;
            progress.append(item);
        }
        previous.addEventListener("click", () => show(step - 1, true));
        next.addEventListener("click", () => { if (validateCurrent()) show(step + 1, true); });
        form.addEventListener("invalid", event => {
            const index = panels.findIndex(panel => panel.contains(event.target));
            if (index >= 0 && index !== step) show(index);
            const collapsed = event.target.closest("details");
            if (collapsed) collapsed.open = true;
        }, true);
        form.addEventListener("submit", event => {
            if (step < panels.length - 1) {
                event.preventDefault();
                if (validateCurrent()) show(step + 1, true);
            }
        });
        progress.hidden = false;
        toolbar.hidden = false;
        if (review) review.hidden = false;
        show(form.hasAttribute("data-guide-open-review") ? panels.length - 1 : 0);
    }

    for (const form of document.querySelectorAll("[data-room-context]")) {
        const location = form.querySelector('select[name="roomId"]');
        const facilities = form.querySelector("[data-room-features]");
        function showFacilities() {
            facilities.hidden = !location.value && !facilities.querySelector("input:checked");
        }
        location.addEventListener("change", showFacilities);
        facilities.addEventListener("change", showFacilities);
        showFacilities();
    }

    for (const form of document.querySelectorAll("form[data-equipment-basket]")) {
        const basket = form.querySelector("[data-basket]");
        const summary = basket.querySelector("ul");
        const total = basket.querySelector("[data-basket-total]");
        function refresh() {
            const items = [...form.querySelectorAll('input[name^="qty_"]')].filter(input =>
                !input.disabled && input.validity.valid && Number(input.value) > 0);
            summary.replaceChildren();
            for (const input of items) {
                const item = document.createElement("li");
                item.textContent = input.value + " × " + input.closest("article").querySelector("h3").textContent.trim();
                summary.append(item);
            }
            total.textContent = items.length ? items.length + " " + (items.length === 1 ? basket.dataset.labelOne : basket.dataset.labelMany) : basket.dataset.labelNone || "No equipment selected";
        }
        form.addEventListener("input", refresh);
        form.addEventListener("change", () => queueMicrotask(refresh));
        basket.hidden = false;
        refresh();
    }
})();
for (const form of document.querySelectorAll("[data-room-search]")) {
    const faculty = form.elements.faculty;
    const building = form.elements.building;
    function updateBuildings() {
        for (const option of building.options) {
            const owners = option.dataset.faculties;
            option.hidden = Boolean(faculty.value && owners && !owners.split(" ").includes(faculty.value));
            option.disabled = option.hidden;
            if (option.hidden && option.selected) building.value = "";
        }
        building.setCustomValidity("");
    }
    faculty.addEventListener("change", updateBuildings);
    building.addEventListener("change", updateBuildings);
    form.addEventListener("submit", event => {
        if (faculty.value || building.value) return;
        event.preventDefault();
        building.setCustomValidity("Choose a faculty or building.");
        building.reportValidity();
    });
    updateBuildings();
}

(() => {
    const form = document.querySelector("form[data-workspace-filter]");
    let results = document.querySelector("[data-filter-results]");
    if (!form || !results) return;

    const status = form.parentElement.querySelector("[data-filter-status]");
    let search;
    form.addEventListener("submit", async event => {
        if (event.defaultPrevented || form.method !== "get") return;
        const url = new URL(form.action);
        if (url.origin !== location.origin || url.pathname !== location.pathname) return;
        url.search = new URLSearchParams(new FormData(form, event.submitter)).toString();
        event.preventDefault();

        search?.abort();
        const current = new AbortController();
        search = current;
        results.setAttribute("aria-busy", "true");
        status.hidden = false;
        status.textContent = "Updating results…";
        try {
            const response = await fetch(url, {signal: current.signal});
            if (response.redirected) {
                if (!current.signal.aborted) location.assign(response.url);
                return;
            }
            if (!response.ok) throw new Error();
            const page = new DOMParser().parseFromString(await response.text(), "text/html");
            const next = page.querySelector("[data-filter-results]");
            if (current.signal.aborted) return;
            if (!next) throw new Error();

            if (url.href !== location.href) history.pushState(null, "", url);
            results.replaceWith(next);
            results = next;
            status.textContent = "Results updated.";
            const heading = results.querySelector("h2");
            if (heading) {
                heading.tabIndex = -1;
                heading.focus({preventScroll: true});
            }
        } catch {
            if (!current.signal.aborted) status.textContent = "Could not update results. Your filters are still set. Try again.";
        } finally {
            if (search === current) {
                search = null;
                results.removeAttribute("aria-busy");
            }
        }
    });
    window.addEventListener("popstate", () => location.reload());
})();
