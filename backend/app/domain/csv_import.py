"""Pure CSV parsing and de-duplication for bank statement imports (Milestone 6).

No I/O, no clock, no floats: ``csv``, ``Decimal``, ``hashlib`` and ``datetime``
only. The service layer reads the request body, loads the caller's categories
and existing transactions, and stores what this module returns.

File limits (checked before any row is parsed; nothing is stored on failure):

* at most ``MAX_FILE_BYTES`` (2 MiB) -> ``CSV_FILE_TOO_LARGE``;
* UTF-8 (one leading UTF-8 BOM is removed) -> else ``CSV_INVALID_ENCODING``;
* comma-separated, parseable by :mod:`csv` -> else ``CSV_MALFORMED``;
* a recognised header -> else ``CSV_HEADER_NOT_RECOGNIZED``;
* 1 to ``MAX_DATA_ROWS`` (2,000) data rows -> else ``CSV_NO_DATA_ROWS`` /
  ``CSV_TOO_MANY_ROWS``.

Blank lines are ignored. The first non-blank line is the header; data rows are
numbered from 1 in file order. Header cells are matched case-insensitively,
with ``_``/``-`` read as spaces (``txn_date`` = ``Txn Date``):

==========  =====================================================================
Date        ``txn date``, ``transaction date``, ``date``, ``value date``
            (first present wins); ``YYYY-MM-DD``, ``DD/MM/YYYY``, ``DD-MM-YYYY``
Title       ``merchant or title``, ``title``, ``merchant``, ``description``,
            ``narration``, ``particulars`` (first present wins)
Amount      either ``amount`` (signed) with an optional ``type``/``direction``,
            or ``debit``/``withdrawal`` and/or ``credit``/``deposit`` (not both
            styles in one file)
Category    optional ``category``: matched case-insensitively to the caller's
            active categories of the kind the type needs; no match -> ``None``
==========  =====================================================================

Each data row becomes ``VALID`` or ``ERROR`` (first problem only, in the order
date, title, amount/type). :func:`mark_duplicates` then turns ``VALID`` rows
whose fingerprint matches an existing non-voided transaction into
``DUPLICATE``.

Row fingerprint (SHA-256 hex) of a parsed row::

    account_id | txn_date | amount (2 dp) | direction | normalised title | k

where ``k`` counts earlier parsed rows of the same file with the same first
five values (0 for the first). Two identical legitimate rows in one file
therefore differ (``k`` = 0 and 1). Existing transactions on the account get
the same fingerprint, with ``k`` counted in their ``(created_at, id)`` order,
so re-uploading an imported file marks every row ``DUPLICATE``, while a file
with one more same-day twin than the account holds keeps that extra row
``VALID``. An ``ERROR`` row's fingerprint covers ``ERROR``, the account, its
row number and its raw cells.
"""

from __future__ import annotations

import codecs
import csv
import hashlib
import io
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from typing import Final, NamedTuple
from uuid import UUID

MAX_FILE_BYTES: Final = 2 * 1024 * 1024
MAX_DATA_ROWS: Final = 2_000
MAX_TITLE_LENGTH: Final = 160
MAX_MESSAGE_LENGTH: Final = 280
MAX_ECHO_LENGTH: Final = 40
MAX_INTEGER_DIGITS: Final = 12  # NUMERIC(14,2): at most 999999999999.99
EARLIEST_DATE: Final = date(2000, 1, 1)
LATEST_DATE: Final = date(2999, 12, 31)

CSV_FILE_TOO_LARGE: Final = "CSV_FILE_TOO_LARGE"
CSV_TOO_MANY_ROWS: Final = "CSV_TOO_MANY_ROWS"
CSV_INVALID_ENCODING: Final = "CSV_INVALID_ENCODING"
CSV_MALFORMED: Final = "CSV_MALFORMED"
CSV_HEADER_NOT_RECOGNIZED: Final = "CSV_HEADER_NOT_RECOGNIZED"
CSV_NO_DATA_ROWS: Final = "CSV_NO_DATA_ROWS"

