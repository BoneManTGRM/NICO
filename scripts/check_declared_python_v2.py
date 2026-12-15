"""Private pre-opening freeze or diagnostic. Never requests the reserved case.

Run from a trusted NICO tool checkout with python -IB. Use a separate bare
Git store, never a checkout containing executable code from a controlled case.
"""
import argparse
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import sys


def isolated():
    if not sys.flags.isolated or not sys.dont_write_bytecode or os.getenv("DATABASE_URL"):
        raise SystemExit("Use python -IB in an offline process without DATABASE_URL")
    root = Path(__file__).resolve().parents[1]
    for name in ("scripts", "nico"):
        spec = importlib.machinery.ModuleSpec(name, loader=None, is_package=True)
        spec.submodule_search_locations.append(str(root / name))
        sys.modules[name] = importlib.util.module_from_spec(spec)


def read(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("expected regular file")
    with path.open("rb") as stream:
        return stream.read(262145)


def main():
    isolated()
    from nico import declared_python_qualification_v2 as q

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("freeze", "check-open", "verify-freeze"))
    for name in ("git_store", "capture", "index", "expectations"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--sha256")
    args = parser.parse_args()
    try:
        inputs = q.Inputs(args.git_store, read(args.capture), read(args.index), read(args.expectations))
        if args.phase == "freeze":
            if args.plan or args.sha256:
                parser.error("freeze requires only inputs")
            out = q.freeze(inputs)
        else:
            if not args.plan or not q.c.identifier(args.sha256):
                parser.error("an existing --plan and independent --sha256 are required")
            raw = read(args.plan)
            if args.phase == "verify-freeze":
                q._replay(inputs, raw, args.sha256)
                out = q.c.encode(dict(plan_sha256=args.sha256, frozen_inputs_match=True, qualified=False))
            else:
                out = q.check_open(inputs, raw, args.sha256)
        sys.stdout.buffer.write(out)
    except (ValueError, OSError, TypeError, KeyError, SyntaxError) as exc:
        parser.exit(1, "v2 verification withheld: " + str(exc) + "\n")


if __name__ == "__main__":
    main()
