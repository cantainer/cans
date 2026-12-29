#!/usr/bin/env python3
"""The Cloudflare Pages mirror's site: Cantainer's documentation and Can Hub in one tree.

    mirror.py state [--out FILE]
    mirror.py fetch --state FILE --work DIR
    mirror.py assemble --state FILE --work DIR --out SITE
    mirror.py check SITE
    mirror.py --self-test

Nothing is built here: both sites are taken as they were already built, checked and published.

- `state` says what is published now, and prints it as JSON: the commit of cantainer's gh-pages
  branch (what docs-publish.yml deploys from), and the Pages artifact of the newest successful
  `github-pages` deployment of this repository (what hub.yml deployed). With this tool's own
  files, that decides the whole site: the same state gives the same bytes. Needs git and gh.
- `fetch` gets both into DIR/docs and DIR/cans, the artifact checked against its digest.
- `assemble` writes SITE: the landing page, /docs/ and /cans/, robots.txt, llms.txt, the
  sitemaps, Cloudflare's _headers and _redirects, page-hashes.json and the key file for IndexNow,
  and mirror.json (the state, the versions and
  the number of cans; mirror/deploy.py compares it with the live one).
- `check` reads SITE as a visitor would: every internal link, canonical URLs, the catalog,
  Cloudflare's limits.

Files are copied byte for byte, but for HTML pages and sitemaps. In HTML pages, links to the two sites'
GitHub Pages addresses become links inside this site; visible text, scripts and everything else
stay. The two sites' sitemaps list this site's URLs, and the root's sitemap.xml points to both.
Each page
gets Cloudflare Web Analytics' script, and Can Hub's Content-Security-Policy allows it.
With canonical = "cloudflare" (mirror/mirror.toml), canonical links, og: URLs and structured
data name this site too. The signed catalog, its signature, the reports, feeds
and search indexes are never touched.

Python standard library only.
"""

import argparse
import hashlib
import html
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile

MIRROR = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(MIRROR.parent / "ci"))
import hub_indexnow  # noqa: E402
# What decides the assembled site besides the two sources. A change to any of them redeploys.
OWN_FILES = [MIRROR / "mirror.py", MIRROR.parent / "ci/hub_indexnow.py", MIRROR / "mirror.toml", *sorted((MIRROR / "root").iterdir())]
# _redirects takes 100 dynamic rules (with a *); a few are left free.
MAX_SPLATS = 90
MAX_REDIRECTS = 2000
STABLE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
VERSION = re.compile(r"^(dev|\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?)$")
NS = "http://www.sitemaps.org/schemas/sitemap/0.9"


class Refused(Exception):
    """The site can't be assembled, or must not be deployed; the message says why."""


def load_config(path=MIRROR / "mirror.toml"):
    with open(path, "rb") as f:
        c = tomllib.load(f)
    if c["mirror"]["canonical"] not in ("github", "cloudflare"):
        raise Refused(f"mirror.toml: canonical is {c['mirror']['canonical']!r}, not github or cloudflare")
    if not re.fullmatch(r"([0-9a-f]{32})?", c["mirror"]["analytics_token"]):
        raise Refused("mirror.toml: analytics_token must be 32 hexadecimal characters, or empty")
    if not hub_indexnow.KEY.match(c["mirror"]["indexnow_key"]):
        raise Refused("mirror.toml: indexnow_key must be 8 to 128 lowercase hexadecimal characters")
    for url in (c["mirror"]["url"], c["docs"]["source"], c["cans"]["source"]):
        if not (url.startswith("https://") and url.endswith("/")):
            raise Refused(f"mirror.toml: {url!r} must start with https:// and end with /")
    return c


# --- state and fetch -------------------------------------------------------------------------


def run(*cmd, **kw):
    out = subprocess.run(cmd, text=True, capture_output=True, **kw)
    if out.returncode != 0:
        raise Refused(f"{' '.join(cmd)} failed:\n{out.stderr.strip()}")
    return out.stdout


def gh(path):
    return json.loads(run("gh", "api", path))


def pick_artifact(deployments, statuses_of, artifacts_of):
    """The Pages artifact GitHub Pages serves now: the one uploaded by the run of the newest
    successful deployment, before that deployment succeeded."""
    for d in deployments:
        # A deployment that was replaced has `inactive` on top of its `success`; one that
        # failed or is still running has no `success` at all.
        done = next((s for s in statuses_of(d["id"]) if s["state"] == "success"), None)
        if not done:
            continue
        m = re.search(r"/actions/runs/(\d+)", done.get("log_url") or "")
        if not m:
            raise Refused(f"deployment {d['id']} doesn't say which run made it")
        found = [a for a in artifacts_of(m[1])
                 if a["name"] == "github-pages" and a["created_at"] <= done["created_at"]]
        if not found:
            raise Refused(f"run {m[1]} deployed Can Hub but has no Pages artifact")
        a = max(found, key=lambda a: a["created_at"])
        if a["expired"]:
            raise Refused(f"the Pages artifact of run {m[1]} has expired: run hub.yml "
                          "(gh workflow run hub.yml), which publishes Can Hub and a new one")
        return {"run": int(m[1]), "artifact": a["id"], "digest": a["digest"]}
    raise Refused("Can Hub has no successful github-pages deployment")


def tool_digest(files=None):
    h = hashlib.sha256()
    for f in files or OWN_FILES:
        h.update(f.name.encode() + b"\0" + hashlib.sha256(f.read_bytes()).digest())
    return h.hexdigest()


