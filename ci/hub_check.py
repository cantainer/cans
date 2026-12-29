#!/usr/bin/env python3
"""Checks the built Can Hub site: `hub_check.py SITE_DIR [--recipes DIR]`.

  - every internal link and asset reference resolves to a file in the site;
  - every page has one <meta name="description"> of at most 160 characters, a title and a
    description no other page has, a canonical URL that is its own address under CANONICAL, and a filled-in
    Content-Security-Policy (ci/hub_csp.py ran);
  - JSON-LD parses, and with --recipes has the type its kind of page needs: WebSite on the home
    page, SoftwareApplication on a can's page, CollectionPage on a topic page;
  - no marker or template left unfilled (<!-- hub:..., {version}, {arch});
  - no inline event handlers (on...=), javascript: or data: links, <iframe>, <object> or
    <embed> anywhere in the output, and no text escaped twice (`&amp;#`);
  - with --recipes: every published can listed in index.json has its page, and index.json
    names no can without one; every number a page states as <... data-hub-count="KEY">N<...>
    is N counted again from index.json (KEY: cans, mcp, offline, macos); feed.xml parses and
    links only to can pages that exist (KEY may also be filter:A+B, a topic page's filters);
  - with --recipes: no can whose page says it's quarantined is in index.json (ci/hub.py
    --quarantine);
  - with --topics: every topic page exists and is in the sitemap, llms.txt and the navigation.

    hub_check.py SITE_DIR [--recipes DIR] [--topics DIR]
    hub_check.py --self-test
"""

import html.parser
import json
import os
import posixpath
import re
import xml.etree.ElementTree as ET
import sys
import tempfile
import urllib.parse

SITE_URL = "https://cantainer.github.io/cans/"
# The address search engines should index (hub/mkdocs.yml, extra.canonical_root).
CANONICAL = "https://cantainer.pages.dev/cans/"


class Page(html.parser.HTMLParser):
    """What the checks need from one page."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []  # (tag, attribute, value)
        self.descriptions = []
        self.canonical = []
        self.csp = []
        self.problems = []
        self.titles = []
        self.jsonld = []
        self.counts = []  # (key, text)
        self._in = None  # "title", "jsonld" or "count" while inside one

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        for name, value in attrs:
            if name.startswith("on"):
                self.problems.append(f"<{tag} {name}=…>: an inline event handler")
            if name in ("href", "src", "action", "formaction") and value:
                scheme = urllib.parse.urlsplit(value.strip()).scheme.lower()
                if scheme in ("javascript", "vbscript") or (scheme == "data" and tag != "img"):
                    self.problems.append(f"<{tag} {name}={value[:40]!r}>: a {scheme}: link")
                self.links.append((tag, name, value))
        if tag in ("iframe", "object", "embed", "frame", "base"):
            self.problems.append(f"<{tag}>: not allowed on the hub")
        if tag == "meta" and a.get("name") == "description":
            self.descriptions.append(a.get("content") or "")
        if tag == "meta" and (a.get("http-equiv") or "").lower() == "content-security-policy":
            self.csp.append(a.get("content") or "")
        if tag == "link" and a.get("rel") == "canonical":
            self.canonical.append(a.get("href") or "")
        if tag == "title":
            self._in, self._text = "title", ""
        if a.get("data-hub-count"):
            self._in, self._text, self._key = "count", "", a["data-hub-count"]
        if tag == "script" and (a.get("type") or "").lower() == "application/ld+json":
            self._in, self._text = "jsonld", ""

    def handle_data(self, data):
        if self._in:
            self._text += data

    def handle_endtag(self, tag):
        if self._in == "title" and tag == "title":
            self.titles.append(self._text.strip())
            self._in = None
        elif self._in == "jsonld" and tag == "script":
            self.jsonld.append(self._text)
            self._in = None
        elif self._in == "count":
            self.counts.append((self._key, self._text.strip()))
            self._in = None


def target(site, page_rel, value):
    """The file an internal link points to, or None for an external or in-page one."""
    parts = urllib.parse.urlsplit(value)
    if parts.scheme or parts.netloc:
        if value.startswith(SITE_URL):
            path = value[len(SITE_URL) :]
        else:
            return None
    elif not parts.path:
        return None  # #fragment or ?query on the same page
    else:
        base = posixpath.dirname(page_rel)
        path = posixpath.normpath(posixpath.join(base, urllib.parse.unquote(parts.path)))
        if path.startswith(".."):
            return ("outside", path)
    path = path.split("#")[0].split("?")[0]
    full = os.path.join(site, path)
    if path == "" or path.endswith("/") or os.path.isdir(full):
        full = os.path.join(full, "index.html")
    return full


def network(e):
    n = e.get("rights", {}).get("network")
    return "none" if n is None else "any" if n == "any" else "hosts"


# The numbers pages may state, counted from the catalog (the same definitions as ci/hub.py's
# counts(); this file runs on its own, so they're written again here, and a disagreement is
# exactly what this check finds).
COUNTS = {
    "cans": lambda cans: len(cans),
    "mcp": lambda cans: sum(1 for e in cans if e.get("category") == "mcp-server"),
    "offline": lambda cans: sum(1 for e in cans if network(e) == "none"),
    "macos": lambda cans: sum(1 for e in cans if any(p["platform"].startswith("darwin") for p in e["versions"][0]["platforms"])),
}


# Topic pages' filters (ci/hub.py TOPIC_FILTERS), for data-hub-count="filter:A+B".
FILTERS = {
    "all": lambda e: True,
    "mcp": lambda e: e.get("category") == "mcp-server",
    "network-none": lambda e: network(e) == "none",
    "env-none": lambda e: not [v for v in e.get("rights", {}).get("env", []) if v != "HOME"],
    "platform:darwin/arm64": lambda e: any(p["platform"] == "darwin/arm64" for p in e["versions"][0]["platforms"]),
    "category:ai-model": lambda e: e.get("category") == "ai-model",
    "category:security": lambda e: e.get("category") == "security",
}


def recount(key, cans):
    """The catalog's own count for a data-hub-count key, or None for an unknown key."""
    if key in COUNTS:
        return COUNTS[key](cans)
    if key.startswith("filter:"):
        names = key[len("filter:"):].split("+")
        if all(n in FILTERS for n in names):
            return sum(1 for e in cans if all(FILTERS[n](e) for n in names))
    return None


