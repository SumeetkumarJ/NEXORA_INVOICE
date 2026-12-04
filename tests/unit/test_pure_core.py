from datetime import date
from decimal import Decimal as D

import pytest

from apps.core.gst import gstin_checksum, is_intra_state, state_from_gstin, validate_gstin
from apps.core.money import amount_in_words, int_to_words, money, qty, round_to_unit, to_decimal
from apps.core.numbering import financial_year_label, financial_year_start, format_document_number
from apps.core.pricing import LineInput, compute_document, compute_line


# ---------------------------------------------------------------- money
def test_float_rejected():
    with pytest.raises(TypeError):
        to_decimal(1.1)


def test_to_decimal_handles_none_blank_and_commas():
    assert to_decimal(None) == 0
    assert to_decimal("") == 0
    assert to_decimal("1,234.50") == D("1234.50")
    with pytest.raises(ValueError):
        to_decimal("abc")


def test_money_rounds_half_up_at_boundary():
    assert money("1.005") == D("1.01")
    assert money("1.004") == D("1.00")
    assert money("-1.005") == D("-1.01")
    assert qty("1.0005") == D("1.001")
    assert round_to_unit("10.50") == D("11")
    assert round_to_unit("10.49") == D("10")


@pytest.mark.parametrize(
    "n,expected",
    [
        (0, "Zero"),
        (7, "Seven"),
        (19, "Nineteen"),
        (21, "Twenty One"),
        (100, "One Hundred"),
        (1234, "One Thousand Two Hundred Thirty Four"),
        (100000, "One Lakh"),
        (12345678, "One Crore Twenty Three Lakh Forty Five Thousand Six Hundred Seventy Eight"),
    ],
)
def test_int_to_words_indian(n, expected):
    assert int_to_words(n) == expected


def test_int_to_words_international():
    assert int_to_words(1_000_000, "international") == "One Million"
    assert int_to_words(2_500_000_000, "international") == "Two Billion Five Hundred Million"
    with pytest.raises(ValueError):
        int_to_words(1, "martian")
    with pytest.raises(ValueError):
        int_to_words(-1)


def test_amount_in_words():
    assert amount_in_words("1234.50") == (
        "One Thousand Two Hundred Thirty Four Rupees and Fifty Paise Only"
    )
    assert amount_in_words("0") == "Zero Rupees Only"
    assert amount_in_words("-5") == "Minus Five Rupees Only"


# ---------------------------------------------------------------- GST
def test_gstin_checksum_known_valid():
    # Widely published sample GSTIN used in GST documentation.
    assert gstin_checksum("27AAPFU0939F1Z") == "V"
    assert validate_gstin("27AAPFU0939F1ZV")


def test_gstin_rejects_bad_values():
    assert not validate_gstin("")
    assert not validate_gstin("27AAPFU0939F1ZX")  # bad checksum
    assert not validate_gstin("00AAPFU0939F1ZV")  # bad state code
    assert not validate_gstin("short")


def test_state_and_place_of_supply():
    assert state_from_gstin("27AAPFU0939F1ZV") == "27"
    assert state_from_gstin("zz") == ""
    assert is_intra_state("27", "27")
    assert not is_intra_state("27", "29")
    assert is_intra_state("", "29")  # unknown defaults to intra-state


# ---------------------------------------------------------------- numbering
def test_financial_year():
    assert financial_year_start(date(2026, 3, 31)) == 2025
    assert financial_year_start(date(2026, 4, 1)) == 2026
    assert financial_year_label(date(2026, 5, 1)) == "2026-27"
    assert financial_year_label(date(2026, 5, 1), start_month=1) == "2026"
    with pytest.raises(ValueError):
        financial_year_start(date(2026, 1, 1), 13)


def test_format_document_number():
    assert format_document_number("{prefix}-{fy}-{seq:04d}", "INV", "2026", 1) == "INV-2026-0001"
    assert format_document_number("", "INV", "2026-27", 12) == "INV-2026-27-0012"
    with pytest.raises(ValueError):
        format_document_number("", "INV", "2026", 0)


# ---------------------------------------------------------------- pricing
def line(**kw):
    base = dict(quantity=D("1"), rate=D("100"))
    base.update(kw)
    return LineInput(**base)


