"""Deterministic comparison of document-extracted fields against bank records.

The vision model that reads a photo lives in the AI client (this server
never calls an LLM): the agent arranges the OCR/vision extraction into a
field dict and hands it to ``verify_client_details``, which fetches the
client's records from Fineract and compares them here — deterministically,
so the same inputs always give the same verdicts and every verdict can be
audited field by field.

Verdict vocabulary (per field):

- ``MATCH``      the extracted value equals the bank record (whitespace,
                 punctuation, case and order-tolerant for names).
- ``REVIEW``     close to the record but not equal — plausible OCR slip or a
                 nickname; a human should look at the document.
- ``MISMATCH``   clearly different (IDs and phone numbers are compared
                 exactly; near-equality there is not a pass).
- ``NO_SOURCE_DATA``  the bank record does not carry that field, so nothing
                 could be compared; not a pass and not a fail.
"""

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

MATCH, REVIEW, MISMATCH, NO_SOURCE_DATA = "MATCH", "REVIEW", "MISMATCH", "NO_SOURCE_DATA"

# Two names this similar after folding are almost always the same person
# with an OCR slip ("Jean-Luc vs Jean Luc"); below that, characters really
# differ ("Reyya" vs "Reyyappa" territory needs a human eye).
_NAME_REVIEW_RATIO = 0.85  # names at/above this similarity are the same person w/ an OCR slip

# Assigned ITU-T E.164 country calling codes (prefix-free by design), including
# 3-digit codes for Africa, Asia, Europe, and the Americas (e.g. Kenya +254,
# Nigeria +234, Uganda +256, Ghana +233, Bangladesh +880, Nepal +977,
# Hong Kong +852, Macau +853). Unassigned prefixes such as '99' are excluded so
# bogus leading digits are never stripped.
_INTL_PREFIXES = (
    # Zone 1 & 7 (1-digit)
    "1", "7",
    # Zone 2
    "20", "27",
    "211", "212", "213", "216", "218",
    "220", "221", "222", "223", "224", "225", "226", "227", "228", "229",
    "230", "231", "232", "233", "234", "235", "236", "237", "238", "239",
    "240", "241", "242", "243", "244", "245", "246", "247", "248", "249",
    "250", "251", "252", "253", "254", "255", "256", "257", "258",
    "260", "261", "262", "263", "264", "265", "266", "267", "268", "269",
    "290", "291", "297", "298", "299",
    # Zone 3
    "30", "31", "32", "33", "34", "36", "39",
    "350", "351", "352", "353", "354", "355", "356", "357", "358", "359",
    "370", "371", "372", "373", "374", "375", "376", "377", "378",
    "380", "381", "382", "383", "385", "386", "387", "389",
    # Zone 4
    "40", "41", "43", "44", "45", "46", "47", "48", "49",
    "420", "421", "423",
    # Zone 5
    "51", "52", "53", "54", "55", "56", "57", "58",
    "500", "501", "502", "503", "504", "505", "506", "507", "508", "509",
    "590", "591", "592", "593", "594", "595", "596", "597", "598", "599",
    # Zone 6
    "60", "61", "62", "63", "64", "65", "66",
    "670", "672", "673", "674", "675", "676", "677", "678", "679",
    "680", "681", "682", "683", "685", "686", "687", "688", "689",
    "690", "691", "692",
    # Zone 8
    "81", "82", "84", "86",
    "850", "852", "853", "855", "856", "880", "886",
    # Zone 9
    "90", "91", "92", "93", "94", "95", "98",
    "960", "961", "962", "963", "964", "965", "966", "967", "968",
    "970", "971", "972", "973", "974", "975", "976", "977",
    "992", "993", "994", "995", "996", "998",
)
# Longest first so 3-digit calling codes are checked before shorter prefixes.
_INTL_PREFIXES_SORTED: tuple[str, ...] = tuple(sorted(_INTL_PREFIXES, key=len, reverse=True))
_INTL_PREFIXES_SET: frozenset[str] = frozenset(_INTL_PREFIXES)
_MIN_NATIONAL_DIGITS = 4
_MAX_NATIONAL_DIGITS = 10
_MAX_E164_DIGITS = 15
# Optional trunk '(0)' written directly after an explicit '+' or '00' calling code,
# e.g. '+44 (0)7123456789' -> '+447123456789' (while preserving '+39 0612345678').
# Quantifiers are explicitly bounded to prevent backtracking on hostile inputs.
_OPTIONAL_TRUNK_ZERO_RE: re.Pattern[str] = re.compile(
    r"^([^\d]{0,16}(?:\+|00)\s{0,8})(\d{1,3})(\)?\s{0,8})\(0\)\s{0,8}"
)
_LEADING_PLUS_RE: re.Pattern[str] = re.compile(r"^[^0-9]{0,16}\+")
# Calling codes whose national numbers keep a significant leading '0' (Italy +39, Cote d'Ivoire +225).
_SIGNIFICANT_LEADING_ZERO_CC: frozenset[str] = frozenset({"39", "225"})
# Explicit '+CC 0...' allowlist where a single domestic trunk '0' may be dropped
# after the calling code during parsing. Keep narrow so significant-zero plans
# (e.g. Italy +39, Cote d'Ivoire +225) stay exact.
_EXPLICIT_TRUNK_ZERO_CC: frozenset[str] = frozenset({"44", "254"})


