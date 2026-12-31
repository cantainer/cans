#!/usr/bin/env python3
"""The gate on a can's scan reports: stops a pull request on a finding nobody accepted.

    gate.py RECIPE REPORT.sarif...   Markdown on stdout (for $GITHUB_STEP_SUMMARY); exit 1 when
                                     a blocking finding isn't accepted
    gate.py --self-test

A report is `TIME-LABEL.sarif` as `cant scan` stores it; LABEL is the scanner (its definition's
name), and only the newest report per scanner counts. What blocks depends on the scanner
(ci/scanners.toml [gate]): "any" result, a "warning" or worse, "high" (SARIF level error,
or a security-severity of 7.0 or more), or "report" (nothing: monitoring mode). A report whose
scan was incomplete (a SARIF invocation with executionSuccessful false) has its reasons listed.

A blocking finding passes when recipes/RECIPE/accepted.toml names it:

    [[accepted]]
    scanner = "osv"
    rule = "DEBIAN-CVE-2026-1234"   # optional: the SARIF ruleId
    match = "libc6"                 # optional: text in the result's message or location
    reason = "Not reachable: the can never resolves names through NSS."

An entry without a reason is an error; one that matches nothing is reported as stale (the
finding went away: remove the entry).
"""

import json
import os
import re
import sys
import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEVELS = {"none": 0, "note": 1, "warning": 2, "error": 3}


def gate_config():
    with open(os.path.join(ROOT, "ci", "scanners.toml"), "rb") as f:
        return tomllib.load(f).get("gate", {})


def label_of(path):
    """`20261216T114205Z-gitleaks.sarif` -> (`20261216T114205Z`, `gitleaks`); a `-2` suffix
    (two reports in one second) stays with the time."""
    m = re.match(r"^(\d{8}T\d{6}Z)-(.+?)(-\d+)?\.sarif$", os.path.basename(path))
    if not m:
        return None
    return m.group(1) + (m.group(3) or ""), m.group(2)


def newest(paths):
    """The newest report per scanner: {label: path}."""
    best = {}
    for p in paths:
        parsed = label_of(p)
        if parsed is None:
            continue
        time, label = parsed
        if label not in best or time > best[label][0]:
            best[label] = (time, p)
    return {label: p for label, (_, p) in best.items()}


def score(result, rules):
    for props in (result.get("properties") or {}, (rules.get(result.get("ruleId")) or {}).get("properties") or {}):
        v = props.get("security-severity")
        try:
            return float(v)
        except (TypeError, ValueError):
            continue
    return None


def findings(log):
    """Every result of a SARIF log: (rule, level, score, text, location)."""
    out = []
    for run in log.get("runs", []):
        rules = {r.get("id"): r for r in (run.get("tool", {}).get("driver", {}).get("rules") or [])}
        for r in run.get("results") or []:
            rule = rules.get(r.get("ruleId")) or {}
            level = r.get("level") or (rule.get("defaultConfiguration") or {}).get("level") or "warning"
            loc = ""
            for l in r.get("locations") or []:
                loc = ((l.get("physicalLocation") or {}).get("artifactLocation") or {}).get("uri", "")
                if loc:
                    break
            out.append((r.get("ruleId") or "", level, score(r, rules),
                        (r.get("message") or {}).get("text", ""), loc))
    return out


def blocks(mode, level, sev):
    if mode == "report":
        return False
    if mode == "any":
        return True
    if mode == "warning":
        return LEVELS.get(level, 2) >= LEVELS["warning"]
    return level == "error" or (sev is not None and sev >= 7.0)


def incomplete(log):
    """The reasons a report's scan was incomplete: each invocation with executionSuccessful
    false gives its notifications' texts (or one general reason)."""
    out = []
    for run in log.get("runs") or []:
        for inv in run.get("invocations") or []:
            if inv.get("executionSuccessful") is not False:
                continue
            said = [str((n.get("message") or {}).get("text") or "").strip()
                    for n in inv.get("toolExecutionNotifications") or []]
            out += [t for t in said if t] or ["the scanner says it didn't finish"]
    return out


def matches(entry, scanner, f):
    rule, _, _, text, loc = f
    return (entry.get("scanner") == scanner
            and entry.get("rule") in (None, rule)
            and (entry.get("match") is None or entry["match"] in text or entry["match"] in loc))


def gate(recipe, reports, accepted, modes, gaps=None):
    """(Markdown, passed). `gaps`: {scanner: reasons its scan was incomplete}."""
    gaps = gaps or {}
    problems = [f"accepted.toml entry {i}: no reason" for i, e in enumerate(accepted)
                if not str(e.get("reason", "")).strip()]
    used = set()
    lines = [f"### Gate: {recipe}\n"]
    blocked = []
    for scanner in sorted(reports):
        found = reports[scanner]
        mode = modes.get(scanner, "high")
        mine = [f for f in found if blocks(mode, f[1], f[2])]
        lines.append(f"- {scanner}: {len(found)} results, {len(mine)} that block ({mode})")
        for why in gaps.get(scanner, [])[:5]:
            lines.append(f"  - incomplete, so not clean: {why[:200]}")
        for f in mine:
            hit = [i for i, e in enumerate(accepted) if matches(e, scanner, f)]
            used.update(hit)
            if hit:
                lines.append(f"  - accepted: `{f[0]}` {f[3][:200]} ({accepted[hit[0]]['reason']})")
            else:
                blocked.append((scanner, f))
    if blocked:
        lines.append("\n**Blocking findings, not accepted** (fix them, or accept each in "
                     f"recipes/{recipe}/accepted.toml with a reason):\n")
        for scanner, (rule, level, sev, text, loc) in blocked:
            where = f" at `{loc}`" if loc else ""
            sev_text = f", security-severity {sev}" if sev is not None else ""
            lines.append(f"- {scanner} `{rule}` ({level}{sev_text}){where}: {text[:300]}")
    stale = [i for i in range(len(accepted)) if i not in used]
    for i in stale:
        e = accepted[i]
        lines.append(f"- stale accepted.toml entry {i} ({e.get('scanner')} {e.get('rule') or ''} "
                     f"{e.get('match') or ''}): it matches nothing now; remove it")
    for p in problems:
        lines.append(f"- **{p}**")
    return "\n".join(lines) + "\n", not blocked and not problems


