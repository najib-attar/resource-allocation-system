"""Import the public İTÜ academic directory without changing user affiliations."""

from collections import Counter
import json
from pathlib import Path
import re
import unicodedata

from sqlalchemy import select, text

from .models import OrganizationUnit


CATALOG = Path(__file__).resolve().parents[2] / "data" / "itu_demo" / "academic_foundation.json"
UNIVERSITY = "İstanbul Teknik Üniversitesi"
UNIT_TYPES = {"University", "Faculty", "Department", "Institute", "Campus", "Conservatory", "Vocational School"}
PROGRAM_LEVELS = {"Associate", "Undergraduate", "Master's", "Master's (second education)", "PhD", "Proficiency in Art"}
PROGRAM_CODE = re.compile(r"[A-Z0-9_]+")
CODE_SUFFIX = re.compile(r" \[([A-Z0-9_]+)\]$")


def _key(value):
    normalized = " ".join(unicodedata.normalize("NFC", value).casefold().replace("\u0307", "").split())
    return re.sub(r"\s*[-–]\s*", "-", normalized)


def _catalog():
    source = json.loads(CATALOG.read_text(encoding="utf-8"))
    rows = [(row["name"], row["type"], row["parent"]) for row in source["units"]]
    if any(kind not in UNIT_TYPES for _, kind, _ in rows):
        raise ValueError("The catalog contains an unsupported academic unit.")
    codes = set()
    for program in source["programs"]:
        code = program["code"]
        if not PROGRAM_CODE.fullmatch(code) or code in codes or program["level"] not in PROGRAM_LEVELS:
            raise ValueError(f"Invalid or repeated program code: {code}.")
        codes.add(code)
        rows.append((f"{program['name']} [{code}]", "Program", program["parent"]))
    known = set()
    for name, kind, parent in rows:
        key = _key(name)
        if not name.strip() or len(name) > 255 or key in known:
            raise ValueError(f"Invalid or duplicate catalog unit: {name}.")
        if parent is None:
            if (name, kind) != (UNIVERSITY, "University"):
                raise ValueError("The catalog must have a single İTÜ university root.")
        elif _key(parent) not in known:
            raise ValueError(f"The catalog parent of {name} is missing or out of order.")
        known.add(key)
    if _key(UNIVERSITY) not in known:
        raise ValueError("The catalog is missing the İTÜ university root.")
    return rows, Counter(program["level"] for program in source["programs"])


def install_itu_foundation(database, *, apply=False):
    catalog, levels = _catalog()
    with database.transaction(read_only=not apply) as session:
        if apply:
            session.execute(text("LOCK TABLE organization_unit IN SHARE ROW EXCLUSIVE MODE"))
        rows = session.scalars(select(OrganizationUnit)).all()
        by_id = {row.id: row for row in rows}
        existing = {}
        existing_codes = {}
        for row in rows:
            existing.setdefault(_key(row.name), []).append(row)
            suffix = CODE_SUFFIX.search(row.name) if row.unit_type == "Program" else None
            if suffix:
                existing_codes.setdefault(suffix[1], []).append(row)
        if _key(UNIVERSITY) not in existing:
            raise ValueError("This database has no existing İTÜ organization root.")
        matched = {}
        additions = []
        for name, kind, parent in catalog:
            key, parent_key = _key(name), _key(parent) if parent else None
            suffix = CODE_SUFFIX.search(name) if kind == "Program" else None
            candidates = existing.get(key, [])
            if suffix:
                candidates = list(set(candidates + existing_codes.get(suffix[1], [])))
            if not candidates:
                additions.append((name, kind, parent_key))
                continue
            if len(candidates) != 1:
                raise ValueError(f"Multiple existing records match {name}. Review them before importing.")
            row = candidates[0]
            actual_parent = _key(by_id[row.parent_id].name) if row.parent_id is not None else None
            if _key(row.name) != key or row.unit_type != kind or actual_parent != parent_key:
                raise ValueError(f"Existing record conflicts with {name}. No records were changed.")
            matched[key] = row

        if apply:
            pending = additions
            while pending:
                available = [(name, kind, parent) for name, kind, parent in pending
                             if parent is None or parent in matched]
                new_rows = [OrganizationUnit(name=name, unit_type=kind,
                    parent_id=matched[parent].id if parent else None) for name, kind, parent in available]
                session.add_all(new_rows)
                session.flush()
                matched.update((_key(row.name), row) for row in new_rows)
                pending = [entry for entry in pending if _key(entry[0]) not in matched]

        before = Counter(row.unit_type or "Unspecified" for row in rows)
        added = Counter(kind for _, kind, _ in additions)
        return {"mode": "applied" if apply else "preview", "before": dict(before),
                "added" if apply else "would_add": dict(added), "catalog_total": len(catalog),
                "catalog_program_levels": dict(levels), "projected": dict(before + added)}
