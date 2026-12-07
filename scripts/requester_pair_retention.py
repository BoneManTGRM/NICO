"""Apply an authorized private device receipt to one NICO report pair.

On the existing backend, pass confirm, expire, or corroborate and provide the private
PhysicalPairReceipt JSON on stdin. Confirm only after verifying both saved
and opened PDFs on the pilot device and obtaining their byte seals. For
that observation set physical_observation to opened_both_saved_editions_on_pilot_device
and record verified_at_utc after opening the second saved file.
Corroborate reads storage metadata only. Also verify the separate live
requester/download result; this operation cannot prove it.
"""
import argparse
import json
import os
import sys

from nico.comprehensive_runtime import _postgres_connection_factory
from nico.self_serve_candidate.pair_retention import PhysicalPairReceipt, corroborate_pair, maintain_pair


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("confirm", "expire", "corroborate"))
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read(4097)
        if len(raw) > 4096:
            raise ValueError("invalid_receipt")
        receipt = PhysicalPairReceipt.model_validate_json(raw)
        connect = _postgres_connection_factory(os.environ["DATABASE_URL"])
        result = (corroborate_pair(connect, receipt) if args.operation == "corroborate"
                  else maintain_pair(connect, receipt, operation=args.operation))
    except Exception:
        # Validation and provider exceptions can contain private input. A lost
        # acknowledgement is recoverable with the same exact receipt.
        print("Pair retention operation unconfirmed.", file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
