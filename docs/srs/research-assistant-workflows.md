# Research Assistant workflows

| Requirement | Implementation | Focused coverage |
|---|---|---|
| R14 · Unified Research Tasks | The Research Tasks board combines owner-private tasks and tasks from active professor associations. Filter by source or actual status. Personal tasks support creation, editing, completion and reopening. Assigned tasks retain the B3 progress and completion controls, revision history and Inbox events. | `test_research_assistant_portal`, `test_research_assistant`, `test_research_delegation` |
| R15 · Unified Availability | The weekly overview uses the dated personal schedule and existing hard-availability and soft-preference projections. General Availability and Scheduling Preferences use the meeting settings service when CDMCS is enabled. Personal Blocks uses the existing ownership and confirmed-commitment checks. The overview warns about unresolved academic dates. | `test_research_assistant_portal`, `test_professor_availability`, `test_group_meeting_preferences`, authenticated browser journey |
| R16 · Home and My Activity | Home shows actions, task counts and reminders, today's schedule, a seven-day commitment preview, and private Inbox updates. My Activity supports type and status filters and pagination across tasks, meetings, room bookings, equipment, waiting lists and scoped academic records. | `test_research_assistant_portal`, `test_student_activity`, `test_professor_dashboard`, authenticated browser journey |

Academic activity lists published allocations in the active run, dated course sections linked to the assistant, and personal university commitments. The Calendar expands those records into occurrences using their effective dates. Task deadlines appear as reminders and do not reserve calendar time.

The Research Assistant workspace links Home, Research Tasks, Meetings, Availability, My Activity, Calendar and Inbox on desktop and mobile. The Meetings link opens appointment history when CDMCS is disabled. Office hours remain an instructor service.
