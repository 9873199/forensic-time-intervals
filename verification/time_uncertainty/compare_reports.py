#!/usr/bin/env python3
"""Compares two verification reports for host-timezone independence.

The ``semantic`` block of a verification report contains every result that
must be independent of the host time zone: the preserved uncertainty
records, intervals, ordering labels, range-query matches and identity keys.
The environment block intentionally records the process host offset and is
not compared.

Usage:
  python compare_reports.py report_utc.json report_pacific.json
"""

import json
import sys


def main(argv):
    if len(argv) != 3:
        print(__doc__)
        return 2

    with open(argv[1], "r", encoding="utf-8") as file_object:
        report_a = json.load(file_object)
    with open(argv[2], "r", encoding="utf-8") as file_object:
        report_b = json.load(file_object)

    if not report_a.get("passed") or not report_b.get("passed"):
        print("One or both harness runs reported failing checks.")
        return 1

    semantic_a = json.dumps(
        report_a.get("semantic"), sort_keys=True, ensure_ascii=False
    )
    semantic_b = json.dumps(
        report_b.get("semantic"), sort_keys=True, ensure_ascii=False
    )

    env_a = report_a.get("environment", {})
    env_b = report_b.get("environment", {})
    print(
        "Host context A: TZ={tz!s} offset={offset!s}".format(
            tz=env_a.get("tz_env"),
            offset=env_a.get("local_utc_offset_seconds"),
        )
    )
    print(
        "Host context B: TZ={tz!s} offset={offset!s}".format(
            tz=env_b.get("tz_env"),
            offset=env_b.get("local_utc_offset_seconds"),
        )
    )

    if semantic_a == semantic_b:
        print("CROSS-TIMEZONE PROOF: semantic results are byte-identical.")
        return 0

    print("CROSS-TIMEZONE PROOF: MISMATCH between semantic blocks.")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