def self_test():
    assert label_of("/x/20261216T114205Z-gitleaks.sarif") == ("20261216T114205Z", "gitleaks")
    assert label_of("20261216T114205Z-guarddog-pypi-2.sarif") == ("20261216T114205Z-2", "guarddog-pypi")
    assert label_of("20261216T114205Z-lint.json") is None
    assert newest(["a/20261201T000000Z-osv.sarif", "a/20261216T000000Z-osv.sarif",
                   "b/20261210T000000Z-gitleaks.sarif"]) == {
        "osv": "a/20261216T000000Z-osv.sarif", "gitleaks": "b/20261210T000000Z-gitleaks.sarif"}
    log = {"runs": [{"tool": {"driver": {"rules": [
        {"id": "CVE-1", "properties": {"security-severity": "8.0"}},
        {"id": "E", "defaultConfiguration": {"level": "error"}}]}},
        "results": [
            {"ruleId": "CVE-1", "level": "warning", "message": {"text": "libc6 2.41: CVE-1"},
             "locations": [{"physicalLocation": {"artifactLocation": {"uri": "sbom.json"}}}]},
            {"ruleId": "LOW", "level": "warning", "message": {"text": "zlib: LOW"},
             "properties": {"security-severity": "3.0"}},
            {"ruleId": "E", "message": {"text": "broken"}},
            {"ruleId": "N", "level": "note", "message": {"text": "a capability"}}]}]}
    fs = findings(log)
    assert [(f[0], f[1], f[2]) for f in fs] == [
        ("CVE-1", "warning", 8.0), ("LOW", "warning", 3.0), ("E", "error", None), ("N", "note", None)]
    assert [blocks("high", f[1], f[2]) for f in fs] == [True, False, True, False]
    assert [blocks("warning", f[1], f[2]) for f in fs] == [True, True, True, False]
    assert all(blocks("any", f[1], f[2]) for f in fs)
    modes = {"osv": "high"}
    md, ok = gate("r", {"osv": fs}, [], modes)
    assert not ok and "osv: 4 results, 2 that block (high)" in md and "`CVE-1`" in md, md
    accepted = [{"scanner": "osv", "rule": "CVE-1", "match": "libc6", "reason": "not reachable"},
                {"scanner": "osv", "rule": "E", "reason": "known"},
                {"scanner": "osv", "rule": "GONE", "reason": "fixed since"}]
    md, ok = gate("r", {"osv": fs}, accepted, modes)
    assert ok, md
    assert "accepted: `CVE-1`" in md and "(not reachable)" in md, md
    assert "stale accepted.toml entry 2" in md, md
    md, ok = gate("r", {"osv": fs}, [dict(accepted[0], reason=" "), accepted[1]], modes)
    assert not ok and "entry 0: no reason" in md, md
    md, ok = gate("r", {"gitleaks": []}, [], {"gitleaks": "any"})
    assert ok and "gitleaks: 0 results, 0 that block (any)" in md, md
    # "report" (monitoring mode) blocks nothing, and lists an incomplete scan's reasons.
    assert not any(blocks("report", f[1], f[2]) for f in fs)
    gap_log = {"runs": [{"invocations": [{"executionSuccessful": False, "toolExecutionNotifications": [
        {"message": {"text": "node 24 can't be looked up"}}]}], "results": []}]}
    assert incomplete(gap_log) == ["node 24 can't be looked up"]
    assert incomplete({"runs": [{"invocations": [{"executionSuccessful": False}]}]}) == [
        "the scanner says it didn't finish"]
    assert incomplete(log) == [] and incomplete({"runs": [{"invocations": [{"executionSuccessful": True}]}]}) == []
    md, ok = gate("r", {"omg": fs}, [], {"omg": "report"}, {"omg": incomplete(gap_log)})
    assert ok and "omg: 4 results, 0 that block (report)" in md, md
    assert "incomplete, so not clean: node 24 can't be looked up" in md, md
    print("gate.py: self-test passed")


def main():
    args = sys.argv[1:]
    if args == ["--self-test"]:
        self_test()
        return
    if len(args) < 1:
        sys.exit("usage: gate.py RECIPE REPORT.sarif... | --self-test")
    recipe, paths = args[0], args[1:]
    reports, gaps = {}, {}
    for label, path in newest(paths).items():
        if label == "lint":
            continue  # report-only (cant lint): refusals are often harmless probes
        with open(path) as f:
            log = json.load(f)
        reports[label] = findings(log)
        gaps[label] = incomplete(log)
    accepted_file = os.path.join(ROOT, "recipes", recipe, "accepted.toml")
    accepted = []
    if os.path.exists(accepted_file):
        with open(accepted_file, "rb") as f:
            accepted = tomllib.load(f).get("accepted", [])
    md, ok = gate(recipe, reports, accepted, gate_config(), gaps)
    print(md)
    sys.exit(0 if ok else 1)


main()
