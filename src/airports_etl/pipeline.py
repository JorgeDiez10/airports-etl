import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

import pandas as pd
from pymongo import MongoClient
from pymongo.errors import PyMongoError

logger = logging.getLogger(__name__)

# Columns the pipeline needs from each input file
AIRPORT_COLUMNS = ["id", "ident", "type", "name", "elevation_ft", "iso_country", "scheduled_service"]
COUNTRY_COLUMNS = ["code", "name"]

# Airport types that count as open airports; closed airports, heliports,
# seaplane bases, and balloon ports are left out
OPEN_AIRPORT_TYPES = ["large_airport", "medium_airport", "small_airport"]
FEET_TO_METERS = 0.3048

SUMMARY_FILE = "airport_summary.csv"
METRICS_FILE = "run_metrics.json"

# MongoDB Atlas database and collection for the optional database load
DATABASE = "airports_etl"
COLLECTION = "country_summary"


# ---------- Extract ----------

def check_columns(table, required_columns, file_name):
    """Raise a ValueError that names the file if a required column is missing."""
    missing = [column for column in required_columns if column not in table.columns]
    if missing:
        raise ValueError(f"{file_name} is missing the columns {missing}")


def extract(airports_file, countries_file):
    """Read the airports and countries CSV files and return them as two DataFrames."""
    # In OurAirports, "NA" is a real code (North America, and Namibia's country code),
    # so only empty cells count as missing values
    airports = pd.read_csv(airports_file, keep_default_na=False, na_values=[""])
    countries = pd.read_csv(countries_file, keep_default_na=False, na_values=[""])
    check_columns(airports, AIRPORT_COLUMNS, airports_file)
    check_columns(countries, COUNTRY_COLUMNS, countries_file)
    return airports[AIRPORT_COLUMNS], countries[COUNTRY_COLUMNS]


# ---------- Transform ----------

def clean_airports(airports):
    """Remove duplicates, keep only open airports, and fix the data types.

    Adds two columns: elevation_m (elevation in meters, one decimal) and
    has_scheduled_service (True or False). An elevation that is missing or
    not a number becomes NaN (empty), so it is left out of the averages.
    """
    airports = airports.drop_duplicates(subset="id")
    airports = airports[airports["type"].isin(OPEN_AIRPORT_TYPES)].copy()
    airports["elevation_ft"] = pd.to_numeric(airports["elevation_ft"], errors="coerce")
    airports["elevation_m"] = (airports["elevation_ft"] * FEET_TO_METERS).round(1)
    airports["has_scheduled_service"] = airports["scheduled_service"] == "yes"
    return airports


def add_country_names(airports, countries):
    """Join each airport to its country name, using the two-letter country code.

    Returns two DataFrames: the airports with a country name, and the rejected
    airports, whose country code is missing or not in the countries file.
    """
    countries = countries.rename(columns={"code": "iso_country", "name": "country"})
    merged = airports.merge(countries, on="iso_country", how="left")
    matched = merged[merged["country"].notna()]
    rejected = merged[merged["country"].isna()]
    return matched, rejected


def summarize_by_country(airports):
    """Return one row per country with airport counts and elevation statistics."""
    airports = airports.copy()
    airports["is_large"] = airports["type"] == "large_airport"
    airports["is_medium"] = airports["type"] == "medium_airport"
    airports["is_small"] = airports["type"] == "small_airport"

    summary = airports.groupby(["iso_country", "country"], as_index=False).agg(
        airports=("id", "count"),
        large_airports=("is_large", "sum"),
        medium_airports=("is_medium", "sum"),
        small_airports=("is_small", "sum"),
        with_scheduled_service=("has_scheduled_service", "sum"),
        avg_elevation_m=("elevation_m", "mean"),
        max_elevation_m=("elevation_m", "max"),
    )
    summary["avg_elevation_m"] = summary["avg_elevation_m"].round(1)
    summary = summary.rename(columns={"iso_country": "country_code"})
    # Countries with the most airports first; ties in alphabetical order
    summary = summary.sort_values(["airports", "country"], ascending=[False, True])
    return summary.reset_index(drop=True)


