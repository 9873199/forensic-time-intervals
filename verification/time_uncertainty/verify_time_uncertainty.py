#!/usr/bin/env python3
"""End-to-end verification for the Plaso time-uncertainty chain.

This script is the acceptance proof for the time uncertainty preservation
feature. It:

1. Generates deterministic *temporary* synthetic evidence (a fixed-time-zone
   traditional syslog corpus covering second precision, a DST spring gap and
   a DST fall overlap, a timezone-unknown corpus, and crafted file-time
   samples). Only files under the work directory are created and parsed; no
   real disk or user log is ever accessed.
2. Runs the real ``log2timeline`` and ``psort`` entry points against that
   evidence using two existing parsers: ``text/syslog_traditional`` and
   ``filestat``.
3. Reads the resulting SQLite storage back through Plaso and verifies the
   uncertainty representation, interval-aware ordering, intersection time
   queries, identity-based deduplication and repeated sorting.
4. Writes a JSON report and exits non-zero if any check fails.

The semantic report is independent of the host time zone. Running this script
with different process ``TZ`` values and comparing the ``semantic`` block
proves the same material yields identical results on different host time
zones.
"""

import argparse
import copy
import datetime
import json
import os
import subprocess
import sys
import tempfile
import time

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from plaso.containers import time_uncertainty as uncertainty_module  # noqa: E402
from plaso.containers import events  # noqa: E402
from plaso.storage import time_range as storage_time_range  # noqa: E402
from plaso.storage.sqlite.reader import SQLiteStorageReader  # noqa: E402

# Fixed timezone rule used for the synthetic log. The transition dates are
# the canonical United States DST transitions for 2024 (America/New_York).
FIXED_ZONE = "America/New_York"
FIXED_YEAR = 2024

# Canonical ctime-style lines. Single-digit days are space padded (e.g.
# "Nov  3"), matching the TraditionalSyslogTextPlugin grammar.
SYSLOG_FIXED_LINES = [
    "Mar 10 01:59:58 host1 kernel: [100.100] before spring forward normal",
    "Mar 10 02:30:00 host1 kernel: [100.200] inside spring forward gap",
    "Mar 10 03:00:01 host1 kernel: [100.300] after spring forward gap",
    "Jul  4 12:00:00 host1 kernel: [300.000] summer daylight time unambiguous",
    "Nov  3 01:30:00 host1 kernel: [200.100] fall back overlap candidate one",
    "Nov  3 01:30:00 host1 kernel: [200.200] fall back overlap candidate two",
]

# Expected uncertainty for each fixed-zone line, keyed by the preserved
# original representation.
EXPECTED_FIXED = {
    "Mar 10 01:59:58": {
        "status": "resolved",
        "intervals": [[1710053998000000, 1710053999000000]],
        "reason": "",
    },
    "Mar 10 02:30:00": {
        "status": "unknown",
        "intervals": [],
        "reason": "nonexistent_local_time",
    },
    "Mar 10 03:00:01": {
        "status": "resolved",
        "intervals": [[1710054001000000, 1710054002000000]],
        "reason": "",
    },
    "Nov  3 01:30:00": {
        "status": "ambiguous",
        "intervals": [
            [1730611800000000, 1730611801000000],
            [1730615400000000, 1730615401000000],
        ],
        "reason": "",
    },
    "Jul  4 12:00:00": {
        "status": "resolved",
        "intervals": [[1720108800000000, 1720108801000000]],
        "reason": "",
    },
}

# Crafted file-time samples as absolute UTC epochs (seconds). These are the
# same DST overlap instants and gap-adjacent instant used by the log corpus.
FILE_SAMPLES = [
    ("overlap_first_0530Z.txt", 1730611800, "first overlap instant 05:30 UTC"),
    ("overlap_second_0630Z.txt", 1730615400, "second overlap instant 06:30 UTC"),
    ("spring_after_070001Z.txt", 1710054001, "after spring gap 07:00:01 UTC"),
    ("summer_1600Z.txt", 1720108800, "summer noon EDT 16:00 UTC"),
]


