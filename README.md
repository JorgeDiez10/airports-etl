# Central American airports ETL pipeline

This is my Data Project 1 for DS 2022. The pipeline takes the open airport data from OurAirports, cleans it, and saves a summary of the airports in the seven Central American countries. For each country it counts the open airports (large, medium and small), counts how many have scheduled airline service, and gives the average and the highest airport elevation in meters.

I'm from Panama, so I wanted to see how it compares with its neighbors. Panama has fewer airports than Costa Rica or Honduras, but it has the most airports with scheduled airline service in the region (13).

## Architecture

![Architecture of the pipeline](assets/architecture.png)

Everything runs in one Docker container. The `data/` folder is mounted read-only as the input, and the `output/` folder is mounted for the results, so the files are still there after the container exits. The diagram's source file is `assets/architecture.svg`.

## Data source

- [OurAirports](https://ourairports.com/data/), files `airports.csv` and `countries.csv`. The data is in the public domain.
- The files change every night, so I used one fixed version: December 2, 2026 (commit `e0dbd17` of [davidmegginson/ourairports-data](https://github.com/davidmegginson/ourairports-data)).
- `data/airports_central_america.csv` is my sample: the 577 airports in Belize, Costa Rica, El Salvador, Guatemala, Honduras, Nicaragua and Panama. `scripts/make_sample.py` made it from the full file (86,416 airports). The top of that script has the command to download the full file again.
- `data/countries.csv` is the full countries file (249 rows). The pipeline uses it for the country names.

## What the pipeline does

1. Extract, `extract()`: reads both CSV files and checks that the columns it needs are there. In this data "NA" is a real code (North America, and Namibia's country code), so only empty cells count as missing.
2. Transform, `transform()`:
   - removes duplicate airports (same `id`)
   - keeps only open airports (`large_airport`, `medium_airport`, `small_airport`), so closed airports and heliports are dropped
   - converts `elevation_ft` to a number and adds `elevation_m` (feet x 0.3048, one decimal). A missing or invalid elevation stays empty and is left out of the averages
   - turns `scheduled_service` ("yes" or "no") into True or False
   - joins each airport to its country name with the two-letter country code. An airport with a missing or unknown code is rejected and named in the log
   - summarizes by country
3. Load, `load()`: saves `output/airport_summary.csv`, plus the same rows in MongoDB Atlas when the Atlas variables are set. Then `save_metrics()` saves `output/run_metrics.json`.

The code is in `src/airports_etl/pipeline.py`.

## Requirements

Only Docker (Rancher Desktop or Docker Desktop). Python and the packages (pandas, pytest, pymongo) are installed inside the image from `pyproject.toml` and `uv.lock`, so you don't need them on your computer.

## Build

```bash
git clone https://github.com/JorgeDiez10/airports-etl.git
cd airports-etl
docker build -t airports-etl:1.0.0 .
```

## Run the pipeline

Create the output folder once:

```bash
mkdir -p output
```

Then this one command runs the whole pipeline on the sample data:

```bash
docker run --rm -v "$PWD/data":/app/data:ro -v "$PWD/output":/app/output airports-etl:1.0.0
```

The results are in `output/`. To compare them with mine:

```bash
diff output/airport_summary.csv expected/airport_summary.csv
```

No output from `diff` means the two files are the same.

## Run the tests

```bash
docker run --rm --entrypoint pytest airports-etl:1.0.0
```

This runs the 9 tests in `tests/test_pipeline.py` inside the container. pytest prints PASSED or FAILED for each test and exits with status 0 only if all of them pass (`echo $?` right after shows the status). The tests use the small files in `tests/data/`.

| Required case | Test |
| --- | --- |
| Extraction | `test_extract_reads_all_rows_and_needed_columns` |
| Transformation | `test_clean_airports_removes_duplicates_and_closed_airports_and_converts_feet`, `test_summary_has_correct_values_for_panama` |
| Invalid or missing data | `test_airport_without_country_code_is_rejected`, `test_missing_or_bad_elevation_becomes_empty`, `test_missing_column_gives_clear_error` |
| Loading | `test_load_csv_saves_expected_fields_and_values`, `test_mongodb_load_is_skipped_without_credentials` |
| Complete pipeline | `test_full_pipeline_produces_expected_output` |

## Output

The results go to the `output/` folder of the repository on your computer (`/app/output` inside the container):

- `airport_summary.csv`: one row per country
- `run_metrics.json`: airports read, filtered out, rejected and used, rows written, and how long the run took

This is the expected result for the sample (also saved in `expected/airport_summary.csv`):

| country_code | country | airports | large_airports | medium_airports | small_airports | with_scheduled_service | avg_elevation_m | max_elevation_m |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| CR | Costa Rica | 132 | 2 | 15 | 115 | 10 | 123.4 | 1417.3 |
| HN | Honduras | 130 | 3 | 5 | 122 | 8 | 188.7 | 1668.8 |
| PA | Panama | 75 | 1 | 8 | 66 | 13 | 65.5 | 1524.0 |
| GT | Guatemala | 61 | 1 | 6 | 54 | 6 | 550.1 | 2418.0 |
| NI | Nicaragua | 39 | 1 | 2 | 36 | 5 | 133.5 | 985.1 |
| BZ | Belize | 28 | 1 | 8 | 19 | 12 | 43.6 | 457.2 |
| SV | El Salvador | 27 | 1 | 1 | 25 | 2 | 143.3 | 679.4 |

## Configuration

Command-line options go after the image name (for example `docker run --rm airports-etl:1.0.0 --help`):

| Option | Default | What it is |
| --- | --- | --- |
| `--airports` | `data/airports_central_america.csv` | airports CSV file |
| `--countries` | `data/countries.csv` | countries CSV file |
| `--output-dir` | `output` | folder for the results |

Environment variables are only needed for the optional MongoDB step: `MONGODB_ATLAS_URL`, `MONGODB_ATLAS_USER` and `MONGODB_ATLAS_PWD` (see `.env.example`). If `MONGODB_ATLAS_URL` is not set, the pipeline skips the database and still saves the files.

## Extra credit

### Run metrics

Every run logs the numbers at the end and saves them in `output/run_metrics.json`. For the sample: 577 airports read, 85 filtered out (closed airports and heliports), 0 rejected, 492 used, 7 rows written. `expected/run_metrics.json` has an example.

### Loading into MongoDB Atlas

The pipeline also saves the summary in MongoDB Atlas, in the collection `country_summary` of the database `airports_etl`. The credentials come from the three environment variables, never from a file in the repository. With the variables set in your terminal (for example in `~/.zshrc`), pass them to the container by name:

```bash
docker run --rm -v "$PWD/data":/app/data:ro -v "$PWD/output":/app/output \
  -e MONGODB_ATLAS_URL -e MONGODB_ATLAS_USER -e MONGODB_ATLAS_PWD \
  airports-etl:1.0.0
```

`-e NAME` without a value copies the variable from your terminal, so the password is not written in the command. Each run replaces the documents of the run before, so the collection always has 7 documents. `evidence/mongodb-run-log.txt` and `evidence/atlas-collection.png` show my run.

### Image on the GitHub Container Registry

The image is published as `ghcr.io/jorgediez10/airports-etl:1.0.0`, built for both `linux/amd64` and `linux/arm64`. The sample data is inside the image, so it runs without cloning or building anything:

```bash
mkdir -p output
docker run --rm -v "$PWD/output":/app/output ghcr.io/jorgediez10/airports-etl:1.0.0
```

The tests run the same way:

```bash
docker run --rm --entrypoint pytest ghcr.io/jorgediez10/airports-etl:1.0.0
```

`evidence/ghcr-image.txt` lists the image's digest and its two platforms.

### Running in the cloud (Amazon EC2)

I ran the pipeline on an EC2 instance. The `evidence/` folder has the terminal log of that run (`ec2-run-log.txt`) and the two output files I copied back from the instance with `scp` (`ec2-airport_summary.csv` and `ec2-run_metrics.json`).

## Repository layout

```text
airports-etl/
├── Dockerfile
├── .dockerignore
├── pyproject.toml, uv.lock, .python-version
├── src/airports_etl/pipeline.py     the pipeline (extract, transform, load)
├── tests/test_pipeline.py           9 tests
├── tests/data/                      small fixed test files
├── data/                            sample input
├── expected/                        expected output for the sample
├── scripts/make_sample.py           makes the sample from the full download
├── assets/architecture.png          architecture diagram (and .svg)
├── evidence/                        logs and screenshots for the extra credit
├── .env.example
└── LICENSE
```

## Credits

- Data: [OurAirports](https://ourairports.com/data/), public domain.
- Code: pandas, pytest and pymongo. The Dockerfile follows Lab 09 of DS 2022, and the tests follow the course notes on testing Python code
- License: MIT, see `LICENSE`.