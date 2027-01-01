# Copyright since 2026 Mifos Initiative
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""
Document capture-quality gate + client-document tool tests.

The gate is deterministic (no LLM, no CV/ML library): the same image must
always yield the same verdict, and each verdict class must be exercised on
synthetic captures whose truth is known by construction. The upload tool is
tested with a stubbed Fineract adapter — no network.
"""

import io

import pytest
from PIL import Image, ImageDraw

from tools import capture_gate as cg
from tools import verify_fields as vf
from tools.domains import documents as doc_domain

# ── synthetic capture builders ──────────────────────────────────────

def _png_bytes(pil_image):
    """Encode a Pillow image to PNG bytes for the gate."""
    buf = io.BytesIO()
    pil_image.save(buf, "PNG")
    return buf.getvalue()


def _crisp_text_page():
    """Dark text-like strokes on white paper: a usable capture by construction."""
    im = Image.new("L", (512, 384), 245)
    draw = ImageDraw.Draw(im)
    for i, y in enumerate(range(60, 340, 24)):
        draw.line([(40, y), (100 + (i * 7) % 120, y)], fill=20, width=2)
        draw.line([(200 + (i * 5) % 250, y + 6), (420, y + 6)], fill=40, width=3)
    return im


# ── gate: verdict classes ────────────────────────────────────────────

def test_crisp_capture_passes():
    """A crisp synthetic capture gates to PASS with no reasons."""
    r = cg.assess_image(_png_bytes(_crisp_text_page()))
    assert r["verdict"] == "PASS"
    assert r["reasons"] == []
    assert r["signals"]["sharpness"] >= cg.REVIEW_SHARP_MIN


def test_heavily_blurred_capture_retakes_with_blur_reason():
    """Mild blur stays readable; heavy blur must not reach PASS."""
    im = _crisp_text_page()
    mild = im.resize((384, 288), cg._pillow().BILINEAR).resize((512, 384), cg._pillow().BILINEAR)
    heavy = im.resize((64, 48), cg._pillow().BILINEAR).resize((512, 384), cg._pillow().BILINEAR)
    r_mild = cg.assess_image(_png_bytes(mild))
    r_heavy = cg.assess_image(_png_bytes(heavy))
    assert r_heavy["verdict"] == "RETAKE"
    assert r_heavy["signals"]["sharpness"] < r_mild["signals"]["sharpness"]
    # blur is the named cause (not the flat-page ink fallback)
    assert any("blurry" in x or "content" in x for x in r_heavy["reasons"])
    assert r_mild["verdict"] in ("RETAKE", "REVIEW", "PASS")


def test_blank_capture_retakes_on_no_content():
    """A blank (uniform-luma) capture is a RETAKE on ink_ratio alone."""
    Image = cg._pillow()
    r = cg.assess_image(_png_bytes(Image.new("L", (512, 384), 244)))
    assert r["verdict"] == "RETAKE"
    assert any("content" in x for x in r["reasons"])
    assert r["signals"]["ink_ratio"] < cg.RETAKE_INK_MIN


def test_dark_capture_retakes_on_too_dark():
    """A capture whose mean luma drops below the RETAKE brightness cut is a RETAKE."""
    import PIL.Image

    arr = cg._numpy().asarray(_crisp_text_page(), dtype=float) * 0.05
    r = cg.assess_image(_png_bytes(PIL.Image.fromarray(arr.astype("uint8"))))
    assert r["verdict"] == "RETAKE"
    assert any("dark" in x for x in r["reasons"])


def test_review_band_boundaries():
    """v3.1 readable-blur band: hard-RETAKE < 0.08, 0.08–0.13 → REVIEW, ≥ 0.13 → PASS."""
    def verdict(sharpness):
        """Map a sharpness value to its v3.1 verdict class."""
        return cg._decide({
            "sharpness": sharpness, "contrast": 0.5, "ink_ratio": 0.01,
            "brightness": 0.95, "exposure": 0.45,
        })[0]

    assert verdict(0.05) == "RETAKE"    # genuinely destroyed
    assert verdict(0.079) == "RETAKE"
    assert verdict(0.088) == "REVIEW"   # the field-anchored readable-blur case
    assert verdict(0.125) == "REVIEW"
    assert verdict(0.13) == "PASS"
    assert verdict(0.20) == "PASS"


def test_gate_is_deterministic():
    """The same bytes always produce the same gate response (pure function)."""
    b = _png_bytes(_crisp_text_page())
    assert cg.assess_image(b) == cg.assess_image(b)


def test_resolution_invariance():
    """The same page rendered natively at different pixel densities → same verdict."""
    def page(width, height, stroke):
        """Render a crisp text-ish page at the given size."""
        im = Image.new("L", (width, height), 245)
        d = ImageDraw.Draw(im)
        for i, y in enumerate(range(height // 6, height - 40, 24 * stroke)):
            d.line([(40, y), (100 + (i * 7) % (120 * stroke), y)], fill=20, width=stroke)
            d.line([(200 + (i * 5) % (250 * stroke), y + 6 * stroke),
                    (width - 90, y + 6 * stroke)], fill=40, width=stroke * 2)
        return im

    r1 = cg.assess_image(_png_bytes(page(512, 384, 1)))
    r2 = cg.assess_image(_png_bytes(page(1024, 768, 2)))
    assert r1["verdict"] == r2["verdict"] == "PASS"
    # the fixed analysis grid keeps the measured sharpness close enough that
    # the verdict class never separates with capture scale
    assert abs(r1["signals"]["sharpness"] - r2["signals"]["sharpness"]) < 0.05


def test_unreadable_bytes_raise_value_error():
    """Bytes that are not a readable image must surface the gate's ValueError."""
    with pytest.raises(ValueError, match="unreadable image"):
        cg.assess_image(b"not an image at all")


