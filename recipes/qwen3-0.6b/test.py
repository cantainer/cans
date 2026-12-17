#!/usr/bin/env python3
"""The qwen3-0.6b can against llama.cpp's own build: `test.py CANFILE CAN_OR_REF`.

Run by build.yml after ci/can-test.py, with the same environment (`cant` on PATH, an empty
store in XDG_DATA_HOME; CAN_TEST_RUNNER=canx for a registry reference). It downloads the
archive the lock pins for this machine and runs it natively, with the model the can installed,
and checks (cantainer design/AI-CANS.md, 13.3's acceptance criteria):

- greedy output (--temp 0, fixed seed) equal to native, prompt from -p and from a file (-f),
  and the same CPU variant (llama.cpp's system_info line);
- a missing model file fails, and SIGINT mid-generation exits 130;
- denied: the network (a model URL), a file not named after -f or -m, -m ~/.ssh/... (refused
  before launch, 125), an environment variable not passed (LLAMA_ARG_N_PREDICT);
- a registry can runs again with --offline;
- inside Docker (ubuntu:24.04, Docker's default seccomp profile, which refuses namespaces, so
  the program starts through the can's loader): the same output and CPU variant, with ggml
  finding its variants beside the loader (beside_loader); skipped without docker
  (CAN_TEST_DOCKER="sudo docker" where it needs sudo);
- speed, warm, same thread count, best of 3: generation and prompt tokens/s against native
  fail past 10% (the goal is 5%; shared runners vary). Time to first token is reported, with a
  warning past 5%, but not checked: it is mostly the model's load, which depends on the C
  library, and the can brings its own glibc (Debian's) while native uses the host's. Measured
  on the runners (PR #20): the same program loads 12% faster with the can's glibc on one
  amd64 machine and 37% slower on another, 1% apart on arm64; under `cant` with the host's
  libraries it loads as fast as native, so the sandbox isn't what differs. The numbers go to
  the job summary. Measured once, on the direct run: through canx (CAN_TEST_RUNNER=canx) it is
  the same program and model, and a second measurement on a slow runner only adds noise and
  time (the maintainer's choice, 2026-12-17, after a macOS run measured prompts 3.9% faster
  directly and 14.4% slower through canx).
"""

import hashlib
import os
import pathlib
import platform
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
import urllib.request

PROMPT = "The capital of France is"
GREEDY = ["--temp", "0", "--seed", "1"]
LIMIT = 0.10  # fail past this; the goal is 5%


def fail(msg):
    print(f"qwen3 test: {msg}", file=sys.stderr)
    sys.exit(1)


def say(msg):
    print(f"qwen3 test: {msg}", flush=True)


