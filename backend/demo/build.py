"""Build the static demo: the shipped client + the shipped engine, for GitHub Pages.

The demo serves the real PWA (``shopping_agent/static``) unchanged. The only additions are a
bundle of the Python package and ``boot.js``, which starts Pyodide, unpacks that bundle and
answers the app's ``/api/v1`` calls through ``shopping_agent.api.bridge`` — the same dispatch
table the server uses. Nothing about the product is re-implemented in JavaScript.

    python demo/build.py            # → demo/dist/
    python demo/build.py --serve    # build, then serve dist/ on 8130 for a browser check
"""

from __future__ import annotations

import argparse
import functools
import http.server
import re
import shutil
import socketserver
import sys
import zipfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
PACKAGE = BACKEND / "shopping_agent"
STATIC = PACKAGE / "static"
WEB = Path(__file__).resolve().parent / "web"
DIST = Path(__file__).resolve().parent / "dist"

SKIP_DIRS = {"__pycache__", "dist", ".pytest_cache", "static", ".vite"}


def zip_engine(target: Path) -> int:
    """Everything the engine imports at run time, plus the data files it reads."""
    written = 0
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as bundle:
        for path in sorted(PACKAGE.rglob("*")):
            if not path.is_file():
                continue
            parts = set(path.relative_to(PACKAGE).parts)
            if parts & SKIP_DIRS or path.suffix in {".pyc", ".png", ".webmanifest"}:
                continue
            relative = path.relative_to(BACKEND)
            bundle.write(path, str(relative))
            written += 1
    return written


MODULE_SCRIPT = re.compile(r'<script type="module"[^>]*src="[^"]+"[^>]*></script>')


def rewrite_shell(source: str) -> str:
    """Point the shipped shell at the demo's own boot script, ahead of the app bundle.

    The client is built by Vite, so the entry script carries a content hash and the tag is
    found rather than matched literally. The boot note and the pyodide loader go immediately
    before that tag, which is where the vanilla shell used to load /app.js.
    """
    match = MODULE_SCRIPT.search(source)
    if match is None:
        raise SystemExit("the shipped index.html no longer loads a module entry — update demo/build.py")
    boot = (
        '<p id="boot-note" class="boot-note" role="status">Starting the shopping engine in this browser…</p>\n'
        '    <p class="boot-note small" id="boot-detail">'
        "The demo runs the same Python engine as the product, compiled to WebAssembly in your tab. "
        "The first load takes a few seconds; everything you type stays in this browser.</p>\n"
        '    <script src="https://cdn.jsdelivr.net/pyodide/v0.28.0/full/pyodide.js"></script>\n'
        '    <script src="/boot.js"></script>\n    '
    )
    return source[: match.start()] + boot + source[match.start() :]


def build() -> Path:
    if DIST.exists():
        shutil.rmtree(DIST)
    (DIST / "icons").mkdir(parents=True)

    shell = (STATIC / "index.html").read_text(encoding="utf-8")
    for path in sorted(STATIC.rglob("*")):
        if not path.is_file() or ".vite" in path.parts:
            continue
        target = DIST / path.relative_to(STATIC)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    # The rewritten shell is written *after* the copy, never before: the loop above copies
    # ``static/index.html`` too, and writing first let it overwrite the Pyodide loader and
    # ``/boot.js`` — the published demo then had no boot script and answered 501 to every
    # action. Order is the contract; ``tests/test_demo_page.py`` proves it against a browser.
    (DIST / "index.html").write_text(rewrite_shell(shell), encoding="utf-8")
    shutil.copyfile(WEB / "boot.js", DIST / "boot.js")

    count = zip_engine(DIST / "py.zip")
    (DIST / ".nojekyll").write_text("", encoding="utf-8")
    print(f"built {DIST} — {count} engine files, {len(list(DIST.rglob('*')))} entries")
    return DIST


def serve(port: int) -> None:
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(DIST))
    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer(("127.0.0.1", port), handler) as httpd:
        print(f"serving {DIST} on http://127.0.0.1:{port}/")
        httpd.serve_forever()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Build the static demo bundle.")
    parser.add_argument("--serve", action="store_true", help="serve the result on 127.0.0.1:8130")
    parser.add_argument("--port", type=int, default=8130)
    args = parser.parse_args(argv)
    build()
    if args.serve:
        serve(args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