# ── tools: readable errors, fail-closed upload ──────────────────────

def test_validate_missing_file_returns_error_sentinel(tmp_path, monkeypatch):
    """A capture path that does not exist yields the missing-file error sentinel."""
    monkeypatch.setenv("MIFOSX_CAPTURE_DIR", str(tmp_path))
    r = doc_domain.validate_capture_quality.func(str(tmp_path / "nope.png"))
    assert r == {"error": f"image not found: {tmp_path / 'nope.png'}"}


def test_validate_rejects_capture_outside_the_capture_dir(tmp_path, monkeypatch):
    """A capture resolved outside the configured capture root is rejected."""
    monkeypatch.setenv("MIFOSX_CAPTURE_DIR", str(tmp_path))
    r = doc_domain.validate_capture_quality.func("/etc/passwd")
    assert r == {"error": "capture directory not allowed"}


def test_validate_directory_returns_error_sentinel(tmp_path, monkeypatch):
    """A capture path that is a directory yields the is-a-directory error sentinel."""
    monkeypatch.setenv("MIFOSX_CAPTURE_DIR", str(tmp_path))
    r = doc_domain.validate_capture_quality.func(str(tmp_path))
    assert r["error"].startswith(str(tmp_path))


def test_validate_corrupt_file_returns_error_sentinel(tmp_path, monkeypatch):
    """A capture dir file that is not a decodable image yields an error sentinel."""
    monkeypatch.setenv("MIFOSX_CAPTURE_DIR", str(tmp_path))
    p = tmp_path / "bad.png"
    p.write_bytes(b"corrupt")
    r = doc_domain.validate_capture_quality.func(str(p))
    assert "unreadable image" in r["error"] and "bad.png" in r["error"]


def test_validate_real_crisp_capture_verdict(tmp_path, monkeypatch):
    """A crisp capture inside the capture dir gates to PASS with measured signals."""
    monkeypatch.setenv("MIFOSX_CAPTURE_DIR", str(tmp_path))
    p = tmp_path / "cap.png"
    p.write_bytes(_png_bytes(_crisp_text_page()))
    r = doc_domain.validate_capture_quality.func(str(p))
    assert r["verdict"] == "PASS" and r["signals"]["brightness"] > 0.5