def read_state(config):
    docs, cans = config["docs"], config["cans"]
    line = run("git", "ls-remote", "--exit-code", docs["repository"], f"refs/heads/{docs['branch']}")
    repo = cans["repository"]
    picked = pick_artifact(
        gh(f"repos/{repo}/deployments?environment=github-pages&per_page=30"),
        lambda i: gh(f"repos/{repo}/deployments/{i}/statuses?per_page=30"),
        lambda r: gh(f"repos/{repo}/actions/runs/{r}/artifacts?per_page=100")["artifacts"],
    )
    return {"docs": line.split()[0], "cans": picked, "tool": tool_digest()}


def unpack_artifact(archive, digest, out):
    """A Pages artifact (a zip holding artifact.tar) into `out`: plain files only."""
    got = "sha256:" + hashlib.sha256(archive.read_bytes()).hexdigest()
    if got != digest:
        raise Refused(f"the Pages artifact is {got}, not {digest}")
    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(archive) as z:
            z.extract("artifact.tar", tmp)
        with tarfile.open(pathlib.Path(tmp) / "artifact.tar") as t:
            members = t.getmembers()
            odd = [m.name for m in members if not (m.isfile() or m.isdir())]
            if odd:
                raise Refused(f"the Pages artifact holds something other than files: {odd[:3]}")
            t.extractall(out, members=members, filter="data")


def fetch(config, state, work):
    work.mkdir(parents=True, exist_ok=True)
    docs, cans = work / "docs", work / "cans"
    for d in (docs, cans):
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir()
    run("git", "init", "--quiet", str(docs))
    run("git", "-C", str(docs), "fetch", "--quiet", "--depth", "1", config["docs"]["repository"], state["docs"])
    run("git", "-C", str(docs), "-c", "core.autocrlf=false", "checkout", "--quiet", "FETCH_HEAD")
    shutil.rmtree(docs / ".git")
    archive = work / "cans.zip"
    with open(archive, "wb") as f:
        path = f"repos/{config['cans']['repository']}/actions/artifacts/{state['cans']['artifact']}/zip"
        if subprocess.run(["gh", "api", path], stdout=f).returncode != 0:
            raise Refused("couldn't download Can Hub's Pages artifact")
    unpack_artifact(archive, state["cans"]["digest"], cans)


# --- rewriting pages -------------------------------------------------------------------------

# A script or style element with its body, a comment, or one start tag. Bodies and comments are
# matched so that what looks like a tag inside them is left alone.
TOKEN = re.compile(
    r"""<!--.*?-->
      | (?P<raw><(?P<rawname>script|style)\b(?P<rawattrs>(?:[^>"']|"[^"]*"|'[^']*')*)>)(?P<body>.*?)(?P<end></(?P=rawname)\s*>)
      | <(?P<name>[a-zA-Z][\w-]*)\b(?P<attrs>(?:[^>"']|"[^"]*"|'[^']*')*)>""",
    re.S | re.I | re.X,
)
ATTR = re.compile(r"""(?P<name>[^\s"'>/=]+)\s*=\s*(?:"(?P<dq>[^"]*)"|'(?P<sq>[^']*)'|(?P<bare>[^\s"'>]+))""")


def attributes(text):
    """{name: unescaped value}, names in lower case; the first of a repeated name counts."""
    out = {}
    for m in ATTR.finditer(text):
        value = next(v for v in (m["dq"], m["sq"], m["bare"]) if v is not None)
        out.setdefault(m["name"].lower(), html.unescape(value))
    return out


# Cloudflare Web Analytics: the script, and where it reports to.
BEACON = "https://static.cloudflareinsights.com/beacon.min.js"
BEACON_REPORTS = "https://cloudflareinsights.com"


def allow_beacon(policy):
    """A Content-Security-Policy that also lets the analytics script load and report."""
    out = []
    for d in policy.split(";"):
        name = d.split()[0] if d.split() else ""
        out.append(d + {"script-src": f" {BEACON}", "connect-src": f" {BEACON_REPORTS}"}.get(name, ""))
    return ";".join(out)


