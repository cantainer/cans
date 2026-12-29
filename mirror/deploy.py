#!/usr/bin/env python3
"""Deploy the Cloudflare Pages mirror that mirror/mirror.py assembled, check it live, roll back.

    deploy.py needed --state FILE [--force]
    deploy.py catalog SITE
    deploy.py verify SITE [--url URL]
    deploy.py deploy SITE [--allow-shrink] [--scheduled]
    deploy.py rollback [--to DEPLOYMENT_ID]
    deploy.py indexnow [--dry-run]
    deploy.py --self-test

- `needed` says (and writes to GITHUB_OUTPUT as `needed`) whether the live site was made from
  another state than FILE's. No credentials.
- `catalog` checks the signature of SITE's Can Hub catalog with cosign.
- `verify` compares what URL serves with SITE: both sites' pages and every machine-readable file
  byte for byte, each documentation version's home page, the redirects, the 404 pages, and the
  catalog's signature on the bytes served. No credentials.
- `deploy` refuses a site that lost documentation versions or many cans, uploads it with
  Wrangler (three tries), verifies it, and on any failure puts the deployment that was live
  before back and checks that it is. With --scheduled, a site that was already deployed and
  taken back isn't tried again: a new publication or a run by hand does that. Once the site is
  verified, IndexNow hears of the pages that are new or say something else than before.
- `indexnow` submits every page of the live site: for after a refusal, which is only a warning.
  No credentials.
- `rollback` puts an earlier deployment back: the one before the live one, or ID.

`deploy` and `rollback` need CLOUDFLARE_API_TOKEN (Account / Cloudflare Pages / Edit) and
CLOUDFLARE_ACCOUNT_ID. Python standard library only; Wrangler comes from mirror/package-lock.json.
"""

import argparse
import concurrent.futures
import contextlib
import hashlib
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))  # -I leaves it out
import mirror  # noqa: E402
from mirror import Refused, hub_indexnow  # noqa: E402

API = "https://api.cloudflare.com/client/v4"
AGENT = "cantainer-mirror"
WRANGLER = mirror.MIRROR / "node_modules/.bin/wrangler"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def get(url, tries=4, pause=2.0):
    """(status, headers, body); redirects aren't followed. Retries what may pass by itself."""
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": AGENT, "Cache-Control": "no-cache"})
            with OPENER.open(req, timeout=60) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            if (e.code != 429 and e.code < 500) or i == tries - 1:
                return e.code, e.headers, e.read()
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if i == tries - 1:
                raise Refused(f"{url}: {e}")
        time.sleep(pause * 2**i)


def live_mirror(url):
    """The live site's mirror.json, or None when there is none yet."""
    status, _, body = get(url + "mirror.json")
    if status != 200:
        # 522 is what a Pages project without a deployment answers.
        if status in (404, 522):
            return None
        raise Refused(f"{url}mirror.json answers {status}")
    try:
        return json.loads(body)
    except ValueError:
        return None


def fingerprint(state):
    return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()[:16]


# The documentation keeps the newest release and the ten before it (cantainer
# scripts/docs/publish.py). With fewer left, versions weren't retired: something is wrong.
MIN_RELEASES = 10


def shrunk(live, new, share):
    """Why `new` looks like a broken build beside `live` (both mirror.json), or None."""
    if not live:
        return None

    def versions(m):
        return set(m["docs"]["versions"]) | set(m["docs"]["on_github_pages_only"])

    gone = sorted(versions(live) - versions(new), key=mirror.version_key)
    left = [v for v in versions(new) if mirror.STABLE.match(v)]
    retired = len(left) >= MIN_RELEASES and all(
        v != "dev" and mirror.version_key(v) < min(map(mirror.version_key, left)) for v in gone)
    if gone and not retired:
        return f"documentation versions that are live are missing: {', '.join(gone)}"
    was, now = live["cans"]["count"], new["cans"]["count"]
    if now < share * was:
        return f"Can Hub would go from {was} cans to {now}"
    return None


