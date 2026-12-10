import pytest

from app.services.csv_import import MAX_ROWS, CsvError, errors_csv, parse_csv, validate_row


def test_headers_are_auto_mapped_through_aliases():
    parsed = parse_csv(b"Company,Site,Mobile,Sector,Extra\nAcme,acme.com,123,Retail,x\n")

    assert parsed.mapping == {
        "Company": "name",
        "Site": "website",
        "Mobile": "phone",
        "Sector": "industry",
        "Extra": None,
    }
    assert parsed.rows == [
        (2, {"name": "Acme", "website": "acme.com", "phone": "123", "industry": "Retail"})
    ]


def test_explicit_mapping_overrides_auto_mapping():
    parsed = parse_csv(b"Org,Web\nAcme,acme.com\n", {"Org": "name", "Web": "website"})

    assert parsed.rows == [(2, {"name": "Acme", "website": "acme.com"})]


def test_blank_rows_are_skipped_and_numbers_follow_the_spreadsheet():
    parsed = parse_csv(b"name\nA\n\nB\n")

    assert [number for number, _ in parsed.rows] == [2, 4]


def test_byte_order_mark_is_ignored():
    assert parse_csv(b"\xef\xbb\xbfname\nA\n").rows == [(2, {"name": "A"})]


def test_missing_name_column_is_rejected():
    with pytest.raises(CsvError, match="Name"):
        parse_csv(b"website\nacme.com\n")


def test_two_columns_mapped_to_one_field_are_rejected():
    with pytest.raises(CsvError):
        parse_csv(b"A,B\nx,y\n", {"A": "name", "B": "name"})


def test_non_utf8_file_is_rejected():
    with pytest.raises(CsvError, match="UTF-8"):
        parse_csv(b"name\n\xe9\n")


def test_empty_and_header_only_files_are_rejected():
    for content in (b"", b"name\n"):
        with pytest.raises(CsvError):
            parse_csv(content)


def test_row_cap_is_enforced():
    at_cap = "name\n" + "\n".join(f"Org {i}" for i in range(MAX_ROWS))
    assert len(parse_csv(at_cap.encode()).rows) == MAX_ROWS

    with pytest.raises(CsvError, match=str(MAX_ROWS)):
        parse_csv((at_cap + "\nOne too many").encode())


def test_valid_row_is_normalized():
    result = validate_row(
        2, {"name": "Acme, Inc.", "website": "Acme.com", "phone": "+1 650 253 0000"}, "IN"
    )

    assert result.status == "valid"
    assert result.columns is not None
    assert result.columns["normalized_domain"] == "acme.com"
    assert result.columns["phone_e164"] == "+16502530000"
    assert result.columns["source"] == "csv"
    assert result.key == ("domain", "acme.com")


def test_invalid_rows_explain_why():
    bad_site = validate_row(2, {"name": "Acme", "website": "not a url"}, "IN")
    no_name = validate_row(3, {"website": "acme.com"}, "IN")

    assert bad_site.status == "invalid"
    assert bad_site.message == "Website is not a valid URL."
    assert no_name.message == "Name is required."


def test_error_report_neutralizes_formulas():
    report = errors_csv(
        [{"row": 2, "status": "invalid", "message": "Bad.", "data": {"name": "=HYPERLINK(1)"}}]
    )

    assert "'=HYPERLINK(1)" in report
    assert report.splitlines()[0].startswith("row,status,reason,name")
