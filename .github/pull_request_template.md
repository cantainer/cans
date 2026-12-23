<!-- For a recipe: answer each line. Other changes: say what and why, and delete the list.
     CONTRIBUTING.md explains each point and what CI checks. -->

**Can:** `NAME` VERSION, from UPSTREAM (npm, PyPI or release URL)

- [ ] Upstream is the project's own, maintained package or release; `version` is upstream's
- [ ] License: SPDX `…`; `ci/licenses.py` knows it (or the exception is in this PR)
- [ ] What it may do, and why each part is needed:
  - files:
  - network:
  - variables it receives:
  - programs it runs:
- [ ] A `[test]` (and `[[test.call]]`s that work without an account, for an MCP server)
- [ ] `[about]`: category, keywords, homepage
- [ ] Locked with a released `cant` (`cant build --lock`), built and run locally
- [ ] README table regenerated (`python3 -I ci/hub.py readme --recipes recipes README.md`)
- [ ] New rights, if any, explained in `recipes/NAME/accepted-rights.toml`

Closes #
