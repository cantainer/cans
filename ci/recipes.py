#!/usr/bin/env python3
"""Which recipes a build covers: only the touched ones when a change stays inside recipes/.

    recipes.py [CHANGED_FILE...]   JSON list of recipe names on stdout
    recipes.py --all               every recipe
    recipes.py --darwin NAMES_JSON those of NAMES_JSON with a darwin build ([build.darwin]):
                                   the macOS rows of the test and reports jobs (ci/darwin.sh)
    recipes.py --self-test

With no changed files (a manual run, or a diff that couldn't be computed: pass --all), every
recipe builds. When every changed file is under recipes/NAME/, only those recipes build. Any
other change (ci/, scanners/, the workflows, the README...) can affect every can, so every
recipe builds. A change that only removes recipes builds every recipe too: there would be
nothing else to build, and an empty matrix is an error in GitHub Actions.
"""

import json
import os
import sys
import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def all_recipes(root=ROOT):
    d = os.path.join(root, "recipes")
    return sorted(n for n in os.listdir(d) if os.path.isfile(os.path.join(d, n, "Canfile")))


def select(changed, recipes):
    touched = set()
    for path in changed:
        parts = path.split("/")
        if len(parts) < 3 or parts[0] != "recipes":
            return list(recipes)
        touched.add(parts[1])
    chosen = [r for r in recipes if r in touched]
    return chosen or list(recipes)


def with_darwin(names, root=ROOT):
    def has(name):
        with open(os.path.join(root, "recipes", name, "Canfile"), "rb") as f:
            return "darwin" in tomllib.load(f).get("build", {})

    return [n for n in names if has(n)]


def self_test():
    rs = ["a", "b", "c"]
    assert select(["recipes/b/Canfile"], rs) == ["b"]
    assert select(["recipes/b/Canfile", "recipes/a/accepted.toml"], rs) == ["a", "b"]
    assert select(["recipes/b/Canfile", "ci/osv.py"], rs) == rs
    assert select([".github/workflows/build.yml"], rs) == rs
    assert select(["recipes/README.md"], rs) == rs
    assert select(["recipes/gone/Canfile"], rs) == rs
    assert select([], rs) == rs
    assert "server-memory" in all_recipes()
    assert with_darwin(["server-memory"]) == ["server-memory"]
    assert with_darwin([]) == []
    print("recipes.py: self-test passed")


def main():
    args = sys.argv[1:]
    if args == ["--self-test"]:
        self_test()
        return
    if len(args) == 2 and args[0] == "--darwin":
        print(json.dumps(with_darwin(json.loads(args[1])), separators=(",", ":")))
        return
    recipes = all_recipes()
    print(json.dumps(recipes if args == ["--all"] else select(args, recipes), separators=(",", ":")))


main()
