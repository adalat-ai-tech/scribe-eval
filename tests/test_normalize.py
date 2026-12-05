"""Tests for token normalisation helpers (date, currency, numeral)."""

import pytest

from scribe import (
    normalize_currency,
    normalize_date,
    normalize_digits,
    normalize_numeral,
    normalize_subsection,
    normalize_token,
)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("22.05.2023", "22-05-2023"),
        ("22/05/2023", "22-05-2023"),
        ("22-05-2023", "22-05-2023"),
    ],
)
def test_normalize_date_canonicalises_separators(raw, expected):
    assert normalize_date(raw) == expected


def test_normalize_date_passes_through_non_dates():
    assert normalize_date("hello") == "hello"


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("10,500", "10500"),
        ("1,000,000", "1000000"),
        ("10500", "10500"),
    ],
)
def test_normalize_currency_strips_commas(raw, expected):
    assert normalize_currency(raw) == expected


def test_normalize_currency_passes_through_plain_words():
    assert normalize_currency("rupees") == "rupees"


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("34 (2)", "34(2)"),
        ("5 (1)(a)", "5(1)(a)"),
        ("34(2)(a)(iii)", "34(2)(a)(iii)"),
        ("304A (1)", "304A(1)"),
        ("120-B", "120-B"),
    ],
)
def test_normalize_subsection_removes_spaces(raw, expected):
    assert normalize_subsection(raw) == expected
    assert normalize_numeral(raw) == expected


@pytest.mark.parametrize("raw", ["34  (2)", "34 ( 2 )", "34 (2 ) (a)"])
def test_normalize_subsection_leaves_bad_spacing(raw):
    assert normalize_subsection(raw) == raw


def test_normalize_numeral_handles_pure_digits():
    # The function may or may not transform plain integers, but it must
    # at least return them unchanged (idempotent on canonical form).
    assert normalize_numeral("42") == "42"


def test_normalize_token_dispatches_by_category():
    """normalize_token routes to the right normaliser based on category."""
    # The exact contract we exercise: token-level normalisation must, at
    # minimum, produce equal outputs for date/currency variants.
    assert normalize_token("22.05.2023", "NUMERAL") == normalize_token("22/05/2023", "NUMERAL")
    assert normalize_token("10,500", "NUMERAL") == normalize_token("10500", "NUMERAL")


def test_normalize_token_word_category_unchanged():
    """LEXICAL-tagged text is not touched by numeral normalisation rules."""
    assert normalize_token("hello", "LEXICAL") == "hello"


# One-two-three written in each script's own digits.
INDIC_123 = {
    "devanagari": "१२३",
    "bengali": "১২৩",
    "gurmukhi": "੧੨੩",
    "gujarati": "૧૨૩",
    "odia": "୧୨୩",
    "tamil": "௧௨௩",
    "telugu": "౧౨౩",
    "kannada": "೧೨೩",
    "malayalam": "൧൨൩",
}


@pytest.mark.parametrize("script", sorted(INDIC_123))
def test_normalize_digits_converts_every_indic_script(script):
    assert normalize_digits(INDIC_123[script]) == "123"


def test_normalize_digits_leaves_non_digits_alone():
    assert normalize_digits("धारा १२३(a), ₹ ൧,൫൦൦") == "धारा 123(a), ₹ 1,500"
    assert normalize_digits("hello 42") == "hello 42"


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("१५.०५.२०२३", "15-05-2023"),  # Devanagari date
        ("౧౦,౫౦౦", "10500"),  # Telugu currency with commas
        ("൩൪ (൨)", "34(2)"),  # Malayalam statute subsection
    ],
)
def test_normalize_numeral_applies_rules_after_digit_conversion(raw, expected):
    assert normalize_numeral(raw) == expected


@pytest.mark.parametrize("script", sorted(INDIC_123))
def test_indic_digits_match_ascii_digits_end_to_end(script):
    """A reference in native digits and a hypothesis in ASCII digits is a match."""
    from scribe.measure import text_error_rates

    rates = text_error_rates(f"धारा {INDIC_123[script]}", "धारा 123")
    assert rates["NUMERAL"]["substitutions"] == 0
    assert rates["NUMERAL"]["correct"] == 1
