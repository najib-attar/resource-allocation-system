"""Validate and import the synthetic İTÜ K26 staging pack into its owned demo."""
import argparse
from collections import Counter, defaultdict
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

from sqlalchemy import func, insert, select, text, update

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.run_itu_cdmcs import (existing_postgres, inspect_database, profile_settings,
                                  required_revisions, serving_lock)
from scripts.setup_local_demo import connection_url
from web.persistence import models as m
from web.persistence.database import Database
from web.persistence.itu_foundation import CATALOG, CODE_SUFFIX, UNIVERSITY, _key


LEVEL = {"Lisans": "Undergraduate", "Yüksek Lisans": "Master's", "Doktora": "PhD"}
SUBJECT_ALIASES = {
    _key("Gemi İnşaatı ve Gemi Makineleri Mühendisliği"): _key("Gemi İnşaatı ve Gemi Makinaları Mühendisliği"),
    _key("Petrol ve Doğalgaz Mühendisliği"): _key("Petrol ve Doğal Gaz Mühendisliği"),
}
PROGRAM_CROSSWALK = {
    ("Siber Güvenlik Mühendisliği", "Master's"): "BGM_KR_YL",
    ("Siber Güvenlik Mühendisliği", "PhD"): "BGM_KR_DR",
    ("Yapay Zeka ve Veri Mühendisliği", "Master's"): "BVA_IA_YL",
    ("Yapay Zeka ve Veri Mühendisliği", "PhD"): "BBL_BBY_DR",
    ("Veri Bilimi ve Analitiği", "Master's"): "BVA_IA_YL",
    ("Veri Bilimi ve Analitiği", "PhD"): "BBL_BBY_DR",
    ("Deniz Ulaştırma İşletme Mühendisliği", "Master's"): "DUM_DU_YL",
    ("Deniz Ulaştırma İşletme Mühendisliği", "PhD"): "DUM_DU_DR",
    ("Gemi Makinaları İşletme Mühendisliği", "Master's"): "DZC_DN_YL",
    ("Gemi Makinaları İşletme Mühendisliği", "PhD"): "DZC_DN_DR",
    ("Elektronik ve Haberleşme Mühendisliği", "Master's"): "ELH_EL_YL",
    ("Elektronik ve Haberleşme Mühendisliği", "PhD"): "ELH_EL_DR",
    ("Gemi İnşaatı ve Gemi Makineleri Mühendisliği", "Undergraduate"): "GEM_LS",
    ("Petrol ve Doğalgaz Mühendisliği", "Undergraduate"): "PET_LS",
    ("İnşaat Mühendisliği", "Master's"): "INS_YA_YL",
    ("İnşaat Mühendisliği", "PhD"): "INS_YA_DR",
    ("Çevre Mühendisliği", "Master's"): "CEV_CB_YL",
    ("Çevre Mühendisliği", "PhD"): "CEV_CB_DR",
    ("Ekonomi", "Master's"): "IKT_IK_YL",
    ("Ekonomi", "PhD"): "IKT_IK_DR",
    ("Moleküler Biyoloji ve Genetik", "Master's"): "MBG_MG_YL",
    ("Moleküler Biyoloji ve Genetik", "PhD"): "MBG_MG_DR",
    ("Metalurji ve Malzeme Mühendisliği", "Master's"): "MET_ML_YL",
    ("Şehir ve Bölge Planlama", "Master's"): "SBP_SP_YL",
    ("Uçak Mühendisliği", "PhD"): "UUM_UU_DR",
    ("Makina Mühendisliği", "Master's"): "MAK_MD_YL",
    ("Mimarlık", "Master's"): "MIM_MS_YL",
    ("Mimarlık", "PhD"): "MIM_MS_DR",
    ("İç Mimarlık", "PhD"): "MIM_YM_DR",
    ("İklim Bilimi ve Meteoroloji Mühendisliği", "Master's"): "MTO_MM_YL",
    ("İklim Bilimi ve Meteoroloji Mühendisliği", "PhD"): "MTO_MM_DR",
    ("Müzikoloji", "PhD"): "MJT_MM_DR",
    ("Müzik Teorisi", "Master's"): "MZT_KM_YL",
    ("Müzik Teorisi", "PhD"): "MJT_MM_DR",
    ("Bestecilik", "Master's"): "MZT_KM_YL",
    ("Bestecilik", "PhD"): "MDP_MZ_DR",
    ("Müzik Teknolojisi", "Master's"): "MDP_MZ_YL",
    ("Müzik Teknolojisi", "PhD"): "MDP_MZ_DR",
    ("Ses Eğitimi", "Master's"): "CGS_CS_YL",
    ("Ses Eğitimi", "PhD"): "MDP_MZ_DR",
    ("Çalgı Eğitimi", "Master's"): "CGS_CS_YL",
    ("Çalgı Eğitimi", "PhD"): "MDP_MZ_DR",
    ("Türk Halk Oyunları", "Master's"): "GDP_GD_YL",
}
LABEL = "[Synthetic K26]"
EXISTING_TERM = "İTÜ 2026–2027 Güz Yarıyılı"
FILES = {
    "academic_period", "equipment_category", "university_user", "user_role", "academic_profile_intent",
    "resource", "room_policy", "course", "course_section", "teaching_assignment", "course_session",
    "enrollment", "professor_availability", "equipment_type", "equipment_unit", "research_association",
    "delegated_research_task", "supervision_intent", "supervision_task_intent",
}
REFERENCES = {
    "user_role": {"user_id": "university_user"},
    "academic_profile_intent": {"user_id": "university_user"},
    "room_policy": {"resource_id": "resource"},
    "course_section": {"course_id": "course", "academic_period_id": "academic_period"},
    "teaching_assignment": {"section_id": "course_section", "user_id": "university_user"},
    "course_session": {"section_id": "course_section", "resource_id": "resource"},
    "enrollment": {"section_id": "course_section", "user_id": "university_user"},
    "professor_availability": {"user_id": "university_user"},
    "equipment_type": {"category_id": "equipment_category"},
    "equipment_unit": {"type_id": "equipment_type"},
    "research_association": {"professor_id": "university_user", "assistant_id": "university_user",
                             "created_by": "university_user"},
    "delegated_research_task": {"association_id": "research_association"},
    "supervision_intent": {"student_id": "university_user", "advisor_id": "university_user"},
    "supervision_task_intent": {"supervision_id": "supervision_intent"},
}