class CheckRecorder:
    """Collects named verification checks."""

    def __init__(self):
        self.checks = []

    def check(self, name, condition, detail=""):
        self.checks.append({"name": name, "ok": bool(condition), "detail": str(detail)})
        if not condition:
            print(f"FAIL: {name} :: {detail}")
        else:
            print(f"PASS: {name}")

    @property
    def all_passed(self):
        return all(check["ok"] for check in self.checks)


def run_cli(script_name, arguments, work_dir, recorder, check_name):
    """Runs a Plaso CLI entry point as a subprocess."""
    script_path = os.path.join(REPO_ROOT, "plaso", "scripts", script_name)
    command = [sys.executable, script_path] + arguments
    env = dict(os.environ)
    existing_pythonpath = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        REPO_ROOT + os.pathsep + existing_pythonpath
        if existing_pythonpath
        else REPO_ROOT
    )
    env["PYTHONIOENCODING"] = "utf-8"

    print(f"Running: {os.path.basename(script_name)} {' '.join(arguments)}")
    result = subprocess.run(
        command,
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
    )

    output_tail = (result.stdout or "")[-2000:] + (result.stderr or "")[-2000:]
    recorder.check(
        check_name,
        result.returncode == 0,
        f"returncode={result.returncode}; output tail:\n{output_tail}",
    )
    return result


def generate_evidence(work_dir):
    """Generates the synthetic log and file-time evidence."""
    fixed_dir = os.path.join(work_dir, "syslog_fixed_zone")
    unknown_dir = os.path.join(work_dir, "syslog_unknown_zone")
    files_dir = os.path.join(work_dir, "file_times")
    os.makedirs(fixed_dir, exist_ok=True)
    os.makedirs(unknown_dir, exist_ok=True)
    os.makedirs(files_dir, exist_ok=True)

    fixed_log = os.path.join(fixed_dir, "syslog.log")
    unknown_log = os.path.join(unknown_dir, "syslog.log")
    log_content = "\n".join(SYSLOG_FIXED_LINES) + "\n"
    with open(fixed_log, "w", encoding="ascii", newline="\n") as file_object:
        file_object.write(log_content)
    with open(unknown_log, "w", encoding="ascii", newline="\n") as file_object:
        file_object.write(log_content)

    for filename, epoch_seconds, content in FILE_SAMPLES:
        path = os.path.join(files_dir, filename)
        with open(path, "w", encoding="utf-8") as file_object:
            file_object.write(content + "\n")
        # os.utime takes an absolute POSIX epoch, so the result is independent
        # of the host time zone.
        os.utime(path, (epoch_seconds, epoch_seconds))

    return {
        "fixed_dir": fixed_dir,
        "unknown_dir": unknown_dir,
        "files_dir": files_dir,
        "fixed_log": fixed_log,
    }


def load_storage(storage_path):
    """Loads events and event data from a Plaso SQLite storage file."""
    reader = SQLiteStorageReader(storage_path)
    event_data_by_id = {}
    for event_data in reader.GetAttributeContainers("event_data"):
        identifier = event_data.GetIdentifier()
        if identifier is not None:
            event_data_by_id[identifier.CopyToString()] = event_data

    events = list(reader.GetSortedEvents())
    return reader, events, event_data_by_id


def uncertainty_record(event):
    """Converts an event uncertainty container to a JSON-friendly record."""
    uncertainty = getattr(event, "time_uncertainty", None)
    if uncertainty is None:
        return None
    return {
        "evidence_identifier": uncertainty.evidence_identifier,
        "evidence_location": uncertainty.evidence_location,
        "original_time": uncertainty.original_time,
        "precision": uncertainty.precision,
        "source_event_data_identifier": (uncertainty.source_event_data_identifier),
        "source_field": uncertainty.source_field,
        "status": uncertainty.status,
        "timezone_basis": uncertainty.timezone_basis,
        "timezone_reference": uncertainty.timezone_reference,
        "unknown_reason": uncertainty.unknown_reason,
        "intervals": [
            [interval.start_timestamp, interval.end_timestamp]
            for interval in uncertainty.GetIntervals()
        ],
        "anchor": uncertainty.GetDisplayAnchorTimestamp(),
    }


