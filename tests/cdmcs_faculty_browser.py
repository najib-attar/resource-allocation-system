"""Run the browser and actual faculty launcher under one loopback network context."""

import argparse
from pathlib import Path
import subprocess
import sys
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.run_cdmcs_faculty import faculty_server, profile_path


def main(args):
    directory = profile_path(args.profile)
    with faculty_server(args, directory) as server:
        web = Thread(target=server.serve_forever)
        web.start()
        try:
            script = "cdmcs_p4_browser.cjs" if args.p4_evidence else "cdmcs_faculty_browser.cjs"
            evidence = [str(args.p4_evidence.resolve())] if args.p4_evidence else []
            subprocess.run(["node", str(ROOT / "tests" / script),
                            f"http://127.0.0.1:{server.server_port}", str(directory), args.search_date, *evidence],
                           cwd=ROOT, check=True, timeout=120)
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
    parser.add_argument("--p4-evidence", type=Path)
    parser.set_defaults(enable_cdmcs=True, port=0)
    main(parser.parse_args())
