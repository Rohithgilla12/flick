"""Flask's own checks, run the way CI runs them: every job in a fresh container. The same jobs through docker and through flick.

usage: ci.py FOLDER [ROUNDS] [KIND...]    FOLDER receives Flask's source and its dependencies, and is reused

matrix     the test suite on Python 3.11 to 3.14, a type check, and a lint, one after another
isolated   every test file in a fresh machine of its own, one after another
together   the same, 4 at a time
rerun      the test suite on Python 3.11 to 3.14 again and again in the same checkout, with Python's usual settings: it
           keeps its compiled files in the checkout, and every run after the first uses them. The other kinds turn that off
steps      100 short steps (`echo` in Alpine), one after another
databases  5 suites, each with its own new Postgres: start it, wait until it answers, load a schema, make 10 checks
           with `exec`, and throw it away. Syncing to disk is off, as usual for tests, so Docker does not wait for it

Sides alternate, and every job must succeed with the same number of passed tests on both sides.
"""
import collections, glob, json, os, re, shutil, statistics, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.realpath(__file__))
FLICK = os.environ.get("FLICK", os.path.join(os.path.dirname(HERE), "bin/flick"))
FLASK, VERSIONS = "3.1.3", ["3.11", "3.12", "3.13", "3.14"]
TOOLS = "asgiref==3.11.0 blinker==1.9.0 click==8.3.1 itsdangerous==2.2.0 jinja2==3.1.6 markupsafe==3.0.3 pytest==9.0.2 python-dotenv==1.2.1 werkzeug==3.1.5"  # from Flask's uv.lock
CHECKS = "mypy==1.19.1 ruff==0.14.14 cryptography==46.0.3 types-contextvars==2.4.7.3 types-dataclasses==0.6.6"


def sh(*a, **k):
    return subprocess.run(a, capture_output=True, text=True, stdin=subprocess.DEVNULL, **k)


def prepare(top):
    src = f"{top}/flask"
    if not os.path.exists(src):
        r = sh("git", "clone", "-q", "--depth", "1", "-b", FLASK, "https://github.com/pallets/flask", src)
        assert r.returncode == 0, r.stderr

    def one(v):
        image, deps = f"python:{v}-slim", f"{top}/deps-{v}"
        assert sh("docker", "pull", "-q", image).returncode == 0
        assert sh(FLICK, "run", image, "true").returncode == 0
        if not os.path.exists(f"{deps}/done"):
            os.makedirs(deps, exist_ok=True)
            extra = CHECKS if v == VERSIONS[-1] else ""
            r = sh("docker", "run", "--rm", "-v", f"{src}:/src:ro", "-v", f"{deps}:/d", image, "sh", "-c", f"cp -r /src /tmp/src && pip install -q --root-user-action=ignore --target /d /tmp/src {TOOLS} {extra} && rm -rf /d/flask && python -m compileall -q /d && touch /d/done")
            assert os.path.exists(f"{deps}/done"), r.stderr

    with ThreadPoolExecutor(4) as ex:
        list(ex.map(one, VERSIONS))
    return src


def job(prog, top, v, *cmd, checkout="flask", settings=("-e", "PYTHONDONTWRITEBYTECODE=1")):
    r = sh(prog, "run", "--rm", "-v", f"{top}/{checkout}:/w", "-v", f"{top}/deps-{v}:/d:ro", "-w", "/w", "-e", "PYTHONPATH=/d:/w/src", *settings, f"python:{v}-slim", *cmd)
    assert r.returncode == 0, (prog, cmd, r.stdout[-600:], r.stderr[-600:])
    m = re.search(r"(\d+) passed", r.stdout)
    return int(m[1]) if m else 0


PYTEST = ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider"]


def matrix(prog, top):
    n = sum(job(prog, top, v, *PYTEST) for v in VERSIONS)
    job(prog, top, "3.14", "python", "-m", "mypy", "--cache-dir=/dev/null")
    job(prog, top, "3.14", "/d/bin/ruff", "check", "--no-cache", "src")
    return n


def files(top):
    return [os.path.relpath(p, f"{top}/flask") for p in sorted(glob.glob(f"{top}/flask/tests/test_*.py"))]


def isolated(prog, top):
    return sum(job(prog, top, "3.14", *PYTEST, f) for f in files(top))


def together(prog, top):
    with ThreadPoolExecutor(4) as ex:
        return sum(ex.map(lambda f: job(prog, top, "3.14", *PYTEST, f), files(top)))


def rerun(prog, top):
    side = "again-" + os.path.basename(prog)  # each side has its own, so neither uses files that the other compiled
    if not os.path.exists(f"{top}/{side}"):
        shutil.copytree(f"{top}/flask", f"{top}/{side}", symlinks=True)
    return sum(job(prog, top, v, *PYTEST, checkout=side, settings=()) for v in VERSIONS)


def steps(prog, top):
    for i in range(100):
        r = sh(prog, "run", "--rm", "alpine:3", "echo", str(i))
        assert r.returncode == 0 and r.stdout == f"{i}\n", r
    return 100


SCHEMA = "create table users(id serial primary key, name text unique not null); insert into users(name) select 'user ' || n from generate_series(1, 1000) n;"


def databases(prog, top):
    for i in range(5):
        name = f"bench-db-{i}"
        r = sh(prog, "run", "-d", "--name", name, "-e", "POSTGRES_PASSWORD=x", "-e", "POSTGRES_INITDB_ARGS=--no-sync", "postgres:18-alpine", "postgres", "-c", "fsync=off")
        assert r.returncode == 0, r
        try:
            psql = [prog, "exec", name, "psql", "-U", "postgres", "-h", "127.0.0.1", "-Atqc"]
            end = time.time() + 30
            while sh(*psql, "select 1").returncode:
                assert time.time() < end, "Postgres does not answer"
                time.sleep(0.01)
            assert sh(*psql, SCHEMA).returncode == 0
            for k in range(1, 11):
                assert sh(*psql, f"select name from users where id = {k * 100}").stdout == f"user {k * 100}\n"
        finally:
            sh(prog, "rm", "-f", name)
    return 50


KINDS = (steps, databases, matrix, rerun, isolated, together)


def main():
    top = os.path.realpath(sys.argv[1])
    os.makedirs(top, exist_ok=True)
    chosen = [k for k in KINDS if k.__name__ in sys.argv[3:]] or KINDS
    prepare(top)
    rounds, out = int(sys.argv[2]) if len(sys.argv) > 2 else 3, {}
    print(f"flask {FLASK}, {len(files(top))} test files; docker: {sh('docker', 'info', '--format', '{{.OperatingSystem}} {{.ServerVersion}}, {{.NCPU}} CPUs').stdout.strip()}; load {os.getloadavg()[0]:.1f}")
    for kind in chosen:
        took, counts = collections.defaultdict(list), set()
        for r in range(rounds + 1):
            for prog in ("docker", FLICK) if r % 2 else (FLICK, "docker"):
                a = time.perf_counter()
                counts.add(kind(prog, top))
                if r:  # the first round only warms both sides up
                    took["docker" if prog == "docker" else "flick"].append(time.perf_counter() - a)
        assert len(counts) == 1, counts
        d, f = statistics.median(took["docker"]), statistics.median(took["flick"])
        out[kind.__name__] = {"docker": took["docker"], "flick": took["flick"], "passed": counts.pop()}
        print(f"{kind.__name__:9} {out[kind.__name__]['passed']:5} passed on both   docker {d:6.2f} s   flick {f:6.2f} s   {d / f:.1f}x", flush=True)
    print(json.dumps(out))


main()
