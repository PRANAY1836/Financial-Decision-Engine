"""Pure CSV parser and de-duplicator (Milestone 6): no database, no clock, no floats."""

from __future__ import annotations

import hashlib
import re
import uuid
from datetime import date
from decimal import Decimal

import pytest

from app.domain import csv_import
from app.domain.csv_import import (
    CSV_FILE_TOO_LARGE,
    CSV_HEADER_NOT_RECOGNIZED,
    CSV_INVALID_ENCODING,
    CSV_MALFORMED,
    CSV_NO_DATA_ROWS,
    CSV_TOO_MANY_ROWS,
    DUPLICATE,
    DUPLICATE_MESSAGE,
    ERROR,
    MAX_DATA_ROWS,
    MAX_FILE_BYTES,
    VALID,
    ColumnMap,
    CsvRejectedError,
    ExistingTransaction,
    ParsedFile,
    detect_columns,
    existing_fingerprints,
    fingerprint,
    mark_duplicates,
    parse_amount,
    parse_csv,
    parse_date,
    row_key,
)

ACCOUNT = uuid.UUID("11111111-1111-1111-1111-111111111111")
OTHER_ACCOUNT = uuid.UUID("22222222-2222-2222-2222-222222222222")
FOOD = uuid.UUID("33333333-3333-3333-3333-333333333333")
SALARY = uuid.UUID("44444444-4444-4444-4444-444444444444")
CATEGORIES = {("EXPENSE", "food & dining"): FOOD, ("INCOME", "salary"): SALARY}


def parse(text: str, *, account: uuid.UUID = ACCOUNT) -> ParsedFile:
    return parse_csv(text.encode("utf-8"), account_id=account, categories=CATEGORIES)


def rejected(payload: bytes) -> CsvRejectedError:
    with pytest.raises(CsvRejectedError) as exc:
        parse_csv(payload, account_id=ACCOUNT, categories=CATEGORIES)
    return exc.value


