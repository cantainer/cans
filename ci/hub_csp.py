#!/usr/bin/env python3
"""Fills in Can Hub's Content-Security-Policy after the build: `hub_csp.py SITE_DIR`.

GitHub Pages can't set headers, so the policy is a <meta http-equiv> tag that hub's template
writes with the placeholder HUB_CSP. The theme writes a few small inline scripts; each page's
policy allows exactly those, by their SHA-256 hashes, and nothing else inline. Everything else
comes from the site itself: no third-party scripts, styles, fonts or images, no frames, no
plugins, no forms that submit anywhere.

    hub_csp.py SITE_DIR
    hub_csp.py --self-test
"""

import base64
import hashlib
import os
import re
import sys

PLACEHOLDER = 'content="HUB_CSP"'
SCRIPT = re.compile(r"<script\b([^>]*)>(.*?)</script\s*>", re.S | re.I)
# Scripts browsers run: no type, or a JavaScript type. Data blocks (application/json,
# application/ld+json) aren't run, so CSP doesn't apply to them.
JS_TYPES = {"", "text/javascript", "application/javascript", "module"}
TYPE = re.compile(r"""\btype\s*=\s*["']?([^"'\s>]+)""", re.I)


def inline_hashes(page):
    """The 'sha256-…' source of each inline script `page` runs, in order, without repeats."""
    out = []
    for m in SCRIPT.finditer(page):
        attrs, body = m.group(1), m.group(2)
        if re.search(r"\bsrc\s*=", attrs, re.I):
            continue
        t = TYPE.search(attrs)
        if (t.group(1).lower() if t else "") not in JS_TYPES:
            continue
        h = base64.b64encode(hashlib.sha256(body.encode("utf-8")).digest()).decode()
        source = f"'sha256-{h}'"
        if source not in out:
            out.append(source)
    return out


def policy(hashes):
    return "; ".join(
        [
            "default-src 'self'",
            "script-src 'self' " + " ".join(hashes) if hashes else "script-src 'self'",
            "style-src 'self'",
            "img-src 'self' data:",
            "font-src 'self'",
            "connect-src 'self'",
            "worker-src 'self'",
            "object-src 'none'",
            "frame-src 'none'",
            "base-uri 'none'",
            "form-action 'none'",
        ]
    )


def fill(page):
    """`page` with its policy in place of the placeholder. Raises if there's no placeholder,
    or more than one: every page must carry exactly one policy."""
    n = page.count(PLACEHOLDER)
    if n != 1:
        raise ValueError(f"{n} CSP placeholders (want 1)")
    return page.replace(PLACEHOLDER, f'content="{policy(inline_hashes(page))}"')


def main_(site):
    pages = 0
    bad = []
    for root, _, files in os.walk(site):
        for f in files:
            if not f.endswith(".html"):
                continue
            path = os.path.join(root, f)
            with open(path, encoding="utf-8") as fh:
                page = fh.read()
            try:
                page = fill(page)
            except ValueError as e:
                bad.append(f"{os.path.relpath(path, site)}: {e}")
                continue
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(page)
            pages += 1
    if bad or not pages:
        sys.exit("hub_csp: " + ("\n  ".join(bad) if bad else f"no pages in {site}"))
    print(f"hub_csp: policy written into {pages} pages")


def self_test():
    page = (
        '<meta http-equiv="Content-Security-Policy" content="HUB_CSP">'
        "<script>a()</script><script src=x.js></script>"
        '<script type="application/json">{"x":1}</script><script>a()</script>'
        "<script type='module'>b()</script>"
    )
    hashes = inline_hashes(page)
    want = "'sha256-" + base64.b64encode(hashlib.sha256(b"a()").digest()).decode() + "'"
    assert hashes[0] == want and len(hashes) == 2, hashes
    out = fill(page)
    assert "HUB_CSP" not in out and want in out and "form-action 'none'" in out
    assert "'unsafe-inline'" not in out and "'unsafe-eval'" not in out
    for broken in ("<p>no placeholder</p>", page + page):
        try:
            fill(broken)
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted: {broken[:40]}")
    assert policy([]).startswith("default-src 'self'; script-src 'self';")
    print("hub_csp.py: self-test passed")


if __name__ == "__main__":
    args = sys.argv[1:]
    if args == ["--self-test"]:
        self_test()
    elif len(args) == 1:
        main_(args[0])
    else:
        sys.exit(__doc__.split("\n\n")[2])
