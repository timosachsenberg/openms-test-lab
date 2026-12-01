"""Initializes S3 through pyOpenMS in child processes and reports whether they abort.
pyOpenMS's __init__ imports pyarrow.fs when pyarrow is installed (_patch_pyarrow_filesystem)."""
import os, subprocess, sys

label = sys.argv[1]
child = ("import sys\n"
         "{pre}"
         "import pyopenms as oms\n"
         "print('pyarrow loaded:', 'pyarrow' in sys.modules, flush=True)\n"
         "try:\n    oms.MzMLFile().load('s3://', oms.MSExperiment())\n"
         "except Exception as error:\n    print('EXCEPTION:', str(error)[:100], flush=True)\n"
         "print('REACHED END', flush=True)\n")
cases = [("import pyopenms", ""),
         ("import pyarrow.fs, then pyopenms", "import pyarrow.fs\n"),
         ("pyarrow blocked (sys.modules['pyarrow'] = None), then pyopenms", "sys.modules['pyarrow'] = None\n")]
lines = []
for name, pre in cases:
    r = subprocess.run([sys.executable, "-c", child.format(pre=pre)], capture_output=True, text=True, timeout=300)
    out = [l for l in (r.stdout + r.stderr).splitlines() if l.strip() and "memory" not in l]
    lines.append(f"{'ABORT' if r.returncode else 'ok   '} exit {r.returncode:>3}  [{label}] {name}: {' | '.join(out[-3:])}")
print("\n".join(lines))
with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
    f.write("```\n" + "\n".join(lines) + "\n```\n")
