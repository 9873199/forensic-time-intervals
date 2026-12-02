#!/usr/bin/env python3
"""Tests for the time uncertainty representation and interval ordering."""

import os
import unittest

import pytz

from dfdatetime import posix_time as dfdatetime_posix_time
from dfdatetime import time_elements as dfdatetime_time_elements

from plaso.containers import events
from plaso.containers import time_uncertainty
from plaso.storage import time_range as storage_time_range
from plaso.storage.fake import writer as fake_writer
from plaso.storage.sqlite import reader as sqlite_reader
from plaso.storage.sqlite import writer as sqlite_writer

from tests import test_lib as shared_test_lib

_NEW_YORK = pytz.timezone("America/New_York")


def _BuildLocalUncertainty(year, month, day, hour, minute, second, basis=None):
    """Builds uncertainty for a naive local time in America/New_York."""
    date_time = dfdatetime_time_elements.TimeElements(
        time_elements_tuple=(year, month, day, hour, minute, second)
    )
    date_time.is_local_time = True
    if basis is None:
        basis = time_uncertainty.TimeZoneBasis(
            time_uncertainty.TIME_ZONE_BASIS_RUN_CONFIGURATION,
            "America/New_York",
            _NEW_YORK,
        )
    return time_uncertainty.BuildTimeUncertainty(
        date_time, "last_written_time", basis, original_time="raw local time"
    )


class PrecisionToMicrosecondsTest(shared_test_lib.BaseTestCase):
    """Tests the PrecisionToMicroseconds function."""

    def testKnownPrecisions(self):
        """Tests precision identifiers map to expected bucket widths."""
        self.assertEqual(time_uncertainty.PrecisionToMicroseconds("1s"), 1_000_000)
        self.assertEqual(time_uncertainty.PrecisionToMicroseconds("1ms"), 1_000)
        self.assertEqual(time_uncertainty.PrecisionToMicroseconds("1us"), 1)
        self.assertEqual(time_uncertainty.PrecisionToMicroseconds("1ns"), 1)
        self.assertEqual(time_uncertainty.PrecisionToMicroseconds(None), 1_000_000)


class TimeIntervalTest(shared_test_lib.BaseTestCase):
    """Tests the TimeInterval class."""

    def testIntersectionAndOrdering(self):
        """Tests intersection and disjoint ordering semantics."""
        interval_a = time_uncertainty.TimeInterval(100, 200)
        interval_b = time_uncertainty.TimeInterval(150, 250)
        interval_touch = time_uncertainty.TimeInterval(
            200, 300, start_inclusive=True, end_inclusive=True
        )
        interval_a_inclusive_end = time_uncertainty.TimeInterval(
            100, 200, end_inclusive=True
        )
        interval_e = time_uncertainty.TimeInterval(201, 300)

        self.assertTrue(interval_a.Intersects(interval_b))
        # Half-open bucket [100, 200) and a range starting at inclusive 200
        # do not share a microsecond, but their order is still provable.
        self.assertFalse(interval_a.Intersects(interval_touch))
        self.assertTrue(interval_a.IsBefore(interval_touch))
        # When both intervals include the boundary microsecond they intersect.
        self.assertTrue(interval_a_inclusive_end.Intersects(interval_touch))
        self.assertTrue(interval_a.IsBefore(interval_e))
        self.assertTrue(interval_e.IsAfter(interval_a))

    def testInvalidInterval(self):
        """Tests that a badly formed interval raises."""
        with self.assertRaises(ValueError):
            time_uncertainty.TimeInterval(300, 200)

    def testDictRoundTrip(self):
        """Tests dictionary serialization round trip."""
        interval = time_uncertainty.TimeInterval(
            1730611800000000,
            1730611801000000,
            start_inclusive=True,
            end_inclusive=False,
        )
        restored = time_uncertainty.TimeInterval.FromDict(interval.ToDict())
        self.assertEqual(restored, interval)


