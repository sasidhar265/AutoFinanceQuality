"""Reject empty, incomplete, skipped or failing repository smoke runs."""

import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def verify(path: Path) -> int:
    root = ET.parse(path).getroot()
    results = root.findall("./{*}Results/{*}UnitTestResult")
    required = {
        f"TC_{area}_{index:03d}"
        for area, count in (("API", 4), ("SEC", 3), ("UI", 2))
        for index in range(1, count + 1)
    }
    passed = {
        "_".join(row.get("testName", "").split("_")[:3])
        for row in results
        if row.get("outcome") == "Passed"
    }
    if required - passed or any(row.get("outcome") != "Passed" for row in results):
        raise ValueError(f"Incomplete smoke run. Missing passes {sorted(required - passed)}")
    return len(results)


if __name__ == "__main__":
    print(f"{verify(Path(sys.argv[1]))} smoke scenarios passed")