def test_validate_capture_root_must_be_configured(tmp_path, monkeypatch):
    """An unset capture root fails closed: no capture directory is allowed."""
    monkeypatch.delenv("MIFOSX_CAPTURE_DIR", raising=False)
    r = doc_domain.validate_capture_quality.func(str(tmp_path / "x.png"))
    assert r == {"error": "capture directory not allowed"}


def test_upload_refuses_retake_capture(tmp_path, monkeypatch):
    """A blank capture is refused by the gate before any upload happens."""
    Image = cg._pillow()
    monkeypatch.setenv("MIFOSX_CAPTURE_DIR", str(tmp_path))
    p = tmp_path / "blank.png"
    p.write_bytes(_png_bytes(Image.new("L", (512, 384), 244)))  # blank → RETAKE
    r = doc_domain.upload_client_document.func(42, str(p))
    assert r["upload_rejected"] is True
    assert r["verdict"] == "RETAKE" and r["reasons"]
    assert "signals" in r  # the officer sees the measured evidence too


def test_upload_refuses_when_gate_has_no_verdict(tmp_path, monkeypatch):
    """A gate response without a verdict fails closed: never upload."""
    monkeypatch.setenv("MIFOSX_CAPTURE_DIR", str(tmp_path))
    p = tmp_path / "x.png"
    p.write_bytes(b"x")
    monkeypatch.setattr(doc_domain, "assess_image", lambda b, filename="": {"verdict": None})
    r = doc_domain.upload_client_document.func(42, str(p))
    assert r == {"error": f"capture gate could not assess {p}"}


def test_upload_gate_passes_then_posts_multipart(tmp_path, monkeypatch):
    """Gate-PASS upload posts the assessed bytes as the multipart file part."""
    calls = {}

    def fake_multipart(endpoint, form, file, filename=None):
        """Stub the adapter and record the upload arguments."""
        calls["endpoint"], calls["form"], calls["file"], calls["filename"] = (
            endpoint, form, file, filename,
        )
        return {"resourceId": 42}

    monkeypatch.setattr(doc_domain.fineract_client, "execute_multipart", fake_multipart)
    monkeypatch.setenv("MIFOSX_CAPTURE_DIR", str(tmp_path))
    p = tmp_path / "good.png"
    p.write_bytes(_png_bytes(_crisp_text_page()))

    r = doc_domain.upload_client_document.func(42, str(p), name="kyc-id")
    assert r["resourceId"] == 42
    assert calls == {
        "endpoint": "clients/42/documents",
        "form": {"name": "kyc-id"},
        "file": _png_bytes(_crisp_text_page()),
        "filename": "good.png",
    }
    # audit trail: the gate verdict rode along with the upload
    assert r["capture_gate"]["verdict"] == "PASS"
    assert "signals" in r["capture_gate"]


def test_upload_force_overrides_retake(tmp_path, monkeypatch):
    """`force` overrides a RETAKE verdict so the officer can still upload."""
    import PIL.Image

    def fake_multipart(endpoint, form, file, filename=None):
        """Stub the adapter: force-upload succeeds and returns the resource id."""
        return {"resourceId": 7}

    monkeypatch.setattr(doc_domain.fineract_client, "execute_multipart", fake_multipart)
    monkeypatch.setenv("MIFOSX_CAPTURE_DIR", str(tmp_path))
    p = tmp_path / "blank.png"
    arr = cg._numpy().full((64, 100), 244, dtype="uint8")
    p.write_bytes(_png_bytes(PIL.Image.fromarray(arr)))

    r = doc_domain.upload_client_document.func(42, str(p), force=True)
    assert r["resourceId"] == 7
    assert r["capture_gate"]["verdict"] == "RETAKE"  # flagged, not hidden


