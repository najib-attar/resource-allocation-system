"use strict";
(() => {
    const scope = document.currentScript.dataset.studentDraftScope;
    const prefix = "campus-space:draft:";
    const keyPrefix = prefix + scope + ":";
    const params = new URLSearchParams(location.search);
    const completed = params.has("scheduled") ? "meeting" : document.currentScript.dataset.studentDraftCompleted;
    try {
        for (const key of Object.keys(sessionStorage)) {
            if (key.startsWith(prefix) && (!key.startsWith(keyPrefix) || key.startsWith(keyPrefix + completed + ":"))) {
                sessionStorage.removeItem(key);
            }
        }
    } catch { /* Storage is optional. */ }

    document.addEventListener("submit", event => {
        if (!event.target.matches(".sign-out-form")) return;
        try {
            for (const key of Object.keys(sessionStorage)) {
                if (key.startsWith(prefix)) sessionStorage.removeItem(key);
            }
        } catch { /* Storage is optional. */ }
    });

    for (const form of document.querySelectorAll("form[data-draft]")) {
        const key = keyPrefix + form.dataset.draft + ":" + (form.dataset.draftContext || "");
        const fields = form.dataset.draftFields.split(" ");
        const allowed = name => fields.some(field => field.endsWith("*") ? name.startsWith(field.slice(0, -1)) : name === field);
        const save = () => {
            try {
                const values = Object.create(null);
                for (const [name, value] of new FormData(form)) {
                    if (allowed(name)) (values[name] ||= []).push(value);
                }
                sessionStorage.setItem(key, JSON.stringify({saved:Date.now(), values}));
            } catch { /* Storage is optional. */ }
        };
        requestAnimationFrame(() => {
            let restored = null;
            try {
                const draft = JSON.parse(sessionStorage.getItem(key));
                if (draft && Date.now() - draft.saved < 4 * 3600 * 1000 && !form.hasAttribute("data-draft-server-values")) {
                    const changed = [];
                    for (const field of form.elements) {
                        if (!allowed(field.name) || !draft.values[field.name]) continue;
                        if ((field.name === "start" || field.name === "duration") &&
                            (params.has(field.name) || (field.name === "start" && params.has("date")))) continue;
                        const values = draft.values[field.name];
                        if (field.type === "checkbox" || field.type === "radio") field.checked = values.includes(field.value);
                        else {
                            const value = values[0];
                            if (field.tagName !== "SELECT" || [...field.options].some(option => option.value === value)) {
                                if (field.type !== "date" || !field.min || value >= field.min) field.value = value;
                            }
                        }
                        changed.push(field);
                    }
                    for (const field of changed) field.dispatchEvent(new Event("change", {bubbles:true}));
                    restored = draft.values;
                }
            } catch { /* A missing or expired draft has no effect. */ }
            form.dispatchEvent(new CustomEvent("draft:restore", {detail:restored}));
            form.addEventListener("input", event => { if (allowed(event.target.name)) save(); });
            form.addEventListener("change", event => { if (allowed(event.target.name)) save(); });
            form.addEventListener("draft:changed", save);
            form.addEventListener("reset", () => {
                try { sessionStorage.removeItem(key); } catch { /* Storage is optional. */ }
            });
        });
    }
})();
