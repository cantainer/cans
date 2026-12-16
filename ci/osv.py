#!/usr/bin/env python3
"""Known vulnerabilities in cans' packages, from OSV (https://osv.dev): report only.

    osv.py [--json OUT] SBOM...            Markdown report on stdout (for $GITHUB_STEP_SUMMARY)
    osv.py --sarif OUT SBOM...             the same, and SARIF 2.1.0 to OUT (for `cant scan CAN
                                           osv`, scanners/osv.toml)
    osv.py [--json OUT] --locks CANFILE...  the same for the Debian source packages the
                                            recipes' locks pin (no can needed)
    osv.py --fixed BEFORE.json AFTER.json   Markdown: advisories in BEFORE and not in AFTER
    osv.py --self-test

Reads each can's CycloneDX SBOM (`sbom.json` of an installed can) and asks the OSV API about
every package in it, in one batch:

  - Debian packages by their *source* package (OSV lists Debian advisories under `glibc`, not
    `libc6`): the SBOM's `cantainer:source-package` and `cantainer:source-version` (cant
    0.0.40+), else the name and version of the `.dsc` its source references point to;
  - npm, PyPI and Go packages (also a Go program's modules, nested in its component) by purl;
  - anything else (`pkg:generic`: the Node and CPython runtimes, model files) isn't in OSV and
    is counted as not checked.

stock osv-scanner reads these SBOMs too, but looks Debian packages up by binary name and so
finds nothing for them (cantainer/cans#11).

Exit status: 0 when the scan finished, whatever it found (report only); 1 when it couldn't
(the API didn't answer): a scan that didn't finish is never reported as clean.
"""

import json
import re
import sys
import tomllib
import urllib.error
import urllib.request

API = "https://api.osv.dev/v1"
AGENT = "cantainer-cans-osv"
DEBIAN_RELEASES = {"bookworm": "12", "trixie": "13", "forky": "14"}


# --- what to ask -------------------------------------------------------------------------

def components(sbom):
    """Every component, nested ones (a Go program's modules) included."""
    todo = list(sbom.get("components", []))
    while todo:
        c = todo.pop(0)
        yield c
        todo.extend(c.get("components", []))


def prop(c, name):
    for p in c.get("properties", []):
        if p.get("name") == name:
            return p.get("value")
    return None


def purl_parts(purl):
    """("deb", "debian/libc6", "2.41-1", {"arch": ..., "distro": ...}) from a purl."""
    m = re.match(r"^pkg:([^/]+)/([^@?#]+)(?:@([^?#]*))?(?:\?([^#]*))?", purl)
    if not m:
        return None
    qualifiers = dict(q.split("=", 1) for q in (m.group(4) or "").split("&") if "=" in q)
    return m.group(1), m.group(2), urllib.request.unquote(m.group(3) or ""), qualifiers


def debian_ecosystem(distro):
    """"Debian:13" for distro=debian-13 or debian-trixie."""
    release = distro.removeprefix("debian-")
    return "Debian:" + DEBIAN_RELEASES.get(release, release) if release else "Debian"


def debian_source(c):
    """(source name, source version) of a Debian package."""
    name, version = prop(c, "cantainer:source-package"), prop(c, "cantainer:source-version")
    if name and version:
        return name, version
    # Older SBOMs: the `.dsc` of its source, `<name>_<version>.dsc` (no epoch in file names:
    # it's the binary's when the rest matches, as for most packages).
    for ref in c.get("externalReferences", []):
        m = re.search(r"/([^/_]+)_([^/]+)\.dsc$", ref.get("url", ""))
        if m:
            src, ver = m.group(1), m.group(2)
            binary = c.get("version", "")
            if ":" in binary and ":" not in ver:
                epoch, rest = binary.split(":", 1)
                if rest == ver or rest.startswith(ver + "+b"):
                    ver = f"{epoch}:{ver}"
            return src, ver
    return c.get("name"), c.get("version")


def query_of(c):
    """(OSV query, label) for a component, or None when OSV can't know it."""
    parts = purl_parts(c.get("purl", ""))
    if not parts:
        return None
    kind, path, version, qualifiers = parts
    if kind == "deb":
        src, ver = debian_source(c)
        eco = debian_ecosystem(qualifiers.get("distro", ""))
        label = c["name"] if src == c["name"] else f"{c['name']} ({src})"
        return {"package": {"name": src, "ecosystem": eco}, "version": ver}, label
    if kind in ("npm", "pypi", "golang"):
        # Without qualifiers: OSV matches on type, name and version.
        return {"package": {"purl": f"pkg:{kind}/{path}"}, "version": version}, c["name"]
    return None


# --- asking ------------------------------------------------------------------------------