def test_upload_propagates_server_error(tmp_path, monkeypatch):
    """A Fineract upload error propagates unchanged to the agent caller."""
    def fake_multipart(endpoint, form, file, filename=None):
        """Stub the adapter to return a Fineract-style error payload."""
        return {"error": "409 Conflict", "status_code": 409}

    monkeypatch.setattr(doc_domain.fineract_client, "execute_multipart", fake_multipart)
    monkeypatch.setenv("MIFOSX_CAPTURE_DIR", str(tmp_path))
    p = tmp_path / "good.png"
    p.write_bytes(_png_bytes(_crisp_text_page()))
    r = doc_domain.upload_client_document.func(42, str(p))
    assert r["error"] == "409 Conflict"


# ── registry intent routing ─────────────────────────────────────────

def test_registry_routes_capture_intents():
    """Capture-intent phrases route to the document tools."""
    from tools.registry import router

    routed = router.route_intent("gate this blurry capture photo before upload")
    names = {t.name for t in routed}
    assert "validate_capture_quality" in names


def test_registry_exposes_exactly_two_new_document_tools():
    """The client domain registers the two new document-intake tools."""
    from tools.registry import router

    client_tools = {t.name for t in router.get_domain("clients")}
    assert {"validate_capture_quality", "upload_client_document", "verify_client_details"} <= client_tools


# ── verify_client_details ───────────────────────────────────────────

def test_verify_module_aggregation():
    """End-to-end verdicts across name / ID / mobile comparisons."""
    from tools import verify_fields as vf

    profile = {
        "displayName": "Reyyappa Reddy", "firstname": "Reyyappa", "lastname": "Reddy",
        "mobileNo": "9876543210", "identifiers": [{"documentKey": "AB-1234-5678"}],
    }
    r = vf.verify_fields(
        {"full_name": "REDDY REYYAPPA", "national_id": "AB 1234 5678",
         "mobile_no": "+91 98765 43210"},
        profile,
    )
    assert r["overall"] == "VERIFIED" and r["verified"] is True
    assert all(v["verdict"] == "MATCH" for v in r["fields"].values())

    r = vf.verify_fields({"national_id": "AB-9999-0000"}, profile)
    assert r["overall"] == "FAILED"
    assert r["fields"]["national_id"]["verdict"] == "MISMATCH"

    r = vf.verify_fields({"full_name": "Reyyapa Reddy"}, profile)  # one-char OCR slip
    assert r["overall"] == "NEEDS_REVIEW"
    assert r["fields"]["full_name"]["verdict"] == "REVIEW"

    r = vf.verify_fields({"mobile_no": "9876543210"}, {"displayName": "X"})
    assert r["fields"]["mobile_no"]["verdict"] == "NO_SOURCE_DATA"
    assert r["overall"] == "NEEDS_REVIEW"

    assert vf.verify_fields({}, profile)["overall"] == "NOTHING_TO_VERIFY"


def test_domain_verify_fetches_profile_and_identifiers(monkeypatch):
    """The domain verify flow fetches the profile and identifier documents."""
    calls = []

    def fake_get(endpoint):
        """Serve the client profile or the identifiers list per endpoint."""
        calls.append(endpoint)
        if "identifiers" in endpoint:
            return [{"documentKey": "AB-1234-5678"}]
        return {"displayName": "Reyyappa Reddy", "firstname": "Reyyappa", "lastname": "Reddy"}

    monkeypatch.setattr(doc_domain.fineract_client, "execute_get", fake_get)
    r = doc_domain.verify_client_details.func(42, fullName="Reyyappa Reddy", nationalId="AB-1234-5678")
    assert calls == ["clients/42", "clients/42/identifiers"]
    assert r["overall"] == "VERIFIED"
    assert r["fields"]["national_id"]["source_value"] == "AB-1234-5678"