# --- live checks -----------------------------------------------------------------------------


def expectations(site):
    """What the live site must serve: ({path: file}, {path: file of its 404 page})."""
    m = json.loads((site / "mirror.json").read_text())
    pages = {}
    for n in mirror.files_in(site):
        name = n.rsplit("/", 1)[-1]
        if n in ("_headers", "_redirects") or name == "404.html":
            continue
        old_version = re.match(r"docs/([^/]+)/(.*)", n)
        if old_version and old_version[1] not in ("latest", "dev") and old_version[2] != "index.html":
            continue
        path = n[: -len("index.html")] if name == "index.html" else n
        # Pages serves x.html at x, and redirects the longer name there.
        pages[path[: -len(".html")] if path.endswith(".html") else path] = n
    missing = {"no-such-page/": "404.html", "docs/latest/no-such-page/": "docs/latest/404.html",
               "cans/no-such-can/": "cans/404.html",
               "docs/0.0.0/faq/": "docs/404.html"}
    missing = {k: v for k, v in missing.items() if (site / v).is_file()}
    redirect = {f"docs/{v}/": v for v in m["docs"]["on_github_pages_only"]}
    return pages, missing, redirect


def cosign(config, index, bundle):
    c = config["cans"]
    out = subprocess.run(
        ["cosign", "verify-blob-attestation", "--bundle", str(bundle), "--type", c["predicate_type"],
         "--certificate-identity", c["signer"], "--certificate-oidc-issuer", c["issuer"], str(index)],
        text=True, capture_output=True)
    if out.returncode != 0:
        raise Refused(f"the catalog's signature doesn't verify:\n{out.stderr.strip()}")


def catalog(config, site):
    cosign(config, site / "cans/index.json", site / "cans/index.json.sigstore.json")
    print("deploy.py: the catalog's signature is hub.yml's")


def verify(config, site, url, wait=300, settle=240):
    """Raise Refused unless `url` serves `site`: within `wait` seconds its mirror.json, and
    within `settle` more every page."""
    want = json.loads((site / "mirror.json").read_text())
    deadline = time.monotonic() + wait
    while True:
        try:
            if live_mirror(url) == want:
                break
        except Refused as e:
            print(f"deploy.py: {e}")
        if time.monotonic() > deadline:
            raise Refused(f"{url} doesn't serve this site after {wait} seconds")
        time.sleep(5)

    pages, missing, redirect = expectations(site)
    stop = threading.Event()
    settled = time.monotonic() + settle

    def problem(path, file, status_wanted):
        # Cloudflare's edge may serve the previous copy of some pages for a while after the
        # new mirror.json is there: ask again. On 2026-12-29 over 18 seconds for some, and a
        # good deployment was rolled back.
        while not stop.is_set():
            status, _, body = get(url + urllib.request.quote(path))
            if status == status_wanted and body == (site / file).read_bytes():
                return None
            if time.monotonic() >= settled:
                said = f"answers {status}" if status != status_wanted else "serves other content"
                return f"{url}{path} {said}"
            stop.wait(min(10, max(0, settled - time.monotonic())))
        return None

    problems = []
    jobs = [(p, f, 200) for p, f in pages.items()] + [(p, f, 404) for p, f in missing.items()]
    with concurrent.futures.ThreadPoolExecutor(16) as pool:
        for found in pool.map(lambda j: problem(*j), jobs):
            if found:
                problems.append(found)
                if len(problems) >= 20:
                    stop.set()
    for path, v in redirect.items():
        status, headers, _ = get(url + path)
        if status != 302 or headers.get("Location") != f"{config['docs']['source']}{v}/":
            problems.append(f"{url}{path} answers {status}, not a redirect to GitHub Pages")
    if not url.startswith("http://"):
        status, headers, _ = get(url)
        if "noindex" in (headers.get("X-Robots-Tag") or ""):
            problems.append(f"{url} tells search engines not to index it")
    if problems:
        raise Refused("the live site isn't the one deployed:\n  " + "\n  ".join(problems))

    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        for n in ("index.json", "index.json.sigstore.json"):
            (tmp / n).write_bytes(get(f"{url}cans/{n}")[2])
        cosign(config, tmp / "index.json", tmp / "index.json.sigstore.json")
    # Where the pages come from; its outage is GitHub's, not a reason to roll back.
    for source in (config["docs"]["source"] + "latest/", config["cans"]["source"]):
        try:
            status = get(source)[0]
        except Refused as e:
            status = str(e)
        if status != 200:
            print(f"::warning::mirror: {source}, the source, answers {status}")
    print(f"deploy.py: {url} serves this site: {len(jobs)} URLs checked, the catalog's signature verified")


