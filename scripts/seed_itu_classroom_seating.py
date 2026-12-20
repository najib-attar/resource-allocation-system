"""Apply the İTÜ seating migration and seed missing synthetic layouts."""

import argparse
from collections import Counter
from pathlib import Path
import os
import sys

from alembic import command
from alembic.config import Config
from sqlalchemy import select

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.run_itu_cdmcs import existing_postgres, inspect_database, profile_settings
from scripts.seed_itu_operations import backup
from scripts.setup_local_demo import connection_url
from web.classroom_seating import exam_capacity, parse_rows
from web.persistence.database import Database
from web.persistence.models import ClassroomSeating, Resource
from web.persistence.repository import state_row
from web.room_request_service import RoomRequestError, RoomRequestService


def synthetic_layout(room):
    width = min(room.capacity, 8 + room.id % 3 if room.capacity < 80 else 13 + room.id % 5)
    width = max(width, (room.capacity + 199) // 200)
    lines = []
    for offset in range(0, room.capacity, width):
        count = min(width, room.capacity - offset)
        blocks = 1 if count < 7 else 2 if count < 15 else 3
        base, extra = divmod(count, blocks)
        seats = [f"{seat + 1}{'*' if room.capacity >= 30 and (offset + seat + room.id) % 67 == 0 else ''}"
                 for seat in range(count)]
        row = []
        for index in range(blocks):
            size = base + (index < extra)
            row.append(" ".join(seats[:size]))
            seats = seats[size:]
        lines.append(f"R{len(lines) + 1}: " + " | ".join(row))
    return ClassroomSeating(resource_id=room.id, rows=parse_rows("\n".join(lines)), empty_seats=1)


def seed(database, include_dated):
    counts = Counter()
    capacities = []
    skipped = []
    with database.transaction() as session:
        state = state_row(session, True)
        service = RoomRequestService(database, None)
        for room, existing in session.execute(select(Resource, ClassroomSeating).outerjoin(
                ClassroomSeating, Resource.id == ClassroomSeating.resource_id)
                .where(Resource.type == "Classroom").order_by(Resource.id)):
            if existing is not None:
                counts["preserved"] += 1
                capacity = exam_capacity(room.capacity, existing)
            elif room.available and 0 < room.capacity <= 3000:
                layout = synthetic_layout(room)
                capacity = exam_capacity(room.capacity, layout)
                try:
                    service._protect_exam_seating(session, room.id, capacity, include_dated=include_dated)
                except RoomRequestError:
                    skipped.append((room.id, room.name))
                    counts["protected_booking"] += 1
                    continue
                session.add(layout)
                counts["inserted"] += 1
            else:
                counts["ineligible"] += 1
                continue
            if capacity and room.available:
                capacities.append(capacity)
            elif not capacity:
                counts["invalid_layout"] += 1
        if counts["inserted"]:
            state.input_revision += 1
    return dict(counts), capacities, skipped


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path)
    parser.add_argument("postgres_bin", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    directory = args.profile.resolve()
    settings_path, settings = profile_settings(directory)
    url = connection_url(settings)
    database = Database(url, lock_timeout=30)
    with existing_postgres(directory, args.postgres_bin.resolve()):
        revisions = inspect_database(database, settings_path, settings)
        print(f"Verified ras_itu_demo on port 55546, revision {', '.join(sorted(revisions))}.", flush=True)
        if not args.apply:
            return
        if revisions not in ({"0051y"}, {"0051z"}, {"0052a"}, {"0052b"}, {"0052c"}):
            raise ValueError("The İTÜ database revision is outside the supported seating seed range.")
        report = ROOT / "build" / "itu-seating-backups"
        saved = backup(report, args.postgres_bin.resolve(), settings)
        print(f"Verified backup: {saved}", flush=True)
        if revisions == {"0051y"}:
            config = Config(str(ROOT / "alembic.ini"))
            config.set_main_option("script_location", str(ROOT / "migrations"))
            os.environ["DATABASE_URL"] = url
            command.upgrade(config, "0051z")
        revisions = inspect_database(database, settings_path, settings)
        counts, capacities, skipped = seed(database, revisions != {"0051z"})
        print(f"Revision {', '.join(sorted(revisions))}; layout counts {counts}.")
        print(f"Eligible rooms {len(capacities)}; total exam seats {sum(capacities)}; "
              f"capacity range {min(capacities, default=0)}–{max(capacities, default=0)}.")
        for room_id, name in skipped:
            print(f"Skipped room {room_id} ({name}): existing examination exceeds synthetic capacity.")


if __name__ == "__main__":
    main()
