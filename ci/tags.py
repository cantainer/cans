#!/usr/bin/env python3
"""Which tags a build of VERSION should be pushed as (cantainer docs/reference/canfile.md section 3.5).

    tags.py VERSION [EXISTING_TAG...]   prints one tag per line
    tags.py --self-test

Docker Official Images conventions: a build of 2.2.1 is pushed as 2.2.1, and as 2.2, 2 and
latest unless a newer version under that tag is already published (EXISTING_TAG lists what the
registry has). A version that isn't all numbers (1.0.0-rc1, 2026a) gets only its own tag.
"""

import sys


def numeric(v):
    """(2, 2, 1) for "2.2.1"; None unless it's dot-separated numbers."""
    parts = v.split(".")
    if not parts or not all(p.isdigit() for p in parts):
        return None
    return tuple(int(p) for p in parts)


def tags(version, existing):
    own = numeric(version)
    if own is None:
        return [version]
    published = [n for n in (numeric(t) for t in existing) if n is not None and len(n) == len(own)]
    out = [version]
    # Shorter prefixes: 2.2 and 2 for 2.2.1 (not the version itself).
    for k in range(len(own) - 1, 0, -1):
        prefix = own[:k]
        if not any(p[:k] == prefix and p > own for p in published):
            out.append(".".join(str(x) for x in prefix))
    if not any(p > own for p in published):
        out.append("latest")
    return out


def self_test():
    cases = [
        (("2.2.1", []), ["2.2.1", "2.2", "2", "latest"]),
        (("2.2.1", ["2.2.1", "2.2", "2", "latest"]), ["2.2.1", "2.2", "2", "latest"]),
        (("2.2.0", ["2.2.1"]), ["2.2.0"]),
        (("2.1.5", ["2.2.1"]), ["2.1.5", "2.1"]),
        (("1.9.0", ["2.2.1"]), ["1.9.0", "1.9", "1"]),
        (("3.0.0", ["2.2.1", "latest"]), ["3.0.0", "3.0", "3", "latest"]),
        (("2.2.1", ["2.10.0"]), ["2.2.1", "2.2"]),
        (("1.0.0-rc1", []), ["1.0.0-rc1"]),
        (("2026a", []), ["2026a"]),
        (("7", ["6"]), ["7", "latest"]),
        (("2.2.1", ["2.3", "sha256-abc", "2.3.0.1"]), ["2.2.1", "2.2", "2", "latest"]),
    ]
    for (version, existing), want in cases:
        got = tags(version, existing)
        assert got == want, f"{version} {existing}: {got} != {want}"
    print(f"tags.py: {len(cases)} cases passed")


def main():
    if sys.argv[1:] == ["--self-test"]:
        self_test()
        return
    if len(sys.argv) < 2:
        sys.exit("usage: tags.py VERSION [EXISTING_TAG...] | --self-test")
    for t in tags(sys.argv[1], sys.argv[2:]):
        print(t)


main()