# --- IndexNow --------------------------------------------------------------------------------


def live_hashes(url):
    """The live site's page-hashes.json; {} when it has none yet."""
    status, _, body = get(url + "page-hashes.json")
    return json.loads(body) if status == 200 else {}


def indexnow(config, old, new, *, submit=hub_indexnow.submit, dry_run=False):
    """Tell IndexNow of the pages in `new` that `old` doesn't have or that changed. Never
    fails: the pages are live either way."""
    base, key = config["mirror"]["url"], config["mirror"]["indexnow_key"]
    urls = [u for u, h in sorted(new.items()) if old.get(u) != h]
    if not urls:
        print("deploy.py: IndexNow: no page is new or changed; nothing submitted")
        return
    # At most 10,000 URLs in a request.
    for i in range(0, len(urls), 10000):
        body = {"host": urllib.parse.urlsplit(base).netloc, "key": key, "keyLocation": f"{base}{key}.txt",
                "urlList": urls[i : i + 10000]}
        if dry_run:
            print(json.dumps(body, indent=2))
            continue
        ok, message = submit(body)
        print(f"deploy.py: {message}" if ok else f"::warning::mirror: {message}")


# --- Cloudflare ------------------------------------------------------------------------------


class Cloudflare:
    def __init__(self, project):
        self.token = os.environ.get("CLOUDFLARE_API_TOKEN")
        account = os.environ.get("CLOUDFLARE_ACCOUNT_ID")
        if not (self.token and account):
            raise Refused("CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID must be set")
        self.name = project
        self.base = f"{API}/accounts/{account}/pages/projects/{project}"

    def call(self, method, path="", tries=4):
        for i in range(tries):
            req = urllib.request.Request(
                self.base + path, method=method,
                headers={"Authorization": f"Bearer {self.token}", "User-Agent": AGENT})
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    return json.loads(r.read())["result"]
            except urllib.error.HTTPError as e:
                said = e.read().decode("utf-8", "replace")[:300]
                if (e.code != 429 and e.code < 500) or i == tries - 1:
                    raise Refused(f"Cloudflare answers {e.code} to {method} {path or 'the project'}: {said}")
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                if i == tries - 1:
                    raise Refused(f"Cloudflare can't be reached: {e}")
            time.sleep(5 * 2**i)

    def project(self):
        return self.call("GET")

    def deployments(self):
        """The newest 25 production deployments, newest first."""
        return self.call("GET", "/deployments?env=production&per_page=25")

    def rollback(self, deployment):
        return self.call("POST", f"/deployments/{deployment}/rollback")

    def upload(self, site, branch, message):
        cmd = [str(WRANGLER), "pages", "deploy", str(site.resolve()), "--project-name", self.name,
               "--branch", branch, "--commit-message", message, "--commit-dirty=true"]
        if os.environ.get("GITHUB_SHA"):
            cmd += ["--commit-hash", os.environ["GITHUB_SHA"]]
        # An empty directory: Wrangler would upload a `functions` folder it finds beside it.
        with tempfile.TemporaryDirectory() as cwd:
            return subprocess.run(cmd, cwd=cwd).returncode == 0