class BuildTimeUncertaintyTest(shared_test_lib.BaseTestCase):
    """Tests the BuildTimeUncertainty factory."""

    def testSecondPrecisionNormalTime(self):
        """Tests an unambiguous second-precision local time."""
        uncertainty = _BuildLocalUncertainty(2024, 3, 10, 1, 59, 58)
        self.assertEqual(
            uncertainty.status,
            time_uncertainty.TIME_UNCERTAINTY_STATUS_RESOLVED,
        )
        self.assertEqual(len(uncertainty.intervals), 1)
        interval = uncertainty.intervals[0]
        # 2024-03-10 01:59:58 EST (UTC-5) -> 06:59:58 UTC.
        self.assertEqual(interval.start_timestamp, 1710053998000000)
        self.assertEqual(interval.end_timestamp, 1710053999000000)
        self.assertEqual(
            uncertainty.timezone_basis,
            time_uncertainty.TIME_ZONE_BASIS_RUN_CONFIGURATION,
        )
        self.assertEqual(uncertainty.timezone_reference, "America/New_York")
        self.assertEqual(uncertainty.precision, "1s")
        self.assertEqual(uncertainty.source_field, "last_written_time")
        self.assertEqual(uncertainty.original_time, "raw local time")

    def testDstSpringGapIsUnknown(self):
        """Tests that a nonexistent DST gap local time is marked unknown."""
        uncertainty = _BuildLocalUncertainty(2024, 3, 10, 2, 30, 0)
        self.assertEqual(
            uncertainty.status,
            time_uncertainty.TIME_UNCERTAINTY_STATUS_UNKNOWN,
        )
        self.assertEqual(
            uncertainty.unknown_reason,
            time_uncertainty.UNKNOWN_REASON_NONEXISTENT_LOCAL_TIME,
        )
        self.assertEqual(uncertainty.intervals, [])

    def testDstFallOverlapHasTwoIntervals(self):
        """Tests that a DST overlap yields two candidate UTC intervals."""
        uncertainty = _BuildLocalUncertainty(2024, 11, 3, 1, 30, 0)
        self.assertEqual(
            uncertainty.status,
            time_uncertainty.TIME_UNCERTAINTY_STATUS_AMBIGUOUS,
        )
        self.assertEqual(len(uncertainty.intervals), 2)
        starts = sorted(interval.start_timestamp for interval in uncertainty.intervals)
        # 01:30 EDT (UTC-4) -> 05:30 UTC; 01:30 EST (UTC-5) -> 06:30 UTC.
        self.assertEqual(
            starts,
            [1730611800000000, 1730615400000000],
        )
        for interval in uncertainty.intervals:
            self.assertEqual(
                interval.end_timestamp - interval.start_timestamp,
                1_000_000,
            )

    def testUnknownTimeZoneBasis(self):
        """Tests that a missing time zone basis is not guessed."""
        date_time = dfdatetime_time_elements.TimeElements(
            time_elements_tuple=(2024, 11, 3, 1, 30, 0)
        )
        date_time.is_local_time = True
        uncertainty = time_uncertainty.BuildTimeUncertainty(
            date_time,
            "last_written_time",
            time_uncertainty.TimeZoneBasis(time_uncertainty.TIME_ZONE_BASIS_UNKNOWN),
        )
        self.assertEqual(
            uncertainty.status,
            time_uncertainty.TIME_UNCERTAINTY_STATUS_UNKNOWN,
        )
        self.assertEqual(
            uncertainty.unknown_reason,
            time_uncertainty.UNKNOWN_REASON_TIME_ZONE,
        )
        self.assertEqual(uncertainty.intervals, [])

    def testExplicitOffset(self):
        """Tests a source-provided numeric offset."""
        date_time = dfdatetime_time_elements.TimeElementsInMicroseconds(
            time_elements_tuple=(2024, 11, 3, 5, 30, 0, 0),
            time_zone_offset=0,
        )
        uncertainty = time_uncertainty.BuildTimeUncertainty(
            date_time,
            "timestamp",
            time_uncertainty.TimeZoneBasis(
                time_uncertainty.TIME_ZONE_BASIS_EXPLICIT_OFFSET,
                "UTC+00:00",
            ),
        )
        self.assertEqual(
            uncertainty.status,
            time_uncertainty.TIME_UNCERTAINTY_STATUS_RESOLVED,
        )
        self.assertEqual(uncertainty.intervals[0].start_timestamp, 1730611800000000)

    def testAbsolutePosixTime(self):
        """Tests a precise absolute POSIX file time."""
        date_time = dfdatetime_posix_time.PosixTimeInNanoseconds(
            timestamp=1730611800000000000
        )
        uncertainty = time_uncertainty.BuildTimeUncertainty(
            date_time,
            "modification_time",
            time_uncertainty.TimeZoneBasis(
                time_uncertainty.TIME_ZONE_BASIS_ABSOLUTE_UTC, "UTC"
            ),
        )
        self.assertEqual(
            uncertainty.status,
            time_uncertainty.TIME_UNCERTAINTY_STATUS_RESOLVED,
        )
        self.assertEqual(uncertainty.intervals[0].start_timestamp, 1730611800000000)

    def testParserProvenanceIsRetained(self):
        """Tests parser-attached original representation is used."""
        date_time = dfdatetime_time_elements.TimeElements(
            time_elements_tuple=(2024, 3, 10, 2, 30, 0)
        )
        time_uncertainty.SetTimeSourceProvenance(
            date_time,
            original_time="Mar 10 02:30:00",
            source_format="text/syslog_traditional",
        )
        provenance = time_uncertainty.GetTimeSourceProvenance(date_time)
        self.assertIsNotNone(provenance)
        self.assertEqual(provenance.original_time, "Mar 10 02:30:00")