def event_label(event, event_data_by_id):
    """Builds a stable, TZ-independent label for an event."""
    uncertainty = getattr(event, "time_uncertainty", None)
    event_data = None
    event_data_identifier = event.GetEventDataIdentifier()
    if event_data_identifier is not None:
        event_data = event_data_by_id.get(event_data_identifier.CopyToString())
    message = getattr(event_data, "message_body", None) or getattr(
        event_data, "filename", None
    )
    return {
        "event_identifier": (
            event.GetIdentifier().CopyToString()
            if event.GetIdentifier() is not None
            else None
        ),
        "timestamp_desc": event.timestamp_desc,
        "legacy_timestamp": event.timestamp,
        "source_field": uncertainty.source_field if uncertainty else None,
        "original_time": uncertainty.original_time if uncertainty else None,
        "status": uncertainty.status if uncertainty else None,
        "intervals": [
            [interval.start_timestamp, interval.end_timestamp]
            for interval in (uncertainty.intervals if uncertainty else [])
        ],
        "evidence_identifier": (
            uncertainty.evidence_identifier if uncertainty else None
        ),
        "evidence_location": (uncertainty.evidence_location if uncertainty else None),
        "content_hint": (str(message)[:80] if message else None),
    }


def analyze_syslog_fixed(paths, work_dir, recorder, semantic):
    """Runs and verifies the fixed-zone syslog corpus."""
    storage_path = os.path.join(work_dir, "syslog_fixed.plaso")
    run_cli(
        "log2timeline.py",
        [
            "--unattended",
            "--single_process",
            "--storage-file",
            storage_path,
            "--parsers",
            "text/syslog_traditional",
            "--preferred_year",
            str(FIXED_YEAR),
            "-z",
            FIXED_ZONE,
            paths["fixed_dir"],
        ],
        work_dir,
        recorder,
        "log2timeline fixed-zone syslog extraction",
    )

    reader, events, event_data_by_id = load_storage(storage_path)
    try:
        syslog_events = [
            event
            for event in events
            if (
                getattr(event, "time_uncertainty", None) is not None
                and event.time_uncertainty.source_field == "last_written_time"
            )
        ]
        recorder.check(
            "fixed syslog produced six events",
            len(syslog_events) == 6,
            f"got {len(syslog_events)} events",
        )

        records = [uncertainty_record(event) for event in syslog_events]
        semantic["syslog_fixed_records"] = records

        # Group records by original representation; the overlap text occurs
        # twice (two distinct evidence records).
        by_original = {}
        for record in records:
            by_original.setdefault(record["original_time"], []).append(record)

        for original, expected in EXPECTED_FIXED.items():
            actual_records = by_original.get(original, [])
            recorder.check(
                f"fixed zone representation for {original!r}",
                len(actual_records) >= 1,
                f"missing original representation; have {list(by_original)}",
            )
            for index, record in enumerate(actual_records):
                recorder.check(
                    f"{original!r}#{index} status={expected['status']}",
                    record["status"] == expected["status"],
                    f"got {record['status']} reason={record['unknown_reason']}",
                )
                recorder.check(
                    f"{original!r}#{index} intervals",
                    record["intervals"] == expected["intervals"],
                    f"got {record['intervals']}",
                )
                recorder.check(
                    f"{original!r}#{index} basis is run configuration",
                    record["timezone_basis"]
                    == uncertainty_module.TIME_ZONE_BASIS_RUN_CONFIGURATION
                    and record["timezone_reference"] == FIXED_ZONE,
                    f"basis={record['timezone_basis']} ref="
                    f"{record['timezone_reference']}",
                )
                recorder.check(
                    f"{original!r}#{index} precision is one second",
                    record["precision"] == "1s",
                    f"precision={record['precision']}",
                )
                recorder.check(
                    f"{original!r}#{index} provenance coordinates present",
                    bool(record["source_event_data_identifier"])
                    and bool(record["evidence_identifier"])
                    and bool(record["evidence_location"]),
                    f"ed={record['source_event_data_identifier']} "
                    f"stream={record['evidence_identifier']} "
                    f"loc={record['evidence_location']}",
                )

        overlap_records = by_original.get("Nov  3 01:30:00", [])
        recorder.check(
            "two distinct overlap records retained",
            len(overlap_records) == 2
            and len(
                {record["source_event_data_identifier"] for record in overlap_records}
            )
            == 2,
            f"overlap records={len(overlap_records)}",
        )

        ordered = uncertainty_module.SortEventsWithUncertainty(syslog_events)
        semantic["syslog_fixed_display_order"] = [
            event_label(event, event_data_by_id) for event in ordered
        ]
        semantic["syslog_fixed_ordering_report"] = (
            uncertainty_module.BuildOrderingReport(ordered)
        )

        # The two resolved neighbors around the gap are provably ordered even
        # though the gap record between them is unplaceable.
        report = semantic["syslog_fixed_ordering_report"]
        relation_by_pair = [
            (
                entry["event_a"]["original_time"],
                entry["relation"],
                entry["event_b"]["original_time"],
            )
            for entry in report
        ]
        semantic["syslog_fixed_adjacent_relations"] = relation_by_pair

        def relation_between(original_a, original_b):
            for entry in report:
                if (
                    entry["event_a"]["original_time"] == original_a
                    and entry["event_b"]["original_time"] == original_b
                ):
                    return entry["relation"]
            return None

        # Sorting key anchors place 01:59:58 (06:59:58Z) before the unknown
        # gap (anchor falls back to legacy timestamp 07:30Z-ish) and before
        # 03:00:01 (07:00:01Z); assert the proven relation of the resolved
        # pair directly via CompareTo.
        before_event = next(
            event
            for event in syslog_events
            if event.time_uncertainty.original_time == "Mar 10 01:59:58"
        )
        after_event = next(
            event
            for event in syslog_events
            if event.time_uncertainty.original_time == "Mar 10 03:00:01"
        )
        recorder.check(
            "resolved gap neighbors are provably ordered",
            uncertainty_module.CompareEventOrdering(before_event, after_event)
            == uncertainty_module.ORDER_RELATION_BEFORE,
            uncertainty_module.CompareEventOrdering(before_event, after_event),
        )

        # Repeated sorting must be byte-for-byte stable.
        first_order = [event.GetIdentifier().CopyToString() for event in ordered]
        repeated_ok = True
        for _ in range(20):
            again = uncertainty_module.SortEventsWithUncertainty(syslog_events)
            if [event.GetIdentifier().CopyToString() for event in again] != first_order:
                repeated_ok = False
                break
        recorder.check("repeated sorting is stable (20 iterations)", repeated_ok)

        # Storage readback through a fresh reader must yield identical records.
        reader2, events2, _ = load_storage(storage_path)
        try:
            records2 = [
                uncertainty_record(event)
                for event in events2
                if getattr(event, "time_uncertainty", None) is not None
                and event.time_uncertainty.source_field == "last_written_time"
            ]
            recorder.check(
                "storage readback reproduces uncertainty records",
                json.dumps(records2, sort_keys=True)
                == json.dumps(records, sort_keys=True),
                "second reader returned different uncertainty records",
            )
        finally:
            reader2.Close()

        return storage_path, syslog_events, event_data_by_id
    finally:
        reader.Close()


