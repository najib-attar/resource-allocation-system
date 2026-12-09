"""Run the browser and actual faculty launcher under one loopback network context."""

import argparse
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import subprocess
import sys
from threading import Thread
from unittest import mock
import uuid

from sqlalchemy import select

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.run_cdmcs_faculty import faculty_server, profile_path
from web.cdmcs_faculty_profile import profile_manifest
from web.cdmcs_runtime import RUNTIME_EXTENSION
from web.engine_gateway import EngineGateway
from web.equipment_service import EquipmentService
from web.persistence.models import (BorrowRequest, GroupMeeting, GroupMeetingCommitment, GroupMeetingConsent,
    GroupMeetingReschedule, GroupMeetingRescheduleDecision, LoginAccount, OrganizationUnit, RoomReservation,
    StudentRoomRequest, WaitingListEntry, WaitingOffer)
from web.waiting_list_service import POLICY_VERSION, WaitingListService


def prepare_waiting_offer(runtime, directory, purpose='A3 fictional equipment offer'):
    database = runtime.database
    with database.transaction(read_only=True) as session:
        administrator = session.scalar(select(LoginAccount.user_id).where(LoginAccount.administrator.is_(True),
            LoginAccount.enabled.is_(True)).order_by(LoginAccount.user_id))
        faculty = session.scalar(select(OrganizationUnit.id).where(OrganizationUnit.unit_type == 'Faculty')
                                 .order_by(OrganizationUnit.id))
    manifest, _ = profile_manifest(directory)
    borrower, blocker = [row[0] for row in manifest['roster'] if row[2] == 'Student' and row[5]][:2]
    gateway = EngineGateway(ROOT)
    equipment = EquipmentService(database, gateway)
    waiting = WaitingListService(database, gateway)
    equipment.assign_custodian(administrator, faculty, administrator)
    waiting.configure_notice(administrator, 60)
    category = 'Fictional toolkit ' + uuid.uuid4().hex[:6]
    kind = equipment.create_type(administrator, faculty, category, 'Fictional electronics kit', '', {}, 14,
                                 'Collect at the faculty equipment desk.')
    equipment.add_unit(administrator, kind, category)
    start = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(days=2)
    due = start + timedelta(days=1)
    items = [{'typeId': kind, 'quantity': 1}]
    blocking = equipment.submit(blocker, faculty, items, start, due, 'Fictional availability fixture', '', uuid.uuid4().hex)
    equipment.decide(administrator, blocking, True)
    entry = waiting.join_equipment(borrower, faculty, items, start, due, purpose, '',
                                   POLICY_VERSION, True, uuid.uuid4().hex)
    waiting.review(entry, administrator, True)
    equipment.cancel(blocker, blocking)
    assert waiting.detail(entry, borrower)['status'] == 'Offered'
    return str(entry)


def prepare_student_portal(runtime, directory):
    database = runtime.database
    manifest, _ = profile_manifest(directory)
    owner = next(row[0] for row in manifest['roster'] if row[2] == 'Student' and row[5])
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    with database.transaction(read_only=True) as session:
        offer = session.scalar(select(WaitingOffer.entry_id).join(WaitingListEntry).join(
            BorrowRequest, WaitingListEntry.borrow_request_id == BorrowRequest.id).where(
            WaitingListEntry.owner_id == owner, WaitingOffer.status == 'Open', WaitingOffer.deadline > now,
            BorrowRequest.purpose == 'Electronics kit waiting-list offer').order_by(WaitingOffer.entry_id.desc()))
        existing = session.scalar(select(BorrowRequest.id).where(BorrowRequest.borrower_id == owner,
            BorrowRequest.purpose == 'Field recording project', BorrowRequest.status == 'Partially Returned')
            .order_by(BorrowRequest.id.desc()))
        if offer and existing:
            return str(offer), str(existing)
        admin = session.scalar(select(LoginAccount.user_id).where(LoginAccount.administrator.is_(True),
            LoginAccount.enabled.is_(True)).order_by(LoginAccount.user_id))
        faculty = session.scalar(select(OrganizationUnit.id).where(OrganizationUnit.unit_type == 'Faculty')
                                 .order_by(OrganizationUnit.id))
    equipment = EquipmentService(database, EngineGateway(ROOT))
    offer = prepare_waiting_offer(runtime, directory, 'Electronics kit waiting-list offer')
    label = 'A4 fictional recorder ' + uuid.uuid4().hex[:6]
    kind = equipment.create_type(admin, faculty, label, 'Fictional field recorder', '', {}, 7, 'Faculty desk')
    first, _ = [equipment.add_unit(admin, kind, f'{label}-{n}') for n in range(2)]
    start, due = now - timedelta(days=1), now - timedelta(hours=1)
    with mock.patch('web.equipment_service.datetime', wraps=datetime) as clock:
        clock.now.return_value = start - timedelta(hours=1)
        loan = equipment.submit(owner, faculty, [{'typeId': kind, 'quantity': 2}], start, due,
            'Field recording project', '', uuid.uuid4().hex)
        equipment.decide(admin, loan, True)
        clock.now.return_value = start + timedelta(minutes=15)
        equipment.handover(admin, loan, 'Both units inspected')
        clock.now.return_value = now - timedelta(hours=2)
        equipment.return_units(admin, loan, [first], 'usable', 'First recorder returned')
    return offer, str(loan)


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
            if args.a3_evidence:
                if not args.profile.startswith("a3-"):
                    raise ValueError("Use a separate A3 faculty profile for waiting-list screenshots.")
                script = "a3_waiting_offer_browser.cjs"
                runtime = server.app.extensions[RUNTIME_EXTENSION]
                evidence.extend((str(args.a3_evidence.resolve()), prepare_waiting_offer(runtime, directory)))
            if args.a4_evidence:
                if not args.profile.startswith("a4-"):
                    raise ValueError("Use a separate A4 faculty profile for student portal screenshots.")
                script = "a4_student_portal_browser.cjs"
                runtime = server.app.extensions[RUNTIME_EXTENSION]
                evidence.extend((str(args.a4_evidence.resolve()), *prepare_student_portal(runtime, directory)))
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
    evidence.add_argument("--a3-evidence", type=Path)
    evidence.add_argument("--a4-evidence", type=Path)
    parser.add_argument("--replacement-date")
    parser.add_argument("--channel", choices=("msedge", "chrome"), default="msedge")
    parser.set_defaults(enable_cdmcs=True, port=0)
    main(parser.parse_args())
