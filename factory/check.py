#!/usr/bin/env python3
"""The factory's workflow-injection test (design/CAN-IMPORT.md §10 in cantainer/cantainer).

A `${{ ... }}` expression inside a workflow's `run:` script is pasted into the script before the
shell sees it, so a value from a catalog, a branch name or an input becomes code. The factory
handles untrusted catalog data, so its workflows pass every value through `env:` instead, and
this check fails when any `run:` step contains `${{` at all.

    python3 -I factory/check.py .github/workflows/factory.yml ...
    python3 -I factory/check.py --self-test

Python standard library only; YAML is read line by line (block scalars and one-line `run:`),
which is all the workflows use.
"""

import re
import sys

RUN = re.compile(r"^(\s*)(?:-\s+)?run:\s*(.*)$")


def problems(text, name="workflow"):
    """Each `run:` line holding an expression, as `NAME:LINE: ...`."""
    out = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        m = RUN.match(lines[i])
        if not m:
            i += 1
            continue
        indent, rest = len(m.group(1)), m.group(2)
        script = [(i + 1, rest)]
        if rest.strip() in ("|", ">", "|-", ">-", "|+", ">+"):
            j = i + 1
            while j < len(lines) and (not lines[j].strip() or len(lines[j]) - len(lines[j].lstrip()) > indent):
                script.append((j + 1, lines[j]))
                j += 1
            i = j
        else:
            i += 1
        for n, line in script:
            if "${{" in line:
                out.append(f"{name}:{n}: an expression in a run: script (pass it through env:): {line.strip()}")
    return out


GOOD = """
jobs:
  run:
    steps:
      - name: Discover
        env:
          SINCE: ${{ inputs.since }}
        run: |
          cant factory discover --since "$SINCE" -o out.json
      - run: echo "$GITHUB_RUN_ID"
"""

BAD = """
jobs:
  run:
    steps:
      - name: Discover
        run: |
          cant factory discover --since "${{ inputs.since }}"
      - run: echo ${{ github.event.pull_request.title }}
"""


def self_test():
    assert problems(GOOD) == [], problems(GOOD)
    bad = problems(BAD, "bad.yml")
    assert len(bad) == 2, bad
    assert bad[0].startswith("bad.yml:7:") and "inputs.since" in bad[0], bad
    assert bad[1].startswith("bad.yml:8:"), bad
    print("factory/check.py: self-test passed")


def main(argv):
    if argv[1:] == ["--self-test"]:
        self_test()
        return 0
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    found = []
    for path in argv[1:]:
        with open(path, encoding="utf-8") as f:
            found += problems(f.read(), path)
    for p in found:
        print(p, file=sys.stderr)
    if not found:
        print(f"factory/check.py: {len(argv) - 1} workflows, no expressions in run: scripts")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