def _fold(text: Any) -> str:
    """Case/punctuation folded text: '  Rt. Jean-Luc P.  ' -> 'rt jean luc p'."""
    if not isinstance(text, str):
        return ""
    norm = unicodedata.normalize("NFKD", text)
    norm = "".join(c for c in norm if not unicodedata.combining(c))
    norm = re.sub(r"[^0-9a-z\s]", " ", norm.lower())
    return re.sub(r"\s+", " ", norm).strip()


def _tokens(text: str) -> List[str]:
    """Whitespace-separated fold tokens of a name-ish string."""
    return [t for t in _fold(text).split() if t]


def compare_name(extracted: Any, bank_values: List[Any]) -> Tuple[str, Optional[str]]:
    """Names compare as token sets: 'Jean Luc' matches 'LucJean P' order-free.

    A nickname never passes on its own; tokens must all be present in the
    bank name(s) or the fold-equal check must hit. A *partial* extracted
    name (some but not all bank-name tokens missing) never matches: it goes
    to REVIEW so a human judges the OCR slip.
    """
    ext = _tokens(extracted)
    if not ext:
        return NO_SOURCE_DATA, None
    folded_ext = _fold(extracted)
    review_value: Optional[str] = None
    for bank in bank_values or []:
        bank_tokens = _tokens(bank)
        if not bank_tokens:
            continue
        if folded_ext == _fold(bank) or set(ext) == set(bank_tokens):
            return MATCH, str(bank)
        partial = set(ext) < set(bank_tokens)
        joint = SequenceMatcher(None, folded_ext, _fold(bank)).ratio()
        if joint >= _NAME_REVIEW_RATIO and review_value is None:
            review_value = str(bank)
        if partial and review_value is None:
            review_value = str(bank)
    if review_value is not None:
        return REVIEW, review_value
    return MISMATCH, None


def _normalize_id(extracted: Any) -> str:
    """Identity numbers: alphanumeric chars plus decimal digits, separators dropped.

    Unicode decimal digits stay significant (an Arabic-Indic or fullwidth digit is
    a digit, not punctuation to strip), so they are folded to their ASCII value
    before comparison; separators and case differences never change an ID's
    identity.
    """
    if not isinstance(extracted, str):
        return ""
    norm = unicodedata.normalize("NFKD", extracted)
    norm = "".join(c for c in norm if not unicodedata.combining(c))
    chars: List[str] = []
    for ch in norm.lower():
        if ch.isdecimal():
            chars.append(str(unicodedata.digit(ch)))
        elif "a" <= ch <= "z":
            chars.append(ch)
    return "".join(chars)