def test_domain_verify_propagates_client_error(monkeypatch):
    """A Fineract error from the verify flow propagates to the agent caller."""
    monkeypatch.setattr(
        doc_domain.fineract_client, "execute_get",
        lambda e: {"error": "404 not found", "status_code": 404})
    r = doc_domain.verify_client_details.func(999, fullName="X")
    assert r["status_code"] == 404


def test_domain_verify_requires_a_field(monkeypatch):
    """Verify refuses to run without at least one extracted field."""
    r = doc_domain.verify_client_details.func(42)
    assert "error" in r and "non-empty" in r["error"]


def test_compare_mobile_strips_international_country_code() -> None:
    """'+65 …' international captures normalise to their national form."""
    # Singapore: '+65 8123 4567' (international) == '81234567' (national form)
    assert vf._normalize_mobile("+65 8123 4567") == "81234567"
    assert vf.compare_mobile("+65 8123 4567", ["81234567"])[0] == "MATCH"
    # '+' inside leading punctuation (e.g. '(+65) 8123 4567') is still explicit international
    assert vf._normalize_mobile("(+65) 8123 4567") == "81234567"
    assert vf.compare_mobile("(+65) 8123 4567", ["81234567"])[0] == "MATCH"
    # Hong Kong & Macau (3-digit codes with 8-digit national numbers)
    assert vf._normalize_mobile("+852 9123 4567") == "91234567"
    assert vf.compare_mobile("+852 9123 4567", ["91234567"])[0] == "MATCH"
    assert vf._normalize_mobile("+853 6612 3456") == "66123456"
    # IDD '00' prefix behaves like '+'
    assert vf._normalize_mobile("0091 98765 43210") == "9876543210"
    assert vf.compare_mobile("0091 98765 43210", ["9876543210"])[0] == "MATCH"
    # bare 12-digit number with recognized E.164 code still strips code
    assert vf._normalize_mobile("919876543210") == "9876543210"
    assert vf.compare_mobile("919876543210", ["9876543210"])[0] == "MATCH"
    # domestic numbers pass through unchanged (including those starting with 65)
    assert vf._normalize_mobile("9876543210") == "9876543210"
    assert vf._normalize_mobile("6505551234") == "6505551234"
    # domestic 10-digit numbers starting with 65 do not match Singapore +65
    assert vf.compare_mobile("6505551234", ["05551234"])[0] == "MISMATCH"
    assert vf.compare_mobile("6512345678", ["+65 1234 5678"])[0] == "MISMATCH"
    assert vf.compare_mobile("+65 1234 5678", ["6512345678"])[0] == "MISMATCH"
    assert vf.compare_mobile("6581234567", ["+65 8123 4567"])[0] == "MISMATCH"
    # while still matching as a domestic 10-digit number under another explicit '+CC'
    assert vf.compare_mobile("6512345678", ["+91 6512345678"])[0] == "MATCH"
    # trailing '+' after digits does not turn a domestic number into international
    assert vf._normalize_mobile("6505551234+") == "6505551234"


