"use strict";

for (const picker of document.querySelectorAll("[data-appointment-slots]")) {
    const form = picker.closest("form");
    const step = picker.closest("[data-guide-step]");
    const disclosure = picker.closest("details");
    const date = form.elements.appointmentDate;
    const dateLabel = date.closest("[data-reschedule-date]");
    if (dateLabel) {
        dateLabel.hidden = false;
        date.required = true;
    }
    const start = form.elements.start;
    const manual = picker.querySelector("#manual-time");
    const submit = form.querySelector("[data-appointment-submit]");
    const message = picker.querySelector("[data-slot-message]");
    const choices = picker.querySelector("[data-slot-choices]");
    const selected = picker.querySelector("[data-slot-selected]");
    const retry = picker.querySelector("[data-slot-retry]");
    const prefer = picker.querySelector("[data-slot-prefer]");
    picker.hidden = false;
    let inputKey;
    let controller;
    let loaded = false;
    let preferredStart = "";

    function searchInputs() {
        const formData = new FormData(form);
        const fields = ["appointmentDate", "facultyId", "duration", "professorIds", "invitedIds", "revision"];
        const inputs = new URLSearchParams();
        for (const field of fields) {
            for (const value of formData.getAll(field)) inputs.append(field, value);
        }
        return inputs;
    }

    function setSelection(value, label = "", button = null) {
        start.value = value;
        submit.disabled = !value;
        selected.textContent = label;
        for (const choice of choices.querySelectorAll("button")) {
            choice.setAttribute("aria-pressed", String(choice === button));
        }
    }

    function feedback(text, error = false) {
        message.textContent = text;
        message.setAttribute("role", error ? "alert" : "status");
        retry.hidden = !error;
    }

    async function load() {
        const inputs = searchInputs();
        const key = inputs.toString();
        if (inputKey !== key) {
            inputKey = key;
            controller?.abort();
            controller = null;
            loaded = false;
            preferredStart = "";
            choices.replaceChildren();
            choices.setAttribute("aria-busy", "false");
            if (manual) manual.value = "";
            setSelection("");
        }
        if (step?.hidden || (disclosure && !disclosure.open)) return;
        if (!date.value || !date.validity.valid) {
            feedback("Choose a date to see available times.");
            return;
        }
        if (loaded || controller) return;
        const request = new AbortController();
        controller = request;
        choices.setAttribute("aria-busy", "true");
        feedback("Checking availability…");
        if (preferredStart) inputs.set("preferredStart", preferredStart);
        inputs.set("csrf_token", form.elements.csrf_token.value);
        try {
            const response = await fetch(picker.dataset.appointmentSlots, {
                method: "POST", body: inputs, signal: request.signal
            });
            if (!response.headers.get("content-type")?.includes("application/json")) {
                throw new Error("Availability could not be loaded. Check your sign-in and try again.");
            }
            const result = await response.json();
            if (controller !== request) return;
            if (!response.ok) throw new Error(result.error || "Availability could not be checked.");
            loaded = true;
            feedback(result.items.length
                ? "Select an available time. Best matches are listed first."
                : result.reason || "No times are available on this date. Try another date.");
            for (const item of result.items) {
                const button = document.createElement("button");
                button.type = "button";
                button.className = "appointment-choice";
                button.setAttribute("aria-pressed", String(start.value === item.localStart));
                button.textContent = item.timeLabel;
                button.addEventListener("click", () => {
                    if (manual) manual.value = "";
                    setSelection(item.localStart, `Selected ${item.timeLabel}`, button);
                });
                choices.append(button);
            }
        } catch (error) {
            if (controller === request) feedback(error.message || "Availability could not be checked.", true);
        } finally {
            if (controller === request) {
                choices.setAttribute("aria-busy", "false");
                controller = null;
            }
        }
    }

    form.addEventListener("input", event => {
        if (event.target === date || event.target.name === "duration") load();
    });
    form.addEventListener("appointment:participants", load);
    form.addEventListener("workflow:step", load);
    disclosure?.addEventListener("toggle", load);
    retry.addEventListener("click", load);
    prefer?.addEventListener("click", () => {
        if (!date.value || !manual.value || !manual.validity.valid) {
            manual.focus();
            return;
        }
        preferredStart = `${date.value}T${manual.value}`;
        controller?.abort();
        controller = null;
        loaded = false;
        choices.replaceChildren();
        load();
    });
    manual?.addEventListener("input", () => {
        const valid = date.value && date.validity.valid && manual.value && manual.validity.valid;
        setSelection(valid ? `${date.value}T${manual.value}` : "", valid ? `Proposed ${manual.value}` : "");
    });
    if (!step) load();
}
