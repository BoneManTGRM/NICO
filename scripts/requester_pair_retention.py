"""Apply an authorized private device receipt to one NICO report pair.

On the existing backend, pass confirm or expire and provide the private
PhysicalPairReceipt JSON on stdin. Confirm only after verifying both saved
and opened PDFs on the owner's device and obtaining their byte seals.
"""
import argparse
import json
import os
import sys

from nico.comprehensive_runtime import _postgres_connection_factory
from nico.self_serve_candidate.pair_retention import PhysicalPairReceipt, maintain_pair


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("confirm", "expire"))
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read(4097)
        if len(raw) > 4096:
            raise ValueError("invalid_receipt")
        receipt = PhysicalPairReceipt.model_validate_json(raw)
        result = maintain_pair(_postgres_connection_factory(os.environ["DATABASE_URL"]),
                               receipt, operation=args.operation)
    except Exception:
        # Validation and provider exceptions can contain private input. A lost
        # acknowledgement is recoverable with the same exact receipt.
        print("Pair retention operation unconfirmed.", file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