# --- amounts ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1,25,000.50", "125000.50"),  # Indian grouping
        ("12,34,567", "1234567.00"),
        ("1,234,567.5", "1234567.50"),  # Western grouping
        ("12,500", "12500.00"),
        ("₹1,250.00", "1250.00"),
        ("₹ 1,250", "1250.00"),
        ("INR 500", "500.00"),
        ("inr500.5", "500.50"),
        ("Rs. 99", "99.00"),
        ("Rs 99", "99.00"),
        ("1250 INR", "1250.00"),
        ("  42  ", "42.00"),
        ("-1,250.00", "-1250.00"),
        ("-₹1,250.00", "-1250.00"),
        ("₹-1,250.00", "-1250.00"),
        ("(1,250.00)", "-1250.00"),
        ("+7", "7.00"),
        ("0", "0.00"),
        ("999999999999.99", "999999999999.99"),
    ],
)
def test_amounts_parse_exactly(raw: str, expected: str) -> None:
    value = parse_amount(raw)
    assert isinstance(value, Decimal)
    assert value == Decimal(expected)
    assert str(value) == expected


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("", "Amount is missing."),
        ("   ", "Amount is missing."),
        ("1,2,3", "is not a valid INR amount"),
        ("12,50", "is not a valid INR amount"),
        ("1,23,4567", "is not a valid INR amount"),
        (".50", "is not a valid INR amount"),
        ("12.345", "more than 2 decimal places"),
        ("1e3", "is not a valid INR amount"),
        ("NaN", "is not a valid INR amount"),
        ("१२", "is not a valid INR amount"),  # non-ASCII digits are refused
        ("\uff11\uff12", "is not a valid INR amount"),  # fullwidth
        ("(-5)", "is not a valid INR amount"),
        ("--5", "is not a valid INR amount"),
        ("$5", "is not a valid INR amount"),
        ("1000000000000.00", "larger than 999999999999.99"),
        ("0001000000000000", "larger than 999999999999.99"),
        ("9" * 500, "larger than 999999999999.99"),
    ],
)
def test_bad_amounts_are_row_errors(raw: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_amount(raw)


# --- dates -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026-03-05", date(2026, 3, 5)),
        ("2026-3-5", date(2026, 3, 5)),
        ("05/03/2026", date(2026, 3, 5)),  # DD/MM/YYYY, never MM/DD
        ("5/3/2026", date(2026, 3, 5)),
        ("05-03-2026", date(2026, 3, 5)),
        (" 29/02/2028 ", date(2028, 2, 29)),
    ],
)
def test_dates(raw: str, expected: date) -> None:
    assert parse_date(raw) == expected


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("", "Date is missing."),
        ("03/05/26", "is not YYYY-MM-DD, DD/MM/YYYY or DD-MM-YYYY"),
        ("2026/03/05", "is not YYYY-MM-DD, DD/MM/YYYY or DD-MM-YYYY"),
        ("05/03-2026", "is not YYYY-MM-DD, DD/MM/YYYY or DD-MM-YYYY"),
        ("5 Mar 2026", "is not YYYY-MM-DD, DD/MM/YYYY or DD-MM-YYYY"),
        ("31/02/2026", "is not a real calendar date"),
        ("29/02/2027", "is not a real calendar date"),
        ("13/13/2026", "is not a real calendar date"),
        ("1999-12-31", "between 2000-01-01 and 2999-12-31"),
    ],
)
def test_bad_dates(raw: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_date(raw)


# --- headers ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (["Date", "Title", "Amount"], ColumnMap(date=0, title=1, amount=2)),
        (
            ["TXN_DATE", "merchant_or_title", "amount", "Type", "Category"],
            ColumnMap(date=0, title=1, amount=2, txn_type=3, category=4),
        ),
        (
            ["Value Date", "Transaction Date", "Narration", "Withdrawal", "Deposit"],
            ColumnMap(date=1, title=2, debit=3, credit=4),  # transaction date wins
        ),
        (["particulars", "date", "credit"], ColumnMap(date=1, title=0, credit=2)),
        (["Description", "date", "debit"], ColumnMap(date=1, title=0, debit=2)),
        (["date", "Merchant", "Direction", "amount"], ColumnMap(0, 1, amount=3, txn_type=2)),
        (["  Date  ", "Txn-Date", "title", "amount"], ColumnMap(date=1, title=2, amount=3)),
    ],
)
def test_header_detection(header: list[str], expected: ColumnMap) -> None:
    assert detect_columns(header) == expected


@pytest.mark.parametrize(
    ("header", "message"),
    [
        (["title", "amount"], "no date column"),
        (["date", "amount"], "no title column"),
        (["date", "title", "balance"], "no amount (or debit/credit) column"),
        (["foo", "bar"], "no date, no title, no amount (or debit/credit) column"),
        (["date", "title", "amount", "debit"], "keep one style"),
    ],
)
def test_unrecognised_headers(header: list[str], message: str) -> None:
    with pytest.raises(CsvRejectedError, match=re.escape(message)) as exc:
        detect_columns(header)
    assert exc.value.code == CSV_HEADER_NOT_RECOGNIZED


# --- file-level limits -----------------------------------------------------------------------


def test_utf8_bom_is_stripped() -> None:
    with_bom = parse_csv(
        b"\xef\xbb\xbfDate,Title,Amount\n2026-03-01,Tea,-20\n",
        account_id=ACCOUNT,
        categories={},
    )
    without = parse("Date,Title,Amount\n2026-03-01,Tea,-20\n")
    assert with_bom.columns == without.columns == ColumnMap(date=0, title=1, amount=2)
    assert with_bom.rows == without.rows
    assert with_bom.rows[0].status == VALID
    # The batch hash is of the exact uploaded bytes.
    assert with_bom.file_sha256 != without.file_sha256
    assert (
        with_bom.file_sha256
        == hashlib.sha256(b"\xef\xbb\xbfDate,Title,Amount\n2026-03-01,Tea,-20\n").hexdigest()
    )


def test_invalid_utf8_is_refused() -> None:
    assert rejected(b"Date,Title,Amount\n2026-03-01,Caf\xe9,-20\n").code == CSV_INVALID_ENCODING


