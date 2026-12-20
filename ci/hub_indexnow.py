#!/usr/bin/env python3
"""Tell IndexNow search engines (Bing, Yandex, Seznam, Naver...) which Can Hub pages changed.

    hub_indexnow.py hashes SITE_DIR
    hub_indexnow.py --old OLD_HASHES --new NEW_HASHES [--config hub/mkdocs.yml] [--dry-run]
    hub_indexnow.py --self-test

A page counts as changed when what it says changed, not when a date did. `hashes` writes
SITE_DIR/page-hashes.json before the deploy: {url: sha256} of each page's title, description,
canonical URL, structured data and main content (<article>), without its navigation (a new page
in the menu changes no page's content) and without what every build changes (class
"hub-build": the time and commit in a can page's footer).

After the deploy, OLD_HASHES is the live page-hashes.json saved before it (missing or empty:
every page is new, which is also the first run's case) and NEW_HASHES the one just deployed;
pages that are new or whose hash differs are submitted. A rebuild that changed nothing
submits nothing. Google doesn't take part; it reads the sitemap.

The key (extra.indexnow_key in hub/mkdocs.yml) isn't a secret: the site serves it as
https://cantainer.github.io/cans/<key>.txt, and a key file's directory limits the URLs it may
submit, so it covers /cans/ only (the docs have their own under /cantainer/). Adapted from
cantainer scripts/docs/indexnow.py. Never fails the run: a refusal is a warning (the pages are
live either way, and the engines read the sitemap). Python standard library only.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

ENDPOINT = "https://api.indexnow.org/indexnow"
ROOT = "https://cantainer.github.io/cans/"
KEY = re.compile(r"^[0-9a-f]{8,128}$")
NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
# https://www.indexnow.org/documentation, "Response format".
MEANING = {
    400: "bad request (invalid format)",
    403: "key not valid (key file not found, or it doesn't hold the key)",
    422: "URLs don't belong to the host, or the key doesn't match the schema",
    429: "too many requests (potential spam)",
}


def key_of(config):
    with open(config, encoding="utf-8") as f:
        m = re.search(r"^\s*indexnow_key:\s*\"?([^\s\"]*)\"?\s*$", f.read(), re.M)
    key = m.group(1) if m and m.group(1) else None
    if key is not None and not KEY.match(key):
        raise ValueError("extra.indexnow_key must be 8 to 128 lowercase hexadecimal characters")
    return key


# The parts of a page that say what it is to a search engine. The navigation, the header and the
# footer are the theme's; they change with the site, not with the page.
PARTS = [
    re.compile(r"<title>.*?</title>", re.S),
    re.compile(r'<meta name="description" content="[^"]*">'),
    re.compile(r'<link rel="canonical" href="[^"]*">'),
    re.compile(r'<script type="application/ld\+json">.*?</script>', re.S),
    re.compile(r"<article\b.*</article>", re.S),
]
BUILD = re.compile(r'<p class="hub-build">.*?</p>', re.S)


def page_hash(text):
    """sha256 of what a page says: its PARTS, in order, without its hub-build paragraphs."""
    parts = [m.group(0) for p in PARTS for m in p.finditer(text)]
    return hashlib.sha256(BUILD.sub("", "\n".join(parts)).encode()).hexdigest()


def hashes(site):
    """{url: hash} of every page of the built site (not the 404 page)."""
    out = {}
    for root, _, files in os.walk(site):
        for f in files:
            if not f.endswith(".html") or f == "404.html":
                continue
            rel = os.path.relpath(os.path.join(root, f), site).replace(os.sep, "/")
            url = ROOT + (rel[: -len("index.html")] if rel.endswith("index.html") else rel)
            with open(os.path.join(root, f), encoding="utf-8") as fh:
                out[url] = page_hash(fh.read())
    return dict(sorted(out.items()))


def changed(old, new):
    """URLs that are new in `new` or whose hash differs from `old`'s, in order."""
    return [u for u, h in new.items() if u.startswith(ROOT) and old.get(u) != h]


