# Time uncertainty chain — end-to-end verification

This directory contains the acceptance harness for the time-uncertainty
preservation feature added to Plaso at commit
`70faaf25e3ca2e9b602cf3920f8e34fd0e469ea8`.

The feature keeps the evidence that a single microsecond timestamp destroys:
the original source time representation, the source time-zone basis, the
precision and the derivable UTC interval(s). A DST overlap can produce two
candidate intervals; a DST gap or a missing time-zone basis is explicitly
marked `unknown`. The host time zone and the rules of the execution day are
never used to complete an ambiguous value.

## What the harness does

`verify_time_uncertainty.py` generates deterministic **temporary** evidence
(under `--work-dir`, defaulting to a new directory under the system temp
path) and runs the real Plaso entry points against it:

- `text/syslog_traditional` on a fixed `America/New_York`, year 2024 corpus
  covering second precision, the 2024-03-10 spring-forward gap
  (`02:30:00`), the 2024-11-03 fall-back overlap (`01:30:00`, two distinct
  records) and an unambiguous summer time;
- the same year-less local-time corpus **without** `-z`, proving that a
  missing time-zone basis is recorded as `unknown` instead of being silently
  taken from the host;
- `filestat` on crafted files whose modification times are set to fixed UTC
  epochs (including the two overlap instants), exercising the precise
  absolute-time path and storage readback.

It then reads the `.plaso` SQLite storage back and checks 64 assertions:
interval values and statuses, provenance coordinates
(`source_field`, EventData/EventDataStream identifiers and evidence
location), storage round-trip equality, interval-intersection range queries
with explicit endpoints, proven-order vs unproven-overlap ordering labels,
20 repeated stable sorts, identity-based deduplication that never merges
different sources, and JSON/dynamic output rendering.

Only files inside the temporary work directory are created and parsed; no
real disk image or user log is touched.

## Run it

From the repository root (the active Plaso environment must have the
dependencies installed):

```powershell
python verification\time_uncertainty\verify_time_uncertainty.py `
  --work-dir $env:TEMP\plaso_uc_verify `
  --report-path $env:TEMP\plaso_uc_verify\report.json
```

Exit code `0` means every check passed; the full structured report is written
to `report.json`.

## Cross-host-timezone proof

```powershell
./verification/time_uncertainty/run_cross_tz_proof.ps1
```

This runs the same material through the harness twice against the **same**
evidence path, once with the process local timezone forced to `UTC0`
(observed offset `+00:00`) and once with `PST8PDT,M3.2.0/2,M11.1.0/2`
(observed offset `-08:00` in December), then compares the `semantic`
report blocks with `compare_reports.py`. In the reference run both harness
runs reported `64 passed / 64 total` and the semantic blocks were exactly
identical.

You can also compare two existing reports directly:

```powershell
python verification\time_uncertainty\compare_reports.py report_utc.json report_pacific.json
```

## Unit tests

```powershell
python -m pytest tests/containers/time_uncertainty.py -q
```

The new tests cover interval algebra and endpoint semantics, DST gap /
overlap / unknown-basis construction, explicit offsets and absolute POSIX
times, relation ordering, range intersection, SQLite serialization
round-trip, the timeliner integration and identity deduplication.

## Implementation map

- `plaso/containers/time_uncertainty.py` — `TimeInterval`,
  `TimeUncertainty` container/schema, the explicit-basis builder, ordering
  relations, display sort key, range matcher and identity dedup.
- `plaso/containers/events.py` — `EventObject.time_uncertainty` schema field
  and uncertainty-aware `__lt__`.
- `plaso/engine/timeliner.py` — builds and attaches the representation for
  every mapped time attribute with the source field and evidence
  coordinates, using an explicit time-zone basis.
- `plaso/storage/time_range.py` — open bounds and explicit endpoint
  inclusivity.
- `plaso/storage/sqlite/sqlite_file.py` and
  `plaso/storage/fake/fake_store.py` — intersection-semantic event range
  filtering and schema-tolerant reads (older storage files without the new
  column keep working).
- `plaso/storage/serializers.py` and `plaso/serializer/json_serializer.py`
  — JSON (de)serialization for `TimeUncertainty` / `TimeInterval`.
- `plaso/output/shared_json.py`, `plaso/output/formatting_helper.py`,
  `plaso/output/dynamic.py`, `plaso/output/l2t_csv.py` — output carries the
  full structure (JSON) or a compact summary (DSV/dynamic).
- `plaso/parsers/text_plugins/syslog.py` and `plaso/parsers/filestat.py` —
  the two existing parsers attach the original source time representation
  as provenance.