def test_size_cap_is_exact() -> None:
    line = b"2026-03-01,Tea,-20\n"
    header = b"Date,Title,Amount\n"
    payload = header + line * 10
    padded = payload + b"\n" * (MAX_FILE_BYTES - len(payload))  # blank lines are ignored
    assert len(padded) == MAX_FILE_BYTES
    assert len(parse_csv(padded, account_id=ACCOUNT, categories={}).rows) == 10
    error = rejected(padded + b"\n")
    assert (error.code, error.message) == (CSV_FILE_TOO_LARGE, "The file is larger than 2 MB.")


def test_row_cap_is_exact() -> None:
    header = "Date,Title,Amount\n"
    at_cap = header + "2026-03-01,Tea,-20\n" * MAX_DATA_ROWS
    parsed = parse(at_cap)
    assert len(parsed.rows) == MAX_DATA_ROWS
    assert parsed.rows[-1].row_number == MAX_DATA_ROWS
    over = rejected((at_cap + "2026-03-02,Tea,-20\n").encode())
    assert over.code == CSV_TOO_MANY_ROWS
    assert "2,000" in over.message


@pytest.mark.parametrize(
    "payload", [b"", b"\n\n  \n", b"Date,Title,Amount\n", b"Date,Title,Amount\n,,\n"]
)
def test_no_data_rows(payload: bytes) -> None:
    assert rejected(payload).code == CSV_NO_DATA_ROWS


def test_malformed_quoting_is_refused() -> None:
    assert rejected(b'Date,Title,Amount\n2026-03-01,"Tea,-20\n').code == CSV_MALFORMED
    assert rejected(b'Date,Title,Amount\n2026-03-01,"Tea"x,-20\n').code == CSV_MALFORMED


def test_header_errors_are_file_level() -> None:
    assert rejected(b"When,What,How much\n2026-03-01,Tea,20\n").code == CSV_HEADER_NOT_RECOGNIZED


# --- rows ------------------------------------------------------------------------------------


def test_signed_amount_mode_and_types() -> None:
    parsed = parse(
        "date,title,amount,type,category\n"
        '2026-03-01,Swiggy,"-1,25,000.50",,Food & Dining\n'
        '2026-03-02,Salary,"₹ 85,000",,  SALARY \n'
        "2026-03-03,Amazon refund,499,REFUND,food & dining\n"
        "2026-03-04,Rent,25000,debit,\n"
        "2026-03-05,Rent,-25000,Expense,\n"
        "2026-03-06,Bonus,1000,cr,food & dining\n"
        "2026-03-07,Odd,-10,INCOME,\n"
        "2026-03-08,Odd,-10,REFUND,\n"
        "2026-03-09,Odd,10,TRANSFER,\n"
        "2026-03-10,Zero,0.00,,\n"
    )
    summary = [
        (r.row_number, r.status, r.txn_type, r.amount_inr, r.category_id, r.error_message)
        for r in parsed.rows
    ]
    assert summary == [
        (1, VALID, "EXPENSE", Decimal("125000.50"), FOOD, None),
        (2, VALID, "INCOME", Decimal("85000.00"), SALARY, None),
        (3, VALID, "REFUND", Decimal("499.00"), FOOD, None),  # REFUND uses EXPENSE categories
        (4, VALID, "EXPENSE", Decimal("25000.00"), None, None),
        (5, VALID, "EXPENSE", Decimal("25000.00"), None, None),
        (6, VALID, "INCOME", Decimal("1000.00"), None, None),  # wrong kind -> no category
        (7, ERROR, None, None, None, "A negative amount cannot be INCOME."),
        (8, ERROR, None, None, None, "A negative amount cannot be REFUND."),
        (
            9,
            ERROR,
            None,
            None,
            None,
            "Type 'TRANSFER' is not EXPENSE/DEBIT, INCOME/CREDIT or REFUND.",
        ),
        (10, ERROR, None, None, None, "Amount must not be zero."),
    ]