def payload(key, urls):
    return {"host": "cantainer.github.io", "key": key, "keyLocation": f"{ROOT}{key}.txt", "urlList": urls}


def submit(body, opener=urllib.request.urlopen):
    """(ok, message) for one POST of body."""
    req = urllib.request.Request(
        ENDPOINT, data=json.dumps(body).encode(), method="POST",
        headers={"Content-Type": "application/json; charset=utf-8"})
    try:
        with opener(req, timeout=30) as resp:
            status = resp.status
    except urllib.error.HTTPError as e:
        status = e.code
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return False, f"IndexNow unreachable: {e}"
    n = len(body["urlList"])
    if status == 200:
        return True, f"IndexNow: {n} URLs submitted"
    if status == 202:
        return True, f"IndexNow: {n} URLs received; the key is still being checked"
    return False, f"IndexNow refused {n} URLs: HTTP {status}, {MEANING.get(status, 'unexpected')}"


def key_served(key, opener=urllib.request.urlopen, sleep=time.sleep, tries=6):
    """Whether <ROOT><key>.txt is live and holds the key; a fresh deploy may take a moment."""
    for i in range(tries):
        try:
            with opener(f"{ROOT}{key}.txt", timeout=30) as resp:
                if resp.read().decode("utf-8", "replace").strip() == key:
                    return True
        except (urllib.error.URLError, TimeoutError, OSError):
            pass
        if i + 1 < tries:
            sleep(10)
    return False