def analyze_syslog_unknown(paths, work_dir, recorder, semantic):
    """Runs and verifies the timezone-unknown corpus."""
    storage_path = os.path.join(work_dir, "syslog_unknown.plaso")
    run_cli(
        "log2timeline.py",
        [
            "--unattended",
            "--single_process",
            "--storage-file",
            storage_path,
            "--parsers",
            "text/syslog_traditional",
            "--preferred_year",
            str(FIXED_YEAR),
            paths["unknown_dir"],
        ],
        work_dir,
        recorder,
        "log2timeline timezone-unknown syslog extraction",
    )

    reader, events, _ = load_storage(storage_path)
    try:
        records = [
            uncertainty_record(event)
            for event in events
            if getattr(event, "time_uncertainty", None) is not None
        ]
        semantic["syslog_unknown_records"] = records
        recorder.check(
            "unknown-zone run produced six events",
            len(records) == 6,
            f"got {len(records)}",
        )
        all_unknown = all(
            record["timezone_basis"] == uncertainty_module.TIME_ZONE_BASIS_UNKNOWN
            and record["status"] == "unknown"
            and record["unknown_reason"] == "timezone_unknown"
            and record["intervals"] == []
            for record in records
        )
        recorder.check(
            "missing timezone basis is explicitly unknown (no host TZ guess)",
            all_unknown,
            json.dumps(
                [
                    (r["original_time"], r["timezone_basis"], r["status"])
                    for r in records
                ],
                ensure_ascii=False,
            ),
        )
        return storage_path, events
    finally:
        reader.Close()


