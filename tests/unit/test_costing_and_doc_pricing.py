from decimal import Decimal as D

import pytest

from apps.core.costing import cost4, weighted_average, weighted_average_after_removal
from apps.core.doc_pricing import LineData, price_document
from apps.core.exceptions import ValidationFailed


# ------------------------------------------------------------- costing
def test_weighted_average_basic():
    # 10 @ 100 + 10 @ 120 -> 110
    assert weighted_average(D("10"), D("100"), D("10"), D("120")) == D("110.0000")


def test_weighted_average_resets_when_no_positive_stock():
    assert weighted_average(D("0"), D("999"), D("5"), D("40")) == D("40.0000")
    assert weighted_average(D("-3"), D("50"), D("5"), D("40")) == D("40.0000")


def test_weighted_average_ignores_non_receipts():
    assert weighted_average(D("10"), D("100"), D("0"), D("1")) == D("100.0000")


def test_weighted_average_precision_is_four_places():
    result = weighted_average(D("3"), D("10"), D("4"), D("11"))
    assert result == cost4(D("10.5714285714"))
    assert result == D("10.5714")


def test_average_after_removal_reverses_a_receipt():
    avg = weighted_average(D("10"), D("100"), D("10"), D("120"))  # 110
    back = weighted_average_after_removal(D("20"), avg, D("10"), D("120"))
    assert back == D("100.0000")


def test_average_after_removal_keeps_cost_when_stock_runs_out():
    assert weighted_average_after_removal(D("5"), D("42"), D("5"), D("42")) == D("42.0000")
    assert weighted_average_after_removal(D("5"), D("42"), D("9"), D("42")) == D("42.0000")


def test_average_never_goes_negative():
    assert weighted_average_after_removal(D("10"), D("5"), D("2"), D("1000")) == D("0.0000")


# ------------------------------------------------------------- doc pricing
def ld(**kw):
    base = dict(item_id=None, description="Thing", quantity=D("1"), rate=D("100"))
    base.update(kw)
    return LineData(**base)


def test_price_document_intra_state_rows_and_header():
    rows, header = price_document(
        [ld(quantity=D("2"), rate=D("500"), tax_rate=D("18"))],
        business_state="27", place_of_supply="27", tax_inclusive=False,
    )
    assert rows[0]["taxable_value"] == D("1000.00")
    assert rows[0]["cgst"] == D("90.00") and rows[0]["sgst"] == D("90.00") and rows[0]["igst"] == 0
    assert header["grand_total"] == D("1180")
    assert header["round_off"] == D("0.00")


def test_price_document_inter_state_uses_igst():
    _, header = price_document(
        [ld(rate=D("1000"), tax_rate=D("12"))], business_state="27", place_of_supply="29", tax_inclusive=False
    )
    assert header["igst"] == D("120.00") and header["cgst"] == 0 and header["sgst"] == 0


def test_price_document_stores_flat_discount_separately_from_percent():
    rows, header = price_document(
        [ld(rate=D("200"), discount_percent=D("10"), discount_amount=D("5"), tax_rate=D("5"))],
        business_state="27", place_of_supply="27", tax_inclusive=False,
    )
    assert rows[0]["discount_percent"] == D("10")
    assert rows[0]["discount_amount"] == D("5.00")  # flat part only; the 10% is derived from the rate
    assert header["total_discount"] == D("25.00")


def test_stored_rows_reprice_to_the_same_totals():
    """Finalize re-prices stored rows; the result must equal what was saved."""
    original = [
        ld(quantity=D("3"), rate=D("33.33"), discount_percent=D("7.5"), discount_amount=D("1.10"), tax_rate=D("18")),
        ld(quantity=D("1.5"), rate=D("999.99"), tax_rate=D("5"), cess_rate=D("1")),
    ]
    rows, header = price_document(original, business_state="27", place_of_supply="29", tax_inclusive=True,
                                  additional_charges=D("12.34"))
    restored = [
        ld(
            quantity=r["quantity"], rate=r["rate"], discount_percent=r["discount_percent"],
            discount_amount=r["discount_amount"], tax_rate=r["tax_rate"], cess_rate=r["cess_rate"],
        )
        for r in rows
    ]
    _, again = price_document(restored, business_state="27", place_of_supply="29", tax_inclusive=True,
                              additional_charges=D("12.34"))
    assert again == header


def test_discount_cap_is_stable_on_reprice():
    rows, header = price_document(
        [ld(rate=D("100"), discount_amount=D("500"))], business_state="27", place_of_supply="27", tax_inclusive=False
    )
    assert rows[0]["discount_amount"] == D("100.00")
    assert header["grand_total"] == 0


def test_round_off_disabled():
    _, header = price_document(
        [ld(rate=D("10.33"))], business_state="27", place_of_supply="27", tax_inclusive=False, round_total=False
    )
    assert header["grand_total"] == D("10.33") and header["round_off"] == 0


@pytest.mark.parametrize(
    "bad",
    [dict(quantity=D("0")), dict(quantity=D("-1")), dict(rate=D("-1")), dict(discount_percent=D("101"))],
)
def test_price_document_rejects_bad_lines(bad):
    with pytest.raises(ValidationFailed):
        price_document([ld(**bad)], business_state="27", place_of_supply="27", tax_inclusive=False)


def test_price_document_rejects_empty():
    with pytest.raises(ValidationFailed):
        price_document([], business_state="27", place_of_supply="27", tax_inclusive=False)


def test_sample_data_gstins_are_valid():
    from apps.core.gst import gstin_checksum, validate_gstin

    base = "27AABCS1234C1Z"
    assert validate_gstin(base + gstin_checksum(base))
