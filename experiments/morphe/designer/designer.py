# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Launch the standalone PW Mobile form designer on loopback."""

import argparse
import functools
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent


class DesignerHandler(SimpleHTTPRequestHandler):
    """Serve the editor and its bundled resources only."""

    def send_head(self):
        path = Path(self.translate_path(self.path)).resolve()
        if path != ROOT and not (
            path.is_file()
            and (
                path.parent == ROOT / "assets"
                or (path.parent == ROOT and path.suffix in {".js", ".css", ".html"})
            )
        ):
            self.send_error(404)
            return
        return super().send_head()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    if not (ROOT / "assets/catalog.js").is_file():
        parser.error("Missing assets/catalog.js. Restore the designer/assets folder.")
    handler = functools.partial(DesignerHandler, directory=str(ROOT))
    with ThreadingHTTPServer(("127.0.0.1", args.port), handler) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"PW Mobile Designer   {url}   Ctrl+C to stop", flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
