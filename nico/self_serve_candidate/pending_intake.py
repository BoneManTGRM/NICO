"""Minimum form state carried by a single server-side sign-in attempt."""
from dataclasses import dataclass, field, replace
import json
import re
from unicodedata import category

from .run_identity import is_requester_run_id

_REPOSITORY = re.compile(
    r"(?:https://github\.com/)?[A-Za-z0-9-]{1,39}/[A-Za-z0-9_.-]{1,100}/?"
)
_TERMS = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")


@dataclass(frozen=True)
class PendingIntake:
    repository: str = field(repr=False)
    full_name: str = field(repr=False)
    permission_attested: bool
    terms_shown: str
    locale: str = "en"
    # A tab-local correlation value only. Never an authorization or run key.
    launch_id: str | None = field(default=None, repr=False)

    def __post_init__(self):
        if (
            type(self.repository) is not str
            or not _REPOSITORY.fullmatch(self.repository)
            or self.repository.rstrip("/").rsplit("/", 1)[1] in {".", ".."}
            or type(self.full_name) is not str
            or (self.launch_id is not None and (
                type(self.launch_id) is not str or not re.fullmatch("[0-9a-f]{32}", self.launch_id)
            ))
            or (not self.full_name.strip() and (self.full_name != "" or self.launch_id is None))
            or len(self.full_name) > 200
            or any(category(char) in {"Cc", "Cs"} for char in self.full_name)
            or type(self.permission_attested) is not bool
            or type(self.terms_shown) is not str
            or not _TERMS.fullmatch(self.terms_shown)
            or type(self.locale) is not str
            or self.locale not in ("en", "es-MX")
        ):
            raise ValueError("invalid pending intake")

    @property
    def assessment_path(self) -> str:
        return "/es/requester/assessment" if self.locale == "es-MX" else "/requester/assessment"

    def with_current_terms(self, current_terms: str) -> "PendingIntake":
        """Keep the fields, but never carry consent onto different terms."""
        if type(current_terms) is not str or not _TERMS.fullmatch(current_terms):
            raise ValueError("invalid current terms")
        if self.terms_shown != current_terms:
            return replace(self, permission_attested=False)
        return self


@dataclass(frozen=True)
class PendingRecovery:
    """An operation selected before OAuth. Its run locator supplies no authority."""

    action: str
    run_id: str
    locale: str
    session_key: str | None = field(default=None, repr=False)
    handoff_id: str | None = field(default=None, repr=False)
    terms_shown: str | None = None

    def __post_init__(self):
        if (self.action not in ("accept", "resume", "progress", "download")
                or not is_requester_run_id(self.run_id) or self.locale not in ("en", "es-MX")):
            raise ValueError("invalid requester recovery")
        if self.action == "accept":
            if (not isinstance(self.session_key, str) or not re.fullmatch(r"[0-9a-f]{64}", self.session_key)
                    or not isinstance(self.handoff_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", self.handoff_id)
                    or not isinstance(self.terms_shown, str) or not _TERMS.fullmatch(self.terms_shown)):
                raise ValueError("invalid acceptance recovery")
        elif any(v is not None for v in (self.session_key, self.handoff_id, self.terms_shown)):
            raise ValueError("unexpected acceptance fields")

    @property
    def assessment_path(self) -> str:
        return "/es/requester/assessment" if self.locale == "es-MX" else "/requester/assessment"


def encode_pending(value: PendingIntake | PendingRecovery | None) -> str | None:
    if type(value) is PendingRecovery:
        return json.dumps({"recovery": [value.action, value.run_id, value.locale, value.session_key,
                                        value.handoff_id, value.terms_shown]}, separators=(",", ":"))
    if value is None:
        return None
    if type(value) is not PendingIntake:
        raise ValueError("invalid pending intake")
    fields = [value.repository, value.full_name, value.permission_attested, value.terms_shown, value.locale]
    if value.launch_id is not None:
        fields.append(value.launch_id)
    return json.dumps(fields, ensure_ascii=False, separators=(",", ":"))


def decode_pending(value: str | None) -> PendingIntake | PendingRecovery | None:
    if value is None:
        return None
    if type(value) is not str or len(value) > 800:
        raise ValueError("invalid pending intake")
    try:
        fields = json.loads(value)
    except ValueError:
        raise ValueError("invalid pending intake") from None
    if type(fields) is dict and set(fields) == {"recovery"}:
        values = fields["recovery"]
        if type(values) is not list or len(values) != 6:
            raise ValueError("invalid requester recovery")
        return PendingRecovery(*values)
    if type(fields) is not list or len(fields) not in (4, 5, 6):
        raise ValueError("invalid pending intake")
    return PendingIntake(*fields)
