#!/usr/bin/env python3
"""Checks the built Can Hub site: `hub_check.py SITE_DIR [--recipes DIR]`.

  - every internal link and asset reference resolves to a file in the site;
  - every page has one <meta name="description"> of at most 160 characters, a canonical URL
    and a filled-in Content-Security-Policy (ci/hub_csp.py ran);
  - no inline event handlers (on...=), javascript: or data: links, <iframe>, <object> or
    <embed> anywhere in the output, and no text escaped twice (`&amp;#`);
  - with --recipes: every published can listed in index.json has its page, and index.json
    names no can without one.

    hub_check.py SITE_DIR [--recipes DIR]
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
        self._in = None  # "title" or "jsonld" while inside one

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


def check(site, recipes=None):
    problems = []
    pages = 0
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
            with open(path, encoding="utf-8") as fh:
                raw = fh.read()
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
            for block in p.jsonld:
                try:
                    ld = json.loads(block)
                except json.JSONDecodeError as e:
                    where(f"JSON-LD doesn't parse: {e}")
                    continue
                if ld.get("@context") != "https://schema.org" or not (ld.get("@type") or ld.get("@graph")):
                    where("JSON-LD without @context https://schema.org and a @type or @graph")
            if rel != "404.html" and (len(p.canonical) != 1 or not p.canonical[0].startswith(SITE_URL)):
                where(f"canonical URL {p.canonical!r}")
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
        for c in cat["cans"]:
            if not os.path.isfile(os.path.join(site, c["name"], "index.html")):
                problems.append(f"index.json lists {c['name']}, which has no page")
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
            f'<link rel="canonical" href="{SITE_URL}x/">'
            '<a href="../">up</a><a href="#top">top</a><a href="https://example.com/">ext</a>'
            '<img src="data:image/png;base64,AA=="><link href="../assets/a.css" rel="stylesheet">'
        )
        os.makedirs(os.path.join(site, "x"))
        os.makedirs(os.path.join(site, "assets"))
        for rel, text in [("index.html", good.replace("x/", "").replace('"../', '"./').replace('"./"', '"x/"')), ("x/index.html", good),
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
    print("hub_check.py: self-test passed")


def main():
    args = sys.argv[1:]
    if args == ["--self-test"]:
        self_test()
        return
    if len(args) not in (1, 3) or (len(args) == 3 and args[1] != "--recipes"):
        sys.exit(__doc__.split("\n\n")[2])
    problems, pages = check(args[0], args[2] if len(args) == 3 else None)
    if problems:
        sys.exit("hub_check:\n  " + "\n  ".join(problems))
    print(f"hub_check: {pages} pages checked")


if __name__ == "__main__":
    main()