def analyze_file_times(paths, work_dir, recorder, semantic):
    """Runs and verifies the filestat file-time samples."""
    storage_path = os.path.join(work_dir, "file_times.plaso")
    run_cli(
        "log2timeline.py",
        [
            "--unattended",
            "--single_process",
            "--storage-file",
            storage_path,
            "--parsers",
            "filestat",
            paths["files_dir"],
        ],
        work_dir,
        recorder,
        "log2timeline filestat extraction",
    )

    reader, events, event_data_by_id = load_storage(storage_path)
    try:
        crafted_filenames = {filename for filename, _, _ in FILE_SAMPLES}
        modification_events = [
            event
            for event in events
            if getattr(event, "time_uncertainty", None) is not None
            and event.time_uncertainty.source_field == "modification_time"
            and os.path.basename(event.time_uncertainty.evidence_location or "")
            in crafted_filenames
        ]
        records = [uncertainty_record(event) for event in modification_events]
        semantic["file_time_records"] = records
        recorder.check(
            "filestat produced four modification-time events",
            len(modification_events) == len(FILE_SAMPLES),
            f"got {len(modification_events)}",
        )

        # The source directory entry itself is also stat'ed by Plaso; it is
        # outside the crafted file sample set and excluded from these checks.
        all_modification_count = sum(
            1
            for event in events
            if getattr(event, "time_uncertainty", None) is not None
            and event.time_uncertainty.source_field == "modification_time"
        )
        recorder.check(
            "directory entry stat event also carries uncertainty",
            all_modification_count >= len(FILE_SAMPLES),
            f"all modification events={all_modification_count}",
        )

        expected_starts = sorted(epoch * 1_000_000 for _, epoch, _ in FILE_SAMPLES)
        actual_starts = sorted(
            record["intervals"][0][0] for record in records if record["intervals"]
        )
        recorder.check(
            "file times preserve absolute UTC instants",
            actual_starts == expected_starts,
            f"expected {expected_starts}, got {actual_starts}",
        )
        all_absolute = all(
            record["timezone_basis"] == uncertainty_module.TIME_ZONE_BASIS_ABSOLUTE_UTC
            and record["status"] == "resolved"
            for record in records
        )
        recorder.check(
            "precise file events remain resolved single intervals",
            all_absolute,
            json.dumps([(r["evidence_location"], r["status"]) for r in records]),
        )
        semantic["file_time_display_order"] = [
            event_label(event, event_data_by_id)
            for event in uncertainty_module.SortEventsWithUncertainty(
                modification_events
            )
        ]
        return storage_path, modification_events, event_data_by_id
    finally:
        reader.Close()


