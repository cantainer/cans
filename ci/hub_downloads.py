#!/usr/bin/env python3
"""How often each can was downloaded, as GitHub counts it, kept day by day for Can Hub.

    hub_downloads.py --recipes recipes --file hub/downloads.json [--date YYYY-MM-DD] [--dry-run]
    hub_downloads.py --self-test

GitHub's Packages API has no download count; each package's page on github.com shows "Total
downloads", the exact number in the title of the heading after it:

    <span class="...">Total downloads</span>
    <h3 title="3117">3.12K</h3>

For every recipe in --recipes (a directory with a Canfile), this reads that page, one at a
time, and records {date, total} in --file (today's entry replaced on a re-run, one per day):

    {"source": "...", "cans": {"server-memory": [{"date": "2026-12-23", "total": 3117}]}}

Reading a page is scraping, so it fails loudly: a page whose markup doesn't match (no heading,
more than one, a count that isn't a whole number), or a total lower than the last one recorded,
stops the run and leaves the file as it was. Nothing is ever recorded as zero for want of a
number. A recipe with no package yet (HTTP 404: never published) is skipped, with a note.
With --dry-run it prints what it read and writes nothing.

The counts include Cantainer's own CI's pulls (the hub's collect job and the build tests pull
every can). They are a hint of use, never a sign that a can is safe. Python standard library
only.
"""

import argparse
import datetime
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request

PAGE = "https://github.com/orgs/cantainer/packages/container/package/{name}"
SOURCE = "github.com package pages (Total downloads)"
# A recipe's name, as cant build requires it; anything else isn't put in a URL.
NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
COUNT = re.compile(r"Total downloads\s*</span>\s*<h3 title=\"([^\"]*)\"")
MAX_PAGE = 4 << 20
PAUSE = 1.0
TRIES = 4


class Unreadable(Exception):
    """A page that doesn't say its count the way this script reads it."""


def count_of(html):
    """The exact total a package page shows, or Unreadable."""
    found = COUNT.findall(html)
    if len(found) != 1:
        raise Unreadable(f"{len(found)} 'Total downloads' headings, not one")
    if not re.fullmatch(r"[0-9]{1,15}", found[0]):
        raise Unreadable(f"the count {found[0][:20]!r} isn't a whole number")
    return int(found[0])


def recipes_of(directory):
    """The recipe names in `directory`: subdirectories with a Canfile, sorted."""
    names = []
    for name in sorted(os.listdir(directory)):
        if os.path.isfile(os.path.join(directory, name, "Canfile")):
            if not NAME.match(name):
                raise ValueError(f"{name!r}: not a recipe name")
            names.append(name)
    return names


def fetch(url, sleep=time.sleep, opener=urllib.request.urlopen):
    """The page at `url` as text, or None on HTTP 404. Retries 429 and 5xx, then fails."""
    req = urllib.request.Request(url, headers={"User-Agent": "cantainer-cans-downloads"})
    for attempt in range(TRIES):
        try:
            with opener(req, timeout=60) as resp:
                body = resp.read(MAX_PAGE + 1)
            if len(body) > MAX_PAGE:
                raise Unreadable(f"{url}: over {MAX_PAGE >> 20} MiB")
            return body.decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code != 429 and e.code < 500 or attempt == TRIES - 1:
                raise
        except urllib.error.URLError:
            if attempt == TRIES - 1:
                raise
        sleep(PAUSE * 2 ** (attempt + 1))
    raise AssertionError("unreachable")


def record(doc, name, date, total):
    """`doc` with `total` for `name` on `date`: that day's entry replaced, entries by date.
    A total below the last one recorded before `date` is refused (a count never goes down)."""
    series = [e for e in doc["cans"].get(name, []) if e["date"] != date]
    earlier = [e for e in series if e["date"] < date]
    if earlier and total < earlier[-1]["total"]:
        raise Unreadable(f"{name}: {total}, below {earlier[-1]['total']} on {earlier[-1]['date']}")
    series.append({"date": date, "total": total})
    series.sort(key=lambda e: e["date"])
    doc["cans"][name] = series
    return doc


def load(path):
    """The file's document, or an empty one when there's no file yet."""
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except FileNotFoundError:
        return {"source": SOURCE, "cans": {}}
    if not isinstance(doc.get("cans"), dict):
        raise ValueError(f"{path}: no cans object")
    return doc


def save(path, doc):
    """Writes `doc` atomically (a temporary file renamed), sorted, one can per line group."""
    text = json.dumps(doc, indent=1, sort_keys=True) + "\n"
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def collect(names, doc, date, get=fetch, sleep=time.sleep, log=print):
    """`doc` with every name's count for `date`. Raises on the first page it can't read."""
    for i, name in enumerate(names):
        if i:
            sleep(PAUSE)
        html = get(PAGE.format(name=name))
        if html is None:
            log(f"{name}: no package (not published yet), skipped")
            continue
        try:
            total = count_of(html)
        except Unreadable as e:
            raise Unreadable(f"{name}: {e}") from None
        record(doc, name, date, total)
        log(f"{name}: {total}")
    return doc


