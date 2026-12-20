"use strict";
(() => {
    const form = document.querySelector("[data-compact-meeting-picker]");
    if (!form) return;
    const results = document.querySelector("[data-meeting-results]");
    const search = form.querySelector("[data-meeting-person]");
    const studentSearch = form.querySelector("[data-meeting-student]");
    const status = form.querySelector("[data-meeting-search-status]");
    const matches = form.querySelector("[data-meeting-matches]");
    const selected = form.querySelector("[data-meeting-selected]");
    const empty = form.querySelector("[data-meeting-empty]");
    const loading = form.querySelector("[data-meeting-loading]");
    const filters = ["faculty", "department", "role"].filter(key => form.elements[key]);
    const faculty = form.elements.faculty;
    const department = form.elements.department;
    const pages = form.querySelector("[data-meeting-pages]");
    const descriptions = document.querySelectorAll("[data-meeting-description]");
    const attendance = [["requiredIds", "Required"], ["optionalIds", "Optional"]];
    if (form.hasAttribute("data-cohosts")) attendance.splice(1, 0, ["cohostIds", "Co-host"]);
    const guests = new Map();
    let lookupRequest;
    let availabilityRequest;
    let delay;

    function invalidate() {
        availabilityRequest?.abort();
        availabilityRequest = null;
        if (loading) loading.hidden = true;
        results?.replaceChildren();
    }
    function button(label, callback, style = "button-secondary") {
        const item = document.createElement("button");
        item.type = "button";
        item.className = style;
        item.textContent = label;
        item.addEventListener("click", callback);
        return item;
    }
    function row(person) {
        const item = document.createElement("div");
        item.className = "workspace-meeting-person";
        const name = document.createElement("strong");
        name.textContent = person.name;
        const role = document.createElement("small");
        const badge = form.querySelector(`[data-meeting-role="${person.role}"]`);
        if (badge) role.append(badge.content.cloneNode(true));
        else role.textContent = person.role;
        const label = document.createElement("div");
        label.append(name, role);
        item.append(label);
        return item;
    }
    function renderSelection() {
        selected.replaceChildren();
        empty.hidden = guests.size > 0;
        for (const [id, guest] of guests) {
            const item = row(guest.person);
            const choice = document.createElement("select");
            choice.setAttribute("aria-label", `Attendance for ${guest.person.name}`);
            for (const [value, label] of attendance) choice.add(new Option(label, value));
            choice.value = guest.field;
            const hidden = document.createElement("input");
            hidden.type = "hidden";
            hidden.name = guest.field;
            hidden.value = id;
            choice.addEventListener("change", () => {
                guest.field = choice.value;
                hidden.name = choice.value;
                invalidate();
                form.dispatchEvent(new Event("draft:changed"));
            });
            const remove = button("Remove", () => {
                guests.delete(id);
                renderSelection();
                invalidate();
                form.dispatchEvent(new Event("draft:changed"));
                renderMatches();
            });
            remove.setAttribute("aria-label", `Remove ${guest.person.name}`);
            const actions = document.createElement("div");
            actions.className = "workspace-meeting-person-actions";
            actions.append(choice, remove);
            item.append(actions, hidden);
            selected.append(item);
        }
    }
    let people = [];
    function renderMatches() {
        matches.replaceChildren();
        for (const person of people.filter(person => !guests.has(String(person.id)))) {
            const item = row(person);
            const add = button(person.role === "Student" ? "Confirm and add" : "Add", () => {
                if (guests.size >= 7) {
                    status.textContent = "Choose up to seven guests.";
                    return;
                }
                guests.set(String(person.id), {person, field:"requiredIds"});
                renderSelection();
                invalidate();
                form.dispatchEvent(new Event("draft:changed"));
                renderMatches();
            });
            add.setAttribute("aria-label", `${person.role === "Student" ? "Confirm and add" : "Add"} ${person.name}`);
            item.append(add);
            matches.append(item);
        }
    }
    function cascade() {
        for (const option of department.options) {
            if (!option.value) continue;
            option.hidden = option.disabled = option.dataset.faculty !== faculty.value;
        }
        if (department.selectedOptions[0]?.disabled) department.value = "";
        department.disabled = !faculty.value;
        if (form.elements.role) form.elements.role.disabled = !faculty.value;
    }
    function resizeDescription() {
        for (const description of descriptions) {
            if (!description.offsetWidth) continue;
            description.style.height = "auto";
            const border = description.offsetHeight - description.clientHeight;
            description.style.height = `${description.scrollHeight + border}px`;
        }
    }
    async function lookup(restore = null, page = 1) {
        lookupRequest?.abort();
        const query = search.value.trim();
        const studentIdentity = studentSearch.value.trim();
        const ready = studentIdentity.includes("@") ? /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(studentIdentity)
            : studentIdentity.length >= 3;
        const body = new URLSearchParams({query, page, csrf_token:form.elements.csrf_token.value});
        if (ready) body.set("student_identity", studentIdentity);
        for (const key of filters) body.set(key, form.elements[key].value);
        pages.replaceChildren();
        pages.hidden = true;
        if (!restore && (studentIdentity ? !ready : query.length < 2 && (query || !faculty.value))) {
            people = [];
            renderMatches();
            status.textContent = studentIdentity ? "Enter the full student ID or university email."
                : query ? "Enter at least two characters."
                    : "Enter a student’s exact ID or email, or search for other participants.";
            return;
        }
        if (restore) for (const id of restore.keys()) body.append("selected", id);
        const current = new AbortController();
        lookupRequest = current;
        matches.replaceChildren();
        status.textContent = "Looking up participants…";
        try {
            const response = await fetch(form.dataset.lookupUrl, {method:"POST", body, signal:current.signal});
            if (!response.ok) throw new Error();
            const data = await response.json();
            if (current.signal.aborted) return;
            if (restore) {
                for (const person of data.selected) {
                    const id = String(person.id);
                    guests.set(id, {person, field:restore.get(id)});
                }
                renderSelection();
            }
            people = data.people;
            renderMatches();
            status.textContent = studentIdentity
                ? (people.length ? "Check the name, then confirm and add the student." : "No student matches that full ID or email.")
                : people.length ? `Page ${data.page}`
                    : query || faculty.value ? "No matching participants."
                        : "Enter a student’s exact ID or email, or search for other participants.";
            if (data.page > 1) pages.append(button("Previous", () => lookup(null, data.page - 1)));
            if (data.hasNext) pages.append(button("Next", () => lookup(null, data.page + 1)));
            pages.hidden = !pages.childElementCount;
        } catch {
            if (!current.signal.aborted) status.textContent = "Participant lookup failed. Try again.";
        }
    }
    for (const [field, other] of [[search, studentSearch], [studentSearch, search]]) {
        field.addEventListener("input", () => {
            other.value = "";
            lookupRequest?.abort();
            people = [];
            renderMatches();
            pages.hidden = true;
            clearTimeout(delay);
            delay = setTimeout(lookup, 250);
        });
        field.addEventListener("keydown", event => {
            if (event.key === "Enter") { event.preventDefault(); clearTimeout(delay); lookup(); }
        });
    }
    form.addEventListener("input", event => {
        if (event.target.name && !filters.includes(event.target.name)) invalidate();
    });
    form.addEventListener("change", event => {
        if (filters.includes(event.target.name)) { cascade(); clearTimeout(delay); lookup(); }
    });
    form.addEventListener("draft:restore", event => {
        const ids = new Map();
        const draft = event.detail;
        cascade();
        resizeDescription();
        for (const [field] of attendance) {
            for (const id of draft?.[field] || []) ids.set(id, field);
        }
        if (!draft) for (const id of JSON.parse(form.dataset.initialGuests)) ids.set(String(id), "requiredIds");
        if (ids.size || filters.some(key => form.elements[key].value)) lookup(ids);
    });
    form.addEventListener("reset", () => {
        guests.clear();
        renderSelection();
        invalidate();
        clearTimeout(delay);
        lookupRequest?.abort();
        setTimeout(() => { cascade(); resizeDescription(); lookup(); });
    });
    for (const description of descriptions) description.addEventListener("input", resizeDescription);
    window.addEventListener("resize", resizeDescription);
    cascade();
    resizeDescription();
    if (!form.hasAttribute("data-student-meeting")) {
        const ids = new Map();
        for (const [field, members] of Object.entries(JSON.parse(form.dataset.initialAttendance))) {
            for (const id of members) ids.set(String(id), field);
        }
        if (ids.size) lookup(ids);
        return;
    }
    form.addEventListener("submit", async event => {
        event.preventDefault();
        invalidate();
        const current = new AbortController();
        availabilityRequest = current;
        loading.hidden = false;
        try {
            const response = await fetch(form.action, {
                method:"POST", body:new FormData(form), headers:{"X-Meeting-Results":"1"}, signal:current.signal
            });
            if (response.redirected || (!response.ok && response.status !== 409)) throw new Error();
            const html = await response.text();
            if (current.signal.aborted) return;
            results.innerHTML = html;
            results.querySelector("h2")?.focus({preventScroll:true});
            results.scrollIntoView({behavior:matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block:"nearest"});
        } catch {
            if (!current.signal.aborted) {
                const message = document.createElement("p");
                message.setAttribute("role","alert");
                message.textContent = "Availability could not be checked. Try again.";
                results.replaceChildren(message);
            }
        } finally {
            if (availabilityRequest === current) {
                availabilityRequest = null;
                loading.hidden = true;
            }
        }
    });
})();
