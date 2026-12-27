#!/usr/bin/env python3
"""A can against a real database: `db-test.py CANFILE CAN_OR_REF SPEC` | `db-test.py --self-test`.

Run by ci/test-can.sh after ci/can-test.py, for a recipe with a `db-test.toml` (SPEC), with the
same environment (`cant` on PATH, an empty store in XDG_DATA_HOME; CAN_TEST_RUNNER=canx for a
registry reference). It:

1. starts the SPEC's database image (`docker run -d`, no published ports) and waits until its
   `ready` command succeeds inside the container;
2. names the container's address `db.test` in this machine's /etc/hosts (with sudo), so the
   can reaches it the way a user's would: by a name its label allows through `allow_env`, which
   `cant` 0.0.56+ gives a TCP endpoint (a database driver ignores the proxy);
3. runs ci/can-test.py with a `[test]` of the SPEC's own (`env` with the live configuration,
   `[[test.call]]`s against the database);
4. for a can on disk, checks that `cant run --explain` shows the SPEC's `explain` text (the
   host and port allowed) and that neither it nor the test's output contains `secret` (the
   database's password: a login in a URL is never printed);
5. removes the container and the hosts line, also on failure.

Docker is `docker`, or CAN_TEST_DOCKER ("sudo docker"). Without docker (macOS runners), or
outside CI unless CAN_TEST_DB=1, it says it skipped and exits 0: it never reports a test it
didn't run as passed.

SPEC (TOML):
  image  = "postgres:17@sha256:..."        pinned by digest
  env    = { POSTGRES_PASSWORD = "..." }   the container's environment
  args   = [...]                           after the image (its command), optional
  ready  = ["pg_isready", "-U", "postgres"] run with `docker exec` until it exits 0 (120 s)
  secret = "..."                           must never appear in --explain or the test output
  explain = "db.test:5432"                 must appear in --explain
  [test]                                   as a Canfile's [test] (ci/can-test.py)
"""

import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib

NAME = "db.test"
MARK = "# cans ci/db-test.py"
HOSTS = "/etc/hosts"
READY_TIMEOUT = 120  # seconds


def fail(msg):
    print(f"db-test: {msg}", file=sys.stderr)
    sys.exit(1)


