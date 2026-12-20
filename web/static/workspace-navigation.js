"use strict";
(() => {
    const key = "workspace-navigation-scroll";
    const interactive = [
        "script", "[data-directory]", "[data-guide-form]", "[data-room-context]",
        "[data-equipment-basket]", "[data-room-search]", "[data-workspace-filter]", "[data-draft]",
    ].join(",");
    const shell = [...document.body.classList].filter(name => name !== "navigation-open").join(" ");
    const main = () => document.getElementById("main-content");
    const styles = page => [...page.querySelectorAll('head link[rel="stylesheet"]')].map(link => link.getAttribute("href")).join("|");
    const position = () => [window.scrollX, window.scrollY];
    const path = url => url.pathname + url.search;
    let request;
    let scrollTimer;
    let displayed = path(location);
    let restoring = false;

    function remember() {
        if (!restoring) history.replaceState({ ...history.state, workspaceScroll: position() }, "");
    }

    function restore(point, hash = "") {
        if (hash) {
            try {
                const target = document.getElementById(decodeURIComponent(hash.slice(1)));
                if (target) { target.scrollIntoView(); return; }
            } catch { /* Leave malformed fragments alone. */ }
        }
        window.scrollTo({ left: point[0], top: point[1], behavior: "instant" });
    }

    function saveNativeScroll(url, point, fromForm = false) {
        try {
            sessionStorage.setItem(key, JSON.stringify({ destination: url.href, source: location.href, point,
                fromForm, created: Date.now() }));
        } catch { /* Native navigation still works with storage disabled. */ }
    }

    function pendingNativeScroll() {
        try {
            const value = JSON.parse(sessionStorage.getItem(key));
            sessionStorage.removeItem(key);
            if (value && Date.now() - value.created < 60000 &&
                (value.destination === location.href || value.fromForm && value.source === document.referrer)) {
                return value.point;
            }
        } catch { /* Ignore unavailable storage. */ }
        return null;
    }

    function native(url, point) {
        saveNativeScroll(url, point);
        location.assign(url.href);
    }

    async function navigate(url, point, back = false, focusSelector = "") {
        request?.abort();
        const controller = new AbortController();
        request = controller;
        const current = main();
        current.setAttribute("aria-busy", "true");
        try {
            const response = await fetch(url, { signal: controller.signal, cache: "no-store",
                headers: { Accept: "text/html" } });
            if (!response.ok || response.headers.has("Content-Disposition") ||
                !response.headers.get("Content-Type")?.includes("text/html")) {
                throw new Error("Use the destination's native response.");
            }
            const page = new DOMParser().parseFromString(await response.text(), "text/html");
            const next = page.getElementById("main-content");
            if (!next || next.querySelector(interactive) || page.body.className !== shell ||
                styles(page) !== styles(document) || response.redirected ||
                !page.querySelector("#app-sidebar .app-navigation") || !page.querySelector(".app-heading")) {
                throw new Error("Use native navigation for a different workspace or page setup.");
            }
            if (controller.signal.aborted) return;
            clearTimeout(scrollTimer);
            if (!back) history.pushState({ workspaceScroll: point }, "", url.href);
            restoring = true;
            displayed = path(url);
            current.replaceWith(next);
            document.querySelector("#app-sidebar .app-navigation").replaceWith(page.querySelector("#app-sidebar .app-navigation"));
            document.querySelector(".app-heading").replaceChildren(...page.querySelector(".app-heading").childNodes);
            document.title = page.title;
            if (document.body.classList.contains("navigation-open")) {
                document.querySelector("[data-navigation-close]")?.click();
            }
            const focusTarget = focusSelector ? next.querySelector(focusSelector) : next;
            (focusTarget || next).focus({ preventScroll: true });
            restore(point, url.hash);
            requestAnimationFrame(() => { restoring = false; remember(); });
        } catch {
            if (!controller.signal.aborted) {
                if (back) {
                    saveNativeScroll(url, point);
                    location.reload();
                } else {
                    native(url, point);
                }
            }
        } finally {
            if (request === controller) {
                current.removeAttribute("aria-busy");
                request = null;
            }
        }
    }

    document.addEventListener("click", event => {
        if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        const link = event.target.closest("a[href]");
        if (!link || !link.closest("#main-content, #app-sidebar") || link.hasAttribute("download") ||
            link.target && link.target !== "_self" || link.hasAttribute("data-native-navigation")) return;
        const url = new URL(link.href);
        if (url.origin !== location.origin || !["http:", "https:"].includes(url.protocol) ||
            url.pathname === location.pathname && url.search === location.search) return;
        remember();
        const point = position();
        if (main().querySelector(interactive)) {
            saveNativeScroll(url, point);
            return;
        }
        event.preventDefault();
        navigate(url, point);
    });

    document.addEventListener("submit", event => {
        const form = event.target;
        if (event.defaultPrevented || !form.closest("#main-content") || form.target && form.target !== "_self") return;
        const action = new URL(event.submitter?.formAction && event.submitter.hasAttribute("formaction")
            ? event.submitter.formAction : form.action);
        if (action.origin === location.origin) saveNativeScroll(action, position(), true);
    });

    document.addEventListener("change", event => {
        const form = event.target.closest("select")?.form;
        if (!form?.matches("form[data-quick-filters][method=get]")) return;
        const url = new URL(form.action);
        if (url.origin !== location.origin) return;
        url.search = new URLSearchParams(new FormData(form)).toString();
        remember();
        const point = position();
        if (main().querySelector(interactive)) native(url, point);
        else navigate(url, point, false,
            `[data-quick-filters] select[name="${CSS.escape(event.target.name)}"]`);
    });

    window.addEventListener("popstate", event => {
        const url = new URL(location.href);
        const point = event.state?.workspaceScroll || [0, 0];
        clearTimeout(scrollTimer);
        request?.abort();
        if (path(url) === displayed) {
            restoring = false;
            restore(point, url.hash);
        } else if (!main().querySelector(interactive)) {
            restoring = true;
            navigate(url, point, true);
        }
    });
    window.addEventListener("scroll", () => {
        clearTimeout(scrollTimer);
        if (!restoring) scrollTimer = setTimeout(remember, 160);
    }, { passive: true });
    window.addEventListener("pagehide", remember);
    window.addEventListener("pageshow", () => {
        const point = pendingNativeScroll() || history.state?.workspaceScroll;
        if (point) restore(point, location.hash);
        remember();
    });
    history.scrollRestoration = "manual";
})();
