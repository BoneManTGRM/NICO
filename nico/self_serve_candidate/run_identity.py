"""Exact identity shape used by the Comprehensive browser intake."""
import re

_RUN_ID = re.compile(r"comprun_[0-9a-f]{32}")


def is_canonical_run_id(value: object) -> bool:
    return type(value) is str and _RUN_ID.fullmatch(value) is not None


# The prefix is a lookup optimization. Only the durable reservation identifies
# a private run, so an existing ordinary ID sharing this prefix remains valid.
_REQUESTER_PREFIX = "comprun_5251"


def new_requester_run_id(intent_digest: bytes) -> str:
    """Stable for a verified intent across reauthentication and worker restarts."""
    if type(intent_digest) is not bytes or len(intent_digest) != 32:
        raise ValueError("invalid_requester_intent_digest")
    return _REQUESTER_PREFIX + intent_digest[:14].hex()


def is_requester_run_id(value: object) -> bool:
    return is_canonical_run_id(value) and value.startswith(_REQUESTER_PREFIX)