def unique(rows, *fields):
    keys = {tuple(row[field] for field in fields) for row in rows}
    if len(keys) != len(rows):
        raise ValueError(f"Duplicate input identity: {fields}.")


def load(path):
    with ZipFile(path) as pack:
        manifest = json.loads(pack.read("itu_pack/manifest.json"))
        if not manifest["synthetic"] or manifest["department_slots"] != 49 or set(manifest["counts"]) != FILES:
            raise ValueError("Expected the synthetic 49-department K26 pack.")
        data = {}
        for table, expected in manifest["counts"].items():
            entry = f"itu_pack/{table}.jsonl"
            if pack.namelist().count(entry) != 1:
                raise ValueError(f"Expected one {entry}.")
            with pack.open(entry) as stream:
                rows = [json.loads(line) for line in stream]
            if len(rows) != expected:
                raise ValueError(f"Count mismatch in {entry}.")
            keyed = [row for row in rows if "_key" in row]
            unique(keyed, "_key")
            data[table] = rows
    keys = {table: {row["_key"] for row in rows if "_key" in row} for table, rows in data.items()}
    for table, fields in REFERENCES.items():
        for row in data[table]:
            for field, target in fields.items():
                if row[field] not in keys[target]:
                    raise ValueError(f"Unresolved package reference in {table}.{field}: {row[field]}.")
    for table, fields in {
        "university_user": ("email",), "user_role": ("user_id", "ordinal"),
        "academic_profile_intent": ("user_id",), "room_policy": ("resource_id",),
        "course_section": ("academic_period_id", "crn"), "course_session": ("section_id", "ordinal"),
        "teaching_assignment": ("section_id", "ordinal"), "enrollment": ("section_id", "user_id"),
        "equipment_unit": ("asset_tag",), "delegated_research_task": ("submission_key",),
        "supervision_task_intent": ("supervision_id", "title"),
    }.items():
        unique(data[table], *fields)
    validate_schedule(data)
    return data


