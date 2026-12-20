#!/usr/bin/env python3
"""Tell IndexNow search engines (Bing, Yandex, Seznam, Naver...) which Can Hub pages changed.

    hub_indexnow.py --old OLD_SITEMAP --new NEW_SITEMAP [--config hub/mkdocs.yml] [--dry-run]
    hub_indexnow.py --self-test

Run by hub.yml after a deploy. OLD_SITEMAP is the live sitemap saved before deploying (missing
or empty: everything is new), NEW_SITEMAP the one just deployed. Only URLs that are new, or whose
<lastmod> changed, are submitted: a rebuild that changed nothing submits nothing. Google doesn't
take part; it reads the sitemap.

The key (extra.indexnow_key in hub/mkdocs.yml) isn't a secret: the site serves it as
https://cantainer.github.io/cans/<key>.txt, and a key file's directory limits the URLs it may
submit, so it covers /cans/ only (the docs have their own under /cantainer/). Adapted from
cantainer scripts/docs/indexnow.py. Never fails the run: a refusal is a warning (the pages are
live either way, and the engines read the sitemap). Python standard library only.
"""

import argparse
import json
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


def entries(xml_text):
    """{url: lastmod} of a sitemap's pages under ROOT; {} for no sitemap."""
    if not xml_text.strip():
        return {}
    out = {}
    for url in ET.fromstring(xml_text).iter(f"{NS}url"):
        loc = (url.findtext(f"{NS}loc") or "").strip()
        if loc.startswith(ROOT):
            out[loc] = (url.findtext(f"{NS}lastmod") or "").strip()
    return out


def changed(old_xml, new_xml):
    """URLs of the new sitemap that are new or whose lastmod changed, in the new one's order."""
    old, new = entries(old_xml), entries(new_xml)
    return [u for u, mod in new.items() if u not in old or old[u] != mod]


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
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return ""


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
        urls = changed(read(a.old), read(a.new))
    except ET.ParseError as e:
        print(f"::warning::hub_indexnow: a sitemap doesn't parse ({e}); nothing submitted")
        return 0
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

    def sm(pages):
        return ('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                + "".join(f"<url><loc>{ROOT}{p}</loc><lastmod>{d}</lastmod></url>" for p, d in pages)
                + f"<url><loc>https://elsewhere.example/x</loc><lastmod>2026-01-01T00:00:00Z</lastmod></url>"
                + "</urlset>")

    old = sm([("", "2026-12-16T00:00:00Z"), ("a/", "2026-12-15T00:00:00Z"), ("b/", "2026-12-14T00:00:00Z")])
    new = sm([("", "2026-12-20T00:00:00Z"), ("a/", "2026-12-15T00:00:00Z"), ("b/", "2026-12-18T00:00:00Z"),
              ("c/", "2026-12-19T00:00:00Z")])
    assert changed(old, new) == [ROOT, ROOT + "b/", ROOT + "c/"], changed(old, new)
    assert changed(new, new) == []
    assert changed("", new) == [ROOT, ROOT + "a/", ROOT + "b/", ROOT + "c/"]
    assert payload("ab" * 16, ["u"])["keyLocation"] == f"{ROOT}{'ab' * 16}.txt"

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
        cfg, o, n = (os.path.join(d, f) for f in ("mkdocs.yml", "old.xml", "new.xml"))
        with open(cfg, "w") as f:
            f.write(f"extra:\n  indexnow_key: {key}\n")
        for path, text in ((o, old), (n, new)):
            with open(path, "w") as f:
                f.write(text)
        assert main(["--old", o, "--new", n, "--config", cfg], opener, lambda s: None) == 0
        assert sent and sent[0]["urlList"] == [ROOT, ROOT + "b/", ROOT + "c/"] and sent[0]["key"] == key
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
    print("hub_indexnow.py: self-test passed")


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        self_test()
    else:
        sys.exit(main())
