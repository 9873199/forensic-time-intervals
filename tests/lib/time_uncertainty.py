#!/usr/bin/env python3
"""Tests for the time uncertainty helpers."""

import unittest

import pytz

from dfdatetime import time_elements as dfdatetime_time_elements
from dfdatetime import semantic_time as dfdatetime_semantic_time

from plaso.containers import events
from plaso.lib import time_uncertainty
from plaso.storage import time_range

from tests import test_lib as shared_test_lib


class UTCTimeIntervalTest(shared_test_lib.BaseTestCase):
    """Tests the UTC time interval."""

    def testIntersectionAndOrder(self):
        """Tests intersection and order semantics."""
        interval = time_uncertainty.UTCTimeInterval(10, 20)

        self.assertTrue(interval.ContainsTimestamp(10))
        self.assertTrue(interval.ContainsTimestamp(20))
        self.assertFalse(interval.ContainsTimestamp(21))

        # Closed intervals that share an endpoint intersect.
        self.assertTrue(interval.Intersects(time_uncertainty.UTCTimeInterval(20, 30)))
        self.assertFalse(interval.Intersects(time_uncertainty.UTCTimeInterval(21, 30)))

        # Events that only touch are not proven to be ordered.
        self.assertFalse(interval.IsBefore(time_uncertainty.UTCTimeInterval(20, 30)))
        self.assertTrue(interval.IsBefore(time_uncertainty.UTCTimeInterval(21, 30)))


