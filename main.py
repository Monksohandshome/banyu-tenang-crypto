"""Banyu Tenang Crypto grade-run entrypoint.

The race itself happens live on predicted.gg: python/bot.py runs on the
entrant's machine every twenty minutes and trades the paper perp basket.
The grader sandbox is offline and holds no secrets, so all this file
must do is hand the signed bind receipt to the scorer. It therefore
copies PREDICTED.json from beside itself into /output when that
directory exists, and into a local output/ folder otherwise, then
prints where the receipt landed so a rehearsal run is easy to eyeball.
Nothing here reads the network, the environment, or any credential.
"""

import os
import shutil
import sys


def stage_receipt():
    here = os.path.dirname(os.path.abspath(__file__))
    receipt = os.path.join(here, "PREDICTED.json")
    if not os.path.isfile(receipt):
        raise SystemExit(f"bind receipt missing: {receipt}")
    target_dir = "/output" if os.path.isdir("/output") else os.path.join(here, "output")
    os.makedirs(target_dir, exist_ok=True)
    destination = os.path.join(target_dir, "PREDICTED.json")
    shutil.copyfile(receipt, destination)
    return destination


if __name__ == "__main__":
    print("staged bind receipt at", stage_receipt())
    sys.exit(0)
