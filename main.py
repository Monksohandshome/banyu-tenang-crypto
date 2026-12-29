"""Entrypoint for the make.fun grade run: copy PREDICTED.json to /output.

The live trading bot itself is python/bot.py and runs on the entrant's
machine during the race window; the grader sandbox has no network and
no secrets, so this entrypoint only stages the bind file and exits.
"""
import os
import shutil
import sys


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    src = os.path.join(here, "PREDICTED.json")
    out_dir = "/output" if os.path.isdir("/output") else os.path.join(here, "output")
    os.makedirs(out_dir, exist_ok=True)
    dst = os.path.join(out_dir, "PREDICTED.json")
    shutil.copyfile(src, dst)
    print(f"PREDICTED.json staged at {dst}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
