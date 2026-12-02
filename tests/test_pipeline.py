import math
from pathlib import Path

import pandas as pd
import pytest

from airports_etl.pipeline import (
    AIRPORT_COLUMNS,
    add_country_names,
    clean_airports,
    extract,
    load_csv,
    load_mongodb,
    run_pipeline,
    summarize_by_country,
)

TEST_DATA = Path(__file__).parent / "data"
AIRPORTS_FILE = TEST_DATA / "airports_test.csv"
COUNTRIES_FILE = TEST_DATA / "countries_test.csv"
EXPECTED_FILE = TEST_DATA / "expected_summary.csv"


def read_csv(path):
    """Read a CSV file the same way the pipeline does, so "NA" stays a country code."""
    return pd.read_csv(path, keep_default_na=False, na_values=[""])


def transformed_test_data():
    """Run extract and the transformation steps on the test files."""
    airports, countries = extract(AIRPORTS_FILE, COUNTRIES_FILE)
    cleaned = clean_airports(airports)
    matched, rejected = add_country_names(cleaned, countries)
    return cleaned, matched, rejected


# 1. Extraction
def test_extract_reads_all_rows_and_needed_columns():
    """10 airport rows and 3 countries are read; "NA" (Namibia) is kept as text."""
    airports, countries = extract(AIRPORTS_FILE, COUNTRIES_FILE)
    assert len(airports) == 10
    assert len(countries) == 3
    assert list(airports.columns) == AIRPORT_COLUMNS
    assert airports.loc[0, "ident"] == "MPTO"
    assert airports.loc[0, "name"] == "Tocumen International Airport"
    assert list(countries["code"]) == ["CR", "NA", "PA"]


# 2. Transformation: cleaning and unit conversion
def test_clean_airports_removes_duplicates_and_closed_airports_and_converts_feet():
    """Rows 5 (closed) and 7 (heliport) and the second copy of row 6 are removed;
    Tocumen's 135 ft become 41.1 m, and "yes" becomes True."""
    airports, _ = extract(AIRPORTS_FILE, COUNTRIES_FILE)
    cleaned = clean_airports(airports)
    assert list(cleaned["id"]) == [1, 2, 3, 4, 6, 8, 9]
    tocumen = cleaned[cleaned["ident"] == "MPTO"].iloc[0]
    assert tocumen["elevation_m"] == 41.1
    assert bool(tocumen["has_scheduled_service"]) is True


# 3. Transformation: join and summary
def test_summary_has_correct_values_for_panama():
    """Panama has 4 open airports (1 large, 1 medium, 2 small), 2 with scheduled
    service; the average elevation uses only the two known elevations: (41.1 + 27.1) / 2 = 34.1 m."""
    _, matched, _ = transformed_test_data()
    summary = summarize_by_country(matched)
    panama = summary[summary["country"] == "Panama"].iloc[0]
    assert panama["airports"] == 4
    assert panama["large_airports"] == 1
    assert panama["medium_airports"] == 1
    assert panama["small_airports"] == 2
    assert panama["with_scheduled_service"] == 2
    assert panama["avg_elevation_m"] == 34.1
    assert panama["max_elevation_m"] == 41.1


# 4. Invalid or missing data: rejection
def test_airport_without_country_code_is_rejected():
    """Row 8 has no country code, so it is rejected and not counted in any country."""
    _, matched, rejected = transformed_test_data()
    assert list(rejected["name"]) == ["Airstrip Without Country"]
    assert "Airstrip Without Country" not in list(matched["name"])


# 5. Invalid or missing data: empty value
def test_missing_or_bad_elevation_becomes_empty():
    """Rows 3 (empty) and 4 ("unknown") keep their airport, with an empty (NaN) elevation."""
    cleaned, _, _ = transformed_test_data()
    no_elevation = cleaned[cleaned["id"] == 3].iloc[0]
    bad_elevation = cleaned[cleaned["id"] == 4].iloc[0]
    assert math.isnan(no_elevation["elevation_m"])
    assert math.isnan(bad_elevation["elevation_m"])


# 6. Invalid or missing data: clear error
def test_missing_column_gives_clear_error(tmp_path):
    """An airports file without the "type" column stops with a ValueError that names the column."""
    bad_file = tmp_path / "airports_no_type.csv"
    bad_file.write_text("id,ident,name,elevation_ft,iso_country,scheduled_service\n1,MPTO,Tocumen,135,PA,yes\n")
    with pytest.raises(ValueError, match="type"):
        extract(bad_file, COUNTRIES_FILE)


# 7. Loading
def test_load_csv_saves_expected_fields_and_values(tmp_path):
    """A one-row summary is saved as airport_summary.csv with the same columns and values."""
    summary = pd.DataFrame([{
        "country_code": "PA", "country": "Panama", "airports": 4, "large_airports": 1,
        "medium_airports": 1, "small_airports": 2, "with_scheduled_service": 2,
        "avg_elevation_m": 34.1, "max_elevation_m": 41.1,
    }])
    output_file = load_csv(summary, tmp_path)
    assert output_file == tmp_path / "airport_summary.csv"
    saved = read_csv(output_file)
    assert list(saved.columns) == list(summary.columns)
    assert saved.loc[0, "country"] == "Panama"
    assert saved.loc[0, "airports"] == 4
    assert saved.loc[0, "avg_elevation_m"] == 34.1


# 8. Loading: the optional database step is skipped without credentials
def test_mongodb_load_is_skipped_without_credentials(monkeypatch):
    """Without MONGODB_ATLAS_URL, load_mongodb writes nothing and returns 0."""
    monkeypatch.delenv("MONGODB_ATLAS_URL", raising=False)
    summary = read_csv(EXPECTED_FILE)
    assert load_mongodb(summary) == 0


# 9. Complete pipeline
def test_full_pipeline_produces_expected_output(tmp_path):
    """Extract, transform, and load on the test files save exactly expected_summary.csv,
    and the metrics count 10 read, 3 filtered out, 1 rejected, and 3 rows written."""
    metrics = run_pipeline(AIRPORTS_FILE, COUNTRIES_FILE, tmp_path)

    actual = read_csv(tmp_path / "airport_summary.csv")
    expected = read_csv(EXPECTED_FILE)
    pd.testing.assert_frame_equal(actual, expected)

    assert metrics["airports_read"] == 10
    assert metrics["airports_filtered_out"] == 3
    assert metrics["airports_rejected"] == 1
    assert metrics["airports_used"] == 6
    assert metrics["summary_rows_written"] == 3
    assert (tmp_path / "run_metrics.json").exists()