#!/usr/bin/env python3
"""Tests for time uncertainty preserving parser integration."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

from dfvfs.lib import definitions as dfvfs_definitions
from dfvfs.path import factory as path_spec_factory
from dfvfs.resolver import resolver as path_spec_resolver

from plaso.containers import artifacts
from plaso.containers import events
from plaso.engine import timeliner
from plaso.parsers import bodyfile
from plaso.parsers import mediator as parsers_mediator
from plaso.parsers.text_plugins import syslog
from plaso.storage import time_range as storage_time_range
from plaso.storage.sqlite import reader as sqlite_reader
from plaso.storage.sqlite import writer as sqlite_writer

from tests import test_lib as shared_test_lib


class TimeUncertaintyParserIntegrationTest(shared_test_lib.BaseTestCase):
    """Tests time uncertainty through real parsers and storage."""

    def _CreateOSPathSpec(self, path):
        """Creates an OS path specification.

        Args:
          path (str): path of the file.

        Returns:
          dfvfs.PathSpec: path specification.
        """
        return path_spec_factory.Factory.NewPathSpec(
            dfvfs_definitions.TYPE_INDICATOR_OS, location=path
        )

    def _ParseFile(self, path, parser, time_zone=None, preferred_year=None):
        """Parses a temporary evidence file and stores the events.

        Args:
          path (str): path of the temporary evidence file.
          parser (BaseParser): parser or text parser plugin.
          time_zone (Optional[str]): system time zone.
          preferred_year (Optional[int]): preferred year for date-less logs.

        Returns:
          tuple[str, list[EventObject]]: path of the storage file and events.
        """
        temp_directory = os.path.dirname(path)
        storage_path = os.path.join(temp_directory, "test.plaso")

        os_path_spec = self._CreateOSPathSpec(path)
        storage_writer = sqlite_writer.SQLiteStorageWriter()
        storage_writer.Open(path=storage_path)

        parser_mediator = parsers_mediator.ParserMediator()
        parser_mediator.SetStorageWriter(storage_writer)

        file_entry = path_spec_resolver.Resolver.OpenFileEntry(os_path_spec)
        parser_mediator.SetFileEntry(file_entry)

        event_data_stream = events.EventDataStream()
        event_data_stream.path_spec = file_entry.path_spec
        parser_mediator.ProduceEventDataStream(event_data_stream)

        file_object = file_entry.GetFileObject()
        if hasattr(parser, "UpdateChainAndProcess"):
            parser.UpdateChainAndProcess(parser_mediator, file_object=file_object)
        else:
            parser.Parse(parser_mediator, file_object)

        system_configurations = []
        if time_zone:
            system_configuration = artifacts.SystemConfigurationArtifact(
                time_zone=time_zone
            )
            system_configuration.path_specs = [os_path_spec]
            system_configurations = [system_configuration]

        event_data_timeliner = timeliner.EventDataTimeliner(
            data_location=shared_test_lib.DATA_PATH,
            preferred_year=preferred_year,
            system_configurations=system_configurations,
        )

        for event_data in storage_writer.GetAttributeContainers("event_data"):
            event_data_timeliner.ProcessEventData(
                storage_writer, event_data, event_data_stream
            )

        storage_writer.Close()

        storage_reader = sqlite_reader.SQLiteStorageReader(storage_path)
        events_list = list(storage_reader.GetSortedEvents())
        storage_reader.Close()

        return storage_path, events_list

    def _WriteFile(self, directory, filename, data):
        """Writes a temporary evidence file.

        Args:
          directory (str): directory.
          filename (str): name of the file.
          data (str): content of the file.

        Returns:
          str: path of the file.
        """
        path = os.path.join(directory, filename)
        with open(path, "w", encoding="utf-8") as file_object:
            file_object.write(data)

        # Use a fixed modification time so date-less log year inference does
        # not depend on the host clock.
        timestamp = 1704067200
        os.utime(path, (timestamp, timestamp))
        return path

    def testSyslogDSTOverlapGapAndRange(self):
        """Tests syslog DST overlap, DST gap and time range intersection."""
        temp_directory = tempfile.mkdtemp()
        path = self._WriteFile(
            temp_directory,
            "syslog.log",
            (
                "Mar 31 02:30:00 host app[1]: gap\n"
                "Jun  1 12:00:00 host app[1]: normal\n"
                "Oct 27 02:30:00 host app[1]: overlap\n"
            ),
        )

        storage_path, events_list = self._ParseFile(
            path,
            syslog.TraditionalSyslogTextPlugin(),
            time_zone="Europe/Amsterdam",
            preferred_year=2024,
        )

        self.assertEqual(len(events_list), 3)

        events_per_message = {
            getattr(event_data, "message_body", None): event
            for event, event_data in self._GetEventsWithEventData(
                storage_path, events_list
            )
        }

        overlap_event = events_per_message["overlap"]
        self.assertEqual(overlap_event.timestamp_source, "last_written_time")
        self.assertEqual(overlap_event.timestamp_time_zone, "Europe/Amsterdam")
        self.assertFalse(overlap_event.IsTimeUnknown())
        self.assertEqual(
            overlap_event.GetTimestampIntervals(),
            [
                (1729989000000000, 1729989000999999),
                (1729992600000000, 1729992600999999),
            ],
        )

        normal_event = events_per_message["normal"]
        self.assertEqual(
            normal_event.GetTimestampIntervals(),
            [(1717236000000000, 1717236000999999)],
        )

        gap_event = events_per_message["gap"]
        self.assertTrue(gap_event.IsTimeUnknown())
        self.assertEqual(
            gap_event.time_uncertainty.status,
            "nonexistent",
        )

        storage_reader = sqlite_reader.SQLiteStorageReader(storage_path)

        # The first overlap interval is [00:30:00, 00:30:00.999999] UTC.
        time_range_object = storage_time_range.TimeRange(
            1729989000000000, 1729989000999999
        )
        matching_events = list(
            storage_reader.GetSortedEvents(time_range=time_range_object)
        )
        self.assertEqual(len(matching_events), 1)
        self.assertEqual(
            matching_events[0].GetTimestampIntervals(),
            [
                (1729989000000000, 1729989000999999),
                (1729992600000000, 1729992600999999),
            ],
        )

        # The second overlap interval is [01:30:00, 01:30:00.999999] UTC.
        time_range_object = storage_time_range.TimeRange(
            1729992600000000, 1729992600999999
        )
        self.assertEqual(
            len(list(storage_reader.GetSortedEvents(time_range=time_range_object))),
            1,
        )

        # An unknown time never matches a time range.
        time_range_object = storage_time_range.TimeRange(
            1711852200000000, 1711852200999999
        )
        self.assertEqual(
            list(storage_reader.GetSortedEvents(time_range=time_range_object)), []
        )

        first_order = [
            event.timestamp_desc for event in storage_reader.GetSortedEvents()
        ]
        second_order = [
            event.timestamp_desc for event in storage_reader.GetSortedEvents()
        ]
        self.assertEqual(first_order, second_order)

        storage_reader.Close()

    def _GetEventsWithEventData(self, storage_path, events_list):
        """Pairs events with their event data.

        Args:
          storage_path (str): path of the storage file.
          events_list (list[EventObject]): events.

        Yields:
          tuple[EventObject, EventData]: event and event data.
        """
        storage_reader = sqlite_reader.SQLiteStorageReader(storage_path)
        try:
            for event in events_list:
                event_data = storage_reader.GetAttributeContainerByIdentifier(
                    events.EventData.CONTAINER_TYPE,
                    event.GetEventDataIdentifier(),
                )
                yield event, event_data
        finally:
            storage_reader.Close()

    def testSyslogUnknownTimeZone(self):
        """Tests syslog without a time zone basis."""
        temp_directory = tempfile.mkdtemp()
        path = self._WriteFile(
            temp_directory,
            "syslog.log",
            "Oct 27 02:30:00 host app[1]: overlap\n",
        )

        _, events_list = self._ParseFile(
            path,
            syslog.TraditionalSyslogTextPlugin(),
            preferred_year=2024,
        )

        self.assertEqual(len(events_list), 1)
        event = events_list[0]
        self.assertTrue(event.IsTimeUnknown())
        self.assertEqual(event.time_uncertainty.status, "unknown_time_zone")
        self.assertEqual(event.GetTimestampIntervals(), [])
        self.assertTrue(event.timestamp_is_unknown)

    def testBodyfileFileTimes(self):
        """Tests UTC file times from a bodyfile."""
        temp_directory = tempfile.mkdtemp()
        path = self._WriteFile(
            temp_directory,
            "bodyfile.txt",
            ("0|/file|1|r/rrw-------|0|0|10|" "1729989000|1729989001|1729989002|0\n"),
        )

        _, events_list = self._ParseFile(path, bodyfile.BodyfileParser())

        self.assertEqual(len(events_list), 3)

        source_fields = {event.timestamp_source for event in events_list}
        self.assertEqual(
            source_fields,
            {"access_time", "modification_time", "change_time"},
        )

        for event in events_list:
            self.assertFalse(event.IsTimeUnknown())
            self.assertEqual(event.timestamp_time_zone, "UTC")
            intervals = event.GetTimestampIntervals()
            self.assertEqual(len(intervals), 1)
            self.assertEqual(intervals[0][0], event.timestamp)
            self.assertEqual(intervals[0][1], event.timestamp + 999999)

    def testLegacyPreciseEvent(self):
        """Tests that a legacy event without uncertainty still sorts."""
        temp_directory = tempfile.mkdtemp()
        storage_path = os.path.join(temp_directory, "legacy.plaso")

        storage_writer = sqlite_writer.SQLiteStorageWriter()
        storage_writer.Open(path=storage_path)

        event = events.EventObject()
        event.timestamp = 1729989000123456
        event.timestamp_desc = "legacy"
        storage_writer.AddAttributeContainer(event)
        storage_writer.Close()

        storage_reader = sqlite_reader.SQLiteStorageReader(storage_path)
        events_list = list(storage_reader.GetSortedEvents())
        storage_reader.Close()

        self.assertEqual(len(events_list), 1)
        self.assertIsNone(events_list[0].GetTimeUncertainty())
        self.assertEqual(
            events_list[0].GetTimestampIntervals(),
            [(1729989000123456, 1729989000123456)],
        )

    def testHostTimeZoneIndependence(self):
        """Tests that the host time zone does not affect the result."""
        script = r"""
