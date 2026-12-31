#!/usr/bin/env python3
"""
The transcription workbench's local server.

    python3 tools/corpus_server.py        # http://localhost:8793/

Serves workbench/ and a small JSON API over corpus/. Like the glyph
designer, this is a LOCAL tool and is not deployed: the site is static
and has no server, while this one writes files, which is the whole point.
It binds to 127.0.0.1 and is not hardened — don't expose it.

WHAT THE WORKFLOW IS. You supply a reference image and read the Avatarian
off it yourself. The image is **provenance, not input**: nothing here
looks at its pixels. It is stored so the entry can be re-checked in a
year, which is the single thing every current corpus entry is missing.

So the loop is: file the image as a source, transcribe what you can read
into a spelling, let the fuzzy reverse-decode suggest what English word
that is, confirm it, save.

API
---
    GET  /api/corpus         sources + entries + conventions + validation
    POST /api/corpus         save the lot (validates; writes nothing if bad)
    POST /api/conventions    save the unsourced conventions (same contract)
    POST /api/image          store a reference image against a source
    POST /api/fetch_image    fetch one Instagram carousel slide by URL (no login)
    POST /api/push           git commit + push the corpus files
    GET  /images/<file>      a stored reference image

    GET  /site/...           the main site's own files, read-only

Saving goes through tools/build_corpus.py's `save()`, which is the same
function the command line uses — so there is no way to write an entry
through the UI that `python3 tools/build_corpus.py` would then reject.

/site/ is why the workbench can show real Avatarian: it serves the
deployed site's render.js, blocks.css and the rest straight off disk, so
the preview beside your transcription is drawn by the product's own code.
It also serves the 1.6 MB pronunciation dictionary, which the workbench
loads and the wiki renderer deliberately does not — reverse-decode needs
the whole dictionary to search, and this is a tool on your own laptop.
"""

import base64
import json
import pathlib
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import build_corpus                                     # noqa: E402
import instagram                                        # noqa: E402
from localserver import LocalHandler, serve              # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
WEB = ROOT / "workbench"
SITE = ROOT / "site"
IMAGES = ROOT / "corpus" / "sources"

PORT = 8793

# The files under site/ the workbench may read. An allow-list rather than
# a path check, same as the designer: this server exists to write to
# corpus/, and the less of the tree it hands out the better.
SITE_FILES = {
    "js/manifest.js", "js/corpus.js", "js/lexicon.js", "js/g2p.js",
    "js/sounds.js", "js/render.js", "js/recognise.js", "js/draw.js",
    "js/reverse.js", "js/transcribe.js", "css/blocks.css",
    "js/rect.js", "css/rect.css",
}
IMAGE_TYPES = {
    "image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp",
    "image/gif": ".gif",
}
MIME_OF = {ext: mime for mime, ext in IMAGE_TYPES.items()}
FILE_OK = re.compile(r"^[A-Za-z0-9._-]+$")
DATA_URL = re.compile(r"^data:([\w/+.-]+);base64,(.*)$", re.S)

# A reference photo can be big, but nothing legitimate here is enormous,
# and an accidental 200 MB paste should fail fast rather than eat memory.
MAX_IMAGE = 24 * 1024 * 1024
# An image arrives as a base64 data: URL inside JSON, which is a third
# larger than the image itself — so the body cap has to be, too, or the
# real limit is 18 MB while the message says 24.
MAX_BODY = MAX_IMAGE * 4 // 3 + 64 * 1024


def safe_stem(name):
    """
    A filename from user text: keep it recognisable, keep it a name.

    The extension is dropped because the caller appends one derived from
    the actual image type — trusting the name instead would write
    `photo.png.png` for a dropped file, and `photo.png` for a JPEG that
    somebody had misnamed.
    """
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", (name or "").strip()).strip("-.")
    stem = re.sub(r"\.(png|jpe?g|webp|gif|heic|tiff?)$", "", stem, flags=re.I)
    return (stem or "source")[:60]


