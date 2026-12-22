"use strict";
(() => {
    const dialog = document.querySelector("[data-exam-cancel-dialog]");
    if (!dialog) return;
    const opener = document.querySelector("[data-exam-cancel-open]");
    const closeButtons = dialog.querySelectorAll("[data-exam-cancel-close]");
    opener?.addEventListener("click", () => dialog.showModal());
    closeButtons.forEach(button => button.addEventListener("click", () => dialog.close()));
    dialog.addEventListener("click", event => {
        if (event.target === dialog) dialog.close();
    });
})();