def test_split_debit_credit_mode() -> None:
    parsed = parse(
        "Txn Date,Narration,Withdrawal,Deposit,Type\n"
        '01/03/2026,UPI/Swiggy,"1,250.00",,\n'
        '02/03/2026,NEFT Salary,,"1,25,000.00",\n'
        "03/03/2026,Refund,,499,refund\n"
        "04/03/2026,Both,10,20,\n"
        "05/03/2026,Neither,,,\n"
        "06/03/2026,Zeroes,0.00,0.00,\n"
        "07/03/2026,Zero debit,0.00,750,\n"
        "08/03/2026,Negative,-5,,\n"
        "09/03/2026,Bad type,5,,REFUND\n"
        "10/03/2026,Bad credit,,5,EXPENSE\n"
        "11/03/2026,Garbage,abc,,\n"
    )
    summary = [(r.status, r.txn_type, r.amount_inr, r.error_message) for r in parsed.rows]
    assert summary == [
        (VALID, "EXPENSE", Decimal("1250.00"), None),
        (VALID, "INCOME", Decimal("125000.00"), None),
        (VALID, "REFUND", Decimal("499.00"), None),
        (ERROR, None, None, "Both debit and credit have an amount; a row needs exactly one."),
        (ERROR, None, None, "Neither debit nor credit has a non-zero amount."),
        (ERROR, None, None, "Neither debit nor credit has a non-zero amount."),
        (VALID, "INCOME", Decimal("750.00"), None),  # a zero debit is "not populated"
        (ERROR, None, None, "The debit amount must not be negative."),
        (ERROR, None, None, "A debit cannot be REFUND."),
        (ERROR, None, None, "A credit cannot be EXPENSE."),
        (ERROR, None, None, "Amount 'abc' is not a valid INR amount."),
    ]


def test_row_errors_are_reported_in_order_and_kept() -> None:
    parsed = parse(
        "date,title,amount\n"
        "2026-02-30,,abc\n"  # date first
        "2026-03-01,,abc\n"  # then title
        "2026-03-01,Tea,abc\n"  # then amount
        "2026-03-01,Tea,-20,extra\n"  # a non-empty value past the header
        "2026-03-01,Tea,-20,,\n"  # empty trailing cells are fine
        "2026-03-01,Tea\n"  # a short row: missing amount
    )
    assert [(r.row_number, r.status, r.error_message) for r in parsed.rows] == [
        (1, ERROR, "Date '2026-02-30' is not a real calendar date."),
        (2, ERROR, "Title is missing."),
        (3, ERROR, "Amount 'abc' is not a valid INR amount."),
        (4, ERROR, "The row has 4 values but the header has 3 columns."),
        (5, VALID, None),
        (6, ERROR, "Amount is missing."),
    ]
    error_rows = [r for r in parsed.rows if r.status == ERROR]
    assert all(r.txn_date is None and r.amount_inr is None for r in error_rows)
    assert len({r.row_fingerprint for r in parsed.rows}) == len(parsed.rows)


def test_titles_are_cleaned_and_truncated() -> None:
    long_title = "X" * 200
    parsed = parse(
        f'date,title,amount\n2026-03-01,"  UPI/123\n  Swiggy  ",-1\n2026-03-01,{long_title},-1\n'
    )
    assert parsed.rows[0].merchant_or_title == "UPI/123 Swiggy"
    assert parsed.rows[1].merchant_or_title == "X" * 160


def test_error_messages_never_exceed_the_column() -> None:
    parsed = parse("date,title,amount\n2026-03-01,Tea," + "x" * 500 + "\n")
    message = parsed.rows[0].error_message
    assert message is not None
    assert len(message) <= 280
    assert "…" in message  # the echoed value is shortened


def test_blank_lines_are_skipped_and_rows_numbered_in_file_order() -> None:
    parsed = parse("\n\ndate,title,amount\n\n2026-03-01,A,-1\n , , \n2026-03-02,B,-2\n")
    assert [(r.row_number, r.merchant_or_title) for r in parsed.rows] == [(1, "A"), (2, "B")]


def test_crlf_and_quoted_commas() -> None:
    parsed = parse('date,title,amount\r\n2026-03-01,"Coffee, beans","-1,250"\r\n')
    row = parsed.rows[0]
    assert (row.merchant_or_title, row.amount_inr, row.txn_type) == (
        "Coffee, beans",
        Decimal("1250.00"),
        "EXPENSE",
    )