def toml_value(v):
    """TOML for the values a [test] holds: strings, numbers, booleans, lists and tables."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        out = ['"']
        for ch in v:
            if ch in '"\\':
                out.append("\\" + ch)
            elif ord(ch) < 0x20 or ord(ch) == 0x7F:
                out.append(f"\\u{ord(ch):04x}")
            else:
                out.append(ch)
        out.append('"')
        return "".join(out)
    if isinstance(v, list):
        return "[" + ", ".join(toml_value(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{toml_value(k)} = {toml_value(x)}" for k, x in v.items()) + " }"
    raise TypeError(f"no TOML for {type(v).__name__}")


def test_file(test):
    """A Canfile holding only `test` as its [test] (ci/can-test.py reads nothing else)."""
    lines = ["[test]"]
    for k, v in test.items():
        if k != "call":
            lines.append(f"{k} = {toml_value(v)}")
    for c in test.get("call", []):
        lines += ["", "[[test.call]]"] + [f"{k} = {toml_value(v)}" for k, v in c.items()]
    return "\n".join(lines) + "\n"


def check_spec(spec):
    for key, kind in (("image", str), ("ready", list), ("secret", str), ("explain", str),
                      ("test", dict)):
        if not isinstance(spec.get(key), kind):
            fail(f"the spec needs `{key}` ({kind.__name__})")
    if "@sha256:" not in spec["image"]:
        fail(f"pin the image by digest: {spec['image']}")
    if not spec["secret"]:
        fail("`secret` is empty")
    test = spec["test"]
    if not test.get("mcp"):
        fail("[test] needs mcp = true")
    if spec["secret"] not in "".join(str(v) for v in test.get("env", {}).values()):
        fail("`secret` isn't in [test] env: the redaction check would prove nothing")


def leaks(secret, *texts):
    """The texts that contain `secret`."""
    return [i for i, t in enumerate(texts) if secret in t]


def hosts_with(text, ip):
    kept = [ln for ln in text.splitlines() if not ln.endswith(MARK)]
    return "\n".join(kept + [f"{ip} {NAME} {MARK}"]) + "\n"


def hosts_without(text):
    return "\n".join(ln for ln in text.splitlines() if not ln.endswith(MARK)) + "\n"


def write_hosts(text):
    # sudo tee: no shell, the content on stdin.
    r = subprocess.run(["sudo", "-n", "tee", HOSTS], input=text, text=True,
                       stdout=subprocess.DEVNULL)
    if r.returncode:
        fail(f"couldn't write {HOSTS} with sudo")


def self_test():
    spec = {
        "image": "postgres:17@sha256:" + "0" * 64,
        "ready": ["pg_isready"],
        "secret": "s3cret",
        "explain": "db.test:5432",
        "test": {"mcp": True, "env": {"DATABASE_URI": "postgresql://u:s3cret@db.test/x"},
                 "call": [{"tool": "list_schemas", "arguments": {}, "expect": "public"},
                          {"tool": "q", "arguments": {"sql": 'SELECT "a\\b"\n'}}]},
    }
    check_spec(spec)
    text = test_file(spec["test"])
    assert tomllib.loads(text)["test"] == spec["test"], text
    assert leaks("s3cret", "fine", "url s3cret", "") == [1]
    h = hosts_with("127.0.0.1 localhost\n", "172.17.0.2")
    assert h == f"127.0.0.1 localhost\n172.17.0.2 db.test {MARK}\n", h
    assert hosts_with(h, "172.17.0.3").count(MARK) == 1
    assert hosts_without(h) == "127.0.0.1 localhost\n"
    for broken, why in (({**spec, "image": "postgres:17"}, "digest"),
                        ({**spec, "secret": "other"}, "isn't in"),
                        ({**spec, "test": {**spec["test"], "mcp": False}}, "mcp = true")):
        err = io.StringIO()
        try:
            with contextlib.redirect_stderr(err):
                check_spec(broken)
        except SystemExit as e:
            assert e.code == 1 and why in err.getvalue(), (why, err.getvalue())
        else:
            raise AssertionError(f"accepted a spec that should fail on {why!r}")
    print("db-test.py: self-test passed")


def main():
    if sys.argv[1:] == ["--self-test"]:
        self_test()
        return
    if len(sys.argv) != 4:
        sys.exit("usage: db-test.py CANFILE CAN_OR_REF SPEC | --self-test")
    _canfile, can, spec_path = sys.argv[1:]
    with open(spec_path, "rb") as f:
        spec = tomllib.load(f)
    check_spec(spec)
    docker = os.environ.get("CAN_TEST_DOCKER", "docker").split()
    if not shutil.which(docker[-1]):
        print("db-test: skipped: no docker here", file=sys.stderr)
        return
    if not (os.environ.get("GITHUB_ACTIONS") == "true" or os.environ.get("CAN_TEST_DB") == "1"):
        print("db-test: skipped: outside CI (CAN_TEST_DB=1 runs it; it edits /etc/hosts)",
              file=sys.stderr)
        return

    container = None
    with open(HOSTS) as f:
        before = f.read()
    try:
        r = subprocess.run([*docker, "run", "-d", "--rm",
                            *(f"--env={k}={v}" for k, v in spec.get("env", {}).items()),
                            spec["image"], *spec.get("args", [])],
                           capture_output=True, text=True)
        if r.returncode:
            fail(f"docker run {spec['image']}: {r.stderr.strip()}")
        container = r.stdout.strip()
        deadline = time.monotonic() + READY_TIMEOUT
        while subprocess.run([*docker, "exec", container, *spec["ready"]],
                             capture_output=True).returncode:
            if time.monotonic() > deadline:
                fail(f"the database wasn't ready within {READY_TIMEOUT} s")
            time.sleep(2)
        ip = subprocess.run([*docker, "inspect", "-f",
                             "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", container],
                            capture_output=True, text=True, check=True).stdout.strip()
        if not ip:
            fail("the container has no address")
        write_hosts(hosts_with(before, ip))
        print(f"db-test: {spec['image'].split('@')[0]} at {ip}, named {NAME}")

        env = {**os.environ, **{k: str(v) for k, v in spec["test"].get("env", {}).items()}}
        explain = ""
        if os.environ.get("CAN_TEST_RUNNER", "") == "":
            r = subprocess.run(["cant", "run", "--explain", can], env=env,
                               capture_output=True, text=True)
            explain = r.stdout + r.stderr
            if r.returncode or spec["explain"] not in explain:
                fail(f"`cant run --explain` (status {r.returncode}) doesn't show "
                     f"{spec['explain']}:\n{explain.replace(spec['secret'], '***')}")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "Canfile")
            with open(path, "w") as f:
                f.write(test_file(spec["test"]))
            here = os.path.dirname(os.path.abspath(__file__))
            r = subprocess.run([sys.executable, "-I", os.path.join(here, "can-test.py"), path, can],
                               capture_output=True, text=True)
        out = r.stdout + r.stderr
        print(out.replace(spec["secret"], "***"), end="")
        if leaks(spec["secret"], explain, out):
            fail("the database's password appeared in the output (shown as ***)")
        if r.returncode:
            fail("the live test failed")
        print("db-test: passed")
    finally:
        if container:
            subprocess.run([*docker, "rm", "-f", container], capture_output=True)
        with open(HOSTS) as f:
            now = f.read()
        if MARK in now:
            write_hosts(hosts_without(now))


main()
