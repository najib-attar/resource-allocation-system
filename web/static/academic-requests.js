"use strict";
(() => {
    const t = (value) => window.CampusFlowI18n?.t(value) ?? value;
    const format = (value, params) => window.CampusFlowI18n?.format(value, params) ?? value;
    const form = document.querySelector("[data-academic-form]");
    if (!form) return;
    const resource = form.querySelector("[data-resource-select]");
    const summary = form.querySelector("[data-resource-summary]");
    function showResource() {
        const option = resource.selectedOptions[0];
        summary.hidden = !option?.value;
        if (!option?.value) return;
        const data = option.dataset;
        const capacity = data.examCapacity === undefined ? `${t("Capacity")} ${data.capacity}`
            : `${t("Normal capacity")} ${data.capacity} · ${t("Exam capacity")} ${data.examCapacity}`;
        summary.textContent = `${data.name} · ${t(data.type)} · ${capacity} · ${t("Building")}: ${data.building || t("Not specified")} · ${t("Facilities")}: ${data.features || t("None recorded")} · ${t(data.available === "true" ? "In service" : "Out of service")}. ${t("This is not a reservation.")}`;
    }
    resource.addEventListener("change", showResource); showResource();
    const helper = form.querySelector("[data-weekly-helper]");
    if (helper) {
        helper.hidden = false;
        helper.querySelector("[data-add-slot]").addEventListener("click", () => {
            const day = helper.querySelector("[data-slot-day]").value;
            const start = helper.querySelector("[data-slot-start]").value;
            const end = helper.querySelector("[data-slot-end]").value.trim();
            const status = helper.querySelector("[data-slot-status]");
            if (!start || !end) { status.textContent = t("Choose a weekday, start and end time before adding a slot."); return; }
            const field = form.elements.timeData;
            field.value = [field.value.trim(),`${day}-${start}-${end}`].filter(Boolean).join(";");
            status.textContent = t("Weekly slot added. Review the list before submitting; scheduling constraints are checked by the service.");
            field.dispatchEvent(new Event("input", {bubbles:true}));
        });
    }
    const picker = form.querySelector("[data-participant-picker]");
    if (picker) {
        const faculty = picker.querySelector("[data-committee-faculty]");
        const department = picker.querySelector("[data-committee-department]");
        const role = picker.querySelector("[data-committee-role]");
        const search = picker.querySelector("[data-committee-search]");
        const results = picker.querySelector("[data-committee-results]");
        const selected = form.querySelector("[data-committee-selected]");
        const count = form.querySelector("[data-participant-count]");
        const previous = picker.querySelector("[data-committee-prev]");
        const next = picker.querySelector("[data-committee-next]");
        let page = 1, sequence = 0, timer;
        function updateCount() {
            count.textContent = `(${selected.querySelectorAll('[name="requiredParticipantIds"]:checked').length})`;
        }
        function updateDepartments() {
            for (const option of department.options) option.hidden = Boolean(option.value && option.dataset.faculty !== faculty.value);
            if (department.selectedOptions[0]?.hidden) department.value = "";
        }
        async function load() {
            const current = ++sequence;
            if (!faculty.value && search.value.trim().length < 2) {
                results.textContent = t("Choose a faculty or enter at least two characters.");
                previous.hidden = next.hidden = true;
                return;
            }
            const url = new URL(picker.dataset.lookupUrl, location.href);
            for (const [key, value] of Object.entries({faculty: faculty.value, department: department.value,
                    role: role.value, query: search.value.trim(), page: String(page)})) if (value) url.searchParams.set(key, value);
            results.textContent = t("Searching…");
            try {
                const response = await fetch(url, {headers: {Accept: "application/json"}, cache: "no-store"});
                if (!response.ok) throw new Error();
                const data = await response.json();
                if (current !== sequence) return;
                results.replaceChildren();
                for (const person of data.people) {
                    const button = document.createElement("button");
                    button.type = "button";
                    button.className = "academic-committee-result";
                    button.textContent = `${person.name} · ${t(person.role)}`;
                    button.disabled = Boolean(selected.querySelector(`[data-selected-id="${person.id}"]`));
                    button.addEventListener("click", () => {
                        const row = document.createElement("div");
                        row.className = "academic-person";
                        row.dataset.selectedId = person.id;
                        const label = document.createElement("label");
                        const checkbox = document.createElement("input");
                        checkbox.type = "checkbox"; checkbox.name = "requiredParticipantIds";
                        checkbox.value = person.id; checkbox.checked = true;
                        label.append(checkbox, " " + person.name);
                        const roleLabel = document.createElement("label");
                        roleLabel.append("Committee role ");
                        const roleInput = document.createElement("input");
                        roleInput.name = "participantRole_" + person.id;
                        roleInput.maxLength = 100; roleInput.value = "Participant";
                        roleLabel.append(roleInput);
                        row.append(label, roleLabel); selected.append(row);
                        button.disabled = true; updateCount();
                    });
                    results.append(button);
                }
                if (!data.people.length) results.textContent = t("No eligible participants match these filters.");
                previous.hidden = page <= 1; next.hidden = !data.hasNext;
            } catch { if (current === sequence) results.textContent = t("Participant search is unavailable. Retry."); }
        }
        faculty.addEventListener("change", () => { updateDepartments(); page = 1; load(); });
        department.addEventListener("change", () => { page = 1; load(); });
        role.addEventListener("change", () => { page = 1; load(); });
        search.addEventListener("input", () => { clearTimeout(timer); page = 1; timer = setTimeout(load, 250); });
        previous.addEventListener("click", () => { page--; load(); });
        next.addEventListener("click", () => { page++; load(); });
        selected.addEventListener("change", event => {
            if (event.target.matches('[name="requiredParticipantIds"]') && !event.target.checked) {
                event.target.closest("[data-selected-id]").remove(); updateCount(); load();
            }
        });
        updateDepartments(); updateCount();
    }
})();