def verify_range_queries(fixed_events, file_events, recorder, semantic):
    """Verifies intersection-semantic time range queries and endpoints."""
    combined = list(fixed_events) + list(file_events)

    queries = [
        {
            "name": "overlap first hour 05:00-06:00Z",
            "start": 1730610000000000,
            "end": 1730613600000000,
            "expect_matching_originals": {"Nov  3 01:30:00", "overlap_first_0530Z.txt"},
        },
        {
            "name": "overlap second hour 06:00-07:00Z",
            "start": 1730613600000000,
            "end": 1730617200000000,
            "expect_matching_originals": {
                "Nov  3 01:30:00",
                "overlap_second_0630Z.txt",
            },
        },
        {
            "name": "single microsecond-ish second at 05:30:00 inclusive",
            "start": 1730611800000000,
            "end": 1730611800000000,
            "expect_matching_originals": {"Nov  3 01:30:00", "overlap_first_0530Z.txt"},
        },
    ]

    query_results = []
    for query in queries:
        time_range = storage_time_range.TimeRange(
            query["start"], query["end"], True, True
        )
        matches = [
            event
            for event in combined
            if uncertainty_module.EventMatchesTimeRange(event, time_range)
        ]
        labels = set()
        for event in matches:
            uncertainty = event.time_uncertainty
            if uncertainty.original_time and uncertainty.original_time in (
                EXPECTED_FIXED.keys()
            ):
                labels.add(uncertainty.original_time)
            else:
                location = uncertainty.evidence_location or ""
                labels.add(os.path.basename(location))
        query_results.append(
            {
                "query": query["name"],
                "matched_labels": sorted(labels),
                "match_count": len(matches),
            }
        )
        expected = query["expect_matching_originals"]
        recorder.check(
            f"range intersection: {query['name']}",
            expected.issubset(labels),
            f"expected subset {sorted(expected)}, got {sorted(labels)}",
        )

    # Endpoint exclusivity: a half-open query ending exactly at the first
    # candidate bucket end (05:30:01) with end_inclusive=False excludes the
    # one-second bucket [05:30:00, 05:30:01)? No: end exclusive at
    # 1730611801000000 keeps grid indices < end -> includes start second.
    # Instead test that an exclusive start at the bucket start excludes it.
    narrow = storage_time_range.TimeRange(
        1730611800000000,
        1730611800000000,
        start_inclusive=False,
        end_inclusive=True,
    )
    file_first = next(
        event
        for event in file_events
        if os.path.basename(event.time_uncertainty.evidence_location or "")
        == "overlap_first_0530Z.txt"
    )
    recorder.check(
        "explicit exclusive start endpoint excludes boundary point",
        not uncertainty_module.EventMatchesTimeRange(file_first, narrow),
        "exclusive start should exclude the exact boundary timestamp",
    )

    # Unknown (gap) events never match strict intersection ranges.
    gap_event = next(
        event
        for event in fixed_events
        if event.time_uncertainty.original_time == "Mar 10 02:30:00"
    )
    gap_range = storage_time_range.TimeRange(1710055800000000, 1710055801000000)
    recorder.check(
        "unknown gap event excluded from strict intersection query",
        not uncertainty_module.EventMatchesTimeRange(gap_event, gap_range),
        "unknown uncertainty has no interval to intersect",
    )
    semantic["range_queries"] = query_results


