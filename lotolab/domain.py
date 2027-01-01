import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Sao_Paulo")


def today():
    return datetime.now(TZ).date()


def numbers(value: str) -> tuple[int, ...]:
    parts = re.split(r"[\s,;]+", value.strip())
    if len(parts) != 15 or any(not p.isascii() or not p.isdigit() for p in parts):
        raise ValueError("Informe exatamente 15 dezenas, separadas por espaço ou vírgula.")
    result = tuple(sorted(map(int, parts)))
    if len(set(result)) != 15 or result[0] < 1 or result[-1] > 25:
        raise ValueError("As 15 dezenas devem ser distintas, entre 01 e 25.")
    return result


def canonical(value):
    return " ".join(f"{n:02}" for n in numbers(value))


def money(value: str, *, positive=False) -> int:
    # Sem separador de milhares, para evitar ambiguidades na entrada.
    try:
        if len(value) > 64:
            raise ValueError
        number = Decimal(value.strip().replace(",", "."))
        if not number.is_finite() or number < 0 or number > Decimal(1000000000):
            raise ValueError
        cents = number * 100
        if cents != cents.to_integral_value() or (positive and cents == 0):
            raise ValueError
        return int(cents)
    except (InvalidOperation, ValueError):
        raise ValueError("Informe um valor válido, com no máximo duas casas decimais.") from None


def iso_date(value):
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise ValueError("Informe uma data válida.") from None


def month_key(value):
    try:
        parsed = date.fromisoformat(value + "-01")
        if parsed.strftime("%Y-%m") != value:
            raise ValueError
        return value
    except ValueError:
        raise ValueError("Informe um mês no formato AAAA-MM.") from None


def reais(cents):
    if cents is None:
        return "Pendente"
    return "R$ " + f"{cents / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
