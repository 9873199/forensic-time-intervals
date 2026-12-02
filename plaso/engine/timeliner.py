"""The timeliner, which is used to generate events from event data."""

import collections
import copy
import datetime
import decimal
import os
import pytz

from dfdatetime import interface as dfdatetime_interface
from dfdatetime import semantic_time as dfdatetime_semantic_time

from plaso.containers import events
from plaso.containers import time_uncertainty as time_uncertainty_module
from plaso.containers import warnings
from plaso.engine import logger
from plaso.engine import yaml_timeliner_file
from plaso.lib import definitions


class EventDataTimeliner:
    """The event data timeliner.

    Attributes:
      data_types_counter (collections.Counter): number of events per data types.
      number_of_produced_events (int): number of produced events.
      parsers_counter (collections.Counter): number of events per parser or
          parser plugin.
    """

    _DEFAULT_TIME_ZONE = pytz.UTC

    _INT64_MIN = -1 << 63
    _INT64_MAX = (1 << 63) - 1

    _TIMELINER_CONFIGURATION_FILENAME = "timeliner.yaml"

    def __init__(
        self, data_location=None, preferred_year=None, system_configurations=None
    ):
        """Initializes an event data timeliner.

        Args:
          data_location (Optional[str]): path of the timeliner configuration file.
          preferred_year (Optional[int]): preferred initial year value for date-less
              date and time values.
          system_configurations (Optional[list[SystemConfigurationArtifact]]):
              system configurations.
        """
        super().__init__()
        self._attribute_mappings = {}
        self._base_dates = {}
        self._current_date = self._GetCurrentDate()
        self._data_location = data_location
        self._place_holder_event = set()
        self._preferred_time_zone = None
        self._preferred_year = preferred_year
        self._time_zone_per_path_spec = None
        self._time_zones_per_hint = {}

        self.data_types_counter = collections.Counter()
        self.event_labels_counter = collections.Counter()
        self.number_of_produced_event_tags = 0
        self.number_of_produced_events = 0
        self.parsers_counter = collections.Counter()

        self._CreateTimeZonePerPathSpec(system_configurations)
        self._ReadConfigurationFile()

    def _AddEvent(
        self,
        storage_writer,
        parser_name,
        event_data,
        event,
        labels,
    ):
        """Adds an event to the storage.

        Args:
          storage_writer (StorageWriter): storage writer.
          parser_name (str): name of the parser that extracted the event data related
              to the event.
          event_data (EventData): event data.
          event (EventObject): event.
          labels (list[str]): event tag labels.
        """
        storage_writer.AddAttributeContainer(event)

        data_type = getattr(event_data, "data_type", None)
        if data_type:
            self.data_types_counter[data_type] += 1
        self.data_types_counter["total"] += 1

        if parser_name:
            self.parsers_counter[parser_name] += 1
        self.parsers_counter["total"] += 1

        self.number_of_produced_events += 1

        if labels:
            event_identifier = event.GetIdentifier()

            event_tag = events.EventTag()
            event_tag.SetEventIdentifier(event_identifier)
            event_tag.AddLabels(labels)

            storage_writer.AddOrUpdateEventTag(event_tag)

            for label in event_tag.labels:
                self.event_labels_counter[label] += 1
                self.event_labels_counter["total"] += 1

            self.number_of_produced_event_tags += 1

    def _CreateTimeZonePerPathSpec(self, system_configurations):
        """Creates the time zone per path specification lookup table.

        Args:
          system_configurations (list[SystemConfigurationArtifact]): system
              configurations.
        """
        self._time_zone_per_path_spec = {}

        for system_configuration in system_configurations or []:
            if system_configuration.time_zone:
                for path_spec in system_configuration.path_specs:
                    if path_spec.parent:
                        self._time_zone_per_path_spec[path_spec.parent] = (
                            system_configuration.time_zone
                        )

    def _GetBaseDate(self, storage_writer, event_data):
        """Retrieves the base date.

        Args:
          storage_writer (StorageWriter): storage writer.
          event_data (EventData): event data.

        Returns:
          tuple[int, int, int]: base date, as a tuple of year, month, day of month.
        """
        # If preferred year is set considered it a user override, otherwise try
        # to determine the year based on the date-less log helper or fallback to
        # the current year.

        if self._preferred_year:
            return self._preferred_year, 0, 0

        current_date = self._current_date

        event_data_stream_identifier = event_data.GetEventDataStreamIdentifier()
        if not event_data_stream_identifier:
            return current_date[0], 0, 0

        lookup_key = event_data_stream_identifier.CopyToString()

        base_date = self._base_dates.get(lookup_key)
        if base_date:
            return base_date

        filter_expression = f'_event_data_stream_identifier == "{lookup_key:s}"'

        date_less_log_helpers = list(
            storage_writer.GetAttributeContainers(
                events.DateLessLogHelper.CONTAINER_TYPE,
                filter_expression=filter_expression,
            )
        )
        if not date_less_log_helpers:
            message = (
                f"missing date-less log helper, defaulting to date: "
                f"{current_date[0]:d}-{current_date[1]:d}-{current_date[2]:d}"
            )
            self._ProduceTimeliningWarning(
                storage_writer,
                event_data,
                message,
            )
            base_date = (current_date[0], 0, 0)

        else:
            date_less_log_helper = date_less_log_helpers[0]

            earliest_date = date_less_log_helper.GetEarliestDate()
            last_relative_date = date_less_log_helper.GetLastRelativeDate()
            latest_date = date_less_log_helper.GetLatestDate()

            if date_less_log_helper.granularity == (
                date_less_log_helper.GRANULARITY_NO_YEAR
            ):
                current_date = (current_date[0], 0, 0)

            if earliest_date is None or last_relative_date is None:
                last_date = None
            else:
                last_date = tuple(
                    map(
                        lambda earliest, last_relative: earliest + last_relative,
                        earliest_date,
                        last_relative_date,
                    )
                )

            if earliest_date is None and latest_date is None:
                message = (
                    f"missing earliest and latest date in date-less log helper, "
                    f"defaulting to date: {current_date[0]:d}-{current_date[1]:d}-"
                    f"{current_date[2]:d}"
                )
                self._ProduceTimeliningWarning(
                    storage_writer,
                    event_data,
                    message,
                )
                base_date = current_date

            elif last_date < current_date:
                base_date = earliest_date

            elif latest_date < current_date:
                message = (
                    f"earliest date: {earliest_date[0]:d}-{earliest_date[1]:d}-"
                    f"{earliest_date[2]:d} as base date would exceed : "
                    f"{current_date[0]:d}-{current_date[1]:d}-{current_date[2]:d} + "
                    f"{last_relative_date[0]:d}-{last_relative_date[1]:d}-"
                    f"{last_relative_date[2]:d}, using latest date: {latest_date[0]:d}-"
                    f"{latest_date[1]:d}-{latest_date[2]:d}"
                )
                self._ProduceTimeliningWarning(
                    storage_writer,
                    event_data,
                    message,
                )
                base_date = tuple(
                    map(
                        lambda latest, last_relative: latest - last_relative,
                        latest_date,
                        last_relative_date,
                    )
                )

            else:
                message = (
                    f"earliest date: {earliest_date[0]:d}-{earliest_date[1]:d}-"
                    f"{earliest_date[2]:d} and latest date: {latest_date[0]:d}-"
                    f"{latest_date[1]:d}-{latest_date[2]:d} as base date would exceed "
                    f"date: {current_date[0]:d}-{current_date[1]:d}-"
                    f"{current_date[2]:d} + {last_relative_date[0]:d}-"
                    f"{last_relative_date[1]:d}-{last_relative_date[2]:d}, using date: "
                    f"{current_date[0]:d}-{current_date[1]:d}-{current_date[2]:d}"
                )
                self._ProduceTimeliningWarning(
                    storage_writer,
                    event_data,
                    message,
                )
                base_date = tuple(
                    map(
                        lambda current, last_relative: current - last_relative,
                        current_date,
                        last_relative_date,
                    )
                )

        self._base_dates[lookup_key] = base_date

        return base_date

    def _GetCurrentDate(self):
        """Retrieves current date.

        Returns:
          tuple[int, int, int]: current date, as a tuple of year, month, day of
              month.
        """
        datetime_object = datetime.datetime.now(pytz.UTC)
        return datetime_object.year, datetime_object.month, datetime_object.day

    def _GetEvent(
        self,
        storage_writer,
        event_data,
        event_data_stream,
        date_time,
        date_time_description,
        source_field=None,
    ):
        """Retrieves an event.

        Args:
          storage_writer (StorageWriter): storage writer.
          event_data (EventData): event data.
          event_data_stream (EventDataStream): event data stream.
          date_time (dfdatetime.DateTimeValues): date and time values.
          date_time_description (str): description of the meaning of the date and
              time values.
          source_field (Optional[str]): name of the EventData attribute that
              generated the date and time values.

        Returns:
          EventObject: event.
        """
        timestamp = None
        time_uncertainty = None
        source_provenance = time_uncertainty_module.GetTimeSourceProvenance(date_time)
        source_original_time = (
            source_provenance.original_time if source_provenance is not None else None
        )

        if date_time.is_delta:
            base_date = self._GetBaseDate(storage_writer, event_data)

            try:
                date_time = date_time.NewFromDeltaAndDate(*base_date)
            except ValueError as exception:
                self._ProduceTimeliningWarning(
                    storage_writer, event_data, str(exception)
                )
                date_time = dfdatetime_semantic_time.InvalidTime()
                timestamp = 0

        if timestamp is None:
            try:
                timestamp = date_time.GetPlasoTimestamp()
            except decimal.InvalidOperation as exception:
                self._ProduceTimeliningWarning(
                    storage_writer, event_data, str(exception)
                )
                date_time = dfdatetime_semantic_time.InvalidTime()
                timestamp = 0

        if timestamp is None:
            self._ProduceTimeliningWarning(
                storage_writer, event_data, "unable to determine timestamp"
            )
            date_time = dfdatetime_semantic_time.InvalidTime()
            timestamp = 0

        # Check for out of bounds timestamps, for example if a data format has
        # changed and the conversion leads to an incorrect large integer value.
        # Integer values that are larger than 64-bit will cause an OverflowError
        # in the SQLite storage.

        elif timestamp < self._INT64_MIN or timestamp > self._INT64_MAX:
            self._ProduceTimeliningWarning(
                storage_writer, event_data, "timestamp out of bounds"
            )

            date_time = dfdatetime_semantic_time.InvalidTime()
            timestamp = 0

        else:
            # Preserve the uncertainty representation from the original date
            # and time value, before the legacy single-timestamp local time
            # adjustment below replaces the object with a resolved copy.
            time_uncertainty = self._BuildTimeUncertainty(
                date_time,
                source_field,
                event_data,
                event_data_stream,
                original_time=source_original_time,
            )

            if date_time.is_local_time:
                time_zone = None
                if date_time.time_zone_hint:
                    time_zone = self._time_zones_per_hint.get(date_time.time_zone_hint)
                    if not time_zone:
                        try:
                            time_zone = pytz.timezone(date_time.time_zone_hint)
                            self._time_zones_per_hint[date_time.time_zone_hint] = (
                                time_zone
                            )
                        except pytz.UnknownTimeZoneError:
                            message = (
                                f"unsupported time zone hint: "
                                f"{date_time.time_zone_hint:s}, using default time zone"
                            )
                            self._ProduceTimeliningWarning(
                                storage_writer,
                                event_data,
                                message,
                            )

                if not time_zone and event_data_stream:
                    try:
                        time_zone = self._GetTimeZoneByPathSpec(
                            event_data_stream.path_spec
                        )
                    except pytz.UnknownTimeZoneError:
                        message = (
                            f"unsupported system time zone: "
                            f"{date_time.time_zone_hint:s}, using default time zone"
                        )
                        self._ProduceTimeliningWarning(
                            storage_writer,
                            event_data,
                            message,
                        )

                if not time_zone:
                    time_zone = self._preferred_time_zone or self._DEFAULT_TIME_ZONE

                date_time = copy.copy(date_time)
                date_time.is_local_time = False

                if time_zone != pytz.UTC:
                    datetime_object = datetime.datetime(
                        1970, 1, 1, 0, 0, 0, 0, tzinfo=None
                    )
                    datetime_object += datetime.timedelta(microseconds=timestamp)

                    datetime_delta = time_zone.utcoffset(datetime_object, is_dst=False)
                    seconds_delta = int(datetime_delta.total_seconds())
                    timestamp -= seconds_delta * definitions.MICROSECONDS_PER_SECOND

                    date_time.time_zone_offset = seconds_delta // 60

        event = events.EventObject()
        event.date_time = date_time
        event.timestamp = timestamp
        event.timestamp_desc = date_time_description
        if time_uncertainty is None:
            time_uncertainty = time_uncertainty_module.BuildUnknownTimeUncertainty(
                source_field or "",
                reason=time_uncertainty_module.UNKNOWN_REASON_INVALID_TIME,
                source_event_data_identifier=(
                    event_data.GetIdentifier().CopyToString()
                    if event_data.GetIdentifier() is not None
                    else None
                ),
                evidence_identifier=(
                    event_data_stream.GetIdentifier().CopyToString()
                    if event_data_stream is not None
                    and event_data_stream.GetIdentifier() is not None
                    else None
                ),
                evidence_location=self._GetEvidenceLocation(
                    event_data_stream, event_data=event_data
                ),
            )
        event.time_uncertainty = time_uncertainty

        event_data_identifier = event_data.GetIdentifier()
        event.SetEventDataIdentifier(event_data_identifier)

        return event

    def _GetEvidenceLocation(self, event_data_stream, event_data=None):
        """Retrieves a best effort evidence location from a data stream.

        Args:
          event_data_stream (EventDataStream): event data stream or None.
          event_data (Optional[EventData]): event data, used as a fallback for
              events without an associated data stream (for example the source
              directory entry itself).

        Returns:
          Optional[str]: location string or None.
        """
        locations = []
        if event_data_stream is not None and event_data_stream.path_spec:
            path_spec = event_data_stream.path_spec
            while path_spec is not None:
                location = getattr(path_spec, "location", None)
                if location:
                    locations.append(location)
                path_spec = getattr(path_spec, "parent", None)

        if not locations and event_data is not None:
            display_name = getattr(event_data, "display_name", None)
            if display_name:
                locations.append(display_name)
            else:
                filename = getattr(event_data, "filename", None)
                if filename:
                    locations.append(filename)

        if not locations:
            return None
        return " -> ".join(reversed(locations))

    def _ResolveTimeZoneBasis(self, date_time, event_data_stream):
        """Resolves the explicit source time zone basis for uncertainty.

        The precedence mirrors the legacy timestamp resolution but, unlike it,
        never falls back to UTC or the host time zone for a zone-less local
        time: such a value is reported as an unknown basis so the uncertainty
        chain can mark it unconvertible instead of secretly completing it.

        Args:
          date_time (dfdatetime.DateTimeValues): date and time value.
          event_data_stream (EventDataStream): event data stream.

        Returns:
          time_uncertainty_module.TimeZoneBasis: resolved time zone basis.
        """
        time_zone_offset = getattr(date_time, "time_zone_offset", None)
        if time_zone_offset is not None:
            offset_minutes = int(time_zone_offset)
            sign = "+" if offset_minutes >= 0 else "-"
            absolute_minutes = abs(offset_minutes)
            reference = (
                f"UTC{sign:s}{absolute_minutes // 60:02d}:"
                f"{absolute_minutes % 60:02d}"
            )
            return time_uncertainty_module.TimeZoneBasis(
                time_uncertainty_module.TIME_ZONE_BASIS_EXPLICIT_OFFSET,
                reference,
            )

        time_zone_hint = getattr(date_time, "time_zone_hint", None)
        if time_zone_hint:
            time_zone = self._time_zones_per_hint.get(time_zone_hint)
            if time_zone is None:
                try:
                    time_zone = pytz.timezone(time_zone_hint)
                    self._time_zones_per_hint[time_zone_hint] = time_zone
                except pytz.UnknownTimeZoneError:
                    time_zone = None
            if time_zone is not None:
                return time_uncertainty_module.TimeZoneBasis(
                    time_uncertainty_module.TIME_ZONE_BASIS_NAMED_ZONE,
                    getattr(time_zone, "zone", time_zone_hint),
                    time_zone,
                )

        if event_data_stream:
            try:
                time_zone = self._GetTimeZoneByPathSpec(event_data_stream.path_spec)
            except pytz.UnknownTimeZoneError:
                time_zone = None
            if time_zone is not None:
                return time_uncertainty_module.TimeZoneBasis(
                    time_uncertainty_module.TIME_ZONE_BASIS_SYSTEM_CONFIGURATION,
                    getattr(time_zone, "zone", str(time_zone)),
                    time_zone,
                )

        if self._preferred_time_zone is not None:
            return time_uncertainty_module.TimeZoneBasis(
                time_uncertainty_module.TIME_ZONE_BASIS_RUN_CONFIGURATION,
                getattr(
                    self._preferred_time_zone,
                    "zone",
                    str(self._preferred_time_zone),
                ),
                self._preferred_time_zone,
            )

        if getattr(date_time, "is_local_time", False):
            return time_uncertainty_module.TimeZoneBasis(
                time_uncertainty_module.TIME_ZONE_BASIS_UNKNOWN
            )

        return time_uncertainty_module.TimeZoneBasis(
            time_uncertainty_module.TIME_ZONE_BASIS_ABSOLUTE_UTC, "UTC"
        )

    def _BuildTimeUncertainty(
        self,
        date_time,
        source_field,
        event_data,
        event_data_stream,
        original_time=None,
    ):
        """Builds the uncertainty representation for an event time value.

        Args:
          date_time (dfdatetime.DateTimeValues): original date and time value.
          source_field (Optional[str]): EventData attribute name.
          event_data (EventData): event data.
          event_data_stream (EventDataStream): event data stream.
          original_time (Optional[str]): original source representation captured
              before delta to absolute date resolution.

        Returns:
          TimeUncertainty: uncertainty container or None on failure.
        """
        try:
            source_event_data_identifier = event_data.GetIdentifier()
            evidence_identifier = (
                event_data_stream.GetIdentifier()
                if event_data_stream is not None
                else None
            )
            return time_uncertainty_module.BuildTimeUncertainty(
                date_time,
                source_field or "",
                self._ResolveTimeZoneBasis(date_time, event_data_stream),
                source_event_data_identifier=(
                    source_event_data_identifier.CopyToString()
                    if source_event_data_identifier is not None
                    else None
                ),
                evidence_identifier=(
                    evidence_identifier.CopyToString()
                    if evidence_identifier is not None
                    else None
                ),
                evidence_location=self._GetEvidenceLocation(
                    event_data_stream, event_data=event_data
                ),
                original_time=original_time,
            )
        except Exception as exception:  # pylint: disable=broad-except
            # Uncertainty preservation must never break event production.
            logger.warning(
                f"Unable to build time uncertainty for field "
                f"{source_field!s} with error: {exception!s}"
            )
            return None

    def _GetTimeZoneByPathSpec(self, path_spec):
        """Retrieves a time zone for a specific path specification.

        Args:
          path_spec (dfvfs.PathSpec): path specification.

        Returns:
          pytz.tzfile: time zone or None if not available.

        Raises:
          pytz.UnknownTimeZoneError: if the time zone is unknown.
        """
        if not path_spec or not path_spec.parent:
            return None

        time_zone = self._time_zone_per_path_spec.get(path_spec.parent)
        if not time_zone:
            return None

        if isinstance(time_zone, str):
            try:
                time_zone = pytz.timezone(time_zone)
                self._time_zone_per_path_spec[path_spec.parent] = time_zone
            except pytz.UnknownTimeZoneError as exception:
                self._time_zone_per_path_spec[path_spec.parent] = None
                raise exception

        return time_zone

    def _ProduceTimeliningWarning(self, storage_writer, event_data, message):
        """Produces a timelining warning.

        Args:
          storage_writer (StorageWriter): storage writer.
          event_data (EventData): event data.
          message (str): message of the warning.
        """
        parser_chain = getattr(event_data, "_parser_chain", None)
        path_spec = None

        event_data_stream_identifier = event_data.GetEventDataStreamIdentifier()
        if event_data_stream_identifier:
            event_data_stream = storage_writer.GetAttributeContainerByIdentifier(
                events.EventDataStream.CONTAINER_TYPE, event_data_stream_identifier
            )
            if event_data_stream:
                path_spec = event_data_stream.path_spec

        warning = warnings.TimeliningWarning(
            message=message, parser_chain=parser_chain, path_spec=path_spec
        )
        storage_writer.AddAttributeContainer(warning)

    def _ReadConfigurationFile(self):
        """Reads a timeliner configuration file.

        Raises:
          KeyError: if the attribute mappings are already set for the corresponding
              data type.
        """
        path = os.path.join(self._data_location, self._TIMELINER_CONFIGURATION_FILENAME)

        configuration_file = yaml_timeliner_file.YAMLTimelinerConfigurationFile()
        for timeliner_definition in configuration_file.ReadFromFile(path):
            if timeliner_definition.data_type in self._attribute_mappings:
                raise KeyError(
                    (
                        f"Attribute mappings for data type: "
                        f"{timeliner_definition.data_type:s} already set."
                    )
                )

            self._attribute_mappings[timeliner_definition.data_type] = (
                timeliner_definition.attribute_mappings
            )
            if timeliner_definition.place_holder_event:
                self._place_holder_event.add(timeliner_definition.data_type)

    def ProcessEventData(self, storage_writer, event_data, event_data_stream):
        """Generate events from event data.

        Args:
          storage_writer (StorageWriter): storage writer.
          event_data (EventData): event data.
          event_data_stream (EventDataStream): event data stream.
        """
        self.number_of_produced_events = 0

        attribute_mappings = self._attribute_mappings.get(event_data.data_type) or {}
        if (
            not attribute_mappings
            and event_data.data_type not in self._place_holder_event
        ):
            return

        parser_name = None
        parser_chain = getattr(event_data, "_parser_chain", None)
        if parser_chain:
            parser_name = parser_chain.rsplit("/", maxsplit=1)[-1]

        labels = []
        if getattr(event_data, "_corrupted"):
            labels.append("corrupted")
        if getattr(event_data, "_recovered"):
            labels.append("recovered")

        number_of_events = 0
        for attribute_name, time_description in attribute_mappings.items():
            attribute_values = getattr(event_data, attribute_name, None) or []
            if not isinstance(attribute_values, list):
                attribute_values = [attribute_values]

            for attribute_value in attribute_values:
                if not isinstance(attribute_value, dfdatetime_interface.DateTimeValues):
                    warning_message = (
                        f"unsupported date time attribute: {attribute_name:s}"
                    )
                    self._ProduceTimeliningWarning(
                        storage_writer, event_data, warning_message
                    )
                    continue

                event = self._GetEvent(
                    storage_writer,
                    event_data,
                    event_data_stream,
                    attribute_value,
                    time_description,
                    source_field=attribute_name,
                )
                try:
                    self._AddEvent(
                        storage_writer, parser_name, event_data, event, labels
                    )
                    number_of_events += 1
                except OverflowError as exception:
                    warning_message = f"unable to add event with error: {exception!s}"
                    self._ProduceTimeliningWarning(
                        storage_writer, event_data, warning_message
                    )

        # Create a place holder event for event_data without date and time values to
        # map.
        if not number_of_events and event_data.data_type in self._place_holder_event:
            date_time = dfdatetime_semantic_time.NotSet()
            event = self._GetEvent(
                storage_writer,
                event_data,
                event_data_stream,
                date_time,
                definitions.TIME_DESCRIPTION_NOT_A_TIME,
            )
            try:
                self._AddEvent(storage_writer, parser_name, event_data, event, labels)
            except OverflowError as exception:
                warning_message = f"unable to add event with error: {exception!s}"
                self._ProduceTimeliningWarning(
                    storage_writer, event_data, warning_message
                )

    def SetPreferredTimeZone(self, time_zone_string):
        """Sets the preferred time zone for zone-less date and time values.

        Args:
          time_zone_string (str): time zone such as "Europe/Amsterdam" or None if
              the time zone determined by preprocessing or the default should be
              used.

        Raises:
          ValueError: if the time zone is not supported.
        """
        time_zone = None
        if time_zone_string:
            try:
                time_zone = pytz.timezone(time_zone_string)
            except pytz.UnknownTimeZoneError:
                raise ValueError(f"Unsupported time zone: {time_zone_string!s}")

        self._preferred_time_zone = time_zone