def read(path):
    """{url: hash} from a page-hashes.json; {} when it's missing or empty (no deploy had one)."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        return {}
    if not text.strip():
        return {}
    data = json.loads(text)
    if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
        raise ValueError("not {url: hash}")
    return data


def main(argv=None, opener=urllib.request.urlopen, sleep=time.sleep):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--old", required=True)
    ap.add_argument("--new", required=True)
    ap.add_argument("--config", default="hub/mkdocs.yml")
    ap.add_argument("--dry-run", action="store_true", help="print the request, send nothing")
    a = ap.parse_args(argv)

    key = key_of(a.config)
    if key is None:
        print("hub_indexnow: no extra.indexnow_key; nothing submitted")
        return 0
    try:
        old = read(a.old)
        urls = changed(old, read(a.new))
    except ValueError as e:
        print(f"::warning::hub_indexnow: a page-hashes.json doesn't parse ({e}); nothing submitted")
        return 0
    if not old:
        print("hub_indexnow: no earlier page-hashes.json; every page is new")
    if not urls:
        print("hub_indexnow: no page is new or changed; nothing submitted")
        return 0
    body = payload(key, urls[:10000])
    if a.dry_run:
        print(json.dumps(body, indent=2))
        return 0
    if not key_served(key, opener, sleep):
        print(f"::warning::hub_indexnow: {body['keyLocation']} doesn't serve the key; nothing submitted")
        return 0
    ok, message = submit(body, opener)
    print(message if ok else f"::warning::hub_indexnow: {message}")
    for u in urls[:20]:
        print(f"  {u}")
    return 0


def self_test():
    import io
    import os
    import tempfile

    def page(title, body, build="", nav=""):
        return (f"<html><head><title>{title} | Cantainer Hub</title><meta name=\"description\" content=\"d\">"
                f"<link rel=\"canonical\" href=\"{ROOT}a/\"></head><body><nav>{nav}</nav>"
                f"<article class=\"md-content__inner\">{body}<p class=\"hub-build\">{build}</p></article></body></html>")

    base = page_hash(page("A", "<p>x</p>", "Generated 1", "menu"))
    assert page_hash(page("A", "<p>x</p>", "Generated 2", "menu, and a new topic")) == base, "build time and menu don't count"
    assert page_hash(page("A", "<p>y</p>", "Generated 1", "menu")) != base, "content counts"
    assert page_hash(page("B", "<p>x</p>", "Generated 1", "menu")) != base, "the title counts"
    with tempfile.TemporaryDirectory() as site:
        os.makedirs(os.path.join(site, "a"))
        for rel, text in (("index.html", page("H", "h")), ("a/index.html", page("A", "a")), ("404.html", page("N", "n"))):
            with open(os.path.join(site, rel), "w") as f:
                f.write(text)
        got = hashes(site)
        assert list(got) == [ROOT, ROOT + "a/"], got
    old = {ROOT: "1", ROOT + "a/": "2", ROOT + "b/": "3"}
    new = {ROOT: "1", ROOT + "a/": "9", ROOT + "b/": "3", ROOT + "c/": "4", "https://elsewhere.example/x": "5"}
    assert changed(old, new) == [ROOT + "a/", ROOT + "c/"], changed(old, new)
    assert changed(new, new) == []
    assert changed({}, new) == [ROOT, ROOT + "a/", ROOT + "b/", ROOT + "c/"]
    assert payload("ab" * 16, ["u"])["keyLocation"] == f"{ROOT}{'ab' * 16}.txt"
    old, new = json.dumps(old), json.dumps(new)

    class Resp(io.BytesIO):
        def __init__(self, body=b"", status=200):
            super().__init__(body)
            self.status = status

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    key = "0123456789abcdef0123456789abcdef"
    sent = []

    def opener(req, timeout=30):
        if isinstance(req, str):  # the key file
            return Resp(key.encode() + b"\n")
        sent.append(json.loads(req.data))
        return Resp(status=200)

    with tempfile.TemporaryDirectory() as d:
        cfg, o, n = (os.path.join(d, f) for f in ("mkdocs.yml", "old.json", "new.json"))
        with open(cfg, "w") as f:
            f.write(f"extra:\n  indexnow_key: {key}\n")
        for path, text in ((o, old), (n, new)):
            with open(path, "w") as f:
                f.write(text)
        assert main(["--old", o, "--new", n, "--config", cfg], opener, lambda s: None) == 0
        assert sent and sent[0]["urlList"] == [ROOT + "a/", ROOT + "c/"] and sent[0]["key"] == key
        sent.clear()
        assert main(["--old", n, "--new", n, "--config", cfg], opener, lambda s: None) == 0 and not sent
        # A key the site doesn't serve: nothing is sent, and the run still succeeds.
        slept = []
        assert main(["--old", o, "--new", n, "--config", cfg],
                    lambda req, timeout=30: Resp(b"other") if isinstance(req, str) else sent.append(1),
                    slept.append) == 0
        assert not sent and len(slept) == 5
        # A refusal is a warning, not a failure.
        def refusing(req, timeout=30):
            if isinstance(req, str):
                return Resp(key.encode())
            raise urllib.error.HTTPError(ENDPOINT, 422, "x", {}, None)
        assert main(["--old", o, "--new", n, "--config", cfg], refusing, lambda s: None) == 0
        # No earlier hashes (the first run): every page; a broken file: nothing, and no failure.
        sent.clear()
        assert main(["--old", os.path.join(d, "missing.json"), "--new", n, "--config", cfg], opener, lambda s: None) == 0
        assert sent[0]["urlList"] == [ROOT, ROOT + "a/", ROOT + "b/", ROOT + "c/"], sent
        with open(o, "w") as f:
            f.write("<html>not json")
        sent.clear()
        assert main(["--old", o, "--new", n, "--config", cfg], opener, lambda s: None) == 0 and not sent
    print("hub_indexnow.py: self-test passed")


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        self_test()
    elif sys.argv[1:2] == ["hashes"] and len(sys.argv) == 3:
        with open(os.path.join(sys.argv[2], "page-hashes.json"), "w", encoding="utf-8") as f:
            json.dump(hashes(sys.argv[2]), f, indent=0, sort_keys=True)
            f.write("\n")
        print(f"hub_indexnow: page-hashes.json written for {sys.argv[2]}")
    else:
        sys.exit(main())
