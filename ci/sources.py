#!/usr/bin/env python3
"""Checks that every source a recipe's lock points to still answers: `sources.py CANFILE...`.

Copyleft licenses let a can point to its sources instead of carrying them (cantainer
design/CANS.md §8), as long as the pointers keep working. The SBOM of each can points to what
its lock pins, so this asks each URL once (HEAD, then a one-byte GET when HEAD isn't allowed)
and fails on any that doesn't answer 2xx. sources.yml runs it every week and on changes.

What is read, from the lock (cantainer docs/reference/canfile.md):
  lock.sources."<pkg>".files[].url      Debian source packages (snapshot.debian.org)
  lock.gomod.<arch>."<mod>".source.url  copyleft Go modules (proxy.golang.org)
  lock.bundled.<arch>."<name>".url      what python-build-standalone built CPython from
  lock.program_source.url               a binary program's own source
"""

import sys
import time
import tomllib
import urllib.error
import urllib.request

AGENT = "cantainer-cans-sources-check"
PAUSE = 0.2  # seconds between requests, to be gentle with snapshot.debian.org


def urls(text):
    """The source URLs a Canfile's lock points to."""
    lock = tomllib.loads(text).get("lock", {})
    out = set()
    for pin in lock.get("sources", {}).values():
        out.update(f["url"] for f in pin.get("files", []))
    for mods in lock.get("gomod", {}).values():
        out.update(m["source"]["url"] for m in mods.values() if "source" in m)
    for libs in lock.get("bundled", {}).values():
        out.update(b["url"] for b in libs.values())
    if "program_source" in lock:
        out.add(lock["program_source"]["url"])
    return out


def answers(url, tries=3):
    """None if the URL answers 2xx, else what went wrong."""
    err = None
    for attempt in range(tries):
        for method, headers in (("HEAD", {}), ("GET", {"Range": "bytes=0-0"})):
            req = urllib.request.Request(url, method=method,
                                         headers={"User-Agent": AGENT, **headers})
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    if 200 <= r.status < 300:
                        return None
                    err = f"HTTP {r.status}"
            except urllib.error.HTTPError as e:
                err = f"HTTP {e.code}"
                if e.code not in (403, 405, 429) and e.code < 500:
                    return err  # 404 and the like: no point asking again
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                err = str(getattr(e, "reason", e))
        time.sleep(2 * (attempt + 1))
    return err


def self_test():
    text = (
        '[lock.sources."glibc_2.41-12"]\nfiles = [{ url = "https://a/1.dsc", sha256 = "x" },'
        ' { url = "https://a/2.tar.xz", sha256 = "y" }]\n'
        '[lock.gomod.amd64."m"]\nsource = { url = "https://p/m.zip", sha256 = "z" }\n'
        '[lock.gomod.arm64."m"]\nsource = { url = "https://p/m.zip", sha256 = "z" }\n'
        '[lock.gomod.arm64."n"]\nlicense = "MIT"\n'
        '[lock.bundled.amd64."cpython"]\nurl = "https://c/py.tar.xz"\n'
        '[lock.program_source]\nurl = "https://g/v1.tar.gz"\nsha256 = "w"\n'
    )
    assert urls(text) == {"https://a/1.dsc", "https://a/2.tar.xz", "https://p/m.zip",
                          "https://c/py.tar.xz", "https://g/v1.tar.gz"}, urls(text)
    assert urls("") == set()
    print("sources: self-test passed")


def main(args):
    if args[:1] == ["--self-test"]:
        self_test()
        args = args[1:]
    by_url = {}
    for path in args:
        with open(path) as f:
            for url in urls(f.read()):
                by_url.setdefault(url, []).append(path)
    bad = 0
    for url in sorted(by_url):
        err = answers(url)
        if err:
            bad += 1
            print(f"sources: {url}: {err} (in {', '.join(by_url[url])})", file=sys.stderr)
        time.sleep(PAUSE)
    if args:
        print(f"sources: {len(by_url) - bad} of {len(by_url)} answer")
    if bad:
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
