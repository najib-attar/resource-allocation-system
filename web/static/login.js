"use strict";
const password = document.getElementById("password");
const passwordToggle = document.getElementById("toggle-password");
const showIcon = passwordToggle.querySelector(".login-password-show-icon");
const hideIcon = passwordToggle.querySelector(".login-password-hide-icon");
passwordToggle.addEventListener("click", () => {
    const visible = password.type === "password";
    password.type = visible ? "text" : "password";
    passwordToggle.setAttribute("aria-pressed", String(visible));
    passwordToggle.setAttribute("aria-label", visible ? "Hide password" : "Show password");
    showIcon.hidden = visible;
    hideIcon.hidden = !visible;
});
document.querySelector(".login-error")?.focus();
document.getElementById("login-form").addEventListener("invalid", event => {
    event.target.setAttribute("aria-invalid", "true");
}, true);
document.getElementById("login-form").addEventListener("input", event => {
    if (event.target.validity.valid) event.target.removeAttribute("aria-invalid");
});