class TimeUncertaintyTest(shared_test_lib.BaseTestCase):
    """Tests the time uncertainty."""

    def _CreateLocalDateTime(self, time_elements_tuple):
        """Creates local date and time values.

        Args:
          time_elements_tuple (tuple[int, ...]): time elements.

        Returns:
          dfdatetime.TimeElements: date and time values.
        """
        date_time = dfdatetime_time_elements.TimeElements(
            time_elements_tuple=time_elements_tuple
        )
        date_time.is_local_time = True
        return date_time

    def testCreateFromDateTimeExact(self):
        """Tests an unambiguous local date and time value."""
        time_zone = pytz.timezone("Europe/Amsterdam")
        date_time = self._CreateLocalDateTime((2024, 6, 1, 12, 0, 0))

        uncertainty = time_uncertainty.TimeUncertainty.CreateFromDateTime(
            date_time,
            time_zone=time_zone,
            time_zone_source="system_configuration",
            source_field="last_written_time",
            source_data_type="test:log",
            event_data_identifier="event_data:1",
        )

        self.assertFalse(uncertainty.is_unknown)
        self.assertEqual(uncertainty.status, time_uncertainty.STATUS_EXACT)
        self.assertEqual(uncertainty.precision, "1s")
        self.assertEqual(
            uncertainty.GetTimestampIntervals(),
            [(1717236000000000, 1717236000999999)],
        )
        self.assertEqual(uncertainty.source_field, "last_written_time")
        self.assertEqual(uncertainty.event_data_identifier, "event_data:1")

    def testCreateFromDateTimeDSTOverlap(self):
        """Tests a local date and time value in a DST overlap."""
        time_zone = pytz.timezone("Europe/Amsterdam")
        date_time = self._CreateLocalDateTime((2024, 10, 27, 2, 30, 0))

        uncertainty = time_uncertainty.TimeUncertainty.CreateFromDateTime(
            date_time, time_zone=time_zone
        )

        self.assertFalse(uncertainty.is_unknown)
        self.assertEqual(uncertainty.status, time_uncertainty.STATUS_AMBIGUOUS)
        self.assertEqual(
            uncertainty.GetTimestampIntervals(),
            [
                (1729989000000000, 1729989000999999),
                (1729992600000000, 1729992600999999),
            ],
        )

    def testCreateFromDateTimeDSTGap(self):
        """Tests a local date and time value in a DST gap."""
        time_zone = pytz.timezone("Europe/Amsterdam")
        date_time = self._CreateLocalDateTime((2024, 3, 31, 2, 30, 0))

        uncertainty = time_uncertainty.TimeUncertainty.CreateFromDateTime(
            date_time, time_zone=time_zone
        )

        self.assertTrue(uncertainty.is_unknown)
        self.assertEqual(uncertainty.status, time_uncertainty.STATUS_NONEXISTENT)
        self.assertEqual(uncertainty.GetTimestampIntervals(), [])

    def testCreateFromDateTimeUnknownTimeZone(self):
        """Tests a local date and time value without a time zone basis."""
        date_time = self._CreateLocalDateTime((2024, 6, 1, 12, 0, 0))

        uncertainty = time_uncertainty.TimeUncertainty.CreateFromDateTime(date_time)

        self.assertTrue(uncertainty.is_unknown)
        self.assertEqual(uncertainty.status, time_uncertainty.STATUS_UNKNOWN_TIME_ZONE)
        self.assertEqual(uncertainty.GetTimestampIntervals(), [])

    def testCreateFromSemanticTime(self):
        """Tests that a semantic time value is marked as unknown."""
        uncertainty = time_uncertainty.TimeUncertainty.CreateFromDateTime(
            dfdatetime_semantic_time.NotSet()
        )

        self.assertTrue(uncertainty.is_unknown)
        self.assertEqual(uncertainty.status, time_uncertainty.STATUS_UNKNOWN)
        self.assertEqual(uncertainty.GetTimestampIntervals(), [])

    def testCreateFromDateTimePrecision(self):
        """Tests that the precision determines the interval width."""
        time_zone = pytz.timezone("Europe/Amsterdam")
        date_time = dfdatetime_time_elements.TimeElementsInMicroseconds(
            time_elements_tuple=(2024, 6, 1, 12, 0, 0, 123456)
        )
        date_time.is_local_time = True

        uncertainty = time_uncertainty.TimeUncertainty.CreateFromDateTime(
            date_time, time_zone=time_zone
        )

        self.assertEqual(uncertainty.precision, "1us")
        self.assertEqual(
            uncertainty.GetTimestampIntervals(),
            [(1717236000123456, 1717236000123456)],
        )

    def testCreateFromDateTimeWithOffset(self):
        """Tests a date and time value with an explicit offset."""
        date_time = dfdatetime_time_elements.TimeElements(
            time_elements_tuple=(2024, 6, 1, 12, 0, 0),
            time_zone_offset=120,
        )

        uncertainty = time_uncertainty.TimeUncertainty.CreateFromDateTime(date_time)

        self.assertFalse(uncertainty.is_unknown)
        self.assertEqual(uncertainty.time_zone, "UTC+02:00")
        self.assertEqual(
            uncertainty.time_zone_source,
            time_uncertainty.TIME_ZONE_SOURCE_EVIDENCE_OFFSET,
        )
        self.assertEqual(
            uncertainty.GetTimestampIntervals(),
            [(1717236000000000, 1717236000999999)],
        )

    def testCopyToAndFromDict(self):
        """Tests serialization of the time uncertainty."""
        time_zone = pytz.timezone("Europe/Amsterdam")
        date_time = self._CreateLocalDateTime((2024, 10, 27, 2, 30, 0))
        uncertainty = time_uncertainty.TimeUncertainty.CreateFromDateTime(
            date_time, time_zone=time_zone, source_field="value"
        )

        copied_uncertainty = time_uncertainty.TimeUncertainty.CopyFromDict(
            uncertainty.CopyToDict()
        )

        self.assertEqual(
            copied_uncertainty.GetTimestampIntervals(),
            uncertainty.GetTimestampIntervals(),
        )
        self.assertEqual(copied_uncertainty.status, uncertainty.status)
        self.assertEqual(copied_uncertainty.source_field, "value")