def post(url, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": AGENT})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": AGENT})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def ids_for(queries):
    """Advisory IDs per query, in order (querybatch takes at most 1000 at a time)."""
    out = []
    for i in range(0, len(queries), 1000):
        res = post(f"{API}/querybatch", {"queries": queries[i:i + 1000]})["results"]
        for r in res:
            if r.get("next_page_token"):
                raise RuntimeError("OSV paged a batch result; ask for that package alone")
            out.append([v["id"] for v in r.get("vulns", [])])
    return out


def fixed_in(vuln, query):
    """Versions that fix `vuln` for the package `query` asks about."""
    pkg = query["package"]
    out = []
    for a in vuln.get("affected", []):
        p = a.get("package", {})
        same = (p.get("purl", "").split("@")[0] == pkg.get("purl")) if "purl" in pkg else (
            p.get("name") == pkg["name"] and p.get("ecosystem") == pkg["ecosystem"])
        if same:
            out += [e["fixed"] for r in a.get("ranges", []) for e in r.get("events", []) if "fixed" in e]
    return sorted(set(out))


def severity(vuln):
    s = (vuln.get("database_specific") or {}).get("severity")
    return s.lower() if isinstance(s, str) else ""


# --- the report --------------------------------------------------------------------------

def scan(sboms, fetch_ids=ids_for, fetch_vuln=None):
    """[{can, package, version, id, fixed, severity, summary}] and a count of packages that
    weren't checked, for these SBOMs."""
    fetch_vuln = fetch_vuln or (lambda i: get(f"{API}/vulns/{i}"))
    asked, unchecked = [], {}
    for name, sbom in sboms:
        unchecked[name] = 0
        for c in components(sbom):
            if c.get("type") != "library":
                continue
            q = query_of(c)
            if q is None:
                unchecked[name] += 1
            else:
                asked.append((name, c, *q))
    ids = fetch_ids([q for _, _, q, _ in asked])
    cache, findings = {}, []
    for (name, c, q, label), found in zip(asked, ids):
        for i in found:
            if i not in cache:
                cache[i] = fetch_vuln(i)
            v = cache[i]
            findings.append({
                "can": name, "package": label, "version": q["version"], "id": i,
                "fixed": fixed_in(v, q), "severity": severity(v),
                "summary": (v.get("summary") or "").strip(),
            })
    # The same package in several places (both libc6 paths) counts once.
    unique = {(f["can"], f["package"], f["version"], f["id"]): f for f in findings}
    return sorted(unique.values(), key=lambda f: (f["can"], f["package"], f["id"])), unchecked


def markdown(findings, unchecked):
    out = []
    for can in sorted(unchecked):
        mine = [f for f in findings if f["can"] == can]
        fixable = [f for f in mine if f["fixed"]]
        out.append(f"### Known vulnerabilities: {can}\n")
        out.append(f"{len(mine)} advisories, {len(fixable)} with a fixed version; "
                   f"{unchecked[can]} packages not in OSV (runtimes, files), not checked.\n")
        if mine:
            out.append("| package | version | advisory | fixed in | severity |")
            out.append("|---|---|---|---|---|")
            for f in sorted(mine, key=lambda f: (not f["fixed"], f["package"], f["id"])):
                fixed = ", ".join(f["fixed"]) or "no fix yet"
                out.append(f"| {f['package']} | {f['version']} | [{f['id']}]"
                           f"(https://osv.dev/vulnerability/{f['id']}) | {fixed} | "
                           f"{f['severity'] or '-'} |")
        out.append("")
    return "\n".join(out)


# GitHub's security-severity for OSV's severity words (bands: low < 4, medium < 7, high < 9).
SEVERITY_SCORES = {"low": "2.0", "moderate": "5.5", "medium": "5.5", "high": "8.0", "critical": "9.5"}


def sarif(findings):
    """The findings as a SARIF 2.1.0 log: one rule per advisory, one result per package it
    affects. A finding's OSV severity, when it has one, becomes its security-severity; most
    Debian advisories have none."""
    rules, results = {}, []
    for f in findings:
        score = SEVERITY_SCORES.get(f["severity"])
        props = {"security-severity": score} if score else {}
        rules.setdefault(f["id"], {
            "id": f["id"],
            "shortDescription": {"text": f["summary"] or f["id"]},
            "helpUri": f"https://osv.dev/vulnerability/{f['id']}",
            "properties": props,
        })
        fixed = ", ".join(f["fixed"]) or "no fix yet"
        results.append({
            "ruleId": f["id"],
            "level": "warning",
            "message": {"text": f"{f['package']} {f['version']}: {f['id']}"
                                f"{' (' + f['summary'] + ')' if f['summary'] else ''}; fixed in {fixed}"},
            "locations": [{"physicalLocation": {"artifactLocation": {"uri": "sbom.json"}}}],
            "properties": props,
        })
    return {
        "version": "2.1.0",
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "runs": [{
            "tool": {"driver": {"name": "osv", "informationUri": "https://osv.dev",
                                "rules": list(rules.values())}},
            "results": results,
        }],
    }