def self_test():
    page = ('<div><span class="d-block color-fg-muted text-small tmp-mb-1">Total downloads</span>\n'
            '            <h3 title="3117">3.12K</h3></div>')
    assert count_of(page) == 3117
    for bad in ["<h3>3.12K</h3>", page.replace('title="3117"', 'title="3.12K"'),
                page.replace('title="3117"', 'title="-1"'), page + page,
                page.replace('title="3117"', 'title="' + "9" * 16 + '"'),
                page.replace("Total downloads", "Downloads")]:
        try:
            count_of(bad)
        except Unreadable:
            pass
        else:
            raise AssertionError(bad)

    doc = {"source": SOURCE, "cans": {}}
    record(doc, "a", "2026-12-22", 10)
    record(doc, "a", "2026-12-23", 12)
    record(doc, "a", "2026-12-23", 13)  # a re-run the same day replaces it
    assert doc["cans"]["a"] == [{"date": "2026-12-22", "total": 10}, {"date": "2026-12-23", "total": 13}]
    try:
        record(doc, "a", "2026-12-24", 9)
    except Unreadable as e:
        assert "below 13" in str(e)
    else:
        raise AssertionError("a lower count was kept")

    pages = {"a": page, "b": None, "c": "<html>changed</html>"}
    got = lambda url: pages[url.rsplit("/", 1)[1]]
    logged = []
    out = collect(["a", "b"], {"source": SOURCE, "cans": {}}, "2026-12-23", get=got,
                  sleep=lambda s: None, log=logged.append)
    assert out["cans"] == {"a": [{"date": "2026-12-23", "total": 3117}]}, out
    assert logged == ["a: 3117", "b: no package (not published yet), skipped"], logged
    try:
        collect(["a", "c"], {"source": SOURCE, "cans": {}}, "2026-12-23", get=got,
                sleep=lambda s: None, log=lambda s: None)
    except Unreadable as e:
        assert str(e).startswith("c: 0 "), e
    else:
        raise AssertionError("an unreadable page passed")

    # Retries: 503 then the page; 404 is None; 403 fails at once.
    class Resp:
        def __init__(self, body):
            self.body = body
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def read(self, n):
            return self.body[:n]

    def opener_of(results):
        def opener(req, timeout):
            r = results.pop(0)
            if isinstance(r, int):
                raise urllib.error.HTTPError(req.full_url, r, "x", {}, None)
            return Resp(r)
        return opener

    waits = []
    assert fetch("https://x/a", sleep=waits.append, opener=opener_of([503, b"ok"])) == "ok"
    assert waits == [2.0]
    assert fetch("https://x/a", sleep=waits.append, opener=opener_of([404])) is None
    try:
        fetch("https://x/a", sleep=waits.append, opener=opener_of([403]))
    except urllib.error.HTTPError as e:
        assert e.code == 403
    else:
        raise AssertionError("403 passed")
    try:
        fetch("https://x/a", sleep=lambda s: None, opener=opener_of([429] * TRIES))
    except urllib.error.HTTPError as e:
        assert e.code == 429
    else:
        raise AssertionError("429 forever passed")
    try:
        fetch("https://x/a", sleep=lambda s: None, opener=opener_of([b"x" * (MAX_PAGE + 1)]))
    except Unreadable:
        pass
    else:
        raise AssertionError("a huge page passed")

    with tempfile.TemporaryDirectory() as d:
        for name in ["b", "a", "notes"]:
            os.makedirs(os.path.join(d, "r", name))
        for name in ["a", "b"]:
            open(os.path.join(d, "r", name, "Canfile"), "w").close()
        assert recipes_of(os.path.join(d, "r")) == ["a", "b"]
        os.makedirs(os.path.join(d, "r", "Bad"))
        open(os.path.join(d, "r", "Bad", "Canfile"), "w").close()
        try:
            recipes_of(os.path.join(d, "r"))
        except ValueError:
            pass
        else:
            raise AssertionError("a bad name passed")
        f = os.path.join(d, "downloads.json")
        assert load(f) == {"source": SOURCE, "cans": {}}
        save(f, out)
        assert load(f) == out
    print("hub_downloads.py: self-test passed")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--recipes")
    ap.add_argument("--file")
    ap.add_argument("--date", help="the day counted (default: today, UTC)")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        self_test()
        return 0
    if not a.recipes or not a.file:
        ap.error("--recipes and --file are required")
    date = a.date or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        ap.error("--date is YYYY-MM-DD")
    doc = load(a.file)
    try:
        collect(recipes_of(a.recipes), doc, date)
    except (Unreadable, urllib.error.URLError) as e:
        print(f"hub_downloads.py: {e}; {a.file} left as it was", file=sys.stderr)
        return 1
    if not a.dry_run:
        save(a.file, doc)
    return 0


if __name__ == "__main__":
    sys.exit(main())