class Rewriter:
    """Where the two sites' addresses go: links into this site, canonical URLs as configured."""

    def __init__(self, config):
        self.base = config["mirror"]["url"]
        self.move_canonical = config["mirror"]["canonical"] == "cloudflare"
        self.analytics = config["mirror"]["analytics_token"]
        self.sites = []  # (address on GitHub Pages, its path there, its prefix here)
        for site in (config["docs"], config["cans"]):
            source = site["source"]
            self.sites.append((source, urllib.parse.urlsplit(source).path, site["prefix"]))

    def local(self, url):
        """The path on this site for a link to either site (absolute, or by its path on
        GitHub Pages), or None for any other link."""
        for source, path, prefix in self.sites:
            for start in (source, path):
                if url.startswith(start):
                    return "/" + prefix + url[len(start):]
                bare = start[:-1]
                if url == bare or url.startswith((bare + "?", bare + "#")):
                    return "/" + prefix + url[len(bare):]
        return None

    def canonical(self, text):
        """`text` with every address of the two sites' pages as this site's."""
        for source, _, prefix in self.sites:
            text = text.replace(source, self.base + prefix)
        return text

    def _tag(self, name, attrs):
        values = attributes(attrs)
        rel = values.get("rel", "").lower().split()
        prop = (values.get("property") or values.get("name") or "").lower()

        def new(attr, value):
            if (name == "link" and attr == "href" and "canonical" in rel) or (
                name == "meta" and attr == "content" and prop in ("og:url", "og:image", "twitter:image")
            ):
                return self.canonical(value) if self.move_canonical else None
            if attr in ("href", "src", "action", "poster"):
                return self.local(value)
            if self.analytics and attr == "content" and values.get("http-equiv", "").lower() == "content-security-policy":
                return allow_beacon(value)
            return None

        def replace(m):
            old = next(v for v in (m["dq"], m["sq"], m["bare"]) if v is not None)
            value = new(m["name"].lower(), html.unescape(old))
            if value is None or value == html.unescape(old):
                return m[0]
            return f'{m["name"]}="{html.escape(value, quote=True)}"'

        return ATTR.sub(replace, attrs)

    def page(self, text):
        def replace(m):
            if m["raw"]:
                name, attrs, body = m["rawname"], m["rawattrs"], m["body"]
                values = attributes(attrs)
                kind = values.get("type", "").lower()
                # The theme's settings: on a 404 page, `base` is the site's path. Not a script
                # that runs, so no Content-Security-Policy hash covers it.
                if values.get("id") == "__config" and kind == "application/json":
                    body = self._config(body)
                elif kind == "application/ld+json" and self.move_canonical:
                    body = self.canonical(body)
                return f"<{name}{self._tag(name.lower(), attrs)}>{body}{m['end']}"
            if m["name"]:
                return f"<{m['name']}{self._tag(m['name'].lower(), m['attrs'])}>"
            return m[0]

        return self.measured(TOKEN.sub(replace, text))

    def measured(self, text):
        """The page with the analytics script at its end."""
        if not self.analytics:
            return text
        head, end, tail = text.rpartition("</body>")
        if not end:
            raise Refused("a page has no </body> to put the analytics script before")
        token = json.dumps({"token": self.analytics})
        return f"{head}<script type=\"module\" src=\"{BEACON}\" data-cf-beacon='{token}'></script>\n{end}{tail}"

    def _config(self, body):
        def replace(m):
            path = self.local(json.loads(m[2]))
            return m[1] + json.dumps(path) if path else m[0]

        return re.sub(r'("(?:base|search)":\s*)("(?:[^"\\]|\\.)*")', replace, body)


# --- assembling ------------------------------------------------------------------------------


def files_in(root):
    """Every file under `root`, as sorted relative paths with /; a symlink is refused."""
    out = []
    for d, dirs, names in os.walk(root):
        for n in dirs + names:
            if os.path.islink(os.path.join(d, n)):
                raise Refused(f"{os.path.relpath(os.path.join(d, n), root)} is a symbolic link")
        out += [os.path.relpath(os.path.join(d, n), root).replace(os.sep, "/") for n in names]
    return sorted(out)


def version_key(v):
    """Oldest first; a prerelease before its release, dev after everything."""
    if v == "dev":
        return (1,)
    core, _, pre = v.partition("-")
    return (0, tuple(int(x) for x in core.split(".")), pre == "", pre)


def split_versions(counts, latest, budget):
    """(kept, left out): versions of the documentation that fit in `budget` files, the oldest
    left out first. `latest` and dev always stay; latest counts twice, for /docs/latest/."""
    kept = sorted(counts, key=version_key, reverse=True)
    total = sum(counts.values()) + counts[latest]
    out = []
    for v in sorted(counts, key=version_key):
        if total <= budget:
            break
        if v in (latest, "dev"):
            continue
        total -= counts[v]
        kept.remove(v)
        out.append(v)
    if total > budget:
        raise Refused(f"the newest documentation and Can Hub alone need {total - budget} files "
                      "more than Cloudflare Pages takes (mirror.toml, limits.max_files)")
    return kept, sorted(out, key=version_key, reverse=True)


def redirects(left_out, config):
    """_redirects: versions that are only on GitHub Pages. Whole versions while there are
    dynamic rules left, then only each version's home page."""
    source, prefix = config["docs"]["source"], config["docs"]["prefix"]
    static, dynamic = [], []
    for i, v in enumerate(left_out):
        static += [f"/{prefix}{v} {source}{v}/ 302", f"/{prefix}{v}/ {source}{v}/ 302"]
        if i < MAX_SPLATS:
            dynamic.append(f"/{prefix}{v}/* {source}{v}/:splat 302")
    if len(static) > MAX_REDIRECTS:
        raise Refused(f"{len(left_out)} documentation versions left out: too many for _redirects")
    return "".join(line + "\n" for line in static + dynamic)


HEADERS = """/*
  X-Frame-Options: DENY
  Permissions-Policy: camera=(), geolocation=(), microphone=()
/
  Content-Security-Policy: default-src 'none'; script-src 'none'; connect-src 'none'; style-src 'self'; img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'
"""


def headers(config):
    if not config["mirror"]["analytics_token"]:
        return HEADERS
    return HEADERS.replace("script-src 'none'", f"script-src {BEACON}").replace("connect-src 'none'", f"connect-src {BEACON_REPORTS}")


def sitemap_index(urls):
    return ('<?xml version="1.0" encoding="UTF-8"?>\n' + f'<sitemapindex xmlns="{NS}">\n'
            + "".join(f"  <sitemap><loc>{html.escape(u)}</loc></sitemap>\n" for u in urls) + "</sitemapindex>\n")


def page_hashes(out, base):
    """{URL: hash of what the page says} of the pages IndexNow hears about: the landing page,
    `latest` and Can Hub. dev and old versions tell search engines to look at `latest`."""
    hashes = {}
    for n in files_in(out):
        name = n.rsplit("/", 1)[-1]
        if name != "index.html" or not (n == name or n.startswith(("docs/latest/", "cans/"))):
            continue
        text = (out / n).read_text(encoding="utf-8")
        # The landing page is all content; a hub or documentation page has a menu around it.
        hashes[base + n[: -len(name)]] = (
            hashlib.sha256(text.encode()).hexdigest() if n == name else hub_indexnow.page_hash(text))
    return hashes