def transform(airports, countries):
    """Run all transformation steps and return the summary and the rejected airports."""
    cleaned = clean_airports(airports)
    matched, rejected = add_country_names(cleaned, countries)
    summary = summarize_by_country(matched)
    return summary, rejected


# ---------- Load ----------

def load_csv(summary, output_dir):
    """Save the summary as a CSV file in output_dir and return the file's path."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    output_file = output_dir / SUMMARY_FILE
    summary.to_csv(output_file, index=False)
    logger.info("Saved %s rows to %s", len(summary), output_file)
    return output_file


def load_mongodb(summary):
    """Also save the summary in MongoDB Atlas, if the MONGODB_ATLAS_* variables are set.

    Returns the number of documents written, or 0 when the step is skipped.
    """
    if "MONGODB_ATLAS_URL" not in os.environ:
        logger.info("MONGODB_ATLAS_URL is not set: skipping the MongoDB load")
        return 0

    documents = summary.to_dict("records")  # one dictionary per country
    client = MongoClient(
        os.environ["MONGODB_ATLAS_URL"],
        username=os.environ["MONGODB_ATLAS_USER"],
        password=os.environ["MONGODB_ATLAS_PWD"],
        serverSelectionTimeoutMS=10000,  # fail after 10 s instead of 30 s
    )
    try:
        collection = client[DATABASE][COLLECTION]
        collection.delete_many({})  # remove the rows of an earlier run, so nothing is duplicated
        collection.insert_many(documents)
    finally:
        client.close()  # closes the connection, also after an error
    logger.info("Saved %s documents to MongoDB %s.%s", len(documents), DATABASE, COLLECTION)
    return len(documents)


def load(summary, output_dir):
    """Save the summary as CSV, and in MongoDB when it is set up; return (CSV path, documents written)."""
    output_file = load_csv(summary, output_dir)
    documents_written = load_mongodb(summary)
    return output_file, documents_written


def save_metrics(metrics, output_dir):
    """Save the run metrics as a JSON file in output_dir and return the file's path."""
    metrics_file = Path(output_dir) / METRICS_FILE
    with open(metrics_file, "w") as file:
        json.dump(metrics, file, indent=2)
    return metrics_file


# ---------- Pipeline ----------

def run_pipeline(airports_file, countries_file, output_dir):
    """Run extract, transform, and load, and return the run metrics."""
    start = time.time()

    airports, countries = extract(airports_file, countries_file)
    logger.info("Read %s airports and %s countries", len(airports), len(countries))

    summary, rejected = transform(airports, countries)
    for name in rejected["name"]:
        logger.warning("Rejected %s: missing or unknown country code", name)

    output_file, documents_written = load(summary, output_dir)

    airports_used = int(summary["airports"].sum())
    metrics = {
        "airports_read": len(airports),
        # duplicates, closed airports, heliports, and seaplane bases
        "airports_filtered_out": len(airports) - airports_used - len(rejected),
        "airports_rejected": len(rejected),  # missing or unknown country code
        "airports_used": airports_used,
        "summary_rows_written": len(summary),
        "output_file": str(output_file),
        "mongodb_documents_written": documents_written,
        "elapsed_seconds": round(time.time() - start, 3),
    }
    save_metrics(metrics, output_dir)
    logger.info("Summary by country:\n%s", summary.to_string(index=False))
    return metrics


def main():
    """Read the command-line options and run the pipeline."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Summarize Central American airports from OurAirports data.")
    parser.add_argument("--airports", default="data/airports_central_america.csv", help="airports CSV file")
    parser.add_argument("--countries", default="data/countries.csv", help="countries CSV file")
    parser.add_argument("--output-dir", default="output", help="folder for the results")
    args = parser.parse_args()

    try:
        metrics = run_pipeline(args.airports, args.countries, args.output_dir)
    except (OSError, ValueError, KeyError, PyMongoError) as e:
        # OSError covers a missing input file and an output folder we cannot write to
        logger.error("Pipeline failed: %s", e)
        sys.exit(1)

    logger.info(
        "Done: read %s, filtered out %s, rejected %s, wrote %s rows in %s s",
        metrics["airports_read"],
        metrics["airports_filtered_out"],
        metrics["airports_rejected"],
        metrics["summary_rows_written"],
        metrics["elapsed_seconds"],
    )


if __name__ == "__main__":
    main()