class TimeUncertaintyRelationTest(shared_test_lib.BaseTestCase):
    """Tests interval-set ordering relations and range queries."""

    def setUp(self):
        super().setUp()
        self.overlap = _BuildLocalUncertainty(2024, 11, 3, 1, 30, 0)
        self.file_first = time_uncertainty.BuildTimeUncertainty(
            dfdatetime_posix_time.PosixTimeInMicroseconds(timestamp=1730611800000000),
            "modification_time",
            time_uncertainty.TimeZoneBasis(
                time_uncertainty.TIME_ZONE_BASIS_ABSOLUTE_UTC, "UTC"
            ),
        )
        self.file_second = time_uncertainty.BuildTimeUncertainty(
            dfdatetime_posix_time.PosixTimeInMicroseconds(timestamp=1730615400000000),
            "modification_time",
            time_uncertainty.TimeZoneBasis(
                time_uncertainty.TIME_ZONE_BASIS_ABSOLUTE_UTC, "UTC"
            ),
        )
        self.gap = _BuildLocalUncertainty(2024, 3, 10, 2, 30, 0)

    def testDisjointIntervalsProveOrder(self):
        """Tests that disjoint interval sets yield proven ordering."""
        self.assertEqual(
            self.file_first.CompareTo(self.file_second),
            time_uncertainty.ORDER_RELATION_BEFORE,
        )
        self.assertEqual(
            self.file_second.CompareTo(self.file_first),
            time_uncertainty.ORDER_RELATION_AFTER,
        )

    def testOverlappingSetsAreUnproven(self):
        """Tests that an overlap candidate set intersects precise points."""
        self.assertEqual(
            self.overlap.CompareTo(self.file_first),
            time_uncertainty.ORDER_RELATION_OVERLAP,
        )
        self.assertEqual(
            self.overlap.CompareTo(self.file_second),
            time_uncertainty.ORDER_RELATION_OVERLAP,
        )

    def testUnknownCannotOrder(self):
        """Tests that unknown uncertainty yields an unknown relation."""
        self.assertEqual(
            self.gap.CompareTo(self.file_first),
            time_uncertainty.ORDER_RELATION_UNKNOWN,
        )

    def testRangeIntersectionSemantics(self):
        """Tests range queries use intersection with explicit endpoints."""
        # Narrow inclusive range around the first overlap instant.
        self.assertTrue(
            self.overlap.IntersectsTimeRange(
                1730611800000000, 1730611800000000, True, True
            )
        )
        # Range covering the second candidate hour.
        self.assertTrue(
            self.overlap.IntersectsTimeRange(1730613600000000, 1730617200000000)
        )
        # Range far away does not intersect.
        self.assertFalse(
            self.overlap.IntersectsTimeRange(1700000000000000, 1700000100000000)
        )
        # Unknown values never match strict interval intersection.
        self.assertFalse(
            self.gap.IntersectsTimeRange(1710055800000000, 1710055801000000)
        )
        # Open-ended range.
        self.assertTrue(
            self.file_first.IntersectsTimeRange(
                start_timestamp=None, end_timestamp=1730611801000000
            )
        )

    def testEventMatchesTimeRangeLegacyAndUncertain(self):
        """Tests the event-level range matcher."""
        uncertain_event = events.EventObject()
        uncertain_event.timestamp = 1730611800000000
        uncertain_event.time_uncertainty = self.overlap

        legacy_event = events.EventObject()
        legacy_event.timestamp = 1730611800000000

        time_range = storage_time_range.TimeRange(1730613600000000, 1730617200000000)
        self.assertTrue(
            time_uncertainty.EventMatchesTimeRange(uncertain_event, time_range)
        )
        # Legacy point at 05:30 is outside the 06:00-07:00 range.
        self.assertFalse(
            time_uncertainty.EventMatchesTimeRange(legacy_event, time_range)
        )

        self.assertTrue(time_uncertainty.EventMatchesTimeRange(uncertain_event, None))