def validate_schedule(data):
    sections = {r["_key"]: r for r in data["course_section"]}
    people = {r["_key"]: r for r in data["university_user"]}
    rooms = {r["_key"]: r for r in data["resource"]}
    meetings = defaultdict(list)
    slots = defaultdict(list)

    def add(kind, key, row):
        day, start, end = (row[field] for field in ("day", "start_minutes", "end_minutes"))
        if not (1 <= day <= 7 and 0 <= start < end <= 1440):
            raise ValueError(f"Invalid weekly time for {kind} {key}.")
        slots[kind, key, day].append((start, end))

    for row in data["course_session"]:
        meetings[row["section_id"]].append(row)
        add("room", row["resource_id"], row)
        if sections[row["section_id"]]["quota"] > rooms[row["resource_id"]]["capacity"]:
            raise ValueError(f"Quota exceeds room capacity for {row['section_id']}.")
    for table, role in (("enrollment", "Student"), ("teaching_assignment", "Instructor")):
        for row in data[table]:
            if people[row["user_id"]]["primary_role_id"] != role:
                raise ValueError(f"Invalid {role} in {table}.")
            for meeting in meetings[row["section_id"]]:
                add("person", row["user_id"], meeting)
    for row in data["professor_availability"]:
        if people[row["user_id"]]["primary_role_id"] != "Instructor":
            raise ValueError("An office hours owner is not an advisor.")
        add("person", row["user_id"], row)
    for key, intervals in slots.items():
        intervals.sort()
        if any(left[1] > right[0] for left, right in zip(intervals, intervals[1:])):
            raise ValueError(f"Overlapping package schedule for {key}.")
    for section, count in Counter(r["section_id"] for r in data["enrollment"]).items():
        if count > sections[section]["quota"]:
            raise ValueError(f"Enrollment exceeds quota for {section}.")


def organization(session):
    units = {row.id: row for row in session.scalars(select(m.OrganizationUnit))}
    faculty, paths, programs = {}, {}, defaultdict(list)

    def ancestors(unit):
        seen = set()
        while unit is not None:
            if unit.id in seen:
                raise ValueError("Cycle in organization hierarchy.")
            seen.add(unit.id)
            yield unit
            unit = units[unit.parent_id] if unit.parent_id is not None else None

    departments = []
    for unit in units.values():
        if unit.unit_type == "Department":
            chain = list(ancestors(unit))
            if _key(chain[-1].name) == _key(UNIVERSITY):
                departments.append((tuple(x.name for x in reversed(chain)), unit))
    departments.sort(key=lambda pair: tuple(map(_key, pair[0])))
    if len(departments) != 49:
        raise ValueError(f"Expected 49 existing İTÜ departments, found {len(departments)}.")
    slot_by_id = {}
    for ordinal, (path, unit) in enumerate(departments, 1):
        slot = f"D{ordinal:02d}"
        slot_by_id[unit.id] = slot
        owner = next((u for u in ancestors(unit) if u.unit_type == "Faculty"), None)
        faculty[slot] = owner.id if owner else None
        paths[slot] = {"unit_id": unit.id, "path": list(path), "faculty_id": faculty[slot],
                       "faculty": owner.name if owner else None}

    registry = {row["code"]: row for row in json.loads(CATALOG.read_text(encoding="utf-8"))["programs"]}
    slot_by_subject = {
        SUBJECT_ALIASES.get(_key(path["path"][-1]), _key(path["path"][-1])): slot
        for slot, path in paths.items()
    }
    exact = defaultdict(list)
    catalog_units = {}
    for unit in units.values():
        if unit.unit_type != "Program":
            continue
        suffix = CODE_SUFFIX.search(unit.name)
        if not suffix or suffix[1] not in registry:
            continue
        code = suffix[1]
        program = registry[code]
        level = program["level"]
        catalog_units[code] = (unit, level)
        slot = slot_by_id.get(unit.parent_id)
        if slot:
            programs[slot, level].append((code, unit.name, "department program"))
            continue
        parent = units[unit.parent_id]
        for ending, target in LEVEL.items():
            if level != target or not program["name"].endswith(f" {ending}"):
                continue
            subject = _key(program["name"].removesuffix(f" {ending}").removesuffix(" (İngilizce)"))
            slot = slot_by_subject.get(subject)
            if slot and ((level == "Undergraduate" and parent.id == faculty[slot])
                         or (level != "Undergraduate" and parent.unit_type == "Institute")):
                exact[slot, level].append((code, unit.name, f"exact subject title under {parent.name}"))
    resolved = {key: sorted(options)[0] for key, options in programs.items()}
    resolved.update((key, options[0]) for key, options in exact.items() if key not in resolved and len(options) == 1)
    for slot, path in paths.items():
        for level in LEVEL.values():
            code = PROGRAM_CROSSWALK.get((path["path"][-1], level))
            if (slot, level) not in resolved and code in catalog_units:
                unit, actual_level = catalog_units[code]
                if actual_level != level:
                    raise ValueError(f"Catalog level differs for {code}.")
                resolved[slot, level] = (code, unit.name, "verified related subject in OBS catalog")
    return paths, faculty, resolved