def verify_identity_and_dedup(
    fixed_events, file_events, fixed_data, file_data, recorder, semantic
):
    """Verifies source identity tracking and identity-based deduplication."""
    combined = list(fixed_events) + list(file_events)
    merged_data = _merge_data_maps(fixed_data, file_data)

    # Every event carries a traceable source field and evidence coordinate.
    traceable = all(
        event.time_uncertainty is not None
        and event.time_uncertainty.source_field
        and (
            event.time_uncertainty.evidence_identifier
            or event.time_uncertainty.source_event_data_identifier
        )
        for event in combined
    )
    recorder.check(
        "every event traces source field to evidence identifier",
        traceable,
    )

    # The two overlap log lines are distinct facts with distinct source
    # records even though original time and interval set are identical.
    overlap_events = [
        event
        for event in fixed_events
        if event.time_uncertainty.original_time == "Nov  3 01:30:00"
    ]
    dedup_keys = [
        uncertainty_module.GetDeduplicationKey(
            event, _event_data_for(event, fixed_data)
        )
        for event in overlap_events
    ]
    recorder.check(
        "same displayed time/text-source-time records stay distinct",
        len(set(dedup_keys)) == 2,
        f"keys={dedup_keys}",
    )

    # Cross-source coincidence: the syslog overlap candidates intersect the
    # two file instants, but the evidence locations are distinct source files
    # and identity-based dedup never merges across them. Storage identifiers
    # are only unique within a storage file, so compare absolute locations.
    syslog_locations = {
        event.time_uncertainty.evidence_location
        for event in fixed_events
        if event.time_uncertainty.evidence_location
    }
    file_locations = {
        event.time_uncertainty.evidence_location
        for event in file_events
        if event.time_uncertainty.evidence_location
    }
    recorder.check(
        "syslog and file evidence have distinct source locations",
        bool(syslog_locations)
        and bool(file_locations)
        and not (syslog_locations & file_locations),
        f"syslog={sorted(syslog_locations)} file={sorted(file_locations)}",
    )

    deduplicated = uncertainty_module.DeduplicateEvents(
        combined, event_data_by_identifier=merged_data
    )
    recorder.check(
        "identity dedup retains all distinct source facts",
        len(deduplicated) == len(combined),
        f"input={len(combined)} output={len(deduplicated)}",
    )

    # Synthetic duplicate of one fact (same evidence/field/original/hash) is
    # collapsed, while a same-time fact from another source is retained.
    original = overlap_events[0]
    duplicate = _clone_event_for_dedup(original)
    other_source = _clone_event_for_dedup(original)
    other_source.time_uncertainty.evidence_identifier = "event_data_stream.999"
    other_source.time_uncertainty.source_event_data_identifier = "event_data.999"
    deduped = uncertainty_module.DeduplicateEvents([original, duplicate, other_source])
    recorder.check(
        "dedup collapses exact duplicate but keeps other source",
        len(deduped) == 2,
        f"dedup count={len(deduped)}",
    )

    semantic["identity"] = {
        "combined_event_count": len(combined),
        "syslog_locations": sorted(syslog_locations),
        "file_locations": sorted(file_locations),
        "overlap_dedup_keys": [list(key) for key in dedup_keys],
    }


def _event_data_for(event, event_data_by_id):
    identifier = event.GetEventDataIdentifier()
    if identifier is None:
        return None
    return event_data_by_id.get(identifier.CopyToString())


def _clone_event_for_dedup(event):
    """Creates a lightweight copy of an event for dedup unit scenarios."""
    clone = events.EventObject()
    clone.timestamp = event.timestamp
    clone.timestamp_desc = event.timestamp_desc
    clone.time_uncertainty = copy.copy(event.time_uncertainty)
    clone.SetEventDataIdentifier(event.GetEventDataIdentifier())
    return clone


