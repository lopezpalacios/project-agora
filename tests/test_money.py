from decimal import Decimal

import pytest

from agora.money import Currency, Money, format_minor, parse_minor_text, quantize_minor


def test_money_is_integer_minor_units():
    assert Money.parse("100000.00", "EUR") == Money(Currency.EUR, 10_000_000)
    assert Money.parse("0.01", "CHF").minor == 1
    assert format_minor(10_000_000, "EUR") == "EUR 100,000.00"


def test_sub_cent_precision_is_rejected():
    with pytest.raises(ValueError):
        Money.parse("1.001", "USD")


def test_floating_point_money_is_rejected():
    with pytest.raises(TypeError):
        Money.parse(1.25, "EUR")  # type: ignore[arg-type]


def test_fx_rounding_is_half_up_at_minor_unit():
    assert quantize_minor(Decimal("1.005"), "USD") == 101
    assert quantize_minor(Decimal("0.004"), "USD") == 0
    assert parse_minor_text("1234.5", "USD") == 123_450