def compare_id(extracted: Any, bank_values: List[Any]) -> Tuple[str, Optional[str]]:
    """Identity numbers compare exact after alphanumeric folding: a
    near-miss digit on an ID means the wrong document, so there is no REVIEW."""
    ext = _normalize_id(extracted)
    if not ext:
        return NO_SOURCE_DATA, None
    for bank in bank_values or []:
        if _normalize_id(bank) == ext:
            return MATCH, str(bank)
    return MISMATCH, None


class _ParsedMobile(NamedTuple):
    """Parsed phone number preserving explicit international vs. bare state."""

    cc: Optional[str]
    digits: str
    explicit: bool


def _ascii_digits_text(text: str) -> str:
    """Replace Unicode decimal digits with ASCII digits while preserving punctuation."""
    return "".join(str(unicodedata.digit(ch)) if ch.isdecimal() else ch for ch in text)


def _split_country_code(digits: str, *, allow_single_digit: bool = True) -> Tuple[Optional[str], str]:
    """Split a leading ITU-T E.164 calling code from ``digits`` when valid.

    Explicit international inputs allow 1-digit codes (``1``, ``7``) and any
    national length permitted by E.164 (total length <= 15 digits, national >= 4).
    Bare-number inference disables 1-digit codes so 11-digit national numbers
    such as Chinese mobile ``19812345678`` are not misread as calling code ``1``.
    """
    if len(digits) > _MAX_E164_DIGITS:
        return None, digits
    for cc in _INTL_PREFIXES_SORTED:
        if not allow_single_digit and len(cc) == 1:
            continue
        if digits.startswith(cc):
            remainder = digits[len(cc):]
            if len(remainder) >= _MIN_NATIONAL_DIGITS:
                return cc, remainder
    return None, digits


def _parse_mobile_record(value: Any) -> _ParsedMobile:
    """Parse a phone input into an immutable ``_ParsedMobile`` record.

    Unicode decimal digits are folded to ASCII before optional ``(0)`` trunk
    handling so inputs like ``+٤٤ (0)7123456789`` behave identically to
    ``+44 (0)7123456789``. Explicit international inputs (leading ``+`` or
    ``00``) enforce E.164 bounds and fail closed (``cc=None, explicit=True``)
    when calling-code parsing fails, so rejected prefixes can never fall back
    to matching as bare national numbers. For allowlisted calling codes
    (``_EXPLICIT_TRUNK_ZERO_CC``), a single trunk ``0`` after the code is
    stripped during parsing.

    Bare inputs without ``+`` or ``00`` keep all digits verbatim so national
    numbers such as Brazil ``32987654321`` are never ambiguously truncated.
    """
    if not isinstance(value, str):
        return _ParsedMobile(None, "", False)
    normalized: str = _ascii_digits_text(unicodedata.normalize("NFKD", value).strip())
    after_trunk: str = _OPTIONAL_TRUNK_ZERO_RE.sub(
        lambda m: (
            f"{m.group(1)}{m.group(2)}"
            if m.group(2) in _INTL_PREFIXES_SET and m.group(2) not in _SIGNIFICANT_LEADING_ZERO_CC
            else m.group(0)
        ),
        normalized,
    )
    stripped_paren_trunk: bool = after_trunk != normalized
    normalized = after_trunk
    has_plus: bool = bool(_LEADING_PLUS_RE.match(normalized))
    digits: str = "".join(ch for ch in normalized if "0" <= ch <= "9")
    if not digits:
        return _ParsedMobile(None, "", False)

    intl_digits: Optional[str] = digits if has_plus else (digits[2:] if digits.startswith("00") and len(digits) > 2 else None)
    if intl_digits is not None:
        cc, remainder = _split_country_code(intl_digits, allow_single_digit=True)
        if cc is None:
            return _ParsedMobile(None, digits, True)
        if (
            not stripped_paren_trunk
            and cc in _EXPLICIT_TRUNK_ZERO_CC
            and len(remainder) > _MIN_NATIONAL_DIGITS
            and remainder.startswith("0")
            and not remainder.startswith("00")
        ):
            remainder = remainder[1:]
        return _ParsedMobile(cc, remainder, True)
    return _ParsedMobile(None, digits, False)


