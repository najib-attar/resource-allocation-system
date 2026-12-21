"""Run an authorized account, academic classification, or secondary role operation."""

import argparse
from getpass import getpass
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy.exc import SQLAlchemyError
from web.account_service import AccountService
from web.persistence.database import Database, DatabaseConfigurationError
from web.persistence.models import ACADEMIC_LEVELS
from web.persistence.repository import PersistenceError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user-id", type=int, required=True)
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument("--username")
    operation.add_argument("--academic-level", choices=ACADEMIC_LEVELS)
    operation.add_argument("--clear-academic-level", action="store_true")
    operation.add_argument("--grant-secondary-role", choices=("Student", "TeachingAssistant"))
    operation.add_argument("--revoke-secondary-role", choices=("Student", "TeachingAssistant"))
    parser.add_argument("--administrator", action="store_true", help="Explicitly grant technical dashboard administration.")
    parser.add_argument("--reset-password", action="store_true", help="Explicitly replace an existing account and revoke sessions.")
    args = parser.parse_args()
    if args.username is None and (args.administrator or args.reset_password):
        parser.error("Account options require --username.")
    if args.username is not None:
        password = getpass("Password (12-256 characters): ")
        if password != getpass("Confirm password: "):
            print("Passwords differ.", file=sys.stderr)
            return 1
    database = None
    try:
        database = Database()
        service = AccountService(database)
        if args.grant_secondary_role or args.revoke_secondary_role:
            service.set_secondary_academic_role(args.user_id, args.grant_secondary_role or args.revoke_secondary_role,
                                                granted=args.grant_secondary_role is not None)
            print("Secondary academic role updated for the selected university identity.")
        elif args.username is None:
            service.set_academic_level(args.user_id, args.academic_level)
            print("Academic classification updated for the selected university identity.")
        else:
            service.provision(args.user_id, args.username, password,
                              administrator=args.administrator, reset=args.reset_password)
            print("Account provisioned for the selected university identity.")
        return 0
    except (PersistenceError, DatabaseConfigurationError) as error:
        print(str(error), file=sys.stderr)
        return 1
    except SQLAlchemyError:
        print("Identity operation failed; inspect database connectivity, migration and unique usernames.", file=sys.stderr)
        return 1
    finally:
        if database is not None:
            database.dispose()


if __name__ == "__main__":
    sys.exit(main())
