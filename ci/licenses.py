#!/usr/bin/env python3
"""The license check: `licenses.py [--self-test] CANFILE...`.

Every package a recipe's lock pins must name a license this repository has reviewed (KNOWN
below), or be listed with the reason it was accepted: in the recipe's own
recipes/NAME/license-exceptions.toml (no `recipe` key needed, so a new recipe's PR builds only
itself), or in ci/license-exceptions.toml (older entries). A package
with no license, or with one outside KNOWN and not excepted, fails the check, so a relock that
brings in something new is looked at before it ships.

What is read, from the lock (`cant build --lock`, cantainer docs/reference/canfile.md):
  lock.npm."<path>".license            npm packages
  lock.pypi.<arch>."<name>".license    wheels
  lock.gomod.<arch>."<module>".license Go modules compiled into a binary program
  lock.bundled.<arch>."<name>".license what python-build-standalone built CPython from
  build.spdx                           a binary program's own license (required for binary)

Debian packages (lock.libs) aren't checked here: their licenses are free text in their
copyright files, and every one has its source pinned (lock.sources). Copyleft packages need a
source pointer; `cant push` (run in build.yml's test job) refuses a can without one.
"""

import pathlib
import re
import sys
import tomllib

# Licenses reviewed for redistribution in a can. Copyleft ones are here too: what they ask
# (the source, offered alongside) is what the lock's source pointers and `cant push` give.
KNOWN = {
    # permissive
    "0BSD", "Apache-2.0", "BlueOak-1.0.0", "BSD-2-Clause", "BSD-3-Clause", "BSL-1.0",
    "CC0-1.0", "CNRI-Python", "ISC", "MIT", "MIT-0", "PSF-2.0", "Python-2.0", "Unicode-3.0",
    "Unicode-DFS-2016", "Unlicense", "X11", "Zlib", "OpenSSL", "SSLeay-standalone", "curl",
    "bzip2-1.0.6", "TCL", "CC-BY-4.0", "W3C", "HPND",
    # public domain: SQLite's dedication (sqlite.org/copyright.html), as cant >= 0.0.62 records
    # python-build-standalone's bundled SQLite
    "blessing",
    # copyleft (sources pinned, `cant push` checks)
    "MPL-2.0", "LGPL-2.1-only", "LGPL-2.1-or-later", "LGPL-3.0-only", "LGPL-3.0-or-later",
    "GPL-2.0-only", "GPL-2.0-or-later", "GPL-3.0-only", "GPL-3.0-or-later", "Sleepycat",
    "EPL-2.0",
}
# SPDX operators and exception names that may appear between ids.
WORDS = {"AND", "OR", "WITH", "Classpath-exception-2.0", "GCC-exception-3.1", "LLVM-exception"}

ROOT = pathlib.Path(__file__).resolve().parent.parent
EXCEPTIONS = ROOT / "ci" / "license-exceptions.toml"


def unknown_ids(expr):
    """The ids in an SPDX expression that KNOWN doesn't have ([] when all are known)."""
    ids = [t for t in re.split(r"[\s()]+", expr) if t]
    return [t for t in ids if t not in KNOWN and t not in WORDS]


def packages(canfile):
    """(package, license or None) for every licensed thing a Canfile's lock pins."""
    doc = tomllib.loads(canfile.read_text())
    lock = doc.get("lock", {})
    out = []
    for path, pkg in lock.get("npm", {}).items():
        if path:  # "" is the root package entry, when there is one
            out.append((f"npm {path.removeprefix('node_modules/')}", pkg.get("license")))
    for table in ("pypi", "gomod", "bundled"):
        for _arch, pkgs in sorted(lock.get(table, {}).items()):
            for name, pkg in pkgs.items():
                out.append((f"{table} {name}", pkg.get("license")))
    build = doc.get("build", {})
    if build.get("runtime") == "binary":
        out.append((f"program {doc.get('name')}", build.get("spdx")))
    return sorted(set(out), key=lambda p: (p[0], p[1] or ""))


def load_exceptions(path=EXCEPTIONS, recipe=None):
    """{(recipe, package): license-as-found} from an exceptions file: the shared one, or with
    `recipe` a recipe's own (its entries are that recipe's; a `recipe` key must name it)."""
    if not path.exists():
        return {}
    out = {}
    for e in tomllib.loads(path.read_text()).get("exception", []):
        if recipe is not None:
            if e.setdefault("recipe", recipe) != recipe:
                sys.exit(f"licenses: {path}: an exception for {e['recipe']!r} in {recipe}'s file")
        for key in ("recipe", "package", "license", "reason", "reviewed"):
            if key not in e:
                sys.exit(f"licenses: {path.name}: an exception without `{key}`: {e}")
        k = (e["recipe"], e["package"])
        if k in out:
            sys.exit(f"licenses: {path}: {k[1]} listed twice for {k[0]}")
        out[k] = e["license"]
    return out


