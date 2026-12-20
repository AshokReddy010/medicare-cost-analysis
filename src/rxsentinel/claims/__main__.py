"""Command line for the claims module.

python -m rxsentinel.claims fetch  --raw data/claims/raw          # download and verify the pinned CMS files
python -m rxsentinel.claims land   --raw data/claims/raw --out data/claims/landing
python -m rxsentinel.claims seeds  [--check]                      # CMS-HCC V28 seeds from the committed package
"""

from __future__ import annotations

import argparse
import logging
import sys
import tempfile
from pathlib import Path

from rxsentinel.claims.land import fetch, land
from rxsentinel.claims.reference import build_seeds

ROOT = Path(__file__).resolve().parents[3]
PACKAGE = ROOT / "claims" / "reference" / "CMS_HCC_v28_2026_T_package_v3.zip"
SEEDS = ROOT / "claims" / "seeds" / "cms_hcc_v28"


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    ap = argparse.ArgumentParser(prog="python -m rxsentinel.claims")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--raw", type=Path, required=True)
    la = sub.add_parser("land")
    la.add_argument("--raw", type=Path, required=True)
    la.add_argument("--out", type=Path, required=True)
    s = sub.add_parser("seeds")
    s.add_argument("--check", action="store_true", help="fail if the committed seeds differ from the CMS package")
    a = ap.parse_args(argv)

    if a.cmd == "fetch":
        fetch(a.raw)
    elif a.cmd == "land":
        land(a.raw, a.out)
    elif a.cmd == "seeds":
        if a.check:
            with tempfile.TemporaryDirectory() as tmp:
                drift = [
                    p.name for p in build_seeds(PACKAGE, Path(tmp)) if p.read_text() != (SEEDS / p.name).read_text()
                ]
            if drift:
                print(f"seeds differ from the CMS package: {drift}", file=sys.stderr)
                return 1
            print("seeds match the CMS package")
        else:
            build_seeds(PACKAGE, SEEDS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