def llms_txt(config, latest, cans):
    base = config["mirror"]["url"]
    primary = config["mirror"]["canonical"]
    where = {"github": "GitHub Pages, which this site mirrors", "cloudflare": "this site"}[primary]
    return f"""# Cantainer

> Cantainer runs each program with only the files, network and programs it declares, enforced by the kernel. No daemon, no root. Can Hub is its catalog of signed, ready-to-run programs.

The canonical pages are on {where}.

## Documentation (version {latest})

- [Documentation index]({base}docs/latest/llms.txt): every page, with a summary
- [Documentation in one file]({base}docs/latest/llms-full.txt)
- [Published versions]({base}docs/versions.json)

## Can Hub ({cans} cans)

- [Can Hub index]({base}cans/llms.txt): every can, with a summary
- [Can Hub in one file]({base}cans/llms-full.txt)
- [Catalog]({base}cans/index.json): JSON, the format is in the documentation's reference
- [The catalog's signature]({base}cans/index.json.sigstore.json): a Sigstore bundle
- [New cans and versions]({base}cans/feed.xml): Atom feed
"""


def copy_tree(source, names, target, rewriter, sitemap):
    for name in names:
        dst = target / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        data = (source / name).read_bytes()
        if name.endswith(".html"):
            data = rewriter.page(data.decode("utf-8")).encode("utf-8")
        elif name == sitemap:
            data = rewriter.canonical(data.decode("utf-8")).encode("utf-8")
        dst.write_bytes(data)


def read_versions(docs):
    """versions.json, checked against the tree: ([version], the version `latest` names)."""
    listed = json.loads((docs / "versions.json").read_text())
    versions = [v["version"] for v in listed]
    for v in versions:
        if not VERSION.match(v):
            raise Refused(f"versions.json names an odd version, {v!r}")
        if not (docs / v / "index.html").is_file():
            raise Refused(f"versions.json lists {v}, which has no pages")
    latest = [v["version"] for v in listed if "latest" in v.get("aliases", [])]
    if len(latest) != 1:
        raise Refused(f"versions.json gives `latest` to {latest or 'no version'}")
    return versions, latest[0]


def assemble(config, state, work, out):
    docs, cans = work / "docs", work / "cans"
    versions, latest = read_versions(docs)
    # mike's alias is a symbolic link; Cloudflare gets a copy.
    link = docs / "latest"
    if link.is_symlink():
        if os.readlink(link).rstrip("/") != latest:
            raise Refused(f"`latest` links to {os.readlink(link)}, versions.json says {latest}")
        link.unlink()
    elif link.exists():
        shutil.rmtree(link)
    catalog = json.loads((cans / "index.json").read_text())
    if not catalog.get("cans"):
        raise Refused("Can Hub's index.json lists no cans")

    by_version = {v: files_in(docs / v) for v in versions}
    top = [n for n in os.listdir(docs) if (docs / n).is_file() and not n.startswith(".")]
    hub = files_in(cans)
    root = {p.name: p for p in sorted((MIRROR / "root").iterdir())}
    generated = ["robots.txt", "llms.txt", "sitemap.xml", "sitemap-root.xml", "mirror.json", "_headers", "_redirects",
                 "page-hashes.json", "KEY.txt"]
    rest = len(top) + len(hub) + len(root) + len(generated)
    kept, left_out = split_versions({v: len(f) for v, f in by_version.items()}, latest,
                                    config["limits"]["max_files"] - rest)

    if out.exists():
        shutil.rmtree(out)
    rewriter = Rewriter(config)
    docs_out, cans_out = out / config["docs"]["prefix"], out / config["cans"]["prefix"]
    copy_tree(docs, top, docs_out, rewriter, "sitemap.xml")
    for v in kept:
        copy_tree(docs / v, by_version[v], docs_out / v, rewriter, None)
    copy_tree(docs / latest, by_version[latest], docs_out / "latest", rewriter, None)
    copy_tree(cans, hub, cans_out, rewriter, "sitemap.xml")

    base = config["mirror"]["url"]
    values = {"url": base, "latest": latest, "cans": str(len(catalog["cans"])),
              "docs_source": config["docs"]["source"], "cans_source": config["cans"]["source"]}
    for name, path in root.items():
        data = path.read_bytes()
        if name.endswith(".html"):
            text = data.decode("utf-8")
            for key, value in values.items():
                text = text.replace("{" + key + "}", html.escape(value, quote=True))
            data = rewriter.measured(text).encode("utf-8")
        (out / name).write_bytes(data)
    maps = [f"{base}sitemap-root.xml"] + [f"{base}{config[s]['prefix']}sitemap.xml" for s in ("docs", "cans")]
    texts = {
        "robots.txt": f"User-agent: *\nAllow: /\n\nSitemap: {base}sitemap.xml\n",
        "llms.txt": llms_txt(config, latest, len(catalog["cans"])),
        "sitemap.xml": sitemap_index(maps),
        "sitemap-root.xml": '<?xml version="1.0" encoding="UTF-8"?>\n'
                            f'<urlset xmlns="{NS}">\n  <url><loc>{base}</loc></url>\n</urlset>\n',
        "_headers": headers(config),
        "_redirects": redirects(left_out, config),
        "mirror.json": json.dumps({
            "mirror_version": 1,
            "state": state,
            "canonical": config["mirror"]["canonical"],
            "docs": {"latest": latest, "versions": kept, "on_github_pages_only": left_out},
            "cans": {"count": len(catalog["cans"]), "generated": catalog.get("generated"),
                     "index_sha256": hashlib.sha256((cans / "index.json").read_bytes()).hexdigest()},
        }, indent=2) + "\n",
    }
    key = config["mirror"]["indexnow_key"]
    texts[f"{key}.txt"] = key + "\n"
    texts["page-hashes.json"] = json.dumps(page_hashes(out, base), indent=0, sort_keys=True) + "\n"
    for name, text in texts.items():
        (out / name).write_text(text, encoding="utf-8")