def store_image_bytes(stem, suffix, raw):
    """Store an image under its source name without duplicating a re-drop.

    Re-uploading the exact same image for a source should keep pointing at
    the existing file. Different image content still gets a fresh numbered
    name: `stem.png`, then `stem-2.png`, so re-uploading never overwrites 
    the image an existing entry cites."""
    IMAGES.mkdir(parents=True, exist_ok=True)
    pattern = re.compile(rf"^{re.escape(stem)}(?:-(\d+))?{re.escape(suffix)}$")
    matches = []
    for path in IMAGES.iterdir():
        if path.is_file() and pattern.match(path.name):
            matches.append(path)
    # Prefer the original name, then the lowest numbered variant. This is
    # deterministic even when old duplicate files are already present.
    def order(path):
        match = pattern.match(path.name)
        return int(match.group(1) or 1) if match else 0
    for path in sorted(matches, key=order):
        try:
            if path.read_bytes() == raw:
                return path
        except OSError:
            continue

    n = 1
    while True:
        filename = f"{stem}{suffix}" if n == 1 else f"{stem}-{n}{suffix}"
        path = IMAGES / filename
        if not path.exists():
            path.write_bytes(raw)
            return path
        n += 1


class Handler(LocalHandler):
    WEB = WEB
    SITE = SITE
    SITE_FILES = SITE_FILES
    MAX_BODY = MAX_BODY

    # --- routes -----------------------------------------------------------

    def do_GET(self):
        path = self.route()
        if path == "/api/corpus":
            return self.get_corpus()
        if path.startswith("/site/"):
            return self.send_site(path[len("/site/"):])
        if path.startswith("/images/"):
            return self.send_image(path[len("/images/"):])
        return super().do_GET()

    def get_corpus(self):
        data = build_corpus.load() if build_corpus.SRC.exists() else {}
        problems, records = build_corpus.check(data)
        # Conventions ride along on the same load — they live in a separate
        # file but are edited in the same workbench, and shipping them here
        # saves the UI a second request.
        conv_data = build_corpus.load_conventions()
        conv_problems, _ = build_corpus.check_conventions(conv_data)
        return self.send_json({
            "sources": data.get("sources") or {},
            "entries": data.get("entries") or [],
            "conventions": conv_data.get("conventions") or [],
            "problems": problems,
            "conventionProblems": conv_problems,
            "count": len(records),
        })

    def send_image(self, name):
        if not FILE_OK.match(name):
            return self.send_error(404)
        path = IMAGES / name
        self.send_file(path, MIME_OF.get(path.suffix, "application/octet-stream"))

    def do_POST(self):
        path = self.route()
        try:
            if path == "/api/corpus":
                return self.save_corpus()
            if path == "/api/conventions":
                return self.save_conventions()
            if path == "/api/image":
                return self.store_image()
            if path == "/api/fetch_image":
                return self.fetch_image()
            if path == "/api/push":
                return self.push_corpus()
        except Exception as e:                       # noqa: BLE001
            return self.send_json({"error": f"{type(e).__name__}: {e}"}, 400)
        return self.send_error(404)

    def push_corpus(self):
        """
        Commit the corpus files and push them. The UI saves first (which
        regenerates corpus.js and syncs images), so this just stages what
        corpus work touches, commits and pushes — the chore that used to be
        a terminal round-trip after every transcription session.

        Nothing here invents a commit for the user: it is their data, their
        repo, their git identity, so no Co-Authored-By trailer is added.
        """
        body = self.read_json() or {}
        msg = (body.get("message") or "").strip() or "corpus: update from the workbench"

        def git(*args):
            return subprocess.run(["git", *args], cwd=str(ROOT),
                                  capture_output=True, text=True)

        # Only the paths corpus work changes — never the whole tree, so an
        # unrelated edit elsewhere is never swept into a corpus commit.
        git("add", "corpus/attested.json", "corpus/conventions.json",
            "site/js/corpus.js", "site/sources")
        staged = git("diff", "--cached", "--name-only").stdout.strip()
        if not staged:
            return self.send_json(
                {"pushed": False, "message": "Nothing to push — no corpus changes."})

        commit = git("commit", "-m", msg)
        if commit.returncode != 0:
            return self.send_json(
                {"error": "commit failed: " + (commit.stderr or commit.stdout).strip()}, 400)

        push = git("push")
        if push.returncode != 0:
            return self.send_json(
                {"error": "push failed: " + (push.stderr or push.stdout).strip()}, 400)

        return self.send_json({
            "pushed": True,
            "message": msg,
            "files": staged.split("\n"),
            "output": (push.stderr or push.stdout).strip(),
        })

    def save_corpus(self):
        """
        Validate and write. `save()` writes nothing at all if anything is
        wrong, so a rejected save leaves the file exactly as it was — the
        UI can show the problems and let you fix them without having half
        the edit already on disk.
        """
        body = self.read_json() or {}
        problems, records = build_corpus.save({
            "sources": body.get("sources") or {},
            "entries": body.get("entries") or [],
        })
        return self.send_json({
            "saved": not problems,
            "problems": problems,
            "count": len(records or {}),
        })

    def save_conventions(self):
        """
        Validate and write the unsourced conventions.

        Same all-or-nothing contract as the corpus save: a rejected
        convention leaves both the conventions file and the generated JS
        exactly as they were. `save_conventions` regenerates corpus.js
        from the attested corpus plus these, so one save keeps the shipped
        file whole.
        """
        body = self.read_json() or {}
        problems, compiled = build_corpus.save_conventions(
            body.get("conventions") or [])
        return self.send_json({
            "saved": not problems,
            "problems": problems,
            "count": len(compiled or {}),
        })

    def store_image(self):
        """
        Store a reference image against a source.

        The image is never read by anything here. It is kept so that
        "where did this spelling come from" has an answer that survives
        the session — which is the one thing every entry written before
        this tool existed is missing.
        """
        body = self.read_json() or {}
        match = DATA_URL.match(body.get("data") or "")
        if not match:
            return self.send_json({"error": "expected a data: URL"}, 400)
        mime, encoded = match.group(1), match.group(2)
        if mime not in IMAGE_TYPES:
            return self.send_json(
                {"error": f"{mime} is not an image type this stores "
                          f"({', '.join(sorted(IMAGE_TYPES))})"}, 400)
        raw = base64.b64decode(encoded, validate=False)
        if len(raw) > MAX_IMAGE:
            return self.send_json({"error": "image is over 24 MB"}, 400)

        path = store_image_bytes(
            safe_stem(body.get("name")), IMAGE_TYPES[mime], raw)
        return self.send_json({"file": path.name, "bytes": len(raw)})

    def fetch_image(self):
        """
        File one Instagram carousel slide, no login, from its post URL.

        The login wall on a post is a dismissible overlay — every slide's
        image URL is already in the page HTML — so this reads that public
        data and files the slide exactly as a dropped image would be
        (same result shape). The Instagram quirks all live in
        tools/instagram.py; keep them there.
        """
        body = self.read_json() or {}
        url = (body.get("url") or "").strip()
        if not url:
            return self.send_json({"error": "give an Instagram post URL"}, 400)
        raw_index = body.get("index")
        index = int(raw_index) if str(raw_index).isdigit() else None
        try:
            raw, ext, meta = instagram.fetch_slide(url, index)
        except instagram.InstagramError as e:
            return self.send_json({"error": str(e)}, 400)

        stem = safe_stem(body.get("name") or meta.get("shortcode") or "source")
        path = store_image_bytes(stem, ext, raw)
        return self.send_json({
            "file": path.name, "bytes": len(raw),
            "slide": meta.get("index"), "slides": meta.get("count"),
        })


def main():
    IMAGES.mkdir(parents=True, exist_ok=True)
    data = build_corpus.load() if build_corpus.SRC.exists() else {}
    problems, records = build_corpus.check(data)
    print(f"Transcription workbench on http://localhost:{PORT}/")
    print(f"Corpus: {len(records)} entries, "
          f"{len(data.get('sources') or {})} sources, "
          f"{len(list(IMAGES.glob('*')))} stored image(s).")
    if problems:
        print(f"{len(problems)} problem(s) in the corpus — the workbench "
              f"will show them.")
    serve(Handler, PORT)


if __name__ == "__main__":
    main()