class EventOrderingTest(shared_test_lib.BaseTestCase):
    """Tests uncertainty-aware event sorting and comparison."""

    def _MakeEvent(self, timestamp, uncertainty=None, desc="Time"):
        event = events.EventObject()
        event.timestamp = timestamp
        event.timestamp_desc = desc
        event.time_uncertainty = uncertainty
        return event

    def testRepeatedSortIsStable(self):
        """Tests that repeated uncertainty-aware sorts are identical."""
        overlap = _BuildLocalUncertainty(2024, 11, 3, 1, 30, 0)
        events_list = [
            self._MakeEvent(1730615400000000, overlap),
            self._MakeEvent(1730611800000000, overlap),
            self._MakeEvent(
                1710054001000000, _BuildLocalUncertainty(2024, 3, 10, 3, 0, 1)
            ),
            self._MakeEvent(
                1710053998000000, _BuildLocalUncertainty(2024, 3, 10, 1, 59, 58)
            ),
        ]
        first_order = [
            event.GetIdentifier().CopyToString()
            for event in time_uncertainty.SortEventsWithUncertainty(events_list)
        ]
        for _ in range(10):
            order = [
                event.GetIdentifier().CopyToString()
                for event in time_uncertainty.SortEventsWithUncertainty(events_list)
            ]
            self.assertEqual(order, first_order)

    def testLegacyComparisonPreserved(self):
        """Tests that events without uncertainty keep legacy comparison."""
        event_a = self._MakeEvent(100, desc="A")
        event_b = self._MakeEvent(200, desc="B")
        self.assertTrue(event_a < event_b)
        self.assertFalse(event_b < event_a)

    def testOrderingReportRelations(self):
        """Tests the adjacent-pair ordering report labels."""
        before = self._MakeEvent(
            1710053998000000, _BuildLocalUncertainty(2024, 3, 10, 1, 59, 58)
        )
        after = self._MakeEvent(
            1710054001000000, _BuildLocalUncertainty(2024, 3, 10, 3, 0, 1)
        )
        ordered = time_uncertainty.SortEventsWithUncertainty([after, before])
        report = time_uncertainty.BuildOrderingReport(ordered)
        self.assertEqual(len(report), 1)
        self.assertEqual(
            report[0]["relation"],
            time_uncertainty.ORDER_RELATION_BEFORE,
        )


