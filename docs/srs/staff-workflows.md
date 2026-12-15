# Staff Portal requirements and coverage

The Staff workspace serves active Staff accounts. Faculty room approver and equipment custodian designations determine which operational records each account can see and act on. Administrative accounts keep their Administration workspace and existing assigned action routes.

| Requirement | Implementation | Focused coverage |
|---|---|---|
| R22 Staff Dashboard | Staff Home shows scoped room, equipment and waiting-list decisions separately from open collection windows, checked-out and overdue loans, live offers, issues and closures. It also shows a seven-day personal agenda and Inbox preview. Totals use the same predicates as each four-record queue preview. | Staff Portal dashboard, equipment and waiting-list projection tests. Shared Administration dashboard coverage. |
| R23 Resource Operations | Searchable, filtered and paginated room, equipment, waiting and inventory views lead to existing approval, recurrence, custody, expiry and closure actions. Requesters explicitly accept offers. Existing services retain revision and occupancy validation. | Staff Portal scope and custody tests, recurring room review, waiting-list acceptance and expiry, and effective occupancy protection. |
| R24 Feedback and Maintenance | Scoped issue search and status, priority and resource filters lead to existing issue history, review and resolution. A current faculty approver can reach existing closure controls. Student reporters continue to use receipt-only views. | Staff Portal issue and receipt test, current-assignment revocation and confidential maintenance coverage. |

Operations and issue results have 25 records per page. Collection counts cover an open pickup window and outstanding counts represent requests with unreturned units. A request can appear in both checked-out and overdue totals. Calendar entries follow existing confirmed personal commitments and display unresolved-date warnings from the Calendar service.

The six navigation links are Home, Operations, Issues, Calendar, Meetings and Inbox. Existing action pages retain their own authorization checks and history. E1 uses migration head 0051o. Comprehensive application regression and manual acceptance remain pending.