class Import:
    def __init__(self, session, data, organization_map):
        self.session = session
        self.data = data
        self.paths, self.faculty, self.programs = organization_map
        self.added = Counter()
        self.reused = Counter()
        self.skipped = defaultdict(Counter)

    def skip(self, table, reason):
        self.skipped[table][reason] += 1

    def put(self, model, natural_key, records, ignore=()):
        """Preserve natural-key matches and fail on conflicting existing records."""
        records = list(records)
        if not records:
            return {}
        table = model.__tablename__
        columns = tuple(model.__table__.columns.keys())
        fields = tuple(dict.fromkeys(field for _, values in records for field in values
                                     if field not in ignore))
        selected = tuple(dict.fromkeys((*natural_key, *fields, *(("id",) if "id" in columns else ()))))
        existing = {}
        desired = {tuple(values[key] for key in natural_key) for _, values in records}
        if len(desired) != len(records):
            raise ValueError(f"Duplicate resolved natural key in {table}.")
        query = select(*(getattr(model, field) for field in selected))
        for row in self.session.execute(query).mappings():
            key = tuple(row[field] for field in natural_key)
            if key in desired:
                if key in existing:
                    raise ValueError(f"Ambiguous existing natural key in {table}: {key}.")
                existing[key] = row
        result, pending = {}, []
        for external, values in records:
            key = tuple(values[field] for field in natural_key)
            if key not in existing:
                pending.append((external, values))
                continue
            row = existing[key]
            if any(row[field] != value for field, value in values.items() if field not in ignore):
                raise ValueError(f"Existing record differs for {table} {key}.")
            self.reused[table] += 1
            result[external] = row.get("id", key)
        for first in range(0, len(pending), 2000):
            batch = pending[first:first + 2000]
            if "id" in columns:
                ids = self.session.scalars(insert(model).returning(model.id, sort_by_parameter_order=True),
                                           [values for _, values in batch]).all()
                result.update((external, key) for (external, _), key in zip(batch, ids, strict=True))
            else:
                self.session.execute(insert(model), [values for _, values in batch])
            self.added[table] += len(batch)
        return result

    def rows(self, table):
        for row in self.data[table]:
            values = dict(row)
            yield values.pop("_key", None), values

    def offset(self, model):
        return self.session.scalar(select(func.coalesce(func.max(model.source_order), 0)))

    def accounts(self):
        roles = {r.name: r.id for r in self.session.scalars(select(m.Role))}
        identities, levels = [], {}
        maximum = self.offset(m.User)
        for external, row in self.rows("university_user"):
            slot = row["primary_unit_id"]
            if row["email"] != f"{external.lower()}@itu.example.invalid":
                raise ValueError("Unexpected package identity namespace.")
            if row["program"]:
                prefix, declared_slot, level = row["program"].split("@")
                if prefix != "PROGRAM" or slot != declared_slot:
                    raise ValueError(f"Program reference disagrees with department: {external}.")
                program = self.programs.get((slot, LEVEL[level]))
                if program is None:
                    self.skip("program_affiliation", f"No verified {slot} {LEVEL[level]} program affiliation")
                row["program"] = program[1] if program else ""
                levels[external] = LEVEL[level]
            row.update(primary_unit_id=self.paths[slot]["unit_id"], primary_role_id=roles[row["primary_role_id"]],
                       source_order=maximum + row["source_order"], status="directory-only")
            identities.append((external, row))
        users = self.put(m.User, ("email",), identities, ignore=("source_order", "status", "program"))
        known_values = defaultdict(list)
        for external, row in identities:
            if row["program"]:
                known_values[row["program"]].append(users[external])
        for program, user_ids in known_values.items():
            changed = self.session.execute(update(m.User).where(m.User.id.in_(user_ids), m.User.program == "")
                .values(program=program)).rowcount
            if changed:
                self.added["program_affiliations"] += changed
        grants, profiles = [], []
        for _, row in self.rows("user_role"):
            external = row["user_id"]
            if external not in users:
                self.skip("user_role", "User program unresolved")
                continue
            if row["ordinal"] != 1 or row["role_id"] != self.data_role[external]:
                raise ValueError(f"Unexpected non-primary role in {external}.")
            grants.append((external, dict(user_id=users[external], role_id=roles[row["role_id"]], ordinal=1)))
        self.put(m.UserRole, ("user_id", "role_id"), grants)
        for _, row in self.rows("academic_profile_intent"):
            external = row["user_id"]
            if external not in users:
                self.skip("academic_profile_intent", "User program unresolved")
                continue
            if levels[external] != LEVEL[row["level"]]:
                raise ValueError(f"Classification disagrees with program: {external}.")
            profiles.append((external, dict(user_id=users[external], academic_level=levels[external])))
        self.put(m.UserAcademicProfile, ("user_id",), profiles)
        return users

    def inventory(self):
        maximum = self.offset(m.Resource)
        rooms = self.put(m.Resource, ("building", "name"), (
            (key, dict(row, source_order=maximum + row["source_order"]))
            for key, row in self.rows("resource")), ignore=("source_order",))
        policies = []
        for _, row in self.rows("room_policy"):
            key = row["resource_id"]
            owner = self.faculty[row["faculty_id"].removeprefix("F@")]
            if owner is None:
                self.skip("room_policy", "Department has no faculty ancestor")
                continue
            policies.append((key, dict(row, resource_id=rooms[key], faculty_id=owner)))
        self.put(m.RoomPolicy, ("resource_id",), policies)

        categories = self.put(m.EquipmentCategory, ("name",), self.rows("equipment_category"))
        types = []
        for key, row in self.rows("equipment_type"):
            owner = self.faculty[row["faculty_id"].removeprefix("F@")]
            eligible = [self.faculty[ref.removeprefix("F@")] for ref in row["eligible_faculty_ids"]]
            if owner is None or None in eligible:
                self.skip("equipment_type", "Department has no faculty ancestor")
                continue
            types.append((key, dict(row, faculty_id=owner, eligible_faculty_ids=eligible,
                                    category_id=categories[row["category_id"]])))
        type_ids = self.put(m.EquipmentType, ("faculty_id", "name"), types)
        units = []
        for key, row in self.rows("equipment_unit"):
            if row["type_id"] not in type_ids:
                self.skip("equipment_unit", "Equipment type ownership unresolved")
                continue
            units.append((key, dict(row, type_id=type_ids[row["type_id"]])))
        self.put(m.EquipmentUnit, ("asset_tag",), units)
        return rooms

    def schedule(self, users, rooms):
        _, staged_term = next(self.rows("academic_period"))
        term = self.session.scalar(select(m.AcademicPeriod).where(
            m.AcademicPeriod.name == EXISTING_TERM, m.AcademicPeriod.is_semester.is_(True)))
        if (term is None or term.timezone != staged_term["timezone"]
                or term.start_date > date.fromisoformat(staged_term["end_date"])
                or term.end_date < date.fromisoformat(staged_term["start_date"])):
            raise ValueError("The existing İTÜ fall semester is missing or incompatible with the staging period.")
        period = term.id
        self.reused["academic_period"] += 1
        self.term = dict(id=period, name=term.name, start_date=term.start_date.isoformat(),
                         end_date=term.end_date.isoformat(), timezone=term.timezone)
        tagged = select(m.CourseSection.id, m.CourseSection.course_id).where(
            m.CourseSection.published_schedule["source_sha256"].astext == self.digest,
            m.CourseSection.published_schedule["package"].astext == "itu_pack/K26").subquery()
        prefix = f"{LABEL} "
        for model, field, scope in (
            (m.Course, m.Course.title, select(tagged.c.course_id)),
            (m.CourseSection, m.CourseSection.published_title, select(tagged.c.id)),
        ):
            removed = self.session.execute(update(model).where(model.id.in_(scope), field.startswith(prefix))
                .values({field.key: func.substr(field, len(prefix) + 1)})).rowcount
            if removed:
                print(f"Removed {removed:,} K26 title prefixes from {model.__tablename__}.", flush=True)
        courses = self.put(m.Course, ("code",), self.rows("course"))
        meetings = defaultdict(list)
        for _, row in self.rows("course_session"):
            meetings[row["section_id"]].append({field: row[field] for field in
                ("day", "start_minutes", "end_minutes", "published_day", "published_start", "published_end",
                 "published_building", "published_room")})
        crns = {row["crn"] for _, row in self.rows("course_section")}
        collision = self.session.scalar(select(m.CourseSection.crn).where(
            m.CourseSection.crn.in_(crns), m.CourseSection.academic_period_id != period).limit(1))
        if collision:
            raise ValueError(f"A package CRN already exists outside the synthetic period: {collision}.")
        sections = self.put(m.CourseSection, ("academic_period_id", "crn"), (
            (key, dict(row, course_id=courses[row["course_id"]], academic_period_id=period,
                published_title=row["published_title"],
                academic_level={"UG": "Lisans", "MS": "Y. Lisans", "PhD": "Doktora"}[row["academic_level"]],
                published_schedule={"synthetic": True, "package": "itu_pack/K26",
                                    "source_sha256": self.digest, "sessions": meetings[key]}))
            for key, row in self.rows("course_section")))
        self.put(m.CourseSession, ("section_id", "ordinal"), (
            (key, dict(row, section_id=sections[row["section_id"]], resource_id=rooms[row["resource_id"]]))
            for key, row in self.rows("course_session")))
        self.put(m.TeachingAssignment, ("section_id", "ordinal"), (
            (key, dict(row, section_id=sections[row["section_id"]], user_id=users[row["user_id"]]))
            for key, row in self.rows("teaching_assignment")))
        enrollments = []
        for key, row in self.rows("enrollment"):
            if row["user_id"] not in users:
                self.skip("enrollment", "Student program unresolved")
                continue
            enrollments.append((key, dict(section_id=sections[row["section_id"]], user_id=users[row["user_id"]])))
        self.put(m.Enrollment, ("section_id", "user_id"), enrollments)
        availability = []
        for key, row in self.rows("professor_availability"):
            values = dict(row, user_id=users[row["user_id"]], valid_from=date.fromisoformat(row["valid_from"]),
                          valid_until=date.fromisoformat(row["valid_until"]))
            if values.pop("excluded_dates"):
                raise ValueError("Professor office hours exclusions require a separate mapping.")
            values["valid_from"] = max(values["valid_from"], term.start_date)
            values["valid_until"] = min(values["valid_until"], term.end_date)
            availability.append((key, values))
        self.put(m.ProfessorAvailability, ("user_id", "day", "start_minutes", "end_minutes", "valid_from",
                                         "valid_until", "timezone"), availability)
        return period

    def run(self, digest):
        self.digest = digest
        self.data_role = {r["_key"]: r["primary_role_id"] for r in self.data["university_user"]}
        users = self.accounts()
        rooms = self.inventory()
        period = self.schedule(users, rooms)
        self.validate_existing_schedule(period)
        for table, reason in {
            "research_association": "Requires eligible enabled accounts and an authorized administrator",
            "delegated_research_task": "Requires a validated research association and assigning advisor",
            "supervision_intent": "Requires valid participants and the authorized supervision workflow",
            "supervision_task_intent": "Requires an authorized active supervision",
        }.items():
            self.skipped[table][reason] = len(self.data[table])
        self.skipped["secondary_student_role"]["Requires trusted role-grant decision"] = sum(
            bool(row.get("secondary_role")) for row in self.data["academic_profile_intent"])
        return dict(self.report(), academic_period=self.term)

    def validate_existing_schedule(self, period):
        collision = self.session.execute(text("""
            WITH weekly AS (
                SELECT c.id, p.id AS period_id, p.start_date, p.end_date,
                       coalesce(c.published_schedule->>'source_sha256' = :digest, false) AS package_row,
                       s.id AS meeting_id, s.resource_id, s.day, s.start_minutes, s.end_minutes
                  FROM course_session s JOIN course_section c ON c.id = s.section_id
                  JOIN academic_period p ON p.id = c.academic_period_id
            ), calendars AS (
                SELECT w.*, 'room' AS kind, w.resource_id AS owner FROM weekly w WHERE w.resource_id IS NOT NULL
                UNION ALL
                SELECT w.*, 'person', t.user_id FROM weekly w JOIN teaching_assignment t ON t.section_id = w.id
                  WHERE t.user_id IS NOT NULL
                UNION ALL
                SELECT w.*, 'person', e.user_id FROM weekly w JOIN enrollment e ON e.section_id = w.id
            )
            SELECT a.kind, a.owner, a.meeting_id, b.meeting_id
              FROM calendars a JOIN calendars b ON a.kind = b.kind AND a.owner = b.owner
               AND a.day = b.day AND a.start_minutes < b.end_minutes AND b.start_minutes < a.end_minutes
               AND a.start_date <= b.end_date AND b.start_date <= a.end_date
             WHERE a.period_id = :period AND a.package_row AND NOT b.package_row LIMIT 1
        """), {"period": period, "digest": self.digest}).first()
        if collision:
            raise ValueError(f"Package schedule overlaps an existing weekly calendar: {collision}.")

    def report(self):
        return dict(added=dict(self.added), reused=dict(self.reused),
                    skipped={table: dict(reasons) for table, reasons in self.skipped.items()},
                    departments={slot: dict(path, programs={level: self.programs.get((slot, level)) for level in LEVEL.values()})
                                 for slot, path in self.paths.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--postgres-bin", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    data = load(args.archive)
    digest = sha256(args.archive.read_bytes()).hexdigest()
    print(f"Validated {sum(map(len, data.values())):,} staging rows.", flush=True)
    directory = args.state_dir.resolve()
    settings_path, settings = profile_settings(directory)
    database = Database(connection_url(settings))
    try:
        with serving_lock(directory), existing_postgres(directory, args.postgres_bin):
            revisions = inspect_database(database, settings_path, settings)
            with database.transaction(read_only=not args.apply) as session:
                if args.apply:
                    if revisions != required_revisions():
                        raise ValueError("The owned İTÜ database must first be upgraded to the current schema.")
                    tables = ("organization_unit", "role", "university_user", "user_role", "user_academic_profile",
                              "resource", "room_policy", "equipment_category", "equipment_type", "equipment_unit",
                              "academic_period", "course", "course_section", "course_session", "teaching_assignment",
                              "enrollment", "professor_availability", "course_import")
                    session.execute(text(f"LOCK TABLE {', '.join(tables)} IN SHARE ROW EXCLUSIVE MODE"))
                importer = Import(session, data, organization(session))
                report = importer.run(digest) if args.apply else importer.report()
                report.update(revision=sorted(revisions), input_counts={key: len(rows) for key, rows in data.items()},
                              applied=args.apply, sha256=digest)
            args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    finally:
        database.dispose()
    print(f"Report written to {args.report}.", flush=True)


if __name__ == "__main__":
    main()