class TimeRangeEndpointTest(shared_test_lib.BaseTestCase):
    """Tests endpoint semantics of the storage TimeRange."""

    def testOpenBoundsAndInclusivity(self):
        """Tests open bounds and explicit endpoint flags."""
        time_range = storage_time_range.TimeRange(
            100, 200, start_inclusive=True, end_inclusive=False
        )
        self.assertTrue(time_range.ContainsTimestamp(100))
        self.assertTrue(time_range.ContainsTimestamp(199))
        self.assertFalse(time_range.ContainsTimestamp(200))
        self.assertEqual(time_range.duration, 100)

        inclusive = storage_time_range.TimeRange(100, 200)
        self.assertTrue(inclusive.ContainsTimestamp(200))

        open_ended = storage_time_range.TimeRange(None, 200)
        self.assertIsNone(open_ended.start_timestamp)
        self.assertIsNone(open_ended.duration)
        self.assertTrue(open_ended.ContainsTimestamp(-(10**12)))
        self.assertFalse(open_ended.ContainsTimestamp(201))

        with self.assertRaises(ValueError):
            storage_time_range.TimeRange(None, None)


class DeduplicationTest(shared_test_lib.BaseTestCase):
    """Tests identity-based deduplication."""

    def _MakeEvent(self, evidence_identifier, original_time, values_hash=None):
        uncertainty = time_uncertainty.TimeUncertainty()
        uncertainty.evidence_identifier = evidence_identifier
        uncertainty.source_event_data_identifier = evidence_identifier
        uncertainty.source_field = "last_written_time"
        uncertainty.original_time = original_time
        uncertainty.status = time_uncertainty.TIME_UNCERTAINTY_STATUS_RESOLVED
        uncertainty.AddInterval(time_uncertainty.TimeInterval(100, 200))
        event = events.EventObject()
        event.timestamp = 100
        event.timestamp_desc = "Content Modification Time"
        event.time_uncertainty = uncertainty
        if values_hash is not None:
            event_data = events.EventData(data_type="syslog:line")
            event_data._event_values_hash = values_hash
            event.SetEventDataIdentifier(event_data.GetIdentifier())
            return event, event_data
        return event, None

    def testDistinctSourcesNotMerged(self):
        """Tests that coincident times from different sources are kept."""
        event_a, data_a = self._MakeEvent("event_data_stream.1", "01:30:00", "hash-a")
        event_b, data_b = self._MakeEvent("event_data_stream.2", "01:30:00", "hash-b")
        data_map = {
            data_a.GetIdentifier().CopyToString(): data_a,
            data_b.GetIdentifier().CopyToString(): data_b,
        }
        deduplicated = time_uncertainty.DeduplicateEvents(
            [event_a, event_b], event_data_by_identifier=data_map
        )
        self.assertEqual(len(deduplicated), 2)

    def testExactDuplicateCollapsed(self):
        """Tests that an identical source fact is deduplicated."""
        event_a, data_a = self._MakeEvent("event_data_stream.1", "01:30:00", "hash-a")
        event_b, data_b = self._MakeEvent("event_data_stream.1", "01:30:00", "hash-a")
        data_map = {
            data_a.GetIdentifier().CopyToString(): data_a,
            data_b.GetIdentifier().CopyToString(): data_b,
        }
        deduplicated = time_uncertainty.DeduplicateEvents(
            [event_a, event_b], event_data_by_identifier=data_map
        )
        self.assertEqual(len(deduplicated), 1)