def live_id(project):
    return (project.get("canonical_deployment") or {}).get("id")


def tried_before(deployments, mark):
    return any(mark in ((d.get("deployment_trigger") or {}).get("metadata") or {}).get("commit_message", "")
               for d in deployments)


def restore(cf, deployment, state, url, wait=300):
    """Make `deployment` live again; with its `state` known, wait until it's served."""
    cf.rollback(deployment)
    deadline = time.monotonic() + wait
    while True:
        served = True
        if state is not None:
            try:
                served = (live_mirror(url) or {}).get("state") == state
            except Refused:
                served = False
        if served and live_id(cf.project()) == deployment:
            return
        if time.monotonic() > deadline:
            raise Refused(f"rolled back to {deployment}, but it isn't live after {wait} seconds: "
                          "check the project's Deployments page")
        time.sleep(5)


def deploy(config, site, cf, *, allow_shrink=False, scheduled=False, check=verify, pause=20, tell=indexnow):
    url = config["mirror"]["url"]
    new = json.loads((site / "mirror.json").read_text())
    live = live_mirror(url)
    why = shrunk(live, new, config["limits"]["min_cans_share"])
    if why and not allow_shrink:
        raise Refused(f"{why}. The live site stays as it is; if this is right, run mirror.yml with allow_shrink")
    mark = f"mirror {fingerprint(new['state'])}"
    project = cf.project()
    if scheduled and tried_before(cf.deployments(), mark):
        print("::notice::mirror: this site was deployed before and taken back; not tried again on a "
              "schedule. A new publication, or running mirror.yml by hand, tries again.")
        return False
    before = live_id(project)
    try:
        said = live_hashes(url)
    except (Refused, ValueError) as e:
        said = None
        print(f"::warning::mirror: the live page-hashes.json can't be read ({e}); IndexNow won't be told")
    message = f"{mark}: docs {new['state']['docs'][:12]}, cans run {new['state']['cans']['run']}"
    for i in range(3):
        if cf.upload(site, project["production_branch"], message):
            break
        if i == 2:
            # A failed upload may still have gone live.
            if before and live_id(cf.project()) != before:
                restore(cf, before, live and live["state"], url)
            raise Refused("Wrangler failed three times; the site that was live still is")
        print(f"deploy.py: the upload failed; again in {pause * 2**i} seconds")
        time.sleep(pause * 2**i)
    try:
        check(config, site, url)
    except Exception as e:
        print(f"::error::mirror: {e}")
        if not before:
            raise Refused("the first deployment failed its checks, and there is none before it to go back to")
        restore(cf, before, live and live["state"], url)
        raise Refused(f"the new site failed its checks; the one before it ({before}) is live again")
    if said is not None:
        tell(config, said, json.loads((site / "page-hashes.json").read_text()))
    return True


def rollback(config, cf, to):
    current = live_id(cf.project())
    if not to:
        ids = [d["id"] for d in cf.deployments() if (d.get("latest_stage") or {}).get("status") == "success"]
        older = ids[ids.index(current) + 1:] if current in ids else []
        if not older:
            raise Refused("there is no deployment before the live one; name one with --to")
        to = older[0]
    if not re.fullmatch(r"[0-9a-f-]{36}", to):
        raise Refused(f"{to!r} isn't a deployment's id")
    restore(cf, to, None, config["mirror"]["url"])
    print(f"deploy.py: {to} is live (was {current})")


# --- self-test -------------------------------------------------------------------------------