def _normalize_mobile(digits: str) -> str:
    """Normalise a phone number to ASCII digits, stripping a valid country code.

    Matches ``compare_mobile``'s policy: explicit international inputs (``+`` /
    ``00``) strip recognized ITU-T E.164 calling codes, while unmarked numbers
    only strip a 2-/3-digit code when the remaining national number has at least
    10 digits (and total length <= 15). Shorter national numbers such as Kenya
    ``254712345678`` require an explicit prefix so ambiguous bare numbers like
    Brazil ``32987654321`` are never truncated.
    """
    parsed = _parse_mobile_record(digits)
    if parsed.explicit:
        return parsed.digits
    cc, national = _split_country_code(parsed.digits, allow_single_digit=False)
    if cc is not None and len(national) >= _MAX_NATIONAL_DIGITS:
        return national
    return parsed.digits


def _matches_trunk_zero(cc: Optional[str], national: str, local: str) -> bool:
    """True when ``local`` equals ``national`` with one leading domestic trunk ``0``."""
    return (
        cc is not None
        and cc not in _SIGNIFICANT_LEADING_ZERO_CC
        and not national.startswith("0")
        and local.startswith("0")
        and local[1:] == national
    )


def _intl_matches_bare(intl: _ParsedMobile, bare: str) -> bool:
    """Compare one valid explicit international number against a bare number.

    Only permits the ``cc + national`` form when ``len(bare) > 10`` so a
    domestic 10-digit number (e.g. ``6512345678``) never matches ``+65 1234 5678``.
    """
    if intl.cc is None:
        return False
    if bare == intl.digits or _matches_trunk_zero(intl.cc, intl.digits, bare):
        return True
    if len(bare) <= _MAX_NATIONAL_DIGITS:
        return False
    if bare == intl.cc + intl.digits:
        return True
    return (
        intl.cc in _EXPLICIT_TRUNK_ZERO_CC
        and len(bare) <= _MAX_E164_DIGITS
        and bare.startswith(intl.cc)
        and _matches_trunk_zero(intl.cc, intl.digits, bare[len(intl.cc):])
    )


def _bare_mobiles_match(a: str, b: str) -> bool:
    """Compare two bare numbers without discarding ambiguous leading digits.

    Matches only on exact equality or when the longer number (<= 15 digits)
    prepends a 2-/3-digit E.164 calling code to a >= 10-digit shorter number.
    """
    if a == b:
        return True
    shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
    if len(shorter) < _MAX_NATIONAL_DIGITS or len(longer) > _MAX_E164_DIGITS or not longer.endswith(shorter):
        return False
    prefix: str = longer[:-len(shorter)]
    return len(prefix) >= 2 and prefix in _INTL_PREFIXES_SET


def _mobiles_match_parsed(ext: _ParsedMobile, bank: _ParsedMobile) -> bool:
    """True when two parsed phone records identify the same subscriber."""
    if (ext.explicit and ext.cc is None) or (bank.explicit and bank.cc is None):
        return False
    if ext.explicit and bank.explicit:
        return ext.cc == bank.cc and ext.digits == bank.digits
    if ext.explicit:
        return _intl_matches_bare(ext, bank.digits)
    if bank.explicit:
        return _intl_matches_bare(bank, ext.digits)
    return _bare_mobiles_match(ext.digits, bank.digits)