# --- checking --------------------------------------------------------------------------------


def page_facts(text):
    """(links, canonical URLs) of a page: every href and src outside comments and scripts."""
    links, canonical = [], []
    for m in TOKEN.finditer(text):
        name = (m["rawname"] or m["name"] or "").lower()
        if not name:
            continue
        a = attributes(m["rawattrs"] if m["raw"] else m["attrs"])
        if name == "link" and "canonical" in a.get("rel", "").lower().split():
            canonical.append(a.get("href", ""))
            continue
        links += [a[k] for k in ("href", "src") if a.get(k)]
    return links, canonical


def resolve(site_files, dirs, page, url, base):
    """None if `url` on `page` leaves the site or is served by it; else the missing path."""
    url = urllib.parse.urljoin(base + re.sub(r"(^|/)index\.html$", r"\1", page), url.strip())
    if not url.startswith(base):
        return None
    path = urllib.parse.unquote(urllib.parse.urlsplit(url).path).lstrip("/")
    if path == "" or path.endswith("/"):
        return None if path + "index.html" in site_files else path
    if path in site_files or path in dirs or path + ".html" in site_files:
        return None
    return path


def check(config, site):
    """(errors, warnings) of an assembled site."""
    errors, warnings = [], []
    base = config["mirror"]["url"]
    rewriter = Rewriter(config)
    mirror = json.loads((site / "mirror.json").read_text())
    names = files_in(site)
    files = set(names)
    dirs = {n[: -len("/index.html")] for n in names if n.endswith("/index.html")}
    left_out = tuple(f"{config['docs']['prefix']}{v}" for v in mirror["docs"]["on_github_pages_only"])
    limits = config["limits"]

    if len(names) > limits["max_files"]:
        errors.append(f"{len(names)} files; at most {limits['max_files']}")
    for n in names:
        size = (site / n).stat().st_size
        if size > limits["max_file_bytes"]:
            errors.append(f"{n} is {size} bytes; Cloudflare takes at most {limits['max_file_bytes']}")
        elif size > 0.8 * limits["max_file_bytes"]:
            warnings.append(f"{n} is {size} bytes, close to Cloudflare's {limits['max_file_bytes']}")
    for n in ["index.html", "404.html", "robots.txt", "llms.txt", "docs/index.html", "docs/versions.json",
              "docs/latest/index.html", "docs/latest/llms.txt", "favicon.ico", "cans/index.html", "cans/index.json",
              "cans/index.json.sigstore.json", "cans/llms.txt", "cans/feed.xml", "cans/sitemap.xml"]:
        if n not in files:
            errors.append(f"{n} is missing")

    # Where a page's canonical URL may point: the copy that search engines should index.
    if rewriter.move_canonical:
        allowed = {"docs/": base + "docs/latest/", "cans/": base + "cans/"}
    else:
        allowed = {"docs/": config["docs"]["source"] + "latest/", "cans/": config["cans"]["source"]}
    # A broken link in an old version was broken when it was published: only `latest` and dev
    # keep their pages, and old versions link to `latest`. The newest pages must be whole.
    strict = ("docs/latest/", "docs/dev/", "cans/")
    old = 0
    for n in names:
        if not n.endswith(".html"):
            continue
        text = (site / n).read_text(encoding="utf-8")
        links, canonical = page_facts(text)
        if text.count(BEACON + '"') != (1 if rewriter.analytics else 0):
            errors.append(f"{n}: the analytics script is there {text.count(BEACON + chr(34))} times")
        csp = re.search(r'http-equiv="Content-Security-Policy" content="([^"]*)"', text)
        if csp and rewriter.analytics and not (BEACON in csp[1] and BEACON_REPORTS in csp[1]):
            errors.append(f"{n}: its Content-Security-Policy blocks the analytics script")
        problems = []
        for url in links:
            missing = resolve(files, dirs, n, url, base)
            if missing is not None and not missing.startswith(left_out or ("\0",)):
                problems.append(f"{n}: {url} isn't on the site")
            elif any(url.startswith(source) for source, _, _ in rewriter.sites) and "/" in n:
                errors.append(f"{n}: {url} leaves this site for GitHub Pages")
        if "/" not in n or n.startswith(strict):
            errors += problems
        else:
            old += len(problems)
        is_404 = n.rsplit("/", 1)[-1] == "404.html"
        prefix = next((p for p in allowed if n.startswith(p)), None)
        if prefix is None:
            want = [] if is_404 else [base]
            if canonical != want:
                errors.append(f"{n}: canonical is {canonical}, not {want}")
        elif len(canonical) > 1 or (not canonical and not is_404):
            errors.append(f"{n}: {len(canonical)} canonical URLs")
        elif canonical and not canonical[0].startswith(allowed[prefix]):
            errors.append(f"{n}: canonical {canonical[0]} isn't under {allowed[prefix]}")
        elif canonical and n.startswith("cans/") and not is_404 \
                and canonical[0] != allowed[prefix] + n[len("cans/"):-len("index.html")]:
            errors.append(f"{n}: canonical {canonical[0]} is another page")
    if old:
        warnings.append(f"{old} links in old documentation versions lead nowhere, as on GitHub Pages")

    for n in ("sitemap.xml", "sitemap-root.xml", "docs/sitemap.xml", "cans/sitemap.xml"):
        if n in files:
            locs = [e.text or "" for e in ET.parse(site / n).iter(f"{{{NS}}}loc")]
            if not locs:
                errors.append(f"{n} lists nothing")
            for url in locs:
                if url.startswith(base) and resolve(files, dirs, "index.html", url, base) is not None:
                    errors.append(f"{n}: {url} isn't on the site")
                elif not url.startswith({"docs/sitemap.xml": base + "docs/latest/",
                                         "cans/sitemap.xml": base + "cans/"}.get(n, base)):
                    errors.append(f"{n}: {url} doesn't belong in it")
    listed = [v["version"] for v in json.loads((site / "docs/versions.json").read_text())]
    for v in listed:
        if f"docs/{v}/index.html" not in files and v not in mirror["docs"]["on_github_pages_only"]:
            errors.append(f"documentation version {v} is missing")
    index = (site / "cans/index.json").read_bytes()
    if hashlib.sha256(index).hexdigest() != mirror["cans"]["index_sha256"]:
        errors.append("cans/index.json isn't the published catalog")
    return errors, warnings


# --- self-test -------------------------------------------------------------------------------


def self_test():
    c = load_config()
    c["mirror"].update(canonical="github", analytics_token="")
    moved = json.loads(json.dumps(c))
    moved["mirror"]["canonical"] = "cloudflare"
    gh_docs, gh_cans, base = c["docs"]["source"], c["cans"]["source"], c["mirror"]["url"]
    r, m = Rewriter(c), Rewriter(moved)

    # Links move into the site; look-alikes and other sites don't.
    for url, want in [
        (gh_docs + "latest/faq/#x", "/docs/latest/faq/#x"), (gh_docs[:-1], "/docs/"), ("/cantainer/0.0.1/a.css", "/docs/0.0.1/a.css"),
        (gh_cans + "gitleaks/", "/cans/gitleaks/"), ("/cans/", "/cans/"), (gh_cans[:-1] + "?q=1", "/cans/?q=1"),
        ("https://cantainer.github.io/packages/", None), ("https://cantainer.github.io/cantainers/", None),
        ("../faq/", None), ("https://github.com/cantainer/cantainer/", None), ("/cantainer-x", None),
    ]:
        assert r.local(url) == want, (url, r.local(url))

    page = (f'<head><link rel="canonical" href="{gh_docs}latest/"><meta property="og:url" content="{gh_docs}latest/">'
            f'<link href=/cantainer/0.0.1/x.css rel=stylesheet>'
            f'<script id="__config" type="application/json">{{"base":"/cantainer/0.0.1","search":"../s.js"}}</script>'
            f'<script>var a="<a href=\\"{gh_docs}\\">"</script><script type="application/ld+json">{{"url":"{gh_docs}latest/"}}</script></head>'
            f'<!-- <a href="{gh_docs}"> --><a title="a > b" href="{gh_docs}latest/?a=1&amp;b=2">{gh_docs}</a>'
            f"<a href='{gh_cans}'>x</a><code>&lt;a href=\"{gh_docs}\"&gt;</code>")
    got = r.page(page)
    assert f'<link rel="canonical" href="{gh_docs}latest/">' in got
    assert f'content="{gh_docs}latest/"' in got and f'{{"url":"{gh_docs}latest/"}}' in got
    assert '<link href="/docs/0.0.1/x.css" rel=stylesheet>' in got
    assert '"base":"/docs/0.0.1","search":"../s.js"' in got.replace('": "', '":"'), got
    assert f'<script>var a="<a href=\\"{gh_docs}\\">"</script>' in got, "a script's text changed"
    assert f'<!-- <a href="{gh_docs}"> -->' in got
    assert f'<a title="a > b" href="/docs/latest/?a=1&amp;b=2">{gh_docs}</a>' in got
    assert '<a href="/cans/">x</a>' in got and f'&lt;a href="{gh_docs}"&gt;' in got
    assert r.page(got) == got, "rewriting twice changes the page"
    got = m.page(page)
    assert f'<link rel="canonical" href="{base}docs/latest/">' in got and f'content="{base}docs/latest/"' in got
    assert f'{{"url":"{base}docs/latest/"}}' in got and f'<script>var a="<a href=\\"{gh_docs}\\">"</script>' in got

    # Analytics: one script at the end, allowed by the page's own policy; nothing else in it moves.
    c["mirror"]["analytics_token"] = moved["mirror"]["analytics_token"] = "ab" * 16
    policy = "default-src 'self'; script-src 'self' 'sha256-x'; connect-src 'self'; object-src 'none'"
    got = Rewriter(c).page(f'<head><meta http-equiv="Content-Security-Policy" content="{policy}"></head><body><p>x</p></body>')
    assert got.count(BEACON + '"') == 1 and got.endswith("""data-cf-beacon='{"token": "%s"}'></script>\n</body>""" % ("ab" * 16)), got
    assert allow_beacon(policy) == (f"default-src 'self'; script-src 'self' 'sha256-x' {BEACON}; "
                                    f"connect-src 'self' {BEACON_REPORTS}; object-src 'none'")
    assert html.escape(allow_beacon(policy)) in got
    assert f"script-src {BEACON}; connect-src {BEACON_REPORTS};" in headers(c)
    off = {"mirror": {"analytics_token": ""}}
    assert "script-src 'none'; connect-src 'none';" in headers(off) and Rewriter({**c, **{"mirror": {**c["mirror"], **off["mirror"]}}}).page("<p>x</p>") == "<p>x</p>"
    try:
        Rewriter(c).page("<p>no body</p>")
        raise AssertionError("a page without </body> passed")
    except Refused:
        pass

    # Versions: the oldest go first; dev and latest stay.
    counts = {"dev": 10, "0.0.9": 10, "0.0.10": 10, "0.0.11": 10, "0.0.12-rc.1": 10}
    assert split_versions(counts, "0.0.11", 60) == (["dev", "0.0.12-rc.1", "0.0.11", "0.0.10", "0.0.9"], [])
    assert split_versions(counts, "0.0.11", 45) == (["dev", "0.0.12-rc.1", "0.0.11"], ["0.0.10", "0.0.9"])
    try:
        split_versions(counts, "0.0.11", 20)
        raise AssertionError("too small a budget passed")
    except Refused:
        pass
    rules = redirects([f"0.0.{i}" for i in range(200, 0, -1)], c).splitlines()
    assert rules[0] == f"/docs/0.0.200 {gh_docs}0.0.200/ 302" and len(rules) == 400 + MAX_SPLATS
    assert rules[400] == f"/docs/0.0.200/* {gh_docs}0.0.200/:splat 302"

    # The deployment that counts: the newest successful one, and its own artifact.
    deployments = [{"id": 3}, {"id": 2}, {"id": 1}]
    ok = {"state": "success", "created_at": "2026-01-02T00:00:00Z", "log_url": "https://github.com/o/r/actions/runs/22/job/1"}
    statuses = {3: [{"state": "failure"}], 2: [{"state": "inactive"}, ok], 1: [ok]}

    def artifact(i, at, **kw):
        return {"id": i, "name": "github-pages", "created_at": at, "expired": False, "digest": f"sha256:{i}", **kw}

    arts = [artifact(7, "2026-01-01T00:00:00Z"), artifact(8, "2026-01-01T12:00:00Z"), artifact(9, "2026-01-03T00:00:00Z")]
    assert pick_artifact(deployments, statuses.get, lambda r: arts) == {"run": 22, "artifact": 8, "digest": "sha256:8"}
    for bad in ([], [artifact(7, "2026-01-01T00:00:00Z", expired=True)]):
        try:
            pick_artifact(deployments, statuses.get, lambda r: bad)
            raise AssertionError("a missing or expired artifact passed")
        except Refused:
            pass

    # A small site, assembled and checked in both modes, then broken in each way.
    def html_page(canonical, body=""):
        return f'<html><head><link rel="canonical" href="{canonical}"></head><body>{body}</body></html>'

    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)

        def sources():
            shutil.rmtree(tmp / "work", ignore_errors=True)
            d, k = tmp / "work/docs", tmp / "work/cans"
            for v in ("dev", "0.0.2", "0.0.1"):
                for p in ("", "getting-started/install/", "getting-started/first-cant/", "security/", "guides/using-cans/"):
                    (d / v / p).mkdir(parents=True, exist_ok=True)
                    (d / v / p / "index.html").write_text(html_page(
                        gh_docs + "latest/" + p, f'<a href="{gh_cans}one/">c</a><a href="{gh_docs}latest/">l</a>'))
                (d / v / "llms.txt").write_text("x")
                (d / v / "llms-full.txt").write_text("x")
                (d / v / "404.html").write_text(html_page(gh_docs + "latest/404.html", f'<a href="/cantainer/{v}/">h</a>'))
            (d / "latest").symlink_to("0.0.2")
            (d / "versions.json").write_text(json.dumps([
                {"version": "dev", "aliases": []}, {"version": "0.0.2", "aliases": ["latest"]}, {"version": "0.0.1", "aliases": []}]))
            (d / "index.html").write_text(html_page(gh_docs + "latest/", '<a href="latest/">l</a>'))
            (d / "sitemap.xml").write_text(f'<urlset xmlns="{NS}"><url><loc>{gh_docs}latest/</loc></url></urlset>')
            (k / "one").mkdir(parents=True)
            (k / "index.html").write_text(html_page(gh_cans, '<a href="one/">1</a>'))
            (k / "one/index.html").write_text(html_page(gh_cans + "one/", f'<a href="{gh_docs}latest/security/">s</a>'))
            (k / "404.html").write_text('<body><a href="/cans/">h</a></body>')
            (k / "index.json").write_text('{"generated": "t", "cans": [{"name": "one"}]}')
            for n in ("index.json.sigstore.json", "llms.txt", "llms-full.txt", "feed.xml"):
                (k / n).write_text(gh_cans)
            (k / "sitemap.xml").write_text(f'<urlset xmlns="{NS}"><url><loc>{gh_cans}one/</loc></url></urlset>')

        state = {"docs": "d", "cans": {"run": 1}, "tool": "t"}
        site = tmp / "site"
        for cfg in (c, moved):
            sources()
            assemble(cfg, state, tmp / "work", site)
            errors, warnings = check(cfg, site)
            assert errors == [] and warnings == [], (errors, warnings)
            for n in ("index.json", "index.json.sigstore.json", "feed.xml"):
                assert (site / "cans" / n).read_bytes() == (tmp / "work/cans" / n).read_bytes(), n
            assert (site / "docs/latest/index.html").read_text() == (site / "docs/0.0.2/index.html").read_text()
            hashes = json.loads((site / "page-hashes.json").read_text())
            assert {base, base + "docs/latest/", base + "cans/one/"} <= set(hashes), hashes
            assert not any("/0.0." in u or "/dev/" in u or "404" in u for u in hashes), hashes
            assert (site / (cfg["mirror"]["indexnow_key"] + ".txt")).is_file()
            maps = (site / "sitemap.xml").read_text()
            assert all(f"<loc>{base}{n}</loc>" in maps for n in ("sitemap-root.xml", "docs/sitemap.xml", "cans/sitemap.xml"))
            assert f"<loc>{base}cans/one/</loc>" in (site / "cans/sitemap.xml").read_text()
            assert f"<loc>{base}docs/latest/</loc>" in (site / "docs/sitemap.xml").read_text()
        # A github-mode tree isn't valid as the primary site, and the reverse.
        assert check(c, site)[0], "the wrong canonical URLs passed"

        def broken(change, want):
            sources()
            assemble(c, state, tmp / "work", site)
            change()
            errors = check(c, site)[0]
            assert any(want in e for e in errors), (want, errors)

        broken(lambda: (site / "cans/one/index.html").unlink(), "isn't on the site")
        broken(lambda: (site / "cans/404.html").write_text("<body></body>"), "analytics script is there 0 times")
        broken(lambda: (site / "404.html").unlink(), "404.html is missing")
        broken(lambda: (site / "cans/index.json").write_text("{}"), "isn't the published catalog")
        broken(lambda: (site / "docs/latest/index.html").write_text(html_page(base)), "isn't under")
        broken(lambda: (site / "docs/latest/index.html").write_text(html_page(gh_docs + "latest/", f'<a href="{gh_docs}">x</a>')), "leaves this site")
        broken(lambda: (site / "cans/sitemap.xml").write_text(f'<urlset xmlns="{NS}"><url><loc>{gh_cans}one/</loc></url></urlset>'), "doesn't belong in it")
        broken(lambda: (site / "cans/sitemap.xml").write_text(f'<urlset xmlns="{NS}"><url><loc>{base}cans/two/</loc></url></urlset>'), "isn't on the site")
        broken(lambda: shutil.rmtree(site / "docs/0.0.1"), "version 0.0.1 is missing")

        # Over the budget: 0.0.1 goes to GitHub Pages, its URLs redirect.
        sources()
        small = json.loads(json.dumps(c))
        assemble(c, state, tmp / "work", site)
        small["limits"]["max_files"] = len(files_in(site)) - 1
        sources()
        assemble(small, state, tmp / "work", site)
        assert json.loads((site / "mirror.json").read_text())["docs"]["on_github_pages_only"] == ["0.0.1"]
        assert "/docs/0.0.1/* " in (site / "_redirects").read_text() and not (site / "docs/0.0.1").exists()
        assert check(small, site)[0] == []

        # Refused: a link where files belong, `latest` that disagrees, an empty catalog.
        for change in (
            lambda: (tmp / "work/cans/x").symlink_to("/etc/passwd"),
            lambda: ((tmp / "work/docs/latest").unlink(), (tmp / "work/docs/latest").symlink_to("0.0.1")),
            lambda: (tmp / "work/cans/index.json").write_text('{"cans": []}'),
        ):
            sources()
            change()
            try:
                assemble(c, state, tmp / "work", site)
                raise AssertionError("a bad source passed")
            except Refused:
                pass

        # An artifact: checked against its digest, plain files only.
        def artifact_zip(member):
            with tarfile.open(tmp / "artifact.tar", "w") as t:
                t.addfile(member)
            with zipfile.ZipFile(tmp / "a.zip", "w") as z:
                z.write(tmp / "artifact.tar", "artifact.tar")
            return "sha256:" + hashlib.sha256((tmp / "a.zip").read_bytes()).hexdigest()

        unpack_artifact(tmp / "a.zip", artifact_zip(tarfile.TarInfo("./index.html")), tmp / "un")
        assert (tmp / "un/index.html").is_file()
        link = tarfile.TarInfo("x")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        for digest in ("sha256:0", artifact_zip(link)):
            try:
                unpack_artifact(tmp / "a.zip", digest, tmp / "un2")
                raise AssertionError("a bad artifact passed")
            except Refused:
                pass
    print("mirror.py: self-test passed")


def main():
    if sys.argv[1:] == ["--self-test"]:
        return self_test()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("state")
    p.add_argument("--out", type=pathlib.Path)
    p = sub.add_parser("fetch")
    p.add_argument("--state", type=pathlib.Path, required=True)
    p.add_argument("--work", type=pathlib.Path, required=True)
    p = sub.add_parser("assemble")
    p.add_argument("--state", type=pathlib.Path, required=True)
    p.add_argument("--work", type=pathlib.Path, required=True)
    p.add_argument("--out", type=pathlib.Path, required=True)
    p = sub.add_parser("check")
    p.add_argument("site", type=pathlib.Path)
    a = ap.parse_args()
    config = load_config()
    if a.cmd == "state":
        text = json.dumps(read_state(config), indent=2) + "\n"
        if a.out:
            a.out.write_text(text)
        print(text, end="")
    elif a.cmd == "fetch":
        fetch(config, json.loads(a.state.read_text()), a.work)
    elif a.cmd == "assemble":
        assemble(config, json.loads(a.state.read_text()), a.work, a.out)
        print(f"mirror.py: {len(files_in(a.out))} files in {a.out}")
    else:
        errors, warnings = check(config, a.site)
        for w in warnings:
            print(f"::warning::mirror: {w}")
        for e in errors[:50]:
            print(f"::error::mirror: {e}")
        if errors:
            raise Refused(f"{len(errors)} problems; nothing may be deployed")
        print(f"mirror.py: {a.site} checked, {len(files_in(a.site))} files")


if __name__ == "__main__":
    try:
        main()
    except Refused as e:
        sys.exit(f"mirror.py: {e}")
