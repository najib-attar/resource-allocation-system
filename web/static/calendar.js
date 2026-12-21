"use strict";
// Native Tab scrolling can leave an inline day link partly clipped by the
// timetable's horizontal scrollport. Reveal its complete focus indicator.
document.querySelectorAll(".calendar-table-scroll").forEach(scrollport => {
    scrollport.addEventListener("focusin", event => {
        if (event.target === scrollport) return;
        const target = event.target.getBoundingClientRect();
        const bounds = scrollport.getBoundingClientRect();
        const left = bounds.left + scrollport.clientLeft + 6;
        const right = bounds.left + scrollport.clientLeft + scrollport.clientWidth - 6;
        if (target.width > right - left) return;
        if (target.left < left) scrollport.scrollLeft += target.left - left;
        else if (target.right > right) scrollport.scrollLeft += target.right - right;
    });
});
document.querySelectorAll('.university-continuous-timetable .continuous-day-body').forEach(day => {
    const events = [...day.querySelectorAll('.continuous-event')];
    const groups = [];
    for (const event of events) {
        const top = event.offsetTop, bottom = top + event.offsetHeight;
        let group = groups.find(group => group.some(other => top < other.offsetTop + other.offsetHeight && bottom > other.offsetTop));
        if (!group) groups.push(group = []);
        group.push(event);
    }
    for (const group of groups) {
        group.forEach((event, index) => {
            event.style.left = `calc(${index * 100 / group.length}% + 3px)`;
            event.style.right = `calc(${(group.length - index - 1) * 100 / group.length}% + 3px)`;
        });
    }
});