def check(site, recipes=None, topics=None):
    problems = []
    pages = 0
    stated = []  # (page, key, text) of every data-hub-count
    seen_titles, seen_descriptions = {}, {}
    types = {}  # page -> the JSON-LD @types on it
    quarantined = set()  # pages with the quarantine banner
    for root, _, files in os.walk(site):
        for f in files:
            if not f.endswith(".html"):
                continue
            path = os.path.join(root, f)
            rel = os.path.relpath(path, site).replace(os.sep, "/")
            p = Page()
            with open(path, encoding="utf-8") as fh:
                p.feed(fh.read())
            pages += 1
            where = lambda msg, rel=rel: problems.append(f"{rel}: {msg}")  # noqa: E731
            for msg in p.problems:
                where(msg)
            stated += [(rel, k, t) for k, t in p.counts]
            with open(path, encoding="utf-8") as fh:
                raw = fh.read()
            if 'class="admonition-title">Quarantined</p>' in raw:
                quarantined.add(rel)
            # A reference escaped twice shows as text: Brave Search&#x27;s.
            for twice in ("&amp;#", "&#35;x", "&amp;amp;", "&amp;quot;", "&amp;lt;"):
                if twice in raw:
                    where(f"text escaped twice ({twice})")
                    break
            if len(p.descriptions) != 1:
                where(f"{len(p.descriptions)} meta descriptions (want 1)")
            elif not p.descriptions[0] or len(p.descriptions[0]) > 160:
                where(f"description of {len(p.descriptions[0])} characters (want 1-160)")
            if len(p.titles) != 1 or not p.titles[0].endswith("| Cantainer Hub") or p.titles[0].startswith("|"):
                where(f"title {p.titles!r} (want one, ending with \"| Cantainer Hub\")")
            if rel != "404.html":
                for value, seen, what in ((p.titles[:1], seen_titles, "title"), (p.descriptions[:1], seen_descriptions, "description")):
                    for v in value:
                        if v in seen:
                            where(f"the same {what} as {seen[v]}: {v[:80]!r}")
                        seen.setdefault(v, rel)
            for left in ("<!-- hub:", "{version}", "{arch}"):
                if left in raw:
                    where(f"{left!r} left unfilled")
            for block in p.jsonld:
                try:
                    ld = json.loads(block)
                except json.JSONDecodeError as e:
                    where(f"JSON-LD doesn't parse: {e}")
                    continue
                if ld.get("@context") != "https://schema.org" or not (ld.get("@type") or ld.get("@graph")):
                    where("JSON-LD without @context https://schema.org and a @type or @graph")
                    continue
                types.setdefault(rel, set()).update(
                    x.get("@type") for x in ([ld] if "@type" in ld else ld.get("@graph", [])) if isinstance(x, dict))
            own = CANONICAL + (rel[: -len("index.html")] if rel.endswith("index.html") else rel)
            if rel != "404.html" and p.canonical != [own]:
                where(f"canonical URL {p.canonical!r}, not its own address {own}")
            if len(p.csp) != 1 or "HUB_CSP" in p.csp[0] or "default-src 'self'" not in p.csp[0]:
                where("no filled-in Content-Security-Policy (run ci/hub_csp.py)")
            for tag, attr, value in p.links:
                t = target(site, rel, value)
                if t is None or rel == "404.html":
                    continue
                if isinstance(t, tuple):
                    where(f"<{tag} {attr}={value!r}> leaves the site")
                elif not os.path.isfile(t):
                    where(f"<{tag} {attr}={value!r}>: no such file")
    if not pages:
        problems.append(f"no pages in {site}")
    if topics is not None:
        slugs = sorted(f[:-3] for f in os.listdir(topics) if f.endswith(".md"))
        sitemap_text = open(os.path.join(site, "sitemap.xml"), encoding="utf-8").read() if os.path.isfile(os.path.join(site, "sitemap.xml")) else ""
        llms_text = open(os.path.join(site, "llms.txt"), encoding="utf-8").read() if os.path.isfile(os.path.join(site, "llms.txt")) else ""
        home = open(os.path.join(site, "index.html"), encoding="utf-8").read() if os.path.isfile(os.path.join(site, "index.html")) else ""
        for slug in slugs:
            url = f"{SITE_URL}{slug}/"
            if not os.path.isfile(os.path.join(site, slug, "index.html")):
                problems.append(f"topic {slug}: no page")
            if f"<loc>{url}</loc>" not in sitemap_text:
                problems.append(f"topic {slug}: not in the sitemap")
            if f"({url})" not in llms_text:
                problems.append(f"topic {slug}: not in llms.txt")
            if not re.search(rf'href="(?:\./)?{re.escape(slug)}/"\s+class="md-nav__link', home):
                problems.append(f"topic {slug}: not in the navigation (hub/mkdocs.yml nav)")
    sitemap = os.path.join(site, "sitemap.xml")
    if os.path.isfile(sitemap):
        ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
        seen = set()
        for url in ET.parse(sitemap).getroot().findall(f"{ns}url"):
            loc = url.findtext(f"{ns}loc") or ""
            if loc in seen:
                problems.append(f"sitemap: {loc} twice")
            seen.add(loc)
            if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", url.findtext(f"{ns}lastmod") or ""):
                problems.append(f"sitemap: {loc} has no lastmod (run ci/hub.py sitemap)")
    if recipes is not None:
        with open(os.path.join(site, "index.json"), encoding="utf-8") as fh:
            cat = json.load(fh)
        want = {"index.html": "WebSite"} | {f"{c['name']}/index.html": "SoftwareApplication" for c in cat["cans"]}
        if topics is not None:
            want |= {f"{f[:-3]}/index.html": "CollectionPage" for f in os.listdir(topics) if f.endswith(".md")}
        for rel, t in sorted(want.items()):
            if os.path.isfile(os.path.join(site, rel)) and t not in types.get(rel, set()):
                problems.append(f"{rel}: no JSON-LD {t}")
        for rel, key, text in stated:
            n = recount(key, cat["cans"])
            if n is None:
                problems.append(f"{rel}: data-hub-count={key!r} isn't a known count")
            elif text != str(n):
                problems.append(f"{rel}: says {text!r} for {key}, the catalog counts {n}")
        feed = os.path.join(site, "feed.xml")
        if os.path.isfile(feed):
            atom = "{http://www.w3.org/2005/Atom}"
            try:
                for entry in ET.parse(feed).getroot().findall(f"{atom}entry"):
                    href = entry.find(f"{atom}link").get("href", "")
                    t = target(site, "", href)
                    if not href.startswith(SITE_URL) or not isinstance(t, str) or not os.path.isfile(t):
                        problems.append(f"feed.xml: {href!r} isn't a page of the site")
            except ET.ParseError as e:
                problems.append(f"feed.xml doesn't parse: {e}")
        else:
            problems.append("no feed.xml")
        for c in cat["cans"]:
            if not os.path.isfile(os.path.join(site, c["name"], "index.html")):
                problems.append(f"index.json lists {c['name']}, which has no page")
            if f"{c['name']}/index.html" in quarantined:
                problems.append(f"index.json lists {c['name']}, whose page says it's quarantined")
            if not os.path.isfile(os.path.join(recipes, c["name"], "Canfile")):
                problems.append(f"index.json lists {c['name']}, which has no recipe")
            for f in ("badge.svg", "badge-network.svg", "shields.json"):
                path = os.path.join(site, c["name"], f)
                if not os.path.isfile(path):
                    problems.append(f"{c['name']} has no {f}")
                elif f.endswith(".svg"):
                    try:
                        ET.parse(path)
                    except ET.ParseError as e:
                        problems.append(f"{c['name']}/{f} doesn't parse: {e}")
    return problems, pages


