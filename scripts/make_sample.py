import sys
from pathlib import Path

import pandas as pd

FULL_FILE = "raw/airports.csv"
SAMPLE_FILE = "data/airports_central_america.csv"
# Belize, Costa Rica, Guatemala, Honduras, Nicaragua, Panama, El Salvador
CENTRAL_AMERICA = ["BZ", "CR", "GT", "HN", "NI", "PA", "SV"]


def main():
    """Filter the full airports file and save the sample."""
    if not Path(FULL_FILE).exists():
        sys.exit(f"{FULL_FILE} not found: download it first with the curl command at the top of this file")
    # dtype=str keeps every value exactly as it is written in the original file
    airports = pd.read_csv(FULL_FILE, dtype=str, keep_default_na=False, na_values=[""])
    sample = airports[airports["iso_country"].isin(CENTRAL_AMERICA)]
    sample.to_csv(SAMPLE_FILE, index=False)
    print(f"Saved {len(sample)} of {len(airports)} airports to {SAMPLE_FILE}")


if __name__ == "__main__":
    main()