# Campus Space design system

H1 uses the existing Flask templates, server-rendered components and progressive JavaScript. The shared shell loads `web/static/workspace.css` after the original tokens and service styles. Its navy navigation, pale surface, subdued borders and blue focus indicators apply to all five signed-in portals. Authentication uses its existing template and controls.

| Surface | Pattern |
| --- | --- |
| Shell | A fixed, scrollable sidebar on wide screens and a labelled Menu button at 900 px and below. The mobile drawer keeps focus inside, closes with Escape, and returns focus to the trigger. Without JavaScript, navigation remains in document flow. |
| Home | Use the shared action cards for its role's primary services. Retain scoped dashboard counts, required decisions, schedule and Inbox. Remove repeated shortcuts when the matching service remains directly reachable. Keep empty states compact. |
| First-time guidance | Show one short, role-specific panel adjacent to service shortcuts. Dismissal is stored per role in this browser. |
| Records and operations | Keep domain status labels, dense lists, filters and pagination. Let tables scroll locally when their columns require it. Put resource restrictions and action prerequisites beside the relevant choice. |
| Search | Use record-backed server filters for eligibility, date and resource scope. Client text search filters the result rows already rendered and announces the count. Filtered rows retain form values, including equipment quantities. |
| Guided forms | Use a shared ordered progress indicator and Back/Continue controls. Steps reuse the original fields. Keep optional participants, recurrence, technical requirements, manual proposals and consent available. Form summaries show the selected values without changing them. |
| Requests and lifecycle | Use scoped action labels, such as requesting approval, reviewing an offer and recording a return. Keep pending, approved, collected and returned states distinct. Show published changes and eligibility in their existing separate queues. |
| Availability and schedules | Present dated weeks in compact day groups and keep timezone and unresolved-date messages near the data. Keep preferred windows, hard availability, personal blocks and confirmed commitments visibly distinct. Group weekday controls into compact, labelled start and end pairs. My Courses shows dated weekday columns on wide screens and an agenda on narrow screens. Calendar events link to their full authorized records. |
| Inbox | Keep notification title, timestamp and message in the preview. Limit preview message height. In the Inbox, expand details to read the message, current status and sender. The subject opens the linked record through the existing mark-as-read action. |

Use native form controls and semantic headings. Keep keyboard focus visible. New controls announce results, and state is conveyed in text as well as color. Expandable sections preserve important warnings at the point of decision. Client validation handles common mistakes such as missing selections or an invalid date range. Existing authorization, native optimization and occupancy validation still decide outcomes.

Room directory search applies to the current result set. Its availability link opens the existing dated room record. The equipment request summary reflects the selected quantities and the chosen owning faculty. It uses the existing recommendation and submission paths for actual feasibility. Professor appointments still require JavaScript for live office-hour slots, as at baseline. Meeting search and native form submission remain available in the fully rendered group meeting form without the H1 stepper.
