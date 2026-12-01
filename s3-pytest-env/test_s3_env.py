"""Does the S3 abort of the macOS wheel depend on what the pytest process passes to its child?
PLAIN_ENV_JSON holds the environment of a plain python started from the same shell."""
import json, os, subprocess, sys

CODE = ("import sys\nimport pyopenms as oms\n"
        "try:\n    oms.MzMLFile().load(sys.argv[1], oms.MSExperiment())\n"
        "except Exception as error:\n    print('EXCEPTION:', str(error)[:120], flush=True)\n"
        "print('REACHED END', flush=True)\n")


def run(env, cwd=None):
    r = subprocess.run([sys.executable, "-c", CODE, "s3://"], env=env, cwd=cwd, capture_output=True, text=True, timeout=300)
    tail = [l for l in (r.stdout + r.stderr).splitlines() if l.strip() and "memory" not in l][-1:]
    return r.returncode, tail


def test_s3_env():
    plain = json.load(open(os.environ["PLAIN_ENV_JSON"]))
    here = dict(os.environ)
    added = sorted(set(here) - set(plain))
    changed = sorted(k for k in set(here) & set(plain) if here[k] != plain[k])
    removed = sorted(set(plain) - set(here))
    lines = [f"cwd: {os.getcwd()}", f"added by pytest: {added}", f"changed: {changed}", f"removed: {removed}"]
    cases = [("pytest's environment", here, None),
             ("plain python's environment", plain, None),
             ("pytest's environment without the added variables", {k: v for k, v in here.items() if k not in added}, None),
             ("pytest's environment, cwd = /tmp", here, "/tmp")]
    for name, env, cwd in cases:
        for i in range(3):
            code, tail = run(env, cwd)
            lines.append(f"{'ABORT' if code else 'ok   '} exit {code:>3}  {name} #{i + 1}: {' | '.join(tail)}")
    print("\n".join(lines))
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
        f.write("```\n" + "\n".join(lines) + "\n```\n")