class TimeUncertaintyStorageRoundTripTest(shared_test_lib.BaseTestCase):
    """Tests serialization through the SQLite storage container schema."""

    def testSQLiteRoundTrip(self):
        """Tests uncertainty survives a SQLite storage write/read cycle."""
        uncertainty = _BuildLocalUncertainty(2024, 11, 3, 1, 30, 0)
        uncertainty.source_event_data_identifier = "event_data.7"
        uncertainty.evidence_identifier = "event_data_stream.3"
        uncertainty.evidence_location = r"D:\evidence\syslog"

        event = events.EventObject()
        event.timestamp = 1730611800000000
        event.timestamp_desc = "Content Modification Time"
        event.time_uncertainty = uncertainty

        with shared_test_lib.TempDirectory() as temp_directory:
            storage_path = os.path.join(temp_directory, "uncertainty.plaso")
            storage_writer = sqlite_writer.SQLiteStorageWriter()
            storage_writer.Open(path=storage_path)
            storage_writer.AddAttributeContainer(event)
            storage_writer.Close()

            reader = sqlite_reader.SQLiteStorageReader(storage_path)
            events_list = list(reader.GetSortedEvents())
            reader.Close()

        self.assertEqual(len(events_list), 1)
        restored = events_list[0].time_uncertainty
        self.assertIsNotNone(restored)
        self.assertIsInstance(restored, time_uncertainty.TimeUncertainty)
        self.assertEqual(
            restored.status, time_uncertainty.TIME_UNCERTAINTY_STATUS_AMBIGUOUS
        )
        self.assertEqual(len(restored.intervals), 2)
        self.assertEqual(restored.original_time, "raw local time")
        self.assertEqual(restored.source_field, "last_written_time")
        self.assertEqual(restored.source_event_data_identifier, "event_data.7")
        self.assertEqual(restored.evidence_identifier, "event_data_stream.3")
        self.assertEqual(restored.evidence_location, r"D:\evidence\syslog")
        self.assertEqual(
            restored.timezone_basis, time_uncertainty.TIME_ZONE_BASIS_RUN_CONFIGURATION
        )
        self.assertEqual(
            [interval.start_timestamp for interval in restored.intervals],
            [1730611800000000, 1730615400000000],
        )


class TimelinerUncertaintyIntegrationTest(shared_test_lib.BaseTestCase):
    """Tests the timeliner attaches uncertainty through the real event path."""

    def _CreateStorageWriter(self, event_data):
        storage_writer = fake_writer.FakeStorageWriter()
        storage_writer.Open()
        event_data_stream = events.EventDataStream()
        storage_writer.AddAttributeContainer(event_data_stream)
        event_data.SetEventDataStreamIdentifier(event_data_stream.GetIdentifier())
        storage_writer.AddAttributeContainer(event_data)
        return storage_writer, event_data_stream

    def testGetEventBuildsUncertainty(self):
        """Tests _GetEvent preserves the local DST overlap uncertainty."""
        from plaso.engine import timeliner as timeliner_module

        event_data = events.EventData(data_type="syslog:line")
        event_data.last_written_time = None
        storage_writer, event_data_stream = self._CreateStorageWriter(event_data)

        event_timeliner = timeliner_module.EventDataTimeliner(
            data_location=shared_test_lib.TEST_DATA_PATH,
            preferred_year=2024,
        )
        event_timeliner.SetPreferredTimeZone("America/New_York")

        # Mirror the traditional syslog plugin: a year-less delta relative to
        # the explicitly preferred year 2024.
        date_time = dfdatetime_time_elements.TimeElements(
            is_delta=True, time_elements_tuple=(0, 11, 3, 1, 30, 0)
        )
        date_time.is_local_time = True

        event = event_timeliner._GetEvent(
            storage_writer,
            event_data,
            event_data_stream,
            date_time,
            "Content Modification Time",
            source_field="last_written_time",
        )

        self.assertIsNotNone(event.time_uncertainty)
        self.assertEqual(
            event.time_uncertainty.status,
            time_uncertainty.TIME_UNCERTAINTY_STATUS_AMBIGUOUS,
        )
        self.assertEqual(len(event.time_uncertainty.intervals), 2)
        self.assertEqual(event.time_uncertainty.source_field, "last_written_time")
        self.assertIsNotNone(event.time_uncertainty.source_event_data_identifier)
        self.assertIsNotNone(event.time_uncertainty.evidence_identifier)


if __name__ == "__main__":
    unittest.main()