def main():
    canfile, can = sys.argv[1], sys.argv[2]
    lock = tomllib.load(open(canfile, "rb"))["lock"]
    # The lock's key for this machine: Linux by architecture, macOS on Apple silicon as
    # darwin/arm64 (upstream's macOS archive; no Docker there, and macOS's own C library).
    darwin = platform.system() == "Darwin"
    arch = "darwin/arm64" if darwin else {"x86_64": "amd64", "aarch64": "arm64"}[platform.machine()]
    runner = ["canx"] if os.environ.get("CAN_TEST_RUNNER") == "canx" else ["cant", "run"]
    work = pathlib.Path(tempfile.mkdtemp())
    home = work / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id_ed25519").write_text("not a model\n")
    (work / "secret.txt").write_text("top secret\n")
    (work / "prompt.txt").write_text(PROMPT)
    env = {k: v for k, v in os.environ.items() if not k.startswith("LLAMA_")}
    env["HOME"] = str(home)

    def can_run(*args, extra_env=None, runner_opts=()):
        e = dict(env, **(extra_env or {}))
        return subprocess.run(
            [*runner, *runner_opts, can, *args], cwd=work, env=e, capture_output=True, text=True
        )

    # The can first: it installs the model the native runs use.
    first = can_run("-p", PROMPT, "-n", "16", *GREEDY)
    if first.returncode != 0:
        fail(f"the can failed ({first.returncode}):\n{first.stderr[-2000:]}")
    store = pathlib.Path(os.environ["XDG_DATA_HOME"]) / "cantainer" / "cans"
    model = next(store.glob("*/root/opt/can/qwen3-0.6b/models/Qwen3-0.6B-Q8_0.gguf"), None)
    if model is None:
        fail(f"no model under {store}")

    # Native: the archive the lock pins, checked against its sha256.
    src = lock["source"][arch]
    archive = work / "llama.tar.gz"
    with urllib.request.urlopen(src["url"]) as r, open(archive, "wb") as f:
        f.write(r.read())
    if hashlib.sha256(archive.read_bytes()).hexdigest() != src["sha256"]:
        fail(f"{src['url']} doesn't match the lock")
    native_dir = work / "native"
    with tarfile.open(archive) as t:
        t.extractall(native_dir, filter="tar")
    program = next(native_dir.glob("*/llama-completion"))
    base = ["-m", str(model), "-no-cnv", "--no-display-prompt", "-dev", "none"]  # the Canfile's args

    def native_run(*args):
        return subprocess.run(
            [program, *base, *args], cwd=work, env=env, capture_output=True, text=True
        )

    # Greedy output and the CPU variant.
    want = native_run("-p", PROMPT, "-n", "16", *GREEDY)
    if want.returncode != 0:
        fail(f"native failed ({want.returncode}):\n{want.stderr[-2000:]}")
    if first.stdout != want.stdout:
        fail(f"output differs from native:\n can:    {first.stdout!r}\n native: {want.stdout!r}")
    info = lambda err: re.sub(r"^[0-9.]+ I ", "", next(
        (l for l in err.splitlines() if "system_info:" in l), "(no system_info line)"))
    if info(first.stderr) != info(want.stderr):
        fail(f"another CPU variant:\n can:    {info(first.stderr)}\n native: {info(want.stderr)}")
    say(f"-p: same output as native ({first.stdout.strip()!r}), same CPU variant")

    from_file = can_run("-f", "prompt.txt", "-n", "16", *GREEDY)
    if from_file.returncode != 0 or from_file.stdout != want.stdout:
        fail(f"-f prompt.txt ({from_file.returncode}): {from_file.stdout!r}\n{from_file.stderr[-1000:]}")
    say("-f: same output, from a file granted by naming it")

    # Errors and signals.
    missing = can_run("-p", "hi", "-n", "2", "-m", "nosuch.gguf")
    if missing.returncode == 0:
        fail("a missing model file didn't fail")
    proc = subprocess.Popen(
        [*runner, can, "-p", "Write a long story about the sea.", "-n", "4000"],
        cwd=work, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    if not proc.stdout.read(1):
        fail("no output before SIGINT")
    time.sleep(0.5)
    proc.send_signal(signal.SIGINT)
    status = proc.wait(timeout=60)
    if status != 130:
        fail(f"SIGINT mid-generation: exit {status}, not 130")
    say(f"a missing model exits {missing.returncode}; SIGINT mid-generation exits 130")

    # Denied.
    net = can_run("-p", "hi", "-n", "2", "-mu", "https://example.com/model.gguf")
    if net.returncode == 0 or "failed" not in net.stderr:
        fail(f"a model URL wasn't refused ({net.returncode}):\n{net.stderr[-1000:]}")
    unnamed = can_run("-p", "hi", "-n", "2", "--grammar-file", "secret.txt")
    if unnamed.returncode == 0 or "failed to open file 'secret.txt'" not in unnamed.stderr:
        fail(f"an unnamed file was read ({unnamed.returncode}):\n{unnamed.stderr[-1000:]}")
    ssh = can_run("-p", "hi", "-m", str(home / ".ssh" / "id_ed25519"))
    if ssh.returncode != 125 or "~/.ssh is protected" not in ssh.stderr:
        fail(f"-m ~/.ssh/id_ed25519 wasn't refused before launch ({ssh.returncode}):\n{ssh.stderr}")
    leak = can_run("-p", PROMPT, "-n", "16", *GREEDY, extra_env={"LLAMA_ARG_N_PREDICT": "1"})
    if leak.stdout != want.stdout:
        fail(f"LLAMA_ARG_N_PREDICT reached the program: {leak.stdout!r}")
    say("denied: the network, an unnamed file, ~/.ssh (125), an environment variable")

    if runner == ["canx"]:
        again = can_run("-p", PROMPT, "-n", "16", *GREEDY, runner_opts=["--offline"])
        if again.returncode != 0 or again.stdout != want.stdout:
            fail(f"--offline rerun ({again.returncode}):\n{again.stderr[-1000:]}")
        say("ran again with --offline")

    # Inside Docker: `cant` and the store mounted at their own paths, this user.
    docker = os.environ.get("CAN_TEST_DOCKER", "docker").split()
    cant_bin = os.path.realpath(shutil.which("cant"))
    if darwin:
        say("SKIP: Docker runs Linux cans only (this is the darwin build)")
    elif shutil.which(docker[-1]) is None:
        say("SKIP: no docker")
    else:
        mounts = [cant_bin, os.environ["XDG_DATA_HOME"], str(work)]
        if os.environ.get("XDG_CONFIG_HOME"):
            mounts.append(os.environ["XDG_CONFIG_HOME"])
        if os.path.exists(can):
            mounts.append(os.path.realpath(can))
        inner = [cant_bin, "run", *(["--offline"] if runner == ["canx"] else []), can]
        cmd = [*docker, "run", "--rm", "--user", f"{os.getuid()}:{os.getgid()}",
               "-w", str(work), "-e", f"HOME={home}",
               "-e", f"XDG_DATA_HOME={os.environ['XDG_DATA_HOME']}",
               *(["-e", f"XDG_CONFIG_HOME={os.environ['XDG_CONFIG_HOME']}"]
                 if os.environ.get("XDG_CONFIG_HOME") else []),
               *(a for m in mounts for a in ("-v", f"{m}:{m}")),
               "ubuntu:24.04", *inner, "-p", PROMPT, "-n", "16", *GREEDY]
        boxed = subprocess.run(cmd, capture_output=True, text=True)
        if boxed.returncode != 0 or boxed.stdout != want.stdout:
            fail(f"in Docker ({boxed.returncode}): {boxed.stdout!r}\n{boxed.stderr[-2000:]}")
        if info(boxed.stderr) != info(want.stderr):
            fail(f"another CPU variant in Docker:\n {info(boxed.stderr)}\n {info(want.stderr)}")
        say("in Docker (the loader launch): same output and CPU variant as native")

    if runner == ["canx"]:
        say("speed: measured on the direct run (the same program and model), not through canx")
        say("all checks passed")
        return

    # Speed, warm, same threads: best of 3 each, alternating.
    long_prompt = "Explain in detail how a bicycle works, covering gears, brakes and steering."
    args = ["-p", long_prompt, "-n", "64", "-t", "4", *GREEDY]
    best = {"can": {}, "native": {}}
    for _ in range(3):
        for who in ("can", "native"):
            t0 = time.monotonic()
            r = can_run(*args) if who == "can" else native_run(*args)
            wall = time.monotonic() - t0
            if r.returncode != 0:
                fail(f"{who} failed during timing:\n{r.stderr[-1000:]}")
            got = perf(r.stderr)
            got["wall"] = wall
            b = best[who]
            b["gen"] = max(b.get("gen", 0), got["gen"])
            b["prompt"] = max(b.get("prompt", 0), got["prompt"])
            b["ttft"] = min(b.get("ttft", 1e9), got["ttft"])
    c, n = best["can"], best["native"]
    rows = [  # name, can, native, how much slower the can is, checked
        ("generation (tokens/s)", c["gen"], n["gen"], n["gen"] / c["gen"] - 1, True),
        ("prompt (tokens/s)", c["prompt"], n["prompt"], n["prompt"] / c["prompt"] - 1, True),
        ("time to first token (ms)", c["ttft"], n["ttft"], c["ttft"] / n["ttft"] - 1, False),
    ]
    # The can brings its own glibc (Debian's, from the lock's base); native uses the host's.
    # On macOS both use the system's.
    if darwin:
        libcs = f"macOS {platform.mac_ver()[0]}'s libraries"
    else:
        libcs = f"glibc {lock['libs'][arch]['libc6']['version']} in the can, {platform.libc_ver()[1]} native"
    table = [f"### qwen3-0.6b on {arch}: the can against native (4 threads, best of 3; {libcs})", "",
             "| | can | native | can slower by |", "|---|---|---|---|"]
    table += [f"| {name} | {cv:.1f} | {nv:.1f} | {d:+.1%} |" for name, cv, nv, d, _ in rows]
    print("\n".join(table))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write("\n".join(table) + "\n\n")
    for name, _, _, d, checked in rows:
        if checked and d > LIMIT:
            fail(f"{name}: the can is {d:.1%} slower than native (limit {LIMIT:.0%})")
        if d > 0.05:
            print(f"::warning::qwen3-0.6b {arch}: {name} {d:.1%} slower than native (goal 5%)")
    say("all checks passed")


def perf(stderr):
    """Tokens/s for the prompt and generation, and load + prompt time (to the first token)."""
    def line(label):
        for l in stderr.splitlines():
            if re.search(rf"\b{label} time =", l) and (label != "eval" or "prompt eval" not in l):
                return l
        fail(f"no '{label} time' line in:\n{stderr[-1500:]}")
    ms = lambda l: float(re.search(r"time = +([0-9.]+) ms", l).group(1))
    tps = lambda l: float(re.search(r"([0-9.]+) tokens per second", l).group(1))
    load, prompt, gen = line("load"), line("prompt eval"), line("eval")
    return {"gen": tps(gen), "prompt": tps(prompt), "ttft": ms(load) + ms(prompt)}


if __name__ == "__main__":
    main()