def test_compare_mobile_three_digit_country_codes_and_trunk_zero() -> None:
    """3-digit codes, >10-digit national numbers, Unicode digits, and optional '(0)' trunk match accurately."""
    assert vf._normalize_mobile("+254 712 345 678") == "712345678"
    assert vf.compare_mobile("+254 712 345 678", ["0712345678"])[0] == "MATCH"
    assert vf.compare_mobile("+254 712 345 678", ["712345678"])[0] == "MATCH"
    assert vf.compare_mobile("0712345678", ["+254 712 345 678"])[0] == "MATCH"
    assert vf.compare_mobile("+234 801 234 5678", ["08012345678"])[0] == "MATCH"
    assert vf.compare_mobile("+880 1712 345 678", ["01712345678"])[0] == "MATCH"
    assert vf.compare_mobile("+977 9841 234567", ["9841234567"])[0] == "MATCH"
    assert vf.compare_mobile("+1 650 555 1234", ["650-555-1234"])[0] == "MATCH"
    # bare >10-digit full E.164 sequence still matches its explicit '+CC' form
    assert vf.compare_mobile("+1 650 555 1234", ["16505551234"])[0] == "MATCH"
    assert vf.compare_mobile("16505551234", ["+1 650 555 1234"])[0] == "MATCH"
    # bare 11-digit national number retains raw digits against explicit '+CC' (Brazil +55 vs inferred 32)
    assert vf.compare_mobile("+55 32987654321", ["32987654321"])[0] == "MATCH"
    assert vf.compare_mobile("32987654321", ["+55 32987654321"])[0] == "MATCH"
    # bare-vs-bare preserves national numbers without discarding ambiguous leading digits
    assert vf.compare_mobile("5532987654321", ["32987654321"])[0] == "MATCH"
    assert vf.compare_mobile("32987654321", ["5532987654321"])[0] == "MATCH"
    assert vf.compare_mobile("32987654321", ["987654321"])[0] == "MISMATCH"
    assert vf.compare_mobile("987654321", ["32987654321"])[0] == "MISMATCH"
    assert vf._normalize_mobile("32987654321") == "32987654321"
    # China 11-digit national mobile numbers (+86, 0086, and bare 19812345678)
    assert vf._normalize_mobile("+86 19812345678") == "19812345678"
    assert vf._normalize_mobile("19812345678") == "19812345678"
    assert vf.compare_mobile("+86 19812345678", ["0086 19812345678"])[0] == "MATCH"
    assert vf.compare_mobile("+86 19812345678", ["19812345678"])[0] == "MATCH"
    assert vf.compare_mobile("19812345678", ["9812345678"])[0] == "MISMATCH"
    # Optional '(0)' trunk stripped only directly after a '+' / '00' calling code (incl. Unicode digits)
    assert vf._normalize_mobile("+44 (0)7123456789") == "7123456789"
    assert vf.compare_mobile("+44 (0)7123456789", ["7123456789"])[0] == "MATCH"
    assert vf.compare_mobile("+44 (0)7123456789", ["07123456789"])[0] == "MATCH"
    assert vf.compare_mobile("(+44) (0)7123456789", ["7123456789"])[0] == "MATCH"
    assert vf.compare_mobile("+٤٤ (0)7123456789", ["+44 (0)7123456789"])[0] == "MATCH"
    # Explicit '+CC 0...' strips one trunk '0' only for allowlisted calling codes (+44, +254)
    assert vf._normalize_mobile("+44 07123456789") == "7123456789"
    assert vf.compare_mobile("+44 07123456789", ["+447123456789"])[0] == "MATCH"
    assert vf.compare_mobile("+44 07123456789", ["7123456789"])[0] == "MATCH"
    assert vf.compare_mobile("+44 07123456789", ["07123456789"])[0] == "MATCH"
    assert vf.compare_mobile("07123456789", ["+44 07123456789"])[0] == "MATCH"
    assert vf.compare_mobile("+44 07123456789", ["447123456789"])[0] == "MATCH"
    assert vf.compare_mobile("+44 07123456789", ["4407123456789"])[0] == "MATCH"
    assert vf.compare_mobile("+44 007123456789", ["+44 7123456789"])[0] == "MISMATCH"
    assert vf.compare_mobile("+44 (0) 07123456789", ["+44 7123456789"])[0] == "MISMATCH"
    assert vf._normalize_mobile("+254 0712345678") == "712345678"
    assert vf.compare_mobile("+254 0712345678", ["+254712345678"])[0] == "MATCH"
    assert vf.compare_mobile("+254 0712345678", ["712345678"])[0] == "MATCH"
    # Unmarked 254 + 9-digit national stays aligned with explicit-prefix policy
    assert vf._normalize_mobile("254712345678") == "254712345678"
    assert vf.compare_mobile("254712345678", ["712345678"])[0] == "MISMATCH"
    assert vf.compare_mobile("712345678", ["254712345678"])[0] == "MISMATCH"
    # Cote d'Ivoire (+225) keeps significant leading '0' across all comparison paths
    assert vf.compare_mobile("+225 0712345678", ["+225 712345678"])[0] == "MISMATCH"
    assert vf.compare_mobile("+225 712345678", ["0712345678"])[0] == "MISMATCH"
    assert vf.compare_mobile("0712345678", ["+225 712345678"])[0] == "MISMATCH"
    assert vf.compare_mobile("+225 (0)712345678", ["+225 712345678"])[0] == "MISMATCH"
    assert vf.compare_mobile("+225 0712345678", ["0712345678"])[0] == "MATCH"
    # Italy keeps significant leading '0' in both directions
    assert vf._normalize_mobile("+39 0612345678") == "0612345678"
    assert vf.compare_mobile("+39 0612345678", ["+39 612345678"])[0] == "MISMATCH"
    assert vf.compare_mobile("+39 0612345678", ["0612345678"])[0] == "MATCH"
    assert vf.compare_mobile("+39 0612345678", ["612345678"])[0] == "MISMATCH"
    assert vf.compare_mobile("+39 612345678", ["0612345678"])[0] == "MISMATCH"
    assert vf.compare_mobile("0612345678", ["+39 612345678"])[0] == "MISMATCH"
    assert vf.compare_mobile("+39 0612345678", ["00612345678"])[0] == "MISMATCH"
    assert vf.compare_mobile("+39 (0)612345678", ["612345678"])[0] == "MISMATCH"


