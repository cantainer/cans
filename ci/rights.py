#!/usr/bin/env python3
"""What a pull request changes in what a can may do: its rights against the published can's.

    rights.py NAME NEW.json [OLD.json]   Markdown on stdout (for $GITHUB_STEP_SUMMARY); exit 1
                                         when a right was added that accepted-rights.toml
                                         doesn't name
    rights.py --self-test

NEW.json is `cant inspect --json` of the can the pull request built; OLD.json the same of the
published can (`ghcr.io/cantainer/NAME:latest`), absent for a new recipe, whose every right
then counts as added. Their `rights` are compared member by member (cantainer
docs/reference/inspect-json.md):

    read, write, exec, cants, env   sets: each item added or removed
    unix_sockets, chmod_by_path     flags: turned on (added) or off (removed)
    network                         none < hosts < any; between two allow lists, each host and
                                    each variable naming a host, added or removed

A member this script doesn't know, or a value it can't read, is a change it can't order: it
counts as added. Removed rights never fail the check.

An added right passes when recipes/NAME/accepted-rights.toml names it:

    [[accepted]]
    right = "network.hosts"         # read, write, exec, cants, env, unix_sockets,
                                    # chmod_by_path, network, network.hosts, network.from_env
    value = "api.example.com:443"   # the item; omit it for a flag, or "any" for network
    reason = "The server's own API."

An entry without a reason is an error; one that matches nothing is reported as stale (the
right is published now, or no longer asked for: remove the entry). Python standard library only.
"""

import json
import os
import sys
import tomllib

SETS = ("read", "write", "exec", "cants", "env")
FLAGS = ("unix_sockets", "chmod_by_path")
KNOWN = set(SETS) | set(FLAGS) | {"network"}
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def net_of(n):
    """("none" | "hosts" | "any" | "unknown", hosts, from_env) of a `network` value."""
    if n is None:
        return "none", set(), set()
    if n == "any":
        return "any", set(), set()
    if isinstance(n, dict) and set(n) == {"hosts"} and isinstance(n["hosts"], dict):
        h = n["hosts"]
        hosts, env = h.get("hosts", []), h.get("from_env", [])
        if set(h) <= {"hosts", "from_env"} and all(isinstance(x, str) for x in hosts + env):
            return "hosts", set(hosts), set(env)
    return "unknown", set(), set()


def changes(new, old):
    """[(kind, right, value)]: kind "added" or "removed"; value None for a flag. `old` None:
    a new recipe, everything added."""
    old = old or {}
    out = []
    for m in SETS:
        a, b = new.get(m, []), old.get(m, [])
        if not (isinstance(a, list) and isinstance(b, list)):
            out.append(("added", m, json.dumps(a)))
            continue
        out += [("added", m, x) for x in sorted(set(a) - set(b))]
        out += [("removed", m, x) for x in sorted(set(b) - set(a))]
    for m in FLAGS:
        a, b = new.get(m, False), old.get(m, False)
        if a is not True and a is not False:
            out.append(("added", m, json.dumps(a)))
        elif a and not b:
            out.append(("added", m, None))
        elif b and not a:
            out.append(("removed", m, None))
    (ka, ha, ea), (kb, hb, eb) = net_of(new.get("network")), net_of(old.get("network"))
    if ka == "unknown" or kb == "unknown":
        # Either side unreadable: a change that can't be ordered.
        if new.get("network") != old.get("network"):
            out.append(("added", "network", json.dumps(new.get("network"))))
    elif ka == "any" and kb != "any":
        out.append(("added", "network", "any"))
    elif kb == "any" and ka != "any":
        out.append(("removed", "network", "any"))
    if ka == "hosts" and kb != "unknown":
        out += [("added", "network.hosts", x) for x in sorted(ha - hb)]
        out += [("added", "network.from_env", x) for x in sorted(ea - eb)]
    if kb == "hosts" and ka in ("none", "hosts"):
        out += [("removed", "network.hosts", x) for x in sorted(hb - ha)]
        out += [("removed", "network.from_env", x) for x in sorted(eb - ea)]
    for m in sorted(set(new) - KNOWN):
        if new[m] != old.get(m):
            out.append(("added", m, json.dumps(new[m])))
    return out


def accepted_of(path):
    """The [[accepted]] entries of `path` ([] when there's none), each with a reason."""
    if not os.path.exists(path):
        return []
    with open(path, "rb") as f:
        doc = tomllib.load(f)
    entries = doc.get("accepted", [])
    for i, e in enumerate(entries):
        if not isinstance(e, dict) or not isinstance(e.get("right"), str):
            raise ValueError(f"{path}: entry {i + 1} needs a right")
        if not isinstance(e.get("reason"), str) or not e["reason"].strip():
            raise ValueError(f"{path}: entry {i + 1} ({e['right']}) needs a reason")
    return entries


def matches(entry, right, value):
    return entry["right"] == right and entry.get("value") == value


def cell(s):
    """Text safe in a Markdown table cell (inspect's values and the reasons are untrusted)."""
    s = "".join(c for c in str(s) if c.isprintable())[:200]
    return "`" + s.replace("`", "'").replace("|", "\\|") + "`" if s else ""