VALID: Final = "VALID"
DUPLICATE: Final = "DUPLICATE"
ERROR: Final = "ERROR"

DIRECTION_BY_TYPE: Final = {"EXPENSE": "DEBIT", "INCOME": "CREDIT", "REFUND": "CREDIT"}
CATEGORY_KIND_BY_TYPE: Final = {"EXPENSE": "EXPENSE", "REFUND": "EXPENSE", "INCOME": "INCOME"}
TYPE_ALIASES: Final = {
    "expense": "EXPENSE",
    "debit": "EXPENSE",
    "dr": "EXPENSE",
    "income": "INCOME",
    "credit": "INCOME",
    "cr": "INCOME",
    "refund": "REFUND",
}

DATE_HEADERS: Final = ("txn date", "transaction date", "date", "value date")
TITLE_HEADERS: Final = (
    "merchant or title",
    "title",
    "merchant",
    "description",
    "narration",
    "particulars",
)
AMOUNT_HEADERS: Final = ("amount",)
TYPE_HEADERS: Final = ("type", "direction")
DEBIT_HEADERS: Final = ("debit", "withdrawal")
CREDIT_HEADERS: Final = ("credit", "deposit")
CATEGORY_HEADERS: Final = ("category",)

DUPLICATE_MESSAGE: Final = "Matches an existing transaction on this account."

_SEPARATOR: Final = "\x1f"  # ASCII unit separator: never part of a field value
_HEADER_SPACES = re.compile(r"[\s_\-]+")
# re.ASCII: \d is 0-9 only (never other Unicode digits).
_ISO_DATE = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})", re.ASCII)
_DMY_DATE = re.compile(r"(\d{1,2})([/-])(\d{1,2})\2(\d{4})", re.ASCII)
# Plain digits, Western grouping (1,234,567) or Indian grouping (12,34,567).
_GROUPED_NUMBER = re.compile(
    r"(?:\d+|\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})*,\d{3})(?:\.(?P<fraction>\d+))?",
    re.ASCII,
)
_CURRENCY_PREFIX = re.compile(r"^(?:₹|inr|rs\.?)\s*", re.IGNORECASE)
_CURRENCY_SUFFIX = re.compile(r"\s*(?:₹|inr|rs\.?)$", re.IGNORECASE)