def test_intra_state_exclusive_gst():
    r = compute_line(line(quantity=D("2"), rate=D("500"), tax_rate=D("18")), intra_state=True)
    assert r.gross == D("1000.00")
    assert r.taxable_value == D("1000.00")
    assert r.cgst == D("90.00") and r.sgst == D("90.00") and r.igst == 0
    assert r.line_total == D("1180.00")


def test_inter_state_uses_igst():
    r = compute_line(line(rate=D("1000"), tax_rate=D("12")), intra_state=False)
    assert r.igst == D("120.00") and r.cgst == 0 and r.sgst == 0
    assert r.line_total == D("1120.00")


def test_percent_and_flat_discount_combine():
    r = compute_line(
        line(rate=D("200"), discount_percent=D("10"), discount_amount=D("5"), tax_rate=D("5")),
        intra_state=True,
    )
    assert r.discount == D("25.00")
    assert r.taxable_value == D("175.00")
    assert r.tax_total == D("8.75")


def test_hundred_percent_discount_and_discount_cap():
    r = compute_line(line(discount_percent=D("100"), tax_rate=D("18")), intra_state=True)
    assert r.taxable_value == 0 and r.tax_total == 0 and r.line_total == 0
    r = compute_line(line(discount_amount=D("999")), intra_state=True)
    assert r.discount == D("100.00") and r.line_total == 0


def test_zero_tax():
    r = compute_line(line(rate=D("99.99")), intra_state=True)
    assert r.tax_total == 0 and r.line_total == D("99.99")


def test_tax_inclusive_back_calculation():
    r = compute_line(line(rate=D("118"), tax_rate=D("18"), tax_inclusive=True), intra_state=True)
    assert r.taxable_value == D("100.00")
    assert r.tax_total == D("18.00")
    assert r.cgst + r.sgst == D("18.00")
    assert r.line_total == D("118.00")


def test_tax_inclusive_always_sums_to_net():
    for rate in ("99.99", "1.01", "333.33", "7"):
        r = compute_line(line(rate=D(rate), tax_rate=D("18"), tax_inclusive=True), intra_state=True)
        assert r.taxable_value + r.tax_total == r.line_total == money(rate)


def test_odd_gst_split_keeps_total():
    # 0.25% on 1.00 -> 0.0025 -> 0.00, but ensure cgst+sgst == gst on odd cents
    r = compute_line(line(rate=D("1.01"), tax_rate=D("5")), intra_state=True)
    assert r.cgst + r.sgst + r.igst == money(D("1.01") * D("5") / 100)


def test_cess_added():
    r = compute_line(line(rate=D("1000"), tax_rate=D("28"), cess_rate=D("12")), intra_state=True)
    assert r.cess == D("120.00")
    assert r.tax_total == D("400.00")


@pytest.mark.parametrize(
    "bad",
    [
        dict(quantity=D("-1")),
        dict(rate=D("-1")),
        dict(discount_percent=D("101")),
        dict(tax_rate=D("-5")),
    ],
)
def test_invalid_line_rejected(bad):
    with pytest.raises(ValueError):
        compute_line(line(**bad), intra_state=True)


def test_document_totals_roundoff_and_breakup():
    t = compute_document(
        [
            line(rate=D("100.10"), tax_rate=D("18")),
            line(rate=D("50.05"), tax_rate=D("5")),
            line(rate=D("10"), tax_rate=D("18")),
        ],
        intra_state=True,
        additional_charges=D("10"),
    )
    assert t.subtotal == D("160.15")
    assert set(t.tax_breakup) == {D("18"), D("5")}
    assert t.tax_breakup[D("18")]["taxable"] == D("110.10")
    assert t.total_tax == t.cgst + t.sgst + t.igst + t.cess
    assert t.grand_total == t.grand_total.to_integral_value()
    assert t.grand_total - t.total_before_round == t.round_off
    assert abs(t.round_off) < D("0.5") + D("0.0001")


def test_document_without_rounding():
    t = compute_document([line(rate=D("10.33"))], intra_state=True, round_total=False)
    assert t.grand_total == D("10.33") and t.round_off == 0


def test_empty_document():
    t = compute_document([], intra_state=True)
    assert t.grand_total == 0 and t.round_off == 0
