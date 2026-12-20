# İTÜ academic foundation audit

The updated target is the existing `itu-bbf-fall-2026` local profile, database `ras_itu_demo`. The importer verified the profile marker and the PostgreSQL data directory before it wrote. This is a separate database from the fictional `phase-one-demo` served on port 5000.

The fictional demo uses `resource_allocation` at revision `0051y`. It has 99 public tables, 106 user rows, 100 enabled accounts, two faculties, and four departments. It has zero explicit academic classifications and zero users with both academic roles. The demo was inspected read-only.

## Schema and catalog

The imported İTÜ database has 78 public tables and remains at Alembic revision `0051h`. The change uses `organization_unit`, which stores a unique unit name, a unit type, and a self-referencing parent ID. Existing IDs and parent links were preserved. A program is a `Program` child node named with the official title and a bracketed OBS code, such as `Siber Güvenlik Mühendisliği (İngilizce) Lisans [SECE_LS]`. The checked-in catalog stores the code and degree level separately.

| Unit type | Before | Added | After |
|---|---:|---:|---:|
| University | 1 | 0 | 1 |
| Faculty | 1 | 12 | 13 |
| Department | 3 | 46 | 49 |
| Institute | 0 | 8 | 8 |
| Conservatory | 0 | 1 | 1 |
| Campus | 0 | 1 | 1 |
| Vocational school | 0 | 1 | 1 |
| Program | 0 | 377 | 377 |
| **Total** | **5** | **446** | **451** |

The registry supplied 1 associate, 131 undergraduate, 130 master's, 87 doctoral, and 28 second-education master's codes. These are registry records, which can represent different languages, joint programs, or historical variants. The registry alone does not establish whether a code accepts new students this term. The catalog assigns undergraduate programs to a department when the affiliation is verified and otherwise uses the publishing faculty or other unit. Graduate programs use the institute in the OBS registry. [İTÜ faculties](https://www.itu.edu.tr/en/faculty-list) · [Department directory](https://www.itu.edu.tr/tum-bolumler) · [Associate registry](https://obs.itu.edu.tr/public/GenelTanimlamalar/ProgramKodlariList?programSeviyeTipiId=1) · [Undergraduate registry](https://obs.itu.edu.tr/public/GenelTanimlamalar/ProgramKodlariList?programSeviyeTipiId=2) · [Master’s registry](https://obs.itu.edu.tr/public/GenelTanimlamalar/ProgramKodlariList?programSeviyeTipiId=3) · [Doctoral registry](https://obs.itu.edu.tr/public/GenelTanimlamalar/ProgramKodlariList?programSeviyeTipiId=4) · [Second-education registry](https://obs.itu.edu.tr/public/GenelTanimlamalar/ProgramKodlariList?programSeviyeTipiId=5)

## Existing records and identities

| Records preserved | Count |
|---|---:|
| Users | 239 |
| Enabled login accounts | 220 |
| Courses | 117 |
| Course sections | 147 |
| Teaching assignments | 147 |
| Enrollments | 338 |
| Academic periods | 1 |
| Resources | 38 |
| Equipment types / units | 10 / 40 |
| Legacy busy slots / bindings | 0 / 0 |

Primary roles are Student (120), TeachingAssistant (54), Instructor (49), Staff (15), and Administrator (1). All 54 teaching-assistant profiles carry the Research Assistant marker. There are 239 role rows and zero secondary grants. The directory has 220 active entries and 19 directory-only entries. The original seed combines public directory records with synthetic students and demo accounts.

`university_user` carries student number, free-text program, year, primary unit, email, office, staff title, job title, and assistant type. Student number, program, and year are populated for 120 users, and 237 users have a primary unit. The 120 program values cover Computer Engineering (100), AI and Data Engineering (10), and Cybersecurity Engineering (10). Those values were left intact because a department name does not identify an individual student's OBS program code or cohort.

The current application supports both academic portals on one `university_user` with one `login_account`. A trusted operator grants the secondary role through `user_role`, and research-assistant eligibility also requires the research profile marker. The user's Undergraduate, Master's, or PhD classification is independent and optional in `user_academic_profile`. The older İTÜ schema lacks this profile table and the trusted dual-role predicates introduced by migration `0051q`. This audit did not upgrade the database or alter roles or classifications.

## Verification and follow-up

The additive import inserted 446 rows. A second apply inserted zero. All 377 program nodes have parents, and the database returned zero duplicate program codes. Counts for existing users, accounts, courses, sections, enrollments, equipment, and resources were unchanged. Two current-code PostgreSQL tests passed for switching academic portals on one account and rechecking role permissions.

Remaining work includes linking students to verified program codes, recording effective dates or active admissions status, and modeling any required joint-program ownership or graduate department links. These need authoritative enrollment or program data and an approved change if dedicated columns or relations are required. The new faculties have catalog records independent of the existing course, room, and equipment inventory.

Run the existing owner-verified setup command against the initialized İTÜ profile to preview future imports. Add `--apply` only to insert missing catalog rows.

```powershell
python scripts/setup_local_demo.py --state-dir $ituProfile install-itu-foundation
python scripts/setup_local_demo.py --state-dir $ituProfile install-itu-foundation --apply
```
