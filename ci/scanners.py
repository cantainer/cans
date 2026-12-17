#!/usr/bin/env python3
"""The scanners the cans CI runs on a recipe's can (ci/scanners.toml).

    scanners.py RECIPE          their names, one per line (those that run on this machine's OS)
    scanners.py --gate NAME     what blocks for the scanner NAME: any, warning or high
"""

import os
import platform
import sys
import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def config():
    with open(os.path.join(ROOT, "ci", "scanners.toml"), "rb") as f:
        return tomllib.load(f)


def names(recipe, cfg, system=None):
    """The recipe's scanners that run on `system` ("linux", "darwin"; default: this machine's)."""
    system = system or platform.system().lower()
    with open(os.path.join(ROOT, "recipes", recipe, "Canfile"), "rb") as f:
        build = tomllib.load(f).get("build", {})
    preset = build.get("runtime", "").split("@")[0]
    out = []
    for n in (cfg.get("default", []) + cfg.get("runtime", {}).get(preset, [])
              + cfg.get("recipes", {}).get(recipe, [])):
        if n not in out and system in cfg.get("platforms", {}).get(n, [system]):
            out.append(n)
    return out


def main():
    cfg = config()
    if sys.argv[1:2] == ["--gate"] and len(sys.argv) == 3:
        print(cfg.get("gate", {}).get(sys.argv[2], "high"))
    elif len(sys.argv) == 2:
        print("\n".join(names(sys.argv[1], cfg)))
    else:
        sys.exit("usage: scanners.py RECIPE | --gate NAME")


main()