def lock_sbom(text, name):
    """A stand-in SBOM of the Debian source packages a Canfile's lock pins."""
    lock = tomllib.loads(text).get("lock", {})
    suite = lock.get("inputs", {}).get("base", "debian:trixie@").split(":", 1)[1].split("@")[0]
    comps = []
    for key in sorted(lock.get("sources", {})):
        src, _, ver = key.partition("_")
        comps.append({"type": "library", "name": src, "version": ver,
                      "purl": f"pkg:deb/debian/{src}@{ver}?distro=debian-{suite}",
                      "properties": [{"name": "cantainer:source-package", "value": src},
                                     {"name": "cantainer:source-version", "value": ver}]})
    return {"metadata": {"component": {"name": name}}, "components": comps}


def fixed(before, after):
    """Markdown: the advisories in `before` (findings) that `after` no longer has."""
    left = {(f["can"], f["package"], f["id"]) for f in after}
    gone = {}
    for f in before:
        if (f["can"], f["package"], f["id"]) not in left:
            gone.setdefault((f["package"], f["id"]), set()).add(f["can"])
    if not gone:
        return "No known advisories are fixed by this change.\n"
    ids = sorted({i for _, i in gone})
    out = [f"Fixes {len(ids)} known advisories (OSV):\n", "| package | advisory | recipes |",
           "|---|---|---|"]
    for (pkg, i), cans in sorted(gone.items()):
        out.append(f"| {pkg} | [{i}](https://osv.dev/vulnerability/{i}) | {', '.join(sorted(cans))} |")
    return "\n".join(out) + "\n"


