"""Serve the disposable HTTPS account and the local Google Play ASTC mirror."""

import argparse
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from pwm.cdn.server import ResourceHandler, ResourceServer


class Timeline(ResourceHandler):
    """Record the ordering of CDN requests and HTTPS responses."""

    def handle_one_request(self):
        """Timestamp receipt before processing or sending content."""
        self.received = time.time_ns()
        super().handle_one_request()

    def log_request(self, code="-", size="-"):
        """Report only the timestamp, file name and status."""
        print(
            "CDN",
            self.received,
            self.path.partition("?")[0].split("/")[-1],
            int(code),
            flush=True,
        )


def world_files(template, folder):
    """Expose one first-party world and an empty auxiliary list in the local mirror."""
    if template is None:
        return []
    source = template.read_text(encoding="utf-8")
    if source.count("10.0.2.2\t3345") != 2:
        raise ValueError("Expected the two local world endpoints")
    worlds = folder / "Android_ZS.txt"
    worlds.write_text(
        source.replace("10.0.2.2\t3345", "127.0.0.1\t19546"), encoding="utf-8"
    )
    extra = folder / "NewServerList_ZS.txt"
    extra.write_bytes(b"")
    return [
        (f"/pwm-res-v01/1799/conf/serverlist/{file.name}", file)
        for file in (worlds, extra)
    ]


if __name__ == "__main__":
    from serve import run

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", required=True, type=Path)
    parser.add_argument("--astc", required=True, type=Path)
    parser.add_argument(
        "--worlds", type=Path, help="Local world list template for Global 252"
    )
    args = parser.parse_args()
    prefix = "/pwm-res-v01/1799/res_zs/res/Android/ASTC"
    if not (args.astc / "UpdateResPackage/ResVersion.txt").is_file():
        parser.error("Choose the Google Play ASTC root")
    with (
        TemporaryDirectory() as work,
        ResourceServer(
            ("127.0.0.1", 19547),
            "127.0.0.1",
            [(prefix, args.astc)],
            world_files(args.worlds, Path(work)),
        ) as cdn,
    ):
        cdn.RequestHandlerClass = Timeline
        Thread(target=cdn.serve_forever, daemon=True).start()
        try:
            run(args.folder, "totp", roster=True)
        finally:
            cdn.shutdown()
