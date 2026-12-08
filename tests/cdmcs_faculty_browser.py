"""Run the browser and actual faculty launcher under one loopback network context."""

import argparse
from datetime import date
from pathlib import Path
import subprocess
import sys
from threading import Thread

from sqlalchemy import select

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.run_cdmcs_faculty import faculty_server, profile_path
from web.cdmcs_runtime import RUNTIME_EXTENSION
from web.persistence.models import (GroupMeeting, GroupMeetingCommitment, GroupMeetingConsent, GroupMeetingReschedule,
    GroupMeetingRescheduleDecision, RoomReservation, StudentRoomRequest)


def verify_evaluation_records(database, day, replacement_date):
    with database.transaction(read_only=True) as session:
        def meeting(purpose):
            return session.scalars(select(GroupMeeting).where(GroupMeeting.purpose == purpose)).one()

        original = meeting(f"P5 browser flexible meeting {day}")
        refused = meeting(f"P5 browser refused move {day}")
        accepted = meeting(f"P5 browser consented move {day}")
        assert original.status == accepted.status == "Confirmed" and refused.status == "Declined"
        assert original.revision == 2 and accepted.move_target_id == refused.move_target_id == original.id
        for row in (original, accepted):
            assert {commitment.start_at for commitment in session.scalars(select(GroupMeetingCommitment)
                .where(GroupMeetingCommitment.meeting_id == row.id))} == {row.start_at}
        assert not session.scalar(select(GroupMeetingCommitment.user_id)
                                  .where(GroupMeetingCommitment.meeting_id == refused.id).limit(1))
        assert list(session.scalars(select(GroupMeetingConsent.decision)
                    .where(GroupMeetingConsent.meeting_id == accepted.id))) == ["Approved", "Approved"]

        physical = meeting("P3 fictional integration physical")
        proposal = session.scalars(select(GroupMeetingReschedule).where(
            GroupMeetingReschedule.meeting_id == physical.id, GroupMeetingReschedule.status == "Applied")
            .order_by(GroupMeetingReschedule.source_revision.desc()).limit(1)).one()
        assert proposal.start_at.date() == date.fromisoformat(replacement_date)
        assert physical.revision == proposal.source_revision + 1
        assert physical.room_request_id == proposal.room_request_id
        assert session.get(StudentRoomRequest, proposal.original_room_request_id).status == "Cancelled"
        active = set(session.scalars(select(RoomReservation.request_id).where(
            RoomReservation.request_id.in_([proposal.original_room_request_id, proposal.room_request_id]))))
        assert active == {proposal.room_request_id}
        assert list(session.scalars(select(GroupMeetingRescheduleDecision.decision)
                    .where(GroupMeetingRescheduleDecision.proposal_id == proposal.id))) == ["Approved", "Approved"]
    print("Browser database outcomes passed for declined move, unanimous move, room replacement and old reservation release.")


def main(args):
    directory = profile_path(args.profile)
    if args.p5_evidence and (not args.profile.startswith("p5-") or not args.replacement_date):
        raise ValueError("P5 needs a separately owned p5 profile and a replacement date.")
    with faculty_server(args, directory) as server:
        web = Thread(target=server.serve_forever)
        web.start()
        try:
            output = args.p5_evidence or args.p4_evidence
            script = "cdmcs_p4_browser.cjs" if output else "cdmcs_faculty_browser.cjs"
            evidence = [str(output.resolve())] if output else []
            if args.a1_evidence:
                if not args.profile.startswith("a1-"):
                    raise ValueError("Use a separate A1 faculty profile for A1 screenshots.")
                evidence.append(str(args.a1_evidence.resolve()))
            if args.a2_evidence:
                if not args.profile.startswith("a2-"):
                    raise ValueError("Use a separate A2 faculty profile for A2 screenshots.")
                script = "a2_room_catalog_browser.cjs"
                evidence.append(str(args.a2_evidence.resolve()))
            if args.p5_evidence:
                evidence.extend((args.replacement_date, args.channel))
            subprocess.run(["node", str(ROOT / "tests" / script),
                            f"http://127.0.0.1:{server.server_port}", str(directory), args.search_date, *evidence],
                           cwd=ROOT, check=True, timeout=240 if args.p5_evidence else 120)
            if args.p5_evidence:
                runtime = server.app.extensions[RUNTIME_EXTENSION]
                verify_evaluation_records(runtime.database, args.search_date, args.replacement_date)
        finally:
            server.shutdown()
            web.join(10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--postgres-bin", type=Path, required=True)
    parser.add_argument("--engine", type=Path, required=True)
    parser.add_argument("--engine-sha256", required=True)
    parser.add_argument("--backend", type=Path, required=True)
    parser.add_argument("--search-date", required=True)
    evidence = parser.add_mutually_exclusive_group()
    evidence.add_argument("--p4-evidence", type=Path)
    evidence.add_argument("--p5-evidence", type=Path)
    evidence.add_argument("--a1-evidence", type=Path)
    evidence.add_argument("--a2-evidence", type=Path)
    parser.add_argument("--replacement-date")
    parser.add_argument("--channel", choices=("msedge", "chrome"), default="msedge")
    parser.set_defaults(enable_cdmcs=True, port=0)
    main(parser.parse_args())
