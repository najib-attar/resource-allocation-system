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
            subprocess.run(["node", str(ROOT / "tests/cdmcs_faculty_browser.cjs"),
                            f"http://127.0.0.1:{server.server_port}", str(directory), args.search_date],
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
    parser.set_defaults(enable_cdmcs=True, port=0)
    main(parser.parse_args())