def self_test():
    with tempfile.TemporaryDirectory() as site:
        good = (
            '<meta http-equiv="Content-Security-Policy" content="default-src \'self\'">'
            '<meta name="description" content="A can.">'
            '<title>A can | Cantainer Hub</title>'
            '<script type="application/ld+json">{"@context": "https://schema.org", "@type": "WebSite"}</script>'
            f'<link rel="canonical" href="{CANONICAL}x/">'
            '<a href="../">up</a><a href="#top">top</a><a href="https://example.com/">ext</a>'
            '<img src="data:image/png;base64,AA=="><link href="../assets/a.css" rel="stylesheet">'
        )
        os.makedirs(os.path.join(site, "x"))
        os.makedirs(os.path.join(site, "assets"))
        for rel, text in [("index.html", good.replace("x/", "").replace('"../', '"./').replace('"./"', '"x/"').replace("A can", "Home")), ("x/index.html", good),
                          ("assets/a.css", "")]:
            with open(os.path.join(site, rel), "w") as f:
                f.write(text)
        problems, pages = check(site)
        assert problems == [] and pages == 2, problems
        bad = (
            good.replace("A can.", "x" * 161)
            + '<a href="javascript:alert(1)">x</a><img src=x onerror="alert(1)">'
            + '<a href="missing/">m</a><iframe></iframe><a href="../../../etc">o</a>'
            + '<a href="data:text/html,x">d</a><p>Brave&amp;&#35;x27;s</p>'
            + '<script type="application/ld+json">{"@type": oops}</script>'
        ).replace("A can | Cantainer Hub", "A can - Can Hub").replace("default-src 'self'", "HUB_CSP")
        with open(os.path.join(site, "x", "index.html"), "w") as f:
            f.write(bad)
        problems, _ = check(site)
        text = "\n".join(problems)
        for want in ("description of 161", "javascript: link", "inline event handler",
                     "missing/", "<iframe>", "leaves the site", "data: link",
                     "Content-Security-Policy", "escaped twice", "ending with", "JSON-LD doesn't parse"):
            assert want in text, (want, text)
        # The sitemap: a page twice, or without lastmod, is a problem.
        with open(os.path.join(site, "sitemap.xml"), "w") as f:
            f.write('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                    f"<url><loc>{SITE_URL}</loc><lastmod>2026-12-16T00:00:00Z</lastmod></url>"
                    f"<url><loc>{SITE_URL}x/</loc></url><url><loc>{SITE_URL}x/</loc></url></urlset>")
        text = "\n".join(check(site)[0])
        assert "x/ has no lastmod" in text and "x/ twice" in text and f"{SITE_URL} has" not in text, text
    # Counts against the catalog, and the feed.
    with tempfile.TemporaryDirectory() as site:
        recipes = os.path.join(site, "_recipes")
        can = {"name": "a", "category": "mcp-server", "rights": {}, "versions": [{"platforms": [{"platform": "darwin/arm64"}]}]}
        os.makedirs(os.path.join(recipes, "a"))
        open(os.path.join(recipes, "a", "Canfile"), "w").close()
        with open(os.path.join(site, "index.json"), "w") as f:
            json.dump({"cans": [can]}, f)
        page = good_page = good
        os.makedirs(os.path.join(site, "a"))
        for name in ("badge.svg", "badge-network.svg"):
            with open(os.path.join(site, "a", name), "w") as f:
                f.write('<svg xmlns="http://www.w3.org/2000/svg"/>')
        open(os.path.join(site, "a", "shields.json"), "w").close()
        with open(os.path.join(site, "a", "index.html"), "w") as f:
            f.write(good_page.replace(f"{CANONICAL}x/", f"{CANONICAL}a/").replace('href="../"', 'href="./"').replace("../assets/a.css", "badge.svg")
                    .replace('"@type": "WebSite"', '"@type": "SoftwareApplication"'))
        with open(os.path.join(site, "feed.xml"), "w") as f:
            f.write(f'<feed xmlns="http://www.w3.org/2005/Atom"><entry><link href="{SITE_URL}a/"/></entry></feed>')
        with open(os.path.join(site, "index.html"), "w") as f:
            f.write(good.replace("x/", "").replace('"../', '"./').replace('"./"', '"a/"').replace("./assets/a.css", "a/badge.svg").replace("A can", "Home")
                    + '<strong data-hub-count="cans">1</strong><b data-hub-count="mcp">1</b><b data-hub-count="offline">1</b>'
                    + '<b data-hub-count="macos">1</b>')
        problems, _ = check(site, recipes)
        assert problems == [], problems
        with open(os.path.join(site, "index.html"), "a") as f:
            f.write('<b data-hub-count="cans">2</b><b data-hub-count="stars">9</b>')
        with open(os.path.join(site, "feed.xml"), "w") as f:
            f.write(f'<feed xmlns="http://www.w3.org/2005/Atom"><entry><link href="{SITE_URL}gone/"/></entry></feed>')
        text = "\n".join(check(site, recipes)[0])
        assert "says '2' for cans, the catalog counts 1" in text and "'stars' isn't a known count" in text, text
        assert "gone/" in text, text
        # A can's page without SoftwareApplication JSON-LD, a page with another's title and a
        # canonical URL that isn't its own, and a marker left in.
        with open(os.path.join(site, "a", "copy.html"), "w") as f:
            f.write(good.replace(f"{CANONICAL}x/", f"{CANONICAL}a/").replace('href="../"', 'href="./"')
                    .replace("../assets/a.css", "badge.svg").replace("A can.", "Home.") + "<!-- hub:cans -->")
        text = "\n".join(check(site, recipes)[0])
        for want in ("a/copy.html: the same title as", "a/copy.html: the same description as", "not its own address",
                     "'<!-- hub:' left unfilled"):
            assert want in text, (want, text)
        path = os.path.join(site, "a", "index.html")
        with open(path) as f:
            page_text = f.read()
        with open(path, "w") as f:
            f.write(page_text.replace('"@type": "SoftwareApplication"', '"@type": "WebSite"'))
        assert "a/index.html: no JSON-LD SoftwareApplication" in "\n".join(check(site, recipes)[0])
        with open(path, "w") as f:
            f.write(page_text + '<div class="admonition danger"><p class="admonition-title">Quarantined</p></div>')
        assert "index.json lists a, whose page says it's quarantined" in "\n".join(check(site, recipes)[0])
    print("hub_check.py: self-test passed")


def main():
    args = sys.argv[1:]
    if args == ["--self-test"]:
        self_test()
        return
    opts = dict(zip(args[1::2], args[2::2]))
    if len(args) % 2 != 1 or set(opts) - {"--recipes", "--topics"}:
        sys.exit(__doc__.split("\n\n")[2])
    problems, pages = check(args[0], opts.get("--recipes"), opts.get("--topics"))
    if problems:
        sys.exit("hub_check:\n  " + "\n  ".join(problems))
    print(f"hub_check: {pages} pages checked")


if __name__ == "__main__":
    main()