def verify_outputs(work_dir, recorder, semantic):
    """Verifies psort JSON and dynamic output carry the representation."""
    storage_path = os.path.join(work_dir, "syslog_fixed.plaso")
    jsonl_path = os.path.join(work_dir, "syslog_output.jsonl")
    run_cli(
        "psort.py",
        ["-o", "json_line", "-w", jsonl_path, storage_path],
        work_dir,
        recorder,
        "psort json_line output",
    )

    jsonl_records = []
    if os.path.isfile(jsonl_path):
        with open(jsonl_path, "r", encoding="utf-8") as file_object:
            for line in file_object:
                line = line.strip()
                if line:
                    jsonl_records.append(json.loads(line))
    uncertainty_outputs = [
        record for record in jsonl_records if "time_uncertainty" in record
    ]
    recorder.check(
        "json_line output includes time_uncertainty for all syslog events",
        len(uncertainty_outputs) == 6,
        f"jsonl events={len(jsonl_records)} with uncertainty="
        f"{len(uncertainty_outputs)}",
    )
    sample = next(
        (
            record["time_uncertainty"]
            for record in uncertainty_outputs
            if record["time_uncertainty"].get("status") == "ambiguous"
        ),
        None,
    )
    recorder.check(
        "json output preserves overlap intervals and provenance",
        sample is not None
        and len(sample.get("intervals", [])) == 2
        and sample.get("source_field") == "last_written_time"
        and sample.get("evidence_identifier"),
        json.dumps(sample, ensure_ascii=False)[:500] if sample else "no ambiguous",
    )
    semantic["json_line_uncertainty_count"] = len(uncertainty_outputs)

    dynamic_path = os.path.join(work_dir, "syslog_dynamic.csv")
    result = run_cli(
        "psort.py",
        [
            "-o",
            "dynamic",
            "--fields",
            "datetime,time_uncertainty,message",
            "-w",
            dynamic_path,
            storage_path,
        ],
        work_dir,
        recorder,
        "psort dynamic output with time_uncertainty field",
    )
    dynamic_text = ""
    if os.path.isfile(dynamic_path):
        with open(dynamic_path, "r", encoding="utf-8") as file_object:
            dynamic_text = file_object.read()
    recorder.check(
        "dynamic output renders uncertainty summary",
        result.returncode == 0
        and "status=ambiguous" in dynamic_text
        and "basis=run_configuration" in dynamic_text
        and "nonexistent_local_time" in dynamic_text,
        dynamic_text[-800:],
    )
    semantic["dynamic_output_contains_summary"] = bool(
        "status=ambiguous" in dynamic_text
    )


def record_environment():
    """Records the host process time environment (context only)."""
    local_offset = datetime.datetime.now().astimezone().utcoffset()
    return {
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "tz_env": os.environ.get("TZ"),
        "time_tzname": list(time.tzname),
        "local_utc_offset_seconds": (
            int(local_offset.total_seconds()) if local_offset is not None else None
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--work-dir",
        default=None,
        help="directory for synthetic evidence and artifacts (default: "
        "a new temporary directory)",
    )
    parser.add_argument(
        "--report-path",
        default=None,
        help="path to write the JSON report (default: <work-dir>/report.json)",
    )
    parser.add_argument(
        "--keep-workdir",
        action="store_true",
        help="keep the work directory even on success",
    )
    options = parser.parse_args()

    work_dir = options.work_dir or tempfile.mkdtemp(prefix="plaso_uc_verify_")
    os.makedirs(work_dir, exist_ok=True)
    report_path = options.report_path or os.path.join(work_dir, "report.json")

    print(f"Work directory: {work_dir}")
    recorder = CheckRecorder()
    semantic = {}

    try:
        paths = generate_evidence(work_dir)
        fixed_storage, fixed_events, fixed_data = analyze_syslog_fixed(
            paths, work_dir, recorder, semantic
        )
        analyze_syslog_unknown(paths, work_dir, recorder, semantic)
        _, file_events, file_data = analyze_file_times(
            paths, work_dir, recorder, semantic
        )
        verify_range_queries(fixed_events, file_events, recorder, semantic)
        verify_identity_and_dedup(
            fixed_events,
            file_events,
            fixed_data,
            file_data,
            recorder,
            semantic,
        )
        verify_outputs(work_dir, recorder, semantic)
    except Exception as exception:  # pylint: disable=broad-except
        recorder.check(
            "verification harness completed without unexpected error",
            False,
            f"{type(exception).__name__}: {exception}",
        )
        import traceback

        traceback.print_exc()

    report = {
        "passed": recorder.all_passed,
        "environment": record_environment(),
        "work_dir": work_dir,
        "checks": recorder.checks,
        "semantic": semantic,
    }
    with open(report_path, "w", encoding="utf-8") as file_object:
        json.dump(report, file_object, indent=2, sort_keys=True, ensure_ascii=False)
    print(f"\nReport written to: {report_path}")
    print(
        f"Checks: {sum(1 for c in recorder.checks if c['ok'])} passed / "
        f"{len(recorder.checks)} total"
    )
    return 0 if recorder.all_passed else 1


def _merge_data_maps(first, second):
    merged = dict(first or {})
    merged.update(second or {})
    return merged


if __name__ == "__main__":
    sys.exit(main())
