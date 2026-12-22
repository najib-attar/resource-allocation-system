"use strict";
(() => {
    let sequence = 0;
    let activeController;
    const defaults = {scope: "relevant", states: ["pending", "confirmed", "completed", "overdue"]};
    const root = () => document.querySelector("[data-calendar-root]");
    const preferenceKey = node => `campusflow-calendar:${node?.dataset.userId || "unknown"}`;
    const readPreferences = node => {
        try { return JSON.parse(localStorage.getItem(preferenceKey(node)) || "null"); } catch (_) { return null; }
    };
    const writePreferences = node => {
        if (!node) return;
        const url = new URL(location.href);
        const prefs = {
            view: url.searchParams.get("view") || "month",
            scope: node.querySelector('[data-calendar-param="scope"]')?.value || defaults.scope,
            categories: [...node.querySelectorAll('[data-calendar-filter="category"]:checked')].map(input => input.value),
            states: [...node.querySelectorAll('[data-calendar-filter="state"]:checked')].map(input => input.value)
        };
        try { localStorage.setItem(preferenceKey(node), JSON.stringify(prefs)); } catch (_) { /* Storage can be disabled. */ }
    };
    const applyParams = (url, node) => {
        const selectedView = node.querySelector(".calendar-view-switch [aria-current=page]");
        const view = selectedView ? new URL(selectedView.href).searchParams.get("view") : url.searchParams.get("view") || "month";
        url.searchParams.set("view", view);
        const date = node.querySelector('[data-calendar-param="date"]');
        if (date?.value) url.searchParams.set("date", date.value);
        const scope = node.querySelector('[data-calendar-param="scope"]')?.value || defaults.scope;
        url.searchParams.set("scope", scope);
        url.searchParams.set("filtered", "1");
        url.searchParams.delete("category");
        url.searchParams.delete("state");
        node.querySelectorAll('[data-calendar-filter="category"]:checked').forEach(input => url.searchParams.append("category", input.value));
        node.querySelectorAll('[data-calendar-filter="state"]:checked').forEach(input => url.searchParams.append("state", input.value));
        return url;
    };
    const layoutOverlaps = node => {
        node?.querySelectorAll('.university-continuous-timetable .continuous-day-body').forEach(day => {
            const events = [...day.querySelectorAll('.continuous-event')]
                .sort((a, b) => a.offsetTop - b.offsetTop || b.offsetHeight - a.offsetHeight);
            let cluster = [], clusterEnd = -1;
            const placeCluster = rows => {
                if (!rows.length) return;
                const active = [];
                let lanes = 0;
                for (const event of rows) {
                    const top = event.offsetTop, bottom = top + event.offsetHeight;
                    let lane = active.findIndex(end => end <= top);
                    if (lane < 0) lane = active.length;
                    active[lane] = bottom;
                    event.dataset.calendarLane = String(lane);
                    lanes = Math.max(lanes, lane + 1);
                }
                for (const event of rows) {
                    const lane = Number(event.dataset.calendarLane);
                    event.style.left = `calc(${lane * 100 / lanes}% + 3px)`;
                    event.style.right = `calc(${(lanes - lane - 1) * 100 / lanes}% + 3px)`;
                }
            };
            for (const event of events) {
                const top = event.offsetTop, bottom = top + event.offsetHeight;
                if (cluster.length && top >= clusterEnd) { placeCluster(cluster); cluster = []; clusterEnd = -1; }
                cluster.push(event);
                clusterEnd = Math.max(clusterEnd, bottom);
            }
            placeCluster(cluster);
        });
    };
    const update = async (target, {history = true} = {}) => {
        const current = root();
        if (!current) return;
        const requestId = ++sequence;
        activeController?.abort();
        activeController = new AbortController();
        const filterMenuOpen = Boolean(current.querySelector("[data-filter-menu]")?.open);
        current.setAttribute("aria-busy", "true");
        try {
            const response = await fetch(target, {headers: {"X-Requested-With": "XMLHttpRequest"}, credentials: "same-origin", signal: activeController.signal});
            if (!response.ok) throw new Error("Calendar update failed.");
            const text = await response.text();
            if (requestId !== sequence) return;
            const parsed = new DOMParser().parseFromString(text, "text/html");
            const replacement = parsed.querySelector("[data-calendar-root]");
            if (!replacement) throw new Error("Calendar response was incomplete.");
            if (filterMenuOpen) replacement.querySelector("[data-filter-menu]").open = true;
            replacement.removeAttribute("aria-busy");
            current.replaceWith(replacement);
            layoutOverlaps(replacement);
            if (history) window.history.pushState({calendar: true}, "", target);
            writePreferences(replacement);
        } catch (_) {
            if (requestId === sequence) {
                const live = root();
                live?.removeAttribute("aria-busy");
                const message = document.createElement("p");
                message.className = "calendar-warning";
                message.setAttribute("role", "alert");
                const errorMessage = "The calendar could not be updated. Please try again.";
                message.textContent = window.CampusFlowI18n?.t(errorMessage) || errorMessage;
                live?.prepend(message);
            }
        }
    };
    document.addEventListener("click", event => {
        const link = event.target.closest("a[data-calendar-nav]");
        if (link && root()) { event.preventDefault(); update(link.href); return; }
        const dateButton = event.target.closest("[data-calendar-open-date]");
        if (dateButton) {
            const picker = root()?.querySelector('[data-calendar-param="date"]');
            if (picker?.showPicker) picker.showPicker(); else picker?.click();
            return;
        }
        if (event.target.closest("[data-calendar-reset]")) {
            const node = root();
            if (!node) return;
            node.querySelectorAll('[data-calendar-filter="category"]').forEach(input => { input.checked = true; });
            node.querySelectorAll('[data-calendar-filter="state"]').forEach(input => { input.checked = defaults.states.includes(input.value); });
            const scope = node.querySelector('[data-calendar-param="scope"]');
            if (scope) scope.value = defaults.scope;
            update(applyParams(new URL(location.href), node));
        }
    });
    document.addEventListener("change", event => {
        const node = root();
        if (!node || !event.target.closest("[data-calendar-root]")) return;
        if (event.target.matches("[data-calendar-param], [data-calendar-filter]")) update(applyParams(new URL(location.href), node));
    });
    window.addEventListener("popstate", () => update(location.href, {history: false}));
    const node = root();
    layoutOverlaps(node);
    if (node) {
        const url = new URL(location.href);
        const saved = readPreferences(node);
        if (saved && !url.searchParams.has("filtered") && !url.searchParams.has("category") && !url.searchParams.has("state")) {
            const scope = node.querySelector('[data-calendar-param="scope"]');
            if (scope && saved.scope) scope.value = saved.scope;
            node.querySelectorAll('[data-calendar-filter="category"]').forEach(input => { input.checked = saved.categories?.includes(input.value) ?? true; });
            node.querySelectorAll('[data-calendar-filter="state"]').forEach(input => { input.checked = saved.states?.includes(input.value) ?? defaults.states.includes(input.value); });
            const target = applyParams(url, node);
            if (["month", "week", "day"].includes(saved.view)) target.searchParams.set("view", saved.view);
            update(target, {history: false});
        }
    }
})();