def self_test():
    deb = {"type": "library", "name": "libc6", "version": "2.41-1",
           "purl": "pkg:deb/debian/libc6@2.41-1?arch=amd64&distro=debian-trixie",
           "externalReferences": [{"url": "https://x/pool/main/g/glibc/glibc_2.41-1.dsc"}]}
    assert query_of(deb) == ({"package": {"name": "glibc", "ecosystem": "Debian:13"},
                              "version": "2.41-1"}, "libc6 (glibc)")
    # Properties win over the URL; an epoch is taken from the binary when the rest matches.
    tagged = dict(deb, properties=[{"name": "cantainer:source-package", "value": "glibc2"},
                                   {"name": "cantainer:source-version", "value": "9"}])
    assert query_of(tagged)[0]["package"]["name"] == "glibc2"
    crypt = {"type": "library", "name": "libcrypt1", "version": "1:4.4.38-1+b1",
             "purl": "pkg:deb/debian/libcrypt1@1:4.4.38-1+b1?distro=debian-13",
             "externalReferences": [{"url": "https://x/libxcrypt_4.4.38-1.dsc"}]}
    assert query_of(crypt)[0] == {"package": {"name": "libxcrypt", "ecosystem": "Debian:13"},
                                  "version": "1:4.4.38-1"}
    go = {"type": "library", "name": "golang.org/x/net", "version": "v0.61.0",
          "purl": "pkg:golang/golang.org/x/net@v0.61.0"}
    npm = {"type": "library", "name": "@scope/x", "version": "1.0.0",
           "purl": "pkg:npm/%40scope/x@1.0.0"}
    assert query_of(go)[0] == {"package": {"purl": "pkg:golang/golang.org/x/net"},
                               "version": "v0.61.0"}
    assert query_of(npm)[0]["package"]["purl"] == "pkg:npm/%40scope/x"
    assert query_of({"type": "library", "name": "node", "purl": "pkg:generic/node@24"}) is None
    sbom = {"components": [deb, dict(deb), {"type": "library", "name": "prog",
                                            "purl": "pkg:generic/prog@1", "components": [go]},
                           {"type": "file", "name": "usr/bin/x"}]}
    vulns = {
        "DSA-1": {"summary": "glibc", "affected": [
            {"package": {"name": "glibc", "ecosystem": "Debian:13"},
             "ranges": [{"events": [{"introduced": "0"}, {"fixed": "2.41-2"}]}]},
            {"package": {"name": "glibc", "ecosystem": "Debian:12"},
             "ranges": [{"events": [{"fixed": "2.36-9"}]}]}]},
        "GO-1": {"database_specific": {"severity": "HIGH"}, "affected": [
            {"package": {"purl": "pkg:golang/golang.org/x/net"},
             "ranges": [{"events": [{"fixed": "0.62.0"}]}]}]},
        "DEBIAN-CVE-2": {"affected": [{"package": {"name": "glibc", "ecosystem": "Debian:13"},
                                       "ranges": [{"events": [{"introduced": "0"}]}]}]},
    }
    answers = {"glibc": ["DSA-1", "DEBIAN-CVE-2"], "pkg:golang/golang.org/x/net": ["GO-1"]}

    def ids(queries):
        return [answers.get(q["package"].get("name") or q["package"]["purl"], []) for q in queries]

    findings, unchecked = scan([("c", sbom)], ids, vulns.__getitem__)
    assert [(f["package"], f["id"], f["fixed"]) for f in findings] == [
        ("golang.org/x/net", "GO-1", ["0.62.0"]),
        ("libc6 (glibc)", "DEBIAN-CVE-2", []),
        ("libc6 (glibc)", "DSA-1", ["2.41-2"]),
    ], findings
    assert unchecked == {"c": 1}
    md = markdown(findings, unchecked)
    assert "3 advisories, 2 with a fixed version; 1 packages" in md, md
    assert md.index("DSA-1") < md.index("DEBIAN-CVE-2"), md
    assert "| golang.org/x/net | v0.61.0 | [GO-1](https://osv.dev/vulnerability/GO-1) | 0.62.0 | high |" in md
    lock = ('[lock.inputs]\nbase = "debian:trixie@20261101T000000Z"\n'
            '[lock.sources."glibc_2.41-1"]\nfiles = []\n[lock.sources."libxcrypt_1:4.4.38-1"]\nfiles = []\n')
    stand_in = lock_sbom(lock, "r")
    assert [query_of(c)[0] for c in components(stand_in)] == [
        {"package": {"name": "glibc", "ecosystem": "Debian:13"}, "version": "2.41-1"},
        {"package": {"name": "libxcrypt", "ecosystem": "Debian:13"}, "version": "1:4.4.38-1"}]
    after = [f for f in findings if f["id"] != "DSA-1"]
    gone = fixed(findings, after)
    assert "Fixes 1 known advisories" in gone and "| libc6 (glibc) | [DSA-1]" in gone, gone
    assert "No known advisories" in fixed(after, after)
    log = sarif(findings)
    run = log["runs"][0]
    assert log["version"] == "2.1.0" and len(run["results"]) == 3
    assert [r["id"] for r in run["tool"]["driver"]["rules"]] == ["GO-1", "DEBIAN-CVE-2", "DSA-1"]
    go_result = run["results"][0]
    assert go_result["properties"] == {"security-severity": "8.0"}, go_result
    assert go_result["message"]["text"] == "golang.org/x/net v0.61.0: GO-1; fixed in 0.62.0"
    assert run["results"][1]["properties"] == {}
    assert "no fix yet" in run["results"][1]["message"]["text"]
    print("osv.py: self-test passed")


def main():
    args = sys.argv[1:]
    if args == ["--self-test"]:
        self_test()
        return
    if args[:1] == ["--fixed"] and len(args) == 3:
        with open(args[1]) as b, open(args[2]) as a:
            print(fixed(json.load(b), json.load(a)))
        return
    out_json = out_sarif = None
    if args[:1] == ["--json"]:
        out_json, args = args[1], args[2:]
    if args[:1] == ["--sarif"]:
        out_sarif, args = args[1], args[2:]
    locks = args[:1] == ["--locks"]
    args = args[1:] if locks else args
    if not args:
        sys.exit("usage: osv.py [--json OUT] [--locks] FILE... | --fixed BEFORE AFTER | --self-test")
    sboms = []
    for path in args:
        with open(path) as f:
            if locks:
                name = path.split("/")[-2] if "/" in path else path
                sbom = lock_sbom(f.read(), name)
            else:
                sbom = json.load(f)
                name = (sbom.get("metadata", {}).get("component", {}) or {}).get("name") or path
        sboms.append((name, sbom))
    try:
        findings, unchecked = scan(sboms)
    except (urllib.error.URLError, TimeoutError, OSError, RuntimeError, KeyError) as e:
        print(f"osv.py: the scan didn't finish: {e}", file=sys.stderr)
        print("### Known vulnerabilities\n\nThe scan didn't finish (OSV didn't answer); "
              "nothing is known about these cans.\n")
        sys.exit(1)
    print(markdown(findings, unchecked))
    if out_json:
        with open(out_json, "w") as f:
            json.dump(findings, f, indent=1)
    if out_sarif:
        with open(out_sarif, "w") as f:
            json.dump(sarif(findings), f, indent=1)


main()
