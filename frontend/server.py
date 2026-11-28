"""Dependency-free development server for the standalone frontend.

Run from the repository root:
    FRONTEND_PORT=3000 python3 frontend/server.py
"""

from __future__ import annotations

import os
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


FRONTEND_DIR = Path(__file__).resolve().parent


class FrontendHandler(SimpleHTTPRequestHandler):
    """Serve frontend files and map the browser route /portfolio to its page."""

    def translate_path(self, path: str) -> str:
        path = path.split("?", 1)[0].split("#", 1)[0]
        path = "/portfolio.html" if path == "/portfolio" else path
        requested_file = (FRONTEND_DIR / path.lstrip("/")).resolve()
        if FRONTEND_DIR not in requested_file.parents and requested_file != FRONTEND_DIR:
            return str(FRONTEND_DIR / "__not_found__")
        return str(requested_file)


def main() -> None:
    host = os.getenv("FRONTEND_HOST", "127.0.0.1")
    port = int(os.getenv("FRONTEND_PORT", "3000"))
    server = ThreadingHTTPServer((host, port), FrontendHandler)
    print(f"Frontend available at http://{host}:{port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
