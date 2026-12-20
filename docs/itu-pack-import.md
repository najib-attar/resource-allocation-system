# İTÜ K26 staging import

The package contains 404,746 staging rows. The K26 courses use the existing İTÜ fall semester from 28 September through 31 December 2026 in the Europe/Istanbul timezone. The importer clips office hours to those dates and preserves the existing term and OBS import metadata. Each synthetic section stores the package identifier, digest and derived schedule. The follow-up removed the display prefix from K26 titles.

## Mapping rules

- The 49 department slots resolve against the existing İTÜ departments in normalized full-path order. Faculty ownership comes from the nearest faculty ancestor.
- Existing department programs take precedence. When several such programs share a level, the lowest OBS code gives the synthetic cohort a stable assignment. A unique exact subject-title match can resolve a faculty-level undergraduate program or an institute graduate program. Institute ownership stays on the existing program record. Two documented spelling variants cover the naval architecture and petroleum engineering records.
- All users, primary roles, academic classifications and enrollments resolve independently of the optional program field. Unconfirmed program affiliations are left blank. Equipment and room policies that require an unresolved faculty stay staged. The room records themselves are retained for the timetable.
- Existing login accounts are preserved. The follow-up provisions synthetic accounts through the account service for representative users and the instructors and assistants required by the workflow services.

## Verification

The importer checks manifest counts, external references, enrollment uniqueness, capacity and quota, and weekly conflicts in both the package and overlapping existing course schedules. The database enforces mapped relationships and model constraints within one import transaction. Existing natural-key matches are reused. Conflicting matches stop the import without changing the existing record.

The local run reports include the exact department, faculty and program mapping for every slot and the count of skipped rows by reason. The input ZIP is read as data. Neither its generator nor its validator is run by the importer.

## Initial pass

The owned `ras_itu_demo` database was backed up and upgraded from `0051h` to the application’s `0051y` revision. The import added 312,909 rows. It reused one existing semester and all 49 department slots. The 451 organization records and 220 existing login accounts were preserved. The live rerun added zero rows. The fictional database was untouched.

| Records | Added |
| --- | ---: |
| Directory users and primary roles | 38,173 each |
| Academic profiles | 33,616 |
| Courses, sections, sessions and teaching assignments | 4,900 each |
| Enrollments | 165,200 |
| Professor availability windows | 7,840 |
| Rooms | 1,176 |
| Room policies | 936 |
| Equipment categories, types and units | 5 / 390 / 7,800 |

Unresolved programs affected 6,760 users and their roles and academic profiles, plus 30,800 enrollments. Ten department slots lack a faculty ancestor, affecting 240 room policies, 100 equipment types and 2,000 equipment units. The authorization-dependent rows left staged were 1,176 research associations, 5,880 delegated tasks, 7,840 supervision intents, 23,520 supervision task intents and 1,176 secondary-role requests.

## Completion pass

The follow-up added the remaining 6,760 users, primary roles and academic profiles, as well as all 30,800 remaining enrollments. The package now has 44,933 identities and 196,000 enrollments. The core rerun added zero rows.

The catalog crosswalk backfilled 2,072 additional blank program fields. There are 3,224 unresolved program affiliations among the imported identities. The program report lists the exact slots and levels. D01, D02 and D39 are university-wide departments. D40 through D46 are within the Conservatory. None has a faculty ancestor, and the existing room and equipment services require a Faculty owner. Their 240 policies, 100 equipment types and 2,000 units therefore remain staged.

The visible prefix was removed from 4,900 course titles and 4,900 section titles. The scope of that update was limited to sections tagged with the imported package digest and their course records.

The application services created all 1,176 secondary Student grants, 1,176 research associations, 5,880 delegated tasks, 7,840 official supervision records and 23,520 supervision tasks. They provisioned 5,293 accounts for workflow actors and representative sign-ins. The representative credentials cover Professor, Research Assistant, Staff, Administration, and undergraduate, master’s and doctoral Student sign-ins. Administration uses a university-scoped synthetic operator. Existing users’ sign-in credentials were preserved.

The sample run added 13 appointments, 13 room requests and 13 final-exam requests across 13 faculties. Nine appointments and 12 room reservations were confirmed. One room request remained pending with the existing faculty approver. Five exam requests received eligibility review, and 13 delegation and 13 supervision tasks received representative history events. The example rerun added zero records.

The final checks authenticated a representative of each role and academic level, verified Student access on a Research Assistant’s account, and denied an unrelated professor access to a supervision workspace. They found zero capacity violations, overlapping sample reservations, missing task creation audits, and visible K26 title prefixes. The workflow rerun added zero accounts, grants, research associations, supervisions or tasks.

## Operational population

The final crosswalk only fills blank program fields on K26 users. For synthetic graduate cohorts it uses the published admissions pathways for Computer Science and Building Sciences, the published Music specializations for composition, performance, sound engineering and sonic arts, and the Traditional Dance degree delivered by the Folk Dances department. These choices leave the existing program ownership and student department unchanged. [Computer Science admissions](https://sis.itu.edu.tr/onkayitlar/lisansustu/basvuru/program-kontenjan-sartlar_bilgileri.php?program=BBL_BBY_DR&uygulama_kodu=LU) · [Building Sciences admissions](https://www.tyyc.itu.edu.tr/ProgramHakkinda.php?Dili=TR&Program=MIM_YM_DR&SayfaBaslik=SKayitKabulSartlari-LU-Tum&sdonemkodu=202710) · [Music master’s](https://www.tyyc.itu.edu.tr/ProgramHakkinda.php?Dili=TR&Program=MDP_MZ_YL) · [Music doctorate](https://www.tyyc.itu.edu.tr/ProgramHakkinda.php?Dili=TR&Program=MDP_MZ_DR) · [Traditional Dance](https://www.tyyc.itu.edu.tr/ProgramHakkinda.php?Program=GDP_GD_YL)

The university organization chart and Conservatory report confirm the ten non-faculty departments’ ownership. The room and equipment workflows require a faculty owner, so the remaining records stay staged. [İTÜ organizational chart](https://www.itu.edu.tr/docs/librariesprovider2/default-document-library/itu_org_sema_26.pdf#page=1) · [Conservatory activity report](https://tmdk.itu.edu.tr/docs/librariesprovider4/default-document-library/it%C3%BC-tmdk-faaliyet-raporu-2024.pdf#page=7)

The operational seed uses individual and multi-participant appointments on the standard İTÜ runtime. The dedicated CDMCS group-meeting runtime checks its own approved profile and database identity. Operational approval, cancellation, review and handover actions use the existing application services, which write their own history and notification records.

The run filled 688 blank program fields. The 2,536 unresolved fields comprise 2,472 synthetic students in the three rectorate departments and 64 Folk Dances doctoral profiles. The ten unresolved faculty owners still account for 240 room policies, 100 equipment types and 2,000 units.

The seed added 624 primary operational records across all 13 faculties, plus 1,681 workflow and history events and 1,650 notifications. It added 52 individual and 52 multi-participant appointments, 104 classroom requests, 104 equipment loans or requests, 52 exam requests, 52 other academic requests, 104 supervision tasks and 104 delegated tasks. The scenarios include 52 confirmed and 13 rescheduled appointments, 48 confirmed classroom reservations, six completed equipment returns and 91 task submissions.

The final rerun added zero records and reported zero operational errors. The integrity checks found no over-capacity room requests or overlapping confirmed room reservations. The run created no users or login accounts, used the existing schema, and left the fictional database untouched.
