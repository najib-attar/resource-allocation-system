"use strict";
(() => {
    const form = document.querySelector("[data-exam-form]");
    if (!form) return;
    const selector = form.querySelector("[data-course-filter]");
    const rows = [...form.querySelectorAll("[data-exam-course]")];
    const counter = form.querySelector("[data-exam-count]");
    const choices = new Set();
    for (const option of [...selector.options]) {
        if (option.value && choices.has(option.value)) option.remove();
        else choices.add(option.value);
    }
    const selected = rows.find(row => row.querySelector("input").checked);
    if (selected) selector.value = selected.dataset.examCourse;
    form.querySelector("[data-course-select]").hidden = false;
    let revision = 0;
    async function refreshCount() {
        const current = ++revision;
        const sections = rows.filter(row => !row.hidden && row.querySelector("input").checked);
        if (!sections.length) {
            counter.textContent = "Choose sections to see enrollment.";
            return;
        }
        const url = new URL(form.dataset.enrollmentUrl, location.href);
        for (const row of sections) url.searchParams.append("sectionIds", row.querySelector("input").value);
        try {
            const response = await fetch(url);
            if (!response.ok) throw new Error("Enrollment unavailable");
            const data = await response.json();
            if (current === revision) counter.textContent = `${data.count} enrolled students across ${data.sections} sections`;
        } catch {
            if (current === revision) counter.textContent = "Enrollment could not be loaded.";
        }
    }
    function filter() {
        for (const row of rows) {
            row.hidden = row.dataset.examCourse !== selector.value;
            const input = row.querySelector("input");
            input.disabled = row.hidden;
            if (row.hidden) input.checked = false;
        }
        refreshCount();
    }
    function mode() {
        form.querySelector("[data-exam-range]").hidden = form.elements.mode.value !== "range";
        form.querySelector("[data-exam-fixed]").hidden = form.elements.mode.value !== "fixed";
    }
    selector.addEventListener("change", filter);
    form.addEventListener("change", event => {
        if (event.target.name === "sectionIds") refreshCount();
        if (event.target.name === "mode") mode();
    });
    filter();
    mode();
})();
