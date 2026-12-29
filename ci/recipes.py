#!/usr/bin/env python3
"""Which recipes a build covers: only the touched ones when a change stays inside recipes/.

    recipes.py [CHANGED_FILE...]   JSON list of recipe names on stdout
    recipes.py --all               every recipe
    recipes.py --darwin NAMES_JSON those of NAMES_JSON with a darwin build ([build.darwin]):
                                   the macOS rows of the test and reports jobs (ci/darwin.sh)
    recipes.py --check-names OLD_JSON  refuses a recipe added since OLD_JSON (the names before
                                   the change) whose name is one canx reserves, or one edit
                                   from another recipe's (a lookalike)
    recipes.py --self-test

With no changed files (a manual run, or a diff that couldn't be computed: pass --all), every
recipe builds. When every changed file is under recipes/NAME/, only those recipes build;
README.md doesn't count (its table is generated from the recipes, and the lint job checks it),
so a new recipe with its README row builds only itself. Any other change (ci/, scanners/, the
workflows...) can affect every can, so every recipe builds. A change that only removes recipes builds every recipe too: there would be
nothing else to build, and an empty matrix is an error in GitHub Actions.

A recipe whose version factory/quarantine.toml lists is never built, tested or published
(cantainer design/CAN-FACTORY-OPS.md, quarantine): a quarantined version isn't published again,
and main stays green while it's quarantined. A newer version builds normally. ci/hub.py checks
the file's entries; here a file that doesn't parse stops the build.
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
        if path == "README.md":
            continue
        parts = path.split("/")
        if len(parts) < 3 or parts[0] != "recipes":
            return list(recipes)
        touched.add(parts[1])
    chosen = [r for r in recipes if r in touched]
    return chosen or list(recipes)


def quarantined(root=ROOT):
    """The recipes whose Canfile version factory/quarantine.toml lists."""
    path = os.path.join(root, "factory", "quarantine.toml")
    if not os.path.isfile(path):
        return set()
    with open(path, "rb") as f:
        entries = tomllib.load(f).get("can", [])

    def bare(v):
        return v[1:] if v.startswith("v") else v
    out = set()
    for e in entries:
        name = e.get("name", "")
        canfile = os.path.join(root, "recipes", name, "Canfile")
        if not os.path.isfile(canfile):
            continue
        with open(canfile, "rb") as f:
            version = str(tomllib.load(f).get("version", ""))
        if bare(version) in {bare(str(v)) for v in e.get("versions", [])}:
            out.add(name)
    return out


def with_darwin(names, root=ROOT):
    def has(name):
        with open(os.path.join(root, "recipes", name, "Canfile"), "rb") as f:
            return "darwin" in tomllib.load(f).get("build", {})

    return [n for n in names if has(n)]


# canx's command words (cantainer cant_registry::catalog::RESERVED; ci/hub.py refuses them too).
CANX_RESERVED = frozenset({"help", "info", "list", "run", "search", "source", "update", "x"})


def one_edit(a, b):
    """True when `a` and `b` differ by exactly one insertion, deletion or substitution
    (cantainer's lookalike rule: equal, or one edit, from another name)."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    return a[i + (len(a) == len(b)):] == b[i + 1:]


def name_problems(old, now):
    """Why each recipe in `now` but not in `old` may not have its name."""
    out = []
    for name in sorted(set(now) - set(old)):
        if name in CANX_RESERVED:
            out.append(f"{name}: a word canx reserves for its commands")
        near = [o for o in now if o != name and one_edit(name, o)]
        if near:
            out.append(f"{name}: one letter from {', '.join(near)}; choose a name people won't confuse with it")
    return out


def self_test():
    rs = ["a", "b", "c"]
    assert select(["recipes/b/Canfile"], rs) == ["b"]
    assert select(["recipes/b/Canfile", "recipes/a/accepted.toml"], rs) == ["a", "b"]
    assert select(["recipes/b/Canfile", "ci/osv.py"], rs) == rs
    assert select([".github/workflows/build.yml"], rs) == rs
    assert select(["recipes/README.md"], rs) == rs
    # The README's generated table rides along with a recipe; alone, it builds every recipe.
    assert select(["recipes/b/Canfile", "README.md"], rs) == ["b"]
    assert select(["README.md"], rs) == rs
    assert select(["docs/README.md", "recipes/b/Canfile"], rs) == rs
    assert select(["recipes/gone/Canfile"], rs) == rs
    assert select([], rs) == rs
    assert "server-memory" in all_recipes()
    assert with_darwin(["server-memory"]) == ["server-memory"]
    assert with_darwin([]) == []
    assert one_edit("server-memory", "server-memorry") and one_edit("server-memory", "server-memorx")
    assert one_edit("jq", "jqq") and one_edit("ab", "b") and one_edit("ab", "a")
    assert not one_edit("jq", "jq") and not one_edit("jq", "yq-x") and not one_edit("abc", "bca")
    assert name_problems(["server-memory"], ["server-memory", "server-memorry"]) == [
        "server-memorry: one letter from server-memory; choose a name people won't confuse with it"]
    assert name_problems(["a"], ["a", "search"]) == ["search: a word canx reserves for its commands"]
    # Only new names are judged; old neighbours stay.
    assert name_problems(["mcp-a", "mcp-b"], ["mcp-a", "mcp-b", "other"]) == []
    assert name_problems(all_recipes(), all_recipes()) == []
    import tempfile
    with tempfile.TemporaryDirectory() as root:
        assert quarantined(root) == set()
        for name, version in (("a", "1.0.0"), ("b", "v2.0.0")):
            os.makedirs(os.path.join(root, "recipes", name))
            with open(os.path.join(root, "recipes", name, "Canfile"), "w") as f:
                f.write(f'name = "{name}"\nversion = "{version}"\n')
        os.makedirs(os.path.join(root, "factory"))
        with open(os.path.join(root, "factory", "quarantine.toml"), "w") as f:
            f.write('[[can]]\nname = "a"\nversions = ["0.9", "1.0.0"]\n'
                    '[[can]]\nname = "b"\nversions = ["2.0.0"]\n'
                    '[[can]]\nname = "gone"\nversions = ["1"]\n')
        assert quarantined(root) == {"a", "b"}
        with open(os.path.join(root, "recipes", "a", "Canfile"), "w") as f:
            f.write('name = "a"\nversion = "1.1.0"\n')
        assert quarantined(root) == {"b"}, "a newer version builds"
    print("recipes.py: self-test passed")


def main():
    args = sys.argv[1:]
    if args == ["--self-test"]:
        self_test()
        return
    if len(args) == 2 and args[0] == "--check-names":
        problems = name_problems(json.loads(args[1]), all_recipes())
        for p in problems:
            print(f"recipes.py: {p}", file=sys.stderr)
        sys.exit(1 if problems else 0)
    if len(args) == 2 and args[0] == "--darwin":
        print(json.dumps(with_darwin(json.loads(args[1])), separators=(",", ":")))
        return
    held = quarantined()
    for name in sorted(held):
        print(f"recipes.py: {name} is quarantined at its version (factory/quarantine.toml): not built", file=sys.stderr)
    recipes = [r for r in all_recipes() if r not in held]
    print(json.dumps(recipes if args == ["--all"] else select(args, recipes), separators=(",", ":")))


main()