import json
import os
import tempfile

from dfvfs.lib import definitions as dfvfs_definitions
from dfvfs.path import factory as path_spec_factory
from dfvfs.resolver import resolver as path_spec_resolver

from plaso.containers import artifacts
from plaso.containers import events
from plaso.engine import timeliner
from plaso.parsers import mediator as parsers_mediator
from plaso.parsers.text_plugins import syslog
from plaso.storage.sqlite import reader as sqlite_reader
from plaso.storage.sqlite import writer as sqlite_writer

temp_directory = tempfile.mkdtemp()
path = os.path.join(temp_directory, "syslog.log")
with open(path, "w", encoding="utf-8") as file_object:
    file_object.write("Oct 27 02:30:00 host app[1]: overlap\n")

timestamp = 1704067200
os.utime(path, (timestamp, timestamp))

storage_path = os.path.join(temp_directory, "test.plaso")
os_path_spec = path_spec_factory.Factory.NewPathSpec(
    dfvfs_definitions.TYPE_INDICATOR_OS, location=path
)

storage_writer = sqlite_writer.SQLiteStorageWriter()
storage_writer.Open(path=storage_path)

parser_mediator = parsers_mediator.ParserMediator()
parser_mediator.SetStorageWriter(storage_writer)

file_entry = path_spec_resolver.Resolver.OpenFileEntry(os_path_spec)
parser_mediator.SetFileEntry(file_entry)

