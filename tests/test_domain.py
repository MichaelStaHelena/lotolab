import pytest

from lotolab.domain import canonical, money, numbers

VALID = " ".join(map(str, range(1, 16)))


def test_combinations_are_validated_and_canonical():
    assert canonical(",".join(map(str, range(15, 0, -1)))).startswith("01 02 03")
    assert len(numbers(VALID)) == 15
    for invalid in ["1 2", VALID + " 16", VALID.replace("15", "1"), VALID.replace("15", "26")]:
        with pytest.raises(ValueError):
            numbers(invalid)


def test_money_uses_exact_cents():
    assert money("3,50") == 350
    assert money("0") == 0
    for invalid in ["NaN", "Infinity", "-1", "3.501", "1.000,00", "", "1e100000"]:
        with pytest.raises(ValueError):
            money(invalid)