def exceptions_for(canfile, shared):
    """The shared exceptions plus the recipe's own; one package in both is refused."""
    own = load_exceptions(canfile.parent / "license-exceptions.toml", canfile.parent.name)
    if both := sorted(set(own) & set(shared)):
        sys.exit(f"licenses: {both[0][1]} of {both[0][0]} is in both ci/license-exceptions.toml "
                 "and the recipe's own file; keep one")
    return shared | own


def check(canfile, exceptions):
    """The problems with one Canfile, as lines (none when it passes)."""
    recipe = canfile.parent.name
    bad = []
    for package, lic in packages(canfile):
        excepted = exceptions.get((recipe, package))
        if excepted is not None and excepted == (lic or ""):
            continue
        if not lic:
            bad.append(f"{recipe}: {package} names no license")
        elif unknown := unknown_ids(lic):
            bad.append(f"{recipe}: {package} is `{lic}` ({', '.join(unknown)} not reviewed)")
        elif excepted is not None:
            bad.append(f"{recipe}: {package} is `{lic}` now; its exception says `{excepted}`")
    return bad


def self_test():
    import tempfile

    assert unknown_ids("MIT") == []
    assert unknown_ids("(MIT OR Apache-2.0) AND BSD-3-Clause") == []
    assert unknown_ids("GPL-2.0-only WITH Classpath-exception-2.0") == []
    assert unknown_ids("SSPL-1.0 OR MIT") == ["SSPL-1.0"]
    with tempfile.TemporaryDirectory() as d:
        c = pathlib.Path(d, "demo", "Canfile")
        c.parent.mkdir()
        c.write_text(
            'name = "demo"\n[build]\nruntime = "binary"\n'
            '[lock.npm."node_modules/a"]\nlicense = "MIT"\n'
            '[lock.npm."node_modules/b"]\nversion = "1"\n'
            '[lock.gomod.amd64."x.io/y"]\nlicense = "SSPL-1.0"\n'
            '[lock.gomod.arm64."x.io/y"]\nlicense = "SSPL-1.0"\n'
        )
        assert check(c, {}) == [
            "demo: gomod x.io/y is `SSPL-1.0` (SSPL-1.0 not reviewed)",
            "demo: npm b names no license",
            "demo: program demo names no license",
        ], check(c, {})
        ex = {("demo", "npm b"): "", ("demo", "gomod x.io/y"): "SSPL-1.0",
              ("demo", "program demo"): "MIT"}
        assert check(c, ex) == ["demo: program demo names no license"], check(c, ex)
        e = pathlib.Path(d, "ex.toml")
        e.write_text('[[exception]]\nrecipe = "demo"\npackage = "npm b"\nlicense = ""\n'
                     'reason = "r"\nreviewed = "2026-12-13"\n')
        assert load_exceptions(e) == {("demo", "npm b"): ""}
        # A recipe's own file: no `recipe` key needed, another recipe's name refused.
        own = c.parent / "license-exceptions.toml"
        own.write_text('[[exception]]\npackage = "program demo"\nlicense = ""\n'
                       'reason = "r"\nreviewed = "2026-12-25"\n')
        ex = exceptions_for(c, {("demo", "npm b"): "", ("demo", "gomod x.io/y"): "SSPL-1.0"})
        assert check(c, ex) == [], check(c, ex)
        for bad, shared in [('recipe = "other"\n', {}), ("", {("demo", "program demo"): ""})]:
            own.write_text(f'[[exception]]\n{bad}package = "program demo"\nlicense = ""\n'
                           'reason = "r"\nreviewed = "2026-12-25"\n')
            try:
                exceptions_for(c, shared)
                raise AssertionError(f"accepted: {bad!r} {shared}")
            except SystemExit:
                pass
    print("licenses: self-test passed")


def main(args):
    if args[:1] == ["--self-test"]:
        self_test()
        args = args[1:]
    exceptions = load_exceptions()
    bad, seen = [], 0
    for arg in args:
        canfile = pathlib.Path(arg)
        seen += len(packages(canfile))
        bad += check(canfile, exceptions_for(canfile, exceptions))
    for line in bad:
        print(f"licenses: {line}", file=sys.stderr)
    if bad:
        print(f"licenses: {len(bad)} not reviewed; add the license to KNOWN in ci/licenses.py "
              "or an exception to recipes/NAME/license-exceptions.toml, with the reason", file=sys.stderr)
        sys.exit(1)
    if args:
        print(f"licenses: {seen} packages in {len(args)} recipes, all reviewed")


if __name__ == "__main__":
    main(sys.argv[1:])