# --- fingerprints and duplicates -------------------------------------------------------------


TWINS = "date,title,amount\n2026-03-05,Chai,-20\n2026-03-05,  CHAI ,-20.00\n2026-03-05,Chai,-20\n"


def test_fingerprint_is_sha256_of_the_documented_fields() -> None:
    key = row_key(date(2026, 3, 5), Decimal("20"), "DEBIT", "  Chai  Point ")
    assert key == (date(2026, 3, 5), Decimal("20.00"), "DEBIT", "chai point")
    expected = hashlib.sha256(
        "\x1f".join([str(ACCOUNT), "2026-03-05", "20.00", "DEBIT", "chai point", "0"]).encode()
    ).hexdigest()
    assert fingerprint(ACCOUNT, key, 0) == expected
    assert len(expected) == 64


def test_same_day_twins_in_one_file_get_distinct_fingerprints() -> None:
    rows = parse(TWINS).rows
    assert [r.status for r in rows] == [VALID, VALID, VALID]
    assert len({r.row_fingerprint for r in rows}) == 3
    key = row_key(date(2026, 3, 5), Decimal("20.00"), "DEBIT", "chai")
    assert [r.row_fingerprint for r in rows] == [fingerprint(ACCOUNT, key, k) for k in range(3)]


def test_fingerprints_are_deterministic_and_account_scoped() -> None:
    assert parse(TWINS).rows == parse(TWINS).rows
    other = parse(TWINS, account=OTHER_ACCOUNT).rows
    assert {r.row_fingerprint for r in other}.isdisjoint(
        r.row_fingerprint for r in parse(TWINS).rows
    )


def test_direction_is_part_of_the_fingerprint() -> None:
    rows = parse("date,title,amount\n2026-03-05,Chai,-20\n2026-03-05,Chai,20\n").rows
    assert rows[0].row_fingerprint != rows[1].row_fingerprint
    assert rows[1].row_fingerprint == fingerprint(
        ACCOUNT, row_key(date(2026, 3, 5), Decimal(20), "CREDIT", "chai"), 0
    )


def _existing(count: int, *, title: str = "Chai") -> list[ExistingTransaction]:
    return [
        ExistingTransaction(date(2026, 3, 5), Decimal("20.00"), "DEBIT", title)
        for _ in range(count)
    ]


def test_reupload_marks_every_row_duplicate() -> None:
    rows = parse(TWINS).rows
    marked = mark_duplicates(rows, existing_fingerprints(ACCOUNT, _existing(3)))
    assert [(r.status, r.error_message) for r in marked] == [(DUPLICATE, DUPLICATE_MESSAGE)] * 3
    # Everything else about the row is unchanged.
    assert [r.row_fingerprint for r in marked] == [r.row_fingerprint for r in rows]


def test_more_twins_than_the_account_holds_keeps_the_extra_rows_valid() -> None:
    marked = mark_duplicates(parse(TWINS).rows, existing_fingerprints(ACCOUNT, _existing(1)))
    assert [r.status for r in marked] == [DUPLICATE, VALID, VALID]


def test_existing_titles_are_normalised_the_same_way() -> None:
    marked = mark_duplicates(
        parse(TWINS).rows, existing_fingerprints(ACCOUNT, _existing(2, title=" cHaI "))
    )
    assert [r.status for r in marked] == [DUPLICATE, DUPLICATE, VALID]


def test_other_accounts_and_error_rows_are_never_duplicates() -> None:
    rows = parse(TWINS + "2026-03-05,Chai,oops\n").rows
    assert mark_duplicates(rows, existing_fingerprints(OTHER_ACCOUNT, _existing(3))) == rows
    every = frozenset(r.row_fingerprint for r in rows)
    assert mark_duplicates(rows, every)[-1].status == ERROR


def test_module_is_pure() -> None:
    source = csv_import.__file__
    with open(source, encoding="utf-8") as handle:
        text = handle.read()
    for forbidden in ("sqlalchemy", "import os", "open(", "float(", "datetime.now", "date.today"):
        assert forbidden not in text, forbidden