def report(name, new_doc, old_doc, accepted):
    """(Markdown, ok) for the step summary."""
    found = changes(new_doc.get("rights", {}), old_doc.get("rights", {}) if old_doc else None)
    lines = [f"### Rights: {name}", ""]
    if old_doc is None:
        lines += ["A new recipe: every right it asks for is new.", ""]
    lines += ["What the can's label says now:", ""]
    lines += [f"- {cell(l.get('text', ''))}" for l in new_doc.get("label", []) if isinstance(l, dict)]
    if old_doc is not None:
        lines += ["", "Published:", ""]
        lines += [f"- {cell(l.get('text', ''))}" for l in old_doc.get("label", []) if isinstance(l, dict)]
    lines.append("")
    if not found:
        lines.append("No change in what it may do.")
        return "\n".join(lines) + "\n", True
    lines += ["| Change | Right | Value | Accepted |", "|---|---|---|---|"]
    ok, used = True, set()
    for kind, right, value in found:
        hit = next((i for i, e in enumerate(accepted) if matches(e, right, value)), None)
        if kind == "added" and hit is None:
            ok = False
        if hit is not None:
            used.add(hit)
        mark = cell(accepted[hit]["reason"]) if hit is not None else ("no" if kind == "added" else "")
        lines.append(f"| {kind} | {cell(right)} | {cell(value or '')} | {mark} |")
    for i, e in enumerate(accepted):
        if i not in used:
            lines.append(f"\nStale in accepted-rights.toml: {cell(e['right'])} {cell(e.get('value', ''))}: remove it.")
    if not ok:
        lines += ["", f"A right was added. If it's needed, say why in recipes/{name}/accepted-rights.toml "
                  "(`right`, `value`, `reason`); the maintainer reviews it with the recipe."]
    return "\n".join(lines) + "\n", ok


def self_test():
    hosts = lambda h=(), e=(): {"hosts": {"hosts": list(h), "from_env": list(e)}}
    assert changes({}, {}) == []
    assert changes({"read": ["/a"], "env": ["HOME"]}, None) == [("added", "read", "/a"), ("added", "env", "HOME")]
    assert changes({"write": ["/b"]}, {"write": ["/a"]}) == [("added", "write", "/b"), ("removed", "write", "/a")]
    assert changes({"unix_sockets": True}, {}) == [("added", "unix_sockets", None)]
    assert changes({}, {"chmod_by_path": True}) == [("removed", "chmod_by_path", None)]
    assert changes({"network": "any"}, {}) == [("added", "network", "any")]
    assert changes({"network": "any"}, {"network": hosts(["a:443"])}) == [("added", "network", "any")]
    assert changes({}, {"network": "any"}) == [("removed", "network", "any")]
    assert changes({"network": hosts(["a:443"])}, {"network": "any"}) == [
        ("removed", "network", "any"), ("added", "network.hosts", "a:443")]
    assert changes({"network": hosts(["a:443", "b:443"], ["X"])}, {"network": hosts(["a:443"])}) == [
        ("added", "network.hosts", "b:443"), ("added", "network.from_env", "X")]
    assert changes({"network": hosts(["a:443"])}, {"network": hosts(["a:443", "c:443"], ["Y"])}) == [
        ("removed", "network.hosts", "c:443"), ("removed", "network.from_env", "Y")]
    assert changes({}, {"network": hosts(["a:443"])}) == [("removed", "network.hosts", "a:443")]
    # What it can't read counts as added.
    assert changes({"network": {"proxy": "x"}}, {})[0][:2] == ("added", "network")
    assert changes({"network": hosts(["a:443"])}, {"network": {"proxy": "x"}}) == [
        ("added", "network", json.dumps(hosts(["a:443"])))]
    assert changes({"network": {"proxy": "x"}}, {"network": {"proxy": "x"}}) == []
    assert changes({"read": "/a"}, {})[0][:2] == ("added", "read")
    assert changes({"unix_sockets": "yes"}, {})[0][:2] == ("added", "unix_sockets")
    assert changes({"devices": ["gpu"]}, {}) == [("added", "devices", '["gpu"]')]
    assert changes({"devices": ["gpu"]}, {"devices": ["gpu"]}) == []

    new = {"rights": {"network": hosts(["api.x:443"]), "env": ["HOME", "TOKEN"]},
           "label": [{"text": "connect to api.x:443"}, {"text": "receive | the `TOKEN`"}]}
    old = {"rights": {"network": hosts(["api.x:443"]), "env": ["HOME"]}, "label": [{"text": "no files"}]}
    text, ok = report("x", new, old, [])
    assert not ok and "| added | `env` | `TOKEN` | no |" in text, text
    assert "receive \\| the 'TOKEN'" in text, text
    text, ok = report("x", new, old, [{"right": "env", "value": "TOKEN", "reason": "Its API key."},
                                      {"right": "read", "value": "/gone", "reason": "old"}])
    assert ok and "`Its API key.`" in text and "Stale in accepted-rights.toml: `read` `/gone`" in text, text
    text, ok = report("x", old, old, [])
    assert ok and "No change" in text
    text, ok = report("x", {"rights": {}, "label": []}, None, [])
    assert ok and "A new recipe" in text
    text, ok = report("x", old, None, [])
    assert not ok and "| added | `env` | `HOME` | no |" in text

    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "accepted-rights.toml")
        assert accepted_of(p) == []
        with open(p, "w") as f:
            f.write('[[accepted]]\nright = "env"\nvalue = "TOKEN"\n')
        try:
            accepted_of(p)
        except ValueError as e:
            assert "needs a reason" in str(e)
        else:
            raise AssertionError("an entry without a reason passed")
    print("rights.py: self-test passed")


def main():
    args = sys.argv[1:]
    if args == ["--self-test"]:
        self_test()
        return 0
    if len(args) not in (2, 3):
        sys.exit(__doc__.split("\n\n")[1])
    name = args[0]
    with open(args[1], encoding="utf-8") as f:
        new = json.load(f)
    old = None
    if len(args) == 3:
        with open(args[2], encoding="utf-8") as f:
            old = json.load(f)
    accepted = accepted_of(os.path.join(ROOT, "recipes", name, "accepted-rights.toml"))
    text, ok = report(name, new, old, accepted)
    print(text)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