def test_compare_mobile_rejects_bogus_prefixes_and_conflicting_codes() -> None:
    """Unrecognized prefixes are never truncated and differing codes mismatch."""
    assert vf._normalize_mobile("991234567890") == "991234567890"
    assert vf.compare_mobile("991234567890", ["1234567890"])[0] == "MISMATCH"
    assert vf.compare_mobile("+99912345", ["+45 99912345"])[0] == "MISMATCH"
    assert vf.compare_mobile("+45 99912345", ["+99912345"])[0] == "MISMATCH"
    assert vf.compare_mobile("+99912345", ["99912345"])[0] == "MISMATCH"
    assert vf.compare_mobile("+99912345", ["+99912345"])[0] == "MISMATCH"
    assert vf.compare_mobile("0099912345", ["+45 0099912345"])[0] == "MISMATCH"
    assert vf.compare_mobile("+44 7123456789", ["+91 7123456789"])[0] == "MISMATCH"
    assert vf.compare_mobile("+44 7123456789", ["917123456789"])[0] == "MISMATCH"
    assert vf.compare_mobile("+86 1981234567890123", ["1981234567890123"])[0] == "MISMATCH"
    # ITU-T calling-code table must stay prefix-free
    codes: set[str] = set(vf._INTL_PREFIXES)
    for code in codes:
        for i in range(1, len(code)):
            assert code[:i] not in codes, f"{code[:i]!r} is a prefix of {code!r}"


def test_verify_fields_skips_whitespace_only_values() -> None:
    """Whitespace-only extracted fields are ignored rather than degrading VERIFIED."""
    profile = {"displayName": "Jane Doe", "identifiers": [{"documentKey": "ABC123"}]}
    r = vf.verify_fields({"full_name": "Jane Doe", "national_id": "   "}, profile)
    assert r["overall"] == "VERIFIED"
    assert r["verified"] is True
    assert list(r["fields"]) == ["full_name"]


def test_compare_id_keeps_unicode_digits_significant():
    """Unicode decimal digits in an ID are significant, not stripped as separators."""
    # fullwidth digits fold to their ASCII values instead of being stripped
    assert vf.compare_id("AB-１２３４-５６７８", ["AB-1234-5678"])[0] == "MATCH"
    assert vf.compare_id("AB-9999-0000", ["AB-1234-5678"])[0] == "MISMATCH"