event_data_stream = events.EventDataStream()
event_data_stream.path_spec = file_entry.path_spec
parser_mediator.ProduceEventDataStream(event_data_stream)

plugin = syslog.TraditionalSyslogTextPlugin()
plugin.UpdateChainAndProcess(
    parser_mediator, file_object=file_entry.GetFileObject()
)

system_configuration = artifacts.SystemConfigurationArtifact(
    time_zone="Europe/Amsterdam"
)
system_configuration.path_specs = [os_path_spec]

event_data_timeliner = timeliner.EventDataTimeliner(
    data_location=os.path.join(os.getcwd(), "plaso", "data"),
    preferred_year=2024,
    system_configurations=[system_configuration],
)
for event_data in storage_writer.GetAttributeContainers("event_data"):
    event_data_timeliner.ProcessEventData(
        storage_writer, event_data, event_data_stream
    )

storage_writer.Close()

storage_reader = sqlite_reader.SQLiteStorageReader(storage_path)
events_list = list(storage_reader.GetSortedEvents())
storage_reader.Close()

print(json.dumps([
    event.GetTimestampIntervals() for event in events_list
], sort_keys=True))
"""

        results = []
        for time_zone in ("UTC", "America/New_York", "Asia/Shanghai"):
            environment = dict(os.environ)
            environment["TZ"] = time_zone
            result = subprocess.run(
                [sys.executable, "-c", script],
                cwd=shared_test_lib.PROJECT_PATH,
                env=environment,
                capture_output=True,
                check=True,
                text=True,
            )
            results.append(json.loads(result.stdout))

        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0], results[2])


if __name__ == "__main__":
    unittest.main()