class TimeUncertaintyEventTest(shared_test_lib.BaseTestCase):
    """Tests time uncertainty aware event handling."""

    def _CreateEvent(self, timestamp, timestamp_desc, source_identifier=None):
        """Creates an event.

        Args:
          timestamp (int): timestamp in microseconds since the POSIX epoch.
          timestamp_desc (str): timestamp description.
          source_identifier (Optional[str]): event data identifier.

        Returns:
          EventObject: event.
        """
        event = events.EventObject()
        event.timestamp = timestamp
        event.timestamp_desc = timestamp_desc

        if source_identifier:
            identifier = events.interface.AttributeContainerIdentifier(
                name="event_data", sequence_number=source_identifier
            )
            event.SetEventDataIdentifier(identifier)

        return event

    def testSortEventsWithOverlap(self):
        """Tests a stable sort and unproven order for overlapping intervals."""
        first_event = self._CreateEvent(100, "first", source_identifier=1)
        second_event = self._CreateEvent(100, "second", source_identifier=2)
        third_event = self._CreateEvent(300, "third", source_identifier=3)

        first_event.SetTimeUncertainty(
            time_uncertainty.TimeUncertainty(
                intervals=[
                    time_uncertainty.UTCTimeInterval(100, 199),
                    time_uncertainty.UTCTimeInterval(400, 499),
                ],
                status=time_uncertainty.STATUS_AMBIGUOUS,
                is_unknown=False,
            )
        )
        second_event.SetTimeUncertainty(
            time_uncertainty.TimeUncertainty(
                intervals=[time_uncertainty.UTCTimeInterval(150, 150)],
                status=time_uncertainty.STATUS_EXACT,
                is_unknown=False,
            )
        )

        sorted_events = time_uncertainty.SortEvents(
            [third_event, second_event, first_event]
        )

        self.assertEqual(
            [event.timestamp_desc for event in sorted_events],
            ["first", "second", "third"],
        )
        self.assertFalse(sorted_events[0].time_order_proven)
        self.assertFalse(sorted_events[1].time_order_proven)
        self.assertFalse(sorted_events[2].time_order_proven)

        self.assertFalse(time_uncertainty.IsEventBefore(first_event, second_event))
        self.assertTrue(time_uncertainty.IsEventBefore(second_event, third_event))

    def testSortEventsIsStable(self):
        """Tests that repeated sorting yields the same order."""
        event_objects = [
            self._CreateEvent(100, f"event {index:d}", source_identifier=index)
            for index in range(10)
        ]

        first_order = [
            event.timestamp_desc
            for event in time_uncertainty.SortEvents(list(event_objects))
        ]
        second_order = [
            event.timestamp_desc
            for event in time_uncertainty.SortEvents(list(reversed(event_objects)))
        ]

        self.assertEqual(first_order, second_order)

    def testEventIntersectsTimeRange(self):
        """Tests closed endpoint time range intersection semantics."""
        event = self._CreateEvent(100, "event")
        time_range_object = time_range.TimeRange(50, 100)

        self.assertTrue(
            time_uncertainty.EventIntersectsTimeRange(event, time_range_object)
        )
        self.assertTrue(time_range_object.ContainsTimestamp(100))
        self.assertFalse(time_range_object.ContainsTimestamp(101))

        event.SetTimeUncertainty(
            time_uncertainty.TimeUncertainty(
                intervals=[time_uncertainty.UTCTimeInterval(100, 199)],
                status=time_uncertainty.STATUS_EXACT,
                is_unknown=False,
            )
        )
        self.assertTrue(
            time_uncertainty.EventIntersectsTimeRange(
                event, time_range.TimeRange(199, 300)
            )
        )
        self.assertFalse(
            time_uncertainty.EventIntersectsTimeRange(
                event, time_range.TimeRange(200, 300)
            )
        )

    def testUnknownTimeNeverIntersects(self):
        """Tests that an unknown time does not match a time range."""
        event = self._CreateEvent(0, "unknown")
        event.SetTimeUncertainty(
            time_uncertainty.TimeUncertainty(
                intervals=[],
                status=time_uncertainty.STATUS_UNKNOWN_TIME_ZONE,
                is_unknown=True,
            )
        )

        self.assertTrue(event.IsTimeUnknown())
        self.assertFalse(
            time_uncertainty.EventIntersectsTimeRange(
                event, time_range.TimeRange(0, 1000)
            )
        )

    def testLegacyEvent(self):
        """Tests that a legacy precise event still works."""
        event = self._CreateEvent(123456789, "legacy")

        self.assertEqual(event.GetTimestampIntervals(), [(123456789, 123456789)])
        self.assertFalse(event.IsTimeUnknown())

    def testDeduplicationKeyIncludesEvidenceSource(self):
        """Tests that deduplication does not merge different evidence sources."""
        event_data = events.EventData(data_type="test")
        event_data._event_values_hash = "same"

        first_event = self._CreateEvent(100, "same", source_identifier=1)
        first_event.timestamp_source = "first_field"
        second_event = self._CreateEvent(100, "same", source_identifier=2)
        second_event.timestamp_source = "second_field"

        first_key = time_uncertainty.GetEventDeduplicationKey(first_event, event_data)
        second_key = time_uncertainty.GetEventDeduplicationKey(second_event, event_data)
        self.assertNotEqual(first_key, second_key)

        duplicate_event = self._CreateEvent(100, "same", source_identifier=1)
        duplicate_event.timestamp_source = "first_field"
        duplicate_key = time_uncertainty.GetEventDeduplicationKey(
            duplicate_event, event_data
        )
        self.assertEqual(first_key, duplicate_key)


if __name__ == "__main__":
    unittest.main()