def self_test():
    config = mirror.load_config()

    def m(versions, count, only=(), state="s"):
        return {"state": {"docs": state, "cans": {"run": 1}},
                "docs": {"versions": versions, "on_github_pages_only": list(only)}, "cans": {"count": count}}

    old = m(["dev", "0.0.2", "0.0.1"], 10)
    assert shrunk(None, old, 0.8) is None and shrunk(old, m(["dev", "0.0.2", "0.0.1"], 8), 0.8) is None
    assert shrunk(old, m(["dev", "0.0.2"], 10, ["0.0.1"]), 0.8) is None, "a version redirected isn't gone"
    assert "0.0.1" in shrunk(old, m(["dev", "0.0.2"], 10), 0.8)
    many = ["dev"] + [f"0.0.{i}" for i in range(1, 16)]
    assert shrunk(m(many, 10), m(["dev"] + many[5:], 10), 0.8) is None, "retired versions may go"
    assert "0.0.9" in shrunk(m(many, 10), m([v for v in many if v != "0.0.9"], 10), 0.8), "not from the middle"
    assert "0.0.5" in shrunk(m(many, 10), m(["dev"] + many[7:], 10), 0.8), "too few left"
    assert "dev" in shrunk(m(many, 10), m(many[5:], 10), 0.8)
    assert "10 cans to 7" in shrunk(old, m(["dev", "0.0.2", "0.0.1"], 7), 0.8)

    class Fake:
        """A project whose live site is `self.live` (an id) of `self.sites` ({id: mirror.json})."""

        def __init__(self, sites, live, uploads=(True,), half=False):
            self.sites, self.live, self.uploads, self.half = dict(sites), live, list(uploads), half
            self.messages, self.calls = [], 0

        def project(self):
            return {"production_branch": "main", "canonical_deployment": {"id": self.live} if self.live else None}

        def deployments(self):
            return [{"id": i, "latest_stage": {"status": "success"},
                     "deployment_trigger": {"metadata": {"commit_message": x}}} for i, x in self.messages]

        def rollback(self, i):
            self.live = i

        def upload(self, site, branch, message):
            assert branch == "main"
            self.calls += 1
            ok = self.uploads.pop(0)
            if ok or self.half:
                self.live = "new"
                self.sites["new"] = json.loads((site / "mirror.json").read_text())
                self.messages.insert(0, ("new", message))
            return ok

    global live_mirror, live_hashes
    real_hashes, live_hashes = live_hashes, lambda url: {"a": "1"}
    told = []
    real, before = live_mirror, m(["dev"], 5, state="before")
    with tempfile.TemporaryDirectory() as tmp:
        site = pathlib.Path(tmp)

        def case(cf, new, check=lambda *a: None, **kw):
            global live_mirror
            live_mirror = lambda url: cf.sites.get(cf.live)
            (site / "mirror.json").write_text(json.dumps(new))
            (site / "page-hashes.json").write_text('{"a": "1", "b": "2"}')
            told.clear()
            try:
                # Its messages would read as this run's errors in the Actions log.
                with contextlib.redirect_stdout(io.StringIO()):
                    return deploy(config, site, cf, check=check, pause=0, tell=lambda c, *h: told.append(h), **kw)
            except Refused as e:
                return str(e)

        def fails(*a):
            raise Refused("wrong bytes")

        def crashes(*a):
            raise KeyError("a bug in the check")

        good, sites = m(["dev"], 5, state="after"), {"old": before}
        try:
            cf = Fake(sites, "old")
            assert case(cf, good) is True and cf.live == "new"
            assert told == [({"a": "1"}, {"a": "1", "b": "2"})]
            cf = Fake(sites, "old", [False, False, True])
            assert case(cf, good) is True and cf.calls == 3
            cf = Fake(sites, "old", [False] * 3)
            assert "three times" in case(cf, good) and cf.live == "old"
            cf = Fake(sites, "old", [False] * 3, half=True)
            assert "three times" in case(cf, good) and cf.live == "old", "a half-done upload stayed live"
            for check in (fails, crashes):
                cf = Fake(sites, "old")
                assert "is live again" in case(cf, good, check) and cf.live == "old"
                assert not told, "IndexNow heard of a site that was taken back"
            # Taken back once: a schedule leaves it, a run by hand tries again.
            assert case(cf, good, scheduled=True) is False and cf.live == "old"
            cf.uploads = [True]
            assert case(cf, good) is True and cf.live == "new"
            assert "none before it" in case(Fake({}, None), good, fails)
            assert case(Fake({}, None), good) is True
            cf = Fake(sites, "old")
            assert "allow_shrink" in case(cf, m(["dev"], 1)) and cf.calls == 0
            assert case(cf, m(["dev"], 1), allow_shrink=True) is True
        finally:
            live_mirror, live_hashes = real, real_hashes

        base, sent = config["mirror"]["url"], []
        with contextlib.redirect_stdout(io.StringIO()):
            for answer in ((True, "ok"), (False, "refused")):
                indexnow(config, {base: "1", base + "a/": "1"}, {base: "1", base + "a/": "2", base + "b/": "1"},
                         submit=lambda body: sent.append(body) or answer)
            indexnow(config, {base: "1"}, {base: "1"}, submit=sent.append)
        assert len(sent) == 2 and sent[0]["urlList"] == [base + "a/", base + "b/"], sent
        assert sent[0]["host"] == "cantainer.pages.dev" and sent[0]["keyLocation"].startswith(base)

        for n in ("index.html", "404.html", "_headers", "docs/latest/a/index.html", "docs/latest/404.html",
                  "docs/0.0.1/index.html", "docs/0.0.1/a/index.html", "cans/index.json", "docs/dev/x.js"):
            (site / n).parent.mkdir(parents=True, exist_ok=True)
            (site / n).write_text("x")
        (site / "mirror.json").write_text(json.dumps(m([], 1, ["0.0.0"])))
        pages, missing, redirect = expectations(site)
        assert set(pages) == {"", "docs/latest/a/", "docs/0.0.1/", "cans/index.json", "docs/dev/x.js", "mirror.json",
                              "page-hashes.json"}, pages
        assert missing == {"no-such-page/": "404.html", "docs/latest/no-such-page/": "docs/latest/404.html"}
        assert redirect == {"docs/0.0.0/": "0.0.0"}
    print("deploy.py: self-test passed")