def compare_mobile(extracted: Any, bank_values: List[Any]) -> Tuple[str, Optional[str]]:
    """Phone numbers compare digit-exact as complete numbers, tolerating a
    recognized country-code prefix (and a domestic trunk ``0`` where permitted).
    Partial/suffix matches, bare 10-digit ``cc + national`` collisions, invalid
    explicit international prefixes, and conflicting explicit country codes are
    rejected."""
    ext = _parse_mobile_record(extracted)
    if not ext.digits:
        return NO_SOURCE_DATA, None
    for bank_val in bank_values or []:
        bank = _parse_mobile_record(str(bank_val))
        if not bank.digits:
            continue
        if _mobiles_match_parsed(ext, bank):
            return MATCH, str(bank_val)
    return MISMATCH, None


def _client_source_values(profile: Dict[str, Any], field: str) -> List[Any]:
    """The client record values a given field can be checked against."""
    if field == "full_name":
        parts = [profile.get(k) for k in ("firstname", "middlename", "lastname")]
        tokens = [str(p) for p in parts if p]
        values: List[Any] = []
        if profile.get("displayName"):
            values.append(profile["displayName"])
        if tokens:
            values.append(" ".join(tokens))
        return values
    if field == "national_id":
        for key in ("national_id", "documentKey"):
            if profile.get(key):
                return [profile[key]]
        identifiers = profile.get("identifiers") or []
        return [i.get("documentKey") for i in identifiers if isinstance(i, dict) and i.get("documentKey")]
    if field == "mobile_no":
        for key in ("mobile_no", "mobileNo", "phone"):
            if profile.get(key):
                return [profile[key]]
        return []
    return []


def verify_fields(extracted: Dict[str, Any], profile: Dict[str, Any]) -> Dict[str, Any]:
    """Compare every extracted field against the client profile.

    ``extracted`` is the field dict the AI client produced from the document
    photo (full_name / national_id / mobile_no — the fields the bank can
    check). Returns per-field verdicts plus an overall result.

    Return fields:
        verified: True when overall == VERIFIED.
        overall: one of VERIFIED | NEEDS_REVIEW | FAILED | NOTHING_TO_VERIFY.
        fields: per-field entries with verdict / extracted / (source_value |
            note) — verdict is MATCH | REVIEW | MISMATCH | NO_SOURCE_DATA.
        message: human-readable roll-up for the agent caller.
    """
    field_verdicts: Dict[str, Dict[str, Any]] = {}
    for field, compare in (
        ("full_name", compare_name),
        ("national_id", compare_id),
        ("mobile_no", compare_mobile),
    ):
        value = extracted.get(field)
        if value is None or not str(value).strip():
            continue
        bank_values = _client_source_values(profile, field)
        if not bank_values:
            # nothing on the record to compare with: not a pass, not a fail
            field_verdicts[field] = {
                "verdict": NO_SOURCE_DATA,
                "extracted": extracted[field],
                "note": "the client record carries no such field to compare with",
            }
            continue
        verdict, source = compare(extracted[field], bank_values)
        entry: Dict[str, Any] = {
            "verdict": verdict,
            "extracted": extracted[field],
        }
        if source is not None:
            entry["source_value"] = source
        field_verdicts[field] = entry

    compared = [v["verdict"] for v in field_verdicts.values()]
    if not compared:
        overall = "NOTHING_TO_VERIFY"
    elif any(v == MISMATCH for v in compared):
        overall = "FAILED"
    elif any(v != MATCH for v in compared):
        overall = "NEEDS_REVIEW"
    else:
        overall = "VERIFIED"

    return {
        "verified": overall == "VERIFIED",
        "overall": overall,
        "fields": field_verdicts,
        "message": (
            {
                "VERIFIED": "Every extracted detail matched the client record.",
                "NEEDS_REVIEW": "Some details are close but not exact — a human should check the document.",
                "FAILED": "Extracted details differ from the client record.",
                "NOTHING_TO_VERIFY": "No comparable fields were extracted.",
            }[overall]
        ),
    }
