"""Serve the disposable HTTPS account and the local Google Play ASTC mirror."""

import argparse
import time
from pathlib import Path
from threading import Thread

from pwm.cdn.server import ResourceHandler, ResourceServer
from serve import run


class Timeline(ResourceHandler):
    """Record the ordering of CDN requests and HTTPS responses."""

    def handle_one_request(self):
        """Timestamp receipt before processing or sending content."""
        self.received = time.time_ns()
        super().handle_one_request()

    def log_request(self, code="-", size="-"):
        """Report only the timestamp, file name and status."""
        print("CDN", self.received, self.path.partition("?")[0].split("/")[-1], int(code), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", required=True, type=Path)
    parser.add_argument("--astc", required=True, type=Path)
    args = parser.parse_args()
    prefix = "/pwm-res-v01/1799/res_zs/res/Android/ASTC"
    if not (args.astc / "UpdateResPackage/ResVersion.txt").is_file():
        parser.error("Choose the Google Play ASTC root")
    with ResourceServer(("127.0.0.1", 19547), "127.0.0.1", [(prefix, args.astc)]) as cdn:
        cdn.RequestHandlerClass = Timeline
        Thread(target=cdn.serve_forever, daemon=True).start()
        try:
            run(args.folder, "totp", roster=True)
        finally:
            cdn.shutdown()