class CsvRejectedError(Exception):
    """The whole file is refused; nothing about it is stored."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class ColumnMap:
    """Zero-based column positions of the recognised header cells."""

    date: int
    title: int
    amount: int | None = None
    txn_type: int | None = None
    debit: int | None = None
    credit: int | None = None
    category: int | None = None


@dataclass(frozen=True, slots=True)
class ParsedRow:
    row_number: int
    status: str  # VALID, DUPLICATE or ERROR
    row_fingerprint: str
    txn_date: date | None = None
    txn_type: str | None = None
    amount_inr: Decimal | None = None
    merchant_or_title: str | None = None
    category_id: UUID | None = None
    error_message: str | None = None


@dataclass(frozen=True, slots=True)
class ParsedFile:
    file_sha256: str
    columns: ColumnMap
    rows: tuple[ParsedRow, ...]


@dataclass(frozen=True, slots=True)
class ExistingTransaction:
    """A non-voided transaction already on the account (in ``created_at, id`` order)."""

    txn_date: date
    amount_inr: Decimal
    direction: str
    merchant_or_title: str


class RowKey(NamedTuple):
    """What makes two rows "the same transaction" (before the occurrence index)."""

    txn_date: date
    amount_inr: Decimal
    direction: str
    title: str  # normalize_title(...)


class _RowError(ValueError):
    pass


# --- small parsers ---------------------------------------------------------------------------


def normalize_header(cell: str) -> str:
    return _HEADER_SPACES.sub(" ", cell.casefold()).strip()


def normalize_title(title: str) -> str:
    """Case-folded, whitespace-collapsed title used in fingerprints."""
    return " ".join(title.casefold().split())


def normalize_category(name: str) -> str:
    return " ".join(name.casefold().split())


def _echo(raw: str) -> str:
    text = raw.strip()
    return text if len(text) <= MAX_ECHO_LENGTH else text[: MAX_ECHO_LENGTH - 1] + "…"


def parse_date(raw: str) -> date:
    text = raw.strip()
    if not text:
        raise _RowError("Date is missing.")
    year = month = day = 0
    if (iso := _ISO_DATE.fullmatch(text)) is not None:
        year, month, day = int(iso[1]), int(iso[2]), int(iso[3])
    elif (dmy := _DMY_DATE.fullmatch(text)) is not None:
        day, month, year = int(dmy[1]), int(dmy[3]), int(dmy[4])
    else:
        raise _RowError(f"Date '{_echo(text)}' is not YYYY-MM-DD, DD/MM/YYYY or DD-MM-YYYY.")
    try:
        parsed = date(year, month, day)
    except ValueError:
        raise _RowError(f"Date '{_echo(text)}' is not a real calendar date.") from None
    if not EARLIEST_DATE <= parsed <= LATEST_DATE:
        raise _RowError("Date must be between 2000-01-01 and 2999-12-31.")
    return parsed


def parse_amount(raw: str) -> Decimal:
    """A signed INR amount: ``₹``/``INR``/``Rs`` markers, grouping commas, ``-x`` or ``(x)``."""
    text = raw.strip()
    if not text:
        raise _RowError("Amount is missing.")
    invalid = _RowError(f"Amount '{_echo(raw)}' is not a valid INR amount.")
    parenthesised = text.startswith("(") and text.endswith(")")
    if parenthesised:
        text = text[1:-1].strip()
    negative = parenthesised
    text = _CURRENCY_PREFIX.sub("", text)  # "₹-1,250" -> "-1,250"
    if text[:1] in {"+", "-"}:
        if parenthesised:
            raise invalid
        negative = text[0] == "-"
        text = _CURRENCY_PREFIX.sub("", text[1:].lstrip())  # "-₹1,250" -> "1,250"
    text = _CURRENCY_SUFFIX.sub("", text)
    number = _GROUPED_NUMBER.fullmatch(text)
    if number is None:
        raise invalid
    fraction = number["fraction"]
    if fraction is not None and len(fraction) > 2:
        raise _RowError(f"Amount '{_echo(raw)}' has more than 2 decimal places.")
    digits = text.replace(",", "")
    # Bound the size before Decimal arithmetic (a huge digit string would overflow quantize).
    if len(digits.split(".")[0].lstrip("0")) > MAX_INTEGER_DIGITS:
        raise _RowError("Amount is larger than 999999999999.99.")
    value = Decimal(digits).quantize(Decimal("0.01"))
    return -value if negative else value


def _optional_amount(raw: str, column: str) -> Decimal | None:
    """A debit/credit cell: blank or zero means "not populated"; negatives are refused."""
    if not raw.strip():
        return None
    value = parse_amount(raw)
    if value < 0:
        raise _RowError(f"The {column} amount must not be negative.")
    return value if value > 0 else None


def _parse_type(raw: str) -> str | None:
    text = raw.strip()
    if not text:
        return None
    txn_type = TYPE_ALIASES.get(text.casefold())
    if txn_type is None:
        raise _RowError(f"Type '{_echo(text)}' is not EXPENSE/DEBIT, INCOME/CREDIT or REFUND.")
    return txn_type


def _clean_title(raw: str) -> str:
    title = " ".join(raw.split())
    if not title:
        raise _RowError("Title is missing.")
    return title[:MAX_TITLE_LENGTH]


# --- fingerprints ----------------------------------------------------------------------------


def _sha256(parts: Sequence[str]) -> str:
    return hashlib.sha256(_SEPARATOR.join(parts).encode("utf-8")).hexdigest()


def row_key(txn_date: date, amount_inr: Decimal, direction: str, title: str) -> RowKey:
    return RowKey(txn_date, amount_inr.quantize(Decimal("0.01")), direction, normalize_title(title))


def fingerprint(account_id: UUID, key: RowKey, occurrence_index: int) -> str:
    return _sha256(
        (
            str(account_id),
            key.txn_date.isoformat(),
            f"{key.amount_inr:.2f}",
            key.direction,
            key.title,
            str(occurrence_index),
        )
    )


def _error_fingerprint(account_id: UUID, row_number: int, cells: Sequence[str]) -> str:
    return _sha256((ERROR, str(account_id), str(row_number), *cells))


def existing_fingerprints(
    account_id: UUID, transactions: Iterable[ExistingTransaction]
) -> frozenset[str]:
    """Fingerprints of existing transactions, ``k`` counted in the given order."""
    seen: Counter[RowKey] = Counter()
    result: set[str] = set()
    for txn in transactions:
        key = row_key(txn.txn_date, txn.amount_inr, txn.direction, txn.merchant_or_title)
        result.add(fingerprint(account_id, key, seen[key]))
        seen[key] += 1
    return frozenset(result)


def mark_duplicates(rows: Iterable[ParsedRow], existing: frozenset[str]) -> tuple[ParsedRow, ...]:
    """``VALID`` rows whose fingerprint is already on the account become ``DUPLICATE``."""
    return tuple(
        replace(row, status=DUPLICATE, error_message=DUPLICATE_MESSAGE)
        if row.status == VALID and row.row_fingerprint in existing
        else row
        for row in rows
    )


# --- header and file -------------------------------------------------------------------------


def _first(positions: Mapping[str, int], aliases: Sequence[str]) -> int | None:
    for alias in aliases:
        if alias in positions:
            return positions[alias]
    return None


def detect_columns(header: Sequence[str]) -> ColumnMap:
    positions: dict[str, int] = {}
    for index, cell in enumerate(header):
        positions.setdefault(normalize_header(cell), index)
    date_column = _first(positions, DATE_HEADERS)
    title_column = _first(positions, TITLE_HEADERS)
    amount = _first(positions, AMOUNT_HEADERS)
    debit = _first(positions, DEBIT_HEADERS)
    credit = _first(positions, CREDIT_HEADERS)
    split = debit is not None or credit is not None
    if date_column is None or title_column is None or (amount is None and not split):
        missing = [
            name
            for name, absent in (
                ("date", date_column is None),
                ("title", title_column is None),
                ("amount (or debit/credit)", amount is None and not split),
            )
            if absent
        ]
        raise CsvRejectedError(
            CSV_HEADER_NOT_RECOGNIZED, "The header has no " + ", no ".join(missing) + " column."
        )
    if amount is not None and split:
        raise CsvRejectedError(
            CSV_HEADER_NOT_RECOGNIZED,
            "The header has both an amount column and debit/credit columns; keep one style.",
        )
    return ColumnMap(
        date=date_column,
        title=title_column,
        amount=amount,
        txn_type=_first(positions, TYPE_HEADERS),
        debit=debit,
        credit=credit,
        category=_first(positions, CATEGORY_HEADERS),
    )


def _decode(payload: bytes) -> str:
    if len(payload) > MAX_FILE_BYTES:
        raise CsvRejectedError(CSV_FILE_TOO_LARGE, "The file is larger than 2 MB.")
    if payload.startswith(codecs.BOM_UTF8):
        payload = payload[len(codecs.BOM_UTF8) :]
    try:
        return payload.decode("utf-8")
    except UnicodeDecodeError:
        raise CsvRejectedError(CSV_INVALID_ENCODING, "The file is not valid UTF-8 text.") from None


def _records(text: str) -> tuple[list[str], list[list[str]]]:
    """Header and data rows (blank lines dropped), refusing more than MAX_DATA_ROWS."""
    header: list[str] | None = None
    data: list[list[str]] = []
    try:
        for record in csv.reader(io.StringIO(text, newline=""), strict=True):
            if not any(cell.strip() for cell in record):
                continue
            if header is None:
                header = record
                continue
            if len(data) == MAX_DATA_ROWS:
                raise CsvRejectedError(
                    CSV_TOO_MANY_ROWS, f"The file has more than {MAX_DATA_ROWS:,} data rows."
                )
            data.append(record)
    except csv.Error as exc:
        raise CsvRejectedError(CSV_MALFORMED, f"The file is not valid CSV ({exc}).") from None
    if header is None or not data:
        raise CsvRejectedError(CSV_NO_DATA_ROWS, "The file has no data rows below its header.")
    return header, data


def _cell(record: Sequence[str], index: int | None) -> str:
    if index is None or index >= len(record):
        return ""
    return record[index]


def _amount_and_type(record: Sequence[str], columns: ColumnMap) -> tuple[Decimal, str]:
    stated = _parse_type(_cell(record, columns.txn_type))
    if columns.amount is not None:
        signed = parse_amount(_cell(record, columns.amount))
        if signed == 0:
            raise _RowError("Amount must not be zero.")
        if stated is None:
            return abs(signed), "EXPENSE" if signed < 0 else "INCOME"
        if signed < 0 and stated != "EXPENSE":
            raise _RowError(f"A negative amount cannot be {stated}.")
        return abs(signed), stated
    debit = _optional_amount(_cell(record, columns.debit), "debit")
    credit = _optional_amount(_cell(record, columns.credit), "credit")
    if debit is not None and credit is not None:
        raise _RowError("Both debit and credit have an amount; a row needs exactly one.")
    if debit is not None:
        if stated not in {None, "EXPENSE"}:
            raise _RowError(f"A debit cannot be {stated}.")
        return debit, "EXPENSE"
    if credit is not None:
        if stated == "EXPENSE":
            raise _RowError("A credit cannot be EXPENSE.")
        return credit, stated or "INCOME"
    raise _RowError("Neither debit nor credit has a non-zero amount.")


def _parse_record(
    record: Sequence[str],
    header_width: int,
    columns: ColumnMap,
    categories: Mapping[tuple[str, str], UUID],
) -> tuple[date, str, Decimal, str, UUID | None]:
    extra = [cell for cell in record[header_width:] if cell.strip()]
    if extra:
        raise _RowError(
            f"The row has {len(record)} values but the header has {header_width} columns."
        )
    txn_date = parse_date(_cell(record, columns.date))
    title = _clean_title(_cell(record, columns.title))
    amount, txn_type = _amount_and_type(record, columns)
    category_name = normalize_category(_cell(record, columns.category))
    category_id = (
        categories.get((CATEGORY_KIND_BY_TYPE[txn_type], category_name)) if category_name else None
    )
    return txn_date, txn_type, amount, title, category_id


def parse_csv(
    payload: bytes,
    *,
    account_id: UUID,
    categories: Mapping[tuple[str, str], UUID],
) -> ParsedFile:
    """Parse one uploaded file into ``VALID``/``ERROR`` rows (no duplicate check yet).

    ``categories`` maps ``(kind, normalize_category(name))`` to the id of the
    caller's active category of that kind.
    """
    text = _decode(payload)
    header, records = _records(text)
    columns = detect_columns(header)
    seen: Counter[RowKey] = Counter()
    rows: list[ParsedRow] = []
    for row_number, record in enumerate(records, start=1):
        try:
            txn_date, txn_type, amount, title, category_id = _parse_record(
                record, len(header), columns, categories
            )
        except _RowError as exc:
            rows.append(
                ParsedRow(
                    row_number=row_number,
                    status=ERROR,
                    row_fingerprint=_error_fingerprint(account_id, row_number, record),
                    error_message=str(exc)[:MAX_MESSAGE_LENGTH],
                )
            )
            continue
        key = row_key(txn_date, amount, DIRECTION_BY_TYPE[txn_type], title)
        rows.append(
            ParsedRow(
                row_number=row_number,
                status=VALID,
                row_fingerprint=fingerprint(account_id, key, seen[key]),
                txn_date=txn_date,
                txn_type=txn_type,
                amount_inr=amount,
                merchant_or_title=title,
                category_id=category_id,
            )
        )
        seen[key] += 1
    return ParsedFile(
        file_sha256=hashlib.sha256(payload).hexdigest(), columns=columns, rows=tuple(rows)
    )