def main():
    if sys.argv[1:] == ["--self-test"]:
        return self_test()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("needed")
    p.add_argument("--state", type=pathlib.Path, required=True)
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("catalog")
    p.add_argument("site", type=pathlib.Path)
    p = sub.add_parser("verify")
    p.add_argument("site", type=pathlib.Path)
    p.add_argument("--url")
    p = sub.add_parser("deploy")
    p.add_argument("site", type=pathlib.Path)
    p.add_argument("--allow-shrink", action="store_true")
    p.add_argument("--scheduled", action="store_true")
    p = sub.add_parser("indexnow")
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("rollback")
    p.add_argument("--to", default="")
    a = ap.parse_args()
    config = mirror.load_config()
    url = config["mirror"]["url"]
    if a.cmd == "needed":
        live = live_mirror(url)
        same = live is not None and live.get("state") == json.loads(a.state.read_text())
        needed = a.force or not same
        print(f"deploy.py: {url} {'is up to date' if same else 'is behind'}"
              f"{'; deploying anyway' if same and a.force else ''}")
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
                f.write(f"needed={'true' if needed else 'false'}\n")
    elif a.cmd == "catalog":
        catalog(config, a.site)
    elif a.cmd == "verify":
        verify(config, a.site, a.url or url)
    elif a.cmd == "indexnow":
        indexnow(config, {}, live_hashes(url), dry_run=a.dry_run)
    elif a.cmd == "deploy":
        deploy(config, a.site, Cloudflare(config["mirror"]["project"]),
               allow_shrink=a.allow_shrink, scheduled=a.scheduled)
    else:
        rollback(config, Cloudflare(config["mirror"]["project"]), a.to)


if __name__ == "__main__":
    try:
        main()
    except Refused as e:
        sys.exit(f"deploy.py: {e}")
