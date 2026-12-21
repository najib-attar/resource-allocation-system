"use strict";

const appointmentText = (value) => window.CampusFlowI18n?.t(value) ?? value;
const appointmentFormat = (value, params) => window.CampusFlowI18n?.format(value, params) ?? value;
const appointmentNormalize = (value) => window.CampusFlowI18n?.normalizeSearch(value)
    ?? String(value).toLocaleLowerCase().normalize("NFD").replace(/\p{M}/gu, "");

const form = document.getElementById("appointment-form");
const faculty = document.getElementById("faculty");
const validation = document.getElementById("appointment-validation");
const lookup = form.querySelector("[data-invitee-lookup]");
const identity = lookup.querySelector("[data-invitee-identity]");
const findStudent = lookup.querySelector("[data-find-invitee]");
const lookupMessage = lookup.querySelector("[data-invitee-message]");
const invitees = lookup.querySelector("[data-invitee-results]");

function showValidation() {
    if (!validation) return;
    const errors = [...form.elements].filter(field => field.willValidate && !field.validity.valid);
    const items = validation.querySelector("ul");
    items.replaceChildren();
    errors.forEach(field => {
        field.setAttribute("aria-invalid", "true");
        const item = document.createElement("li");
        const label = field.labels?.[0]?.textContent.trim().replace(/\s+/g, " ") || field.name;
        item.textContent = `${label}: ${field.validationMessage}`;
        items.append(item);
    });
    validation.hidden = errors.length === 0;
}

function updatePickers() {
    form.querySelectorAll('[data-picker="professorIds"]').forEach(picker => {
    const query = appointmentNormalize(picker.querySelector(".picker-search").value.trim());
        const choices = [...picker.querySelectorAll(".picker-option")];
        choices.forEach(option => {
            const input = option.querySelector("input");
            const eligible = !option.dataset.faculty || option.dataset.faculty === faculty.value;
            input.disabled = !eligible;
            if (!eligible) input.checked = false;
            option.hidden = !eligible || !appointmentNormalize(option.textContent).includes(query);
        });
        const chosen = choices.filter(option => option.querySelector("input").checked);
        picker.querySelector(".picker-count").textContent = appointmentFormat("{count} selected", {count: chosen.length});
        picker.querySelector(".picker-hint").textContent = picker.dataset.picker === "professorIds" && !faculty.value ?
            appointmentText("Select a faculty first.") : choices.some(option => !option.hidden) ?
                "" : appointmentText("No eligible professors match this search.");
        const chips = form.querySelector(`[data-selected="${picker.dataset.picker}"]`);
        chips.replaceChildren();
        chosen.forEach(option => {
            const button = document.createElement("button");
            button.type = "button";
            button.className = "participant-chip";
            const name = option.querySelector("strong").textContent;
            button.textContent = `${name} \u00d7`;
            button.setAttribute("aria-label", appointmentFormat("Remove {name}", {name}));
            button.addEventListener("click", () => {
                option.querySelector("input").checked = false;
                changed();
            });
            chips.append(button);
        });
    });
}

function changed() {
    updatePickers();
    form.dispatchEvent(new Event("appointment:participants"));
}

faculty.addEventListener("change", changed);
form.querySelectorAll('[name="professorIds"]').forEach(input => input.addEventListener("change", changed));
form.querySelector(".picker-search").addEventListener("input", updatePickers);
findStudent.addEventListener("click", async () => {
    const query = identity.value.trim();
    if (!query) {
        lookupMessage.textContent = appointmentText("Enter a full institutional ID or university email.");
        identity.focus();
        return;
    }
    findStudent.disabled = true;
    lookupMessage.textContent = appointmentText("Finding student…");
    try {
        const response = await fetch(lookup.dataset.inviteeLookup, {
            method: "POST",
            body: new URLSearchParams({identity: query, csrf_token: form.elements.csrf_token.value})
        });
        if (!response.ok || !response.headers.get("content-type")?.includes("application/json")) throw new Error();
        const {student} = await response.json();
        if (identity.value.trim() !== query) {
            lookupMessage.textContent = appointmentText("Select Find student to check the updated ID or email.");
            return;
        }
        if (!student) {
            lookupMessage.textContent = appointmentText("No eligible student matches that ID or email.");
            return;
        }
        const existing = [...invitees.querySelectorAll("input")].find(input => input.value === String(student.id));
        if (existing?.checked) {
            lookupMessage.textContent = appointmentText("That student is already selected.");
            return;
        }
        const row = lookup.querySelector("[data-invitee-row]").content.firstElementChild.cloneNode(true);
        const input = row.querySelector("input");
        input.value = student.id;
        input.checked = true;
        row.querySelector("strong").textContent = student.name;
        existing?.closest("label").remove();
        invitees.append(row);
        identity.value = "";
        lookupMessage.textContent = appointmentText("Student added. Clear their checkbox to remove them.");
        changed();
    } catch {
        lookupMessage.textContent = appointmentText("Student lookup is unavailable. Try again shortly.");
    } finally {
        findStudent.disabled = false;
    }
});
identity.addEventListener("keydown", event => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    findStudent.click();
});
invitees.addEventListener("change", changed);
form.addEventListener("invalid", showValidation, true);
form.addEventListener("input", event => {
    if (event.target.validity?.valid) event.target.removeAttribute("aria-invalid");
    if (validation && !validation.hidden) showValidation();
});
updatePickers();
