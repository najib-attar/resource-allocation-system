# Portal interface audit

Home and Supervision served as the reference for the shared surface, heading scale, spacing, tabs and controls. The service layout now applies those patterns to the remaining portals. Tables use a labeled, keyboard-focusable scroll region where needed. Shared macros cover simple empty states, and booking forms use dividers between sections inside the form panel.

The changes are limited to templates and styles. Forms keep their existing fields and endpoints, and the application keeps its existing role checks and data.

## Browser coverage

The route inventory contained 129 GET rules with the optional group-meeting feature enabled. The browser runs reached 100 distinct rendered page endpoints, covering lists, nested details, forms and representative tabs and filters using fictional records in a disposable database. Home and Supervision were also captured as visual references. The remaining rules cover sign-in, redirects, JSON, downloads and static assets.

| Portal | Distinct page states |
| --- | ---: |
| Student | 47 |
| Professor | 52 |
| Research Assistant | 38 |
| Staff | 34 |
| Administration | 60 |
| **Total** | **231** |

Each state was captured in Edge at 1440 × 900 and 390 × 844. Follow-up fixtures covered dated academic events, published-change review, official supervision details, management tabs and group-meeting details and rescheduling. The mobile navigation dialog opened and closed with Escape in each portal.

The captured pages returned HTTP 200, each had one main heading, and the checks found no uncaught JavaScript errors or page-level horizontal overflow. The Student portal UI suite passed all 20 tests. Browser captures and route results are available locally under `build/service-style-audit`.

## Layout differences

- Calendar grids, timetables and dense administrative tables keep their data-oriented layouts. Wide content scrolls inside its own region on narrow screens.
- Booking and meeting forms retain workflow-specific steppers, calendars and time pickers. These use the shared typography and controls around their specialized content.
- Availability and meeting settings keep their existing navigation and feature-dependent redirects. Template-level audit coverage does not exercise every form submission, validation error or individual record state.
