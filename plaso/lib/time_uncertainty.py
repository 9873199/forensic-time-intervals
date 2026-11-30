"""Helpers for preserving date and time uncertainty.

Plaso historically stored a single POSIX timestamp, in microseconds since
January 1, 1970 00:00:00 UTC, per event. Converting a local time without an
explicit offset into such a timestamp loses information: at a daylight saving
time (DST) transition a local time can map to two UTC instants, and a local
time in the spring-forward gap does not map to any UTC instant at all.

The objects in this module keep the original representation, the source of the
time zone basis, the precision and the set of UTC intervals that can be
inferred for an event. An interval has inclusive endpoints expressed in
microseconds since the POSIX epoch. A set with more than one interval means
that the source value is ambiguous. An unknown value has no intervals at all.

The helpers deliberately do not use the time zone of the host running Plaso or
the time zone rules in effect on the day of execution. Callers must provide a
time zone basis derived from the evidence (a time zone offset in the record, a
time zone hint, a time zone from system configuration or an explicit user
override).
"""

import datetime
import decimal

from dfdatetime import semantic_time as dfdatetime_semantic_time

try:
    import pytz
except ImportError:  # pragma: no cover - pytz is an existing dependency.
    pytz = None


MICROSECONDS_PER_SECOND = 1000000

# Number of microseconds covered by a date and time value with a specific
# precision. The dfDateTime precision values are used as keys.
PRECISION_MICROSECONDS = {
    "1d": 86400 * MICROSECONDS_PER_SECOND,
    "1h": 3600 * MICROSECONDS_PER_SECOND,
    "1min": 60 * MICROSECONDS_PER_SECOND,
    "1s": MICROSECONDS_PER_SECOND,
    "2s": 2 * MICROSECONDS_PER_SECOND,
    "100ms": 100 * 1000,
    "10ms": 10 * 1000,
    "1ms": 1000,
    "100us": 100,
    "10us": 10,
    "1us": 1,
    "100ns": 1,
    "10ns": 1,
    "1ns": 1,
}

# Status values of a TimeUncertainty object.
STATUS_EXACT = "exact"
STATUS_AMBIGUOUS = "ambiguous"
STATUS_NONEXISTENT = "nonexistent"
STATUS_UNKNOWN = "unknown"
STATUS_UNKNOWN_TIME_ZONE = "unknown_time_zone"

# Sources of the time zone basis.
TIME_ZONE_SOURCE_EVIDENCE_OFFSET = "evidence_offset"
TIME_ZONE_SOURCE_EVIDENCE_TIME_ZONE = "evidence_time_zone"
TIME_ZONE_SOURCE_PARSER_HINT = "parser_hint"
TIME_ZONE_SOURCE_PREFERRED = "preferred_time_zone"
TIME_ZONE_SOURCE_SYSTEM_CONFIGURATION = "system_configuration"
TIME_ZONE_SOURCE_UTC = "utc"
TIME_ZONE_SOURCE_UNKNOWN = "unknown"


class UTCTimeInterval:
    """A closed UTC time interval.

    Attributes:
        end_timestamp (int): end of the interval, inclusive, in microseconds since
                January 1, 1970 00:00:00 UTC.
        start_timestamp (int): start of the interval, inclusive, in microseconds
                since January 1, 1970 00:00:00 UTC.
    """

    def __init__(self, start_timestamp, end_timestamp=None):
        """Initializes a UTC time interval.

        Args:
            start_timestamp (int): start of the interval, inclusive.
            end_timestamp (Optional[int]): end of the interval, inclusive. If not set
                    the interval is a single microsecond.

        Raises:
            TypeError: if a timestamp is not an integer.
            ValueError: if the start of the interval is after the end.
        """
        if end_timestamp is None:
            end_timestamp = start_timestamp

        if not isinstance(start_timestamp, int) or not isinstance(end_timestamp, int):
            raise TypeError("Time interval timestamps must be integers.")

        if start_timestamp > end_timestamp:
            raise ValueError("Time interval start must not be after its end.")

        super().__init__()
        self.start_timestamp = start_timestamp
        self.end_timestamp = end_timestamp

    @property
    def duration(self):
        """int: duration of the interval in microseconds."""
        return self.end_timestamp - self.start_timestamp

    @property
    def end(self):
        """int: end of the interval, inclusive, in microseconds."""
        return self.end_timestamp

    @property
    def start(self):
        """int: start of the interval, inclusive, in microseconds."""
        return self.start_timestamp

    def ContainsTimestamp(self, timestamp):
        """Determines if a timestamp is contained in the interval.

        Args:
            timestamp (int): timestamp in microseconds since the POSIX epoch.

        Returns:
            bool: True if the timestamp is contained in the interval.
        """
        return self.start_timestamp <= timestamp <= self.end_timestamp

    def CopyToDict(self):
        """Copies the interval to a serializable dictionary.

        Returns:
            dict[str, int]: serializable dictionary.
        """
        return {
            "end_timestamp": self.end_timestamp,
            "start_timestamp": self.start_timestamp,
        }

    def Intersects(self, other):
        """Determines if the interval intersects with another interval.

        Args:
            other (UTCTimeInterval): other interval.

        Returns:
            bool: True if the intervals intersect.
        """
        return (
            self.start_timestamp <= other.end_timestamp
            and other.start_timestamp <= self.end_timestamp
        )

    def IsBefore(self, other):
        """Determines if the interval is strictly before another interval.

        The intervals are closed, therefore two intervals that only share an
        endpoint intersect and are not ordered.

        Args:
            other (UTCTimeInterval): other interval.

        Returns:
            bool: True if the interval is strictly before the other interval.
        """
        return self.end_timestamp < other.start_timestamp

    def __eq__(self, other):
        """Determines if the interval is equal to another interval."""
        if not isinstance(other, UTCTimeInterval):
            return NotImplemented
        return (
            self.start_timestamp == other.start_timestamp
            and self.end_timestamp == other.end_timestamp
        )

    def __hash__(self):
        """int: hash of the interval."""
        return hash((self.start_timestamp, self.end_timestamp))

    def __lt__(self, other):
        """Determines if the interval is less than another interval."""
        return (self.start_timestamp, self.end_timestamp) < (
            other.start_timestamp,
            other.end_timestamp,
        )

    def __repr__(self):
        """str: representation of the interval."""
        return f"UTCTimeInterval({self.start_timestamp:d}, {self.end_timestamp:d})"


# Backwards and spelling friendly aliases.
TimeInterval = UTCTimeInterval
UtcTimeInterval = UTCTimeInterval


class TimeUncertainty:
    """The uncertainty of the UTC time of an event.

    Attributes:
        event_data_identifier (str): identifier of the event data the timestamp was
                derived from.
        event_data_stream_identifier (str): identifier of the event data stream the
                timestamp was derived from.
        intervals (list[UTCTimeInterval]): UTC intervals the source value can map
                to. Empty if the UTC time is unknown.
        is_unknown (bool): True if the UTC time cannot be determined.
        precision (str): precision of the original date and time value.
        raw_string (str): original date and time representation as a string.
        raw_value (object): original serializable date and time representation.
        source_data_type (str): data type of the event data.
        source_field (str): name of the event data attribute the timestamp was
                derived from.
        status (str): status of the conversion.
        time_zone (str): time zone basis, for example "Europe/Amsterdam" or
                "UTC+01:00".
        time_zone_source (str): source of the time zone basis.
    """

    def __init__(
        self,
        intervals=None,
        raw_value=None,
        raw_string=None,
        time_zone=None,
        time_zone_source=None,
        precision=None,
        status=STATUS_UNKNOWN,
        is_unknown=True,
        source_field=None,
        source_data_type=None,
        event_data_identifier=None,
        event_data_stream_identifier=None,
    ):
        """Initializes a time uncertainty object.

        Args:
            intervals (Optional[list[UTCTimeInterval]]): UTC intervals.
            raw_value (Optional[object]): original serializable date and time
                    representation.
            raw_string (Optional[str]): original date and time string.
            time_zone (Optional[str]): time zone basis.
            time_zone_source (Optional[str]): source of the time zone basis.
            precision (Optional[str]): precision of the original date and time value.
            status (Optional[str]): status of the conversion.
            is_unknown (Optional[bool]): True if the UTC time is unknown.
            source_field (Optional[str]): name of the event data attribute the
                    timestamp was derived from.
            source_data_type (Optional[str]): data type of the event data.
            event_data_identifier (Optional[str]): identifier of the event data.
            event_data_stream_identifier (Optional[str]): identifier of the event data
                    stream.
        """
        super().__init__()
        self.event_data_identifier = event_data_identifier
        self.event_data_stream_identifier = event_data_stream_identifier
        self.intervals = []
        for interval in intervals or []:
            if isinstance(interval, UTCTimeInterval):
                self.intervals.append(interval)
            else:
                self.intervals.append(UTCTimeInterval(*interval))

        self.intervals.sort()
        self.raw_value = raw_value
        self.raw_string = raw_string
        self.time_zone = time_zone
        self.time_zone_source = time_zone_source
        self.precision = precision
        self.status = status
        self.is_unknown = bool(is_unknown) or not self.intervals
        self.source_field = source_field
        self.source_data_type = source_data_type

    @classmethod
    def CopyFromDict(cls, values):
        """Creates a time uncertainty from a serializable dictionary.

        Args:
            values (dict[str, object]): serializable dictionary.

        Returns:
            TimeUncertainty: time uncertainty.
        """
        values = values or {}

        intervals = []
        for interval_dict in values.get("intervals") or []:
            intervals.append(
                UTCTimeInterval(
                    interval_dict.get("start_timestamp"),
                    interval_dict.get("end_timestamp"),
                )
            )

        return cls(
            intervals=intervals,
            raw_value=values.get("raw_value"),
            raw_string=values.get("raw_string"),
            time_zone=values.get("time_zone"),
            time_zone_source=values.get("time_zone_source"),
            precision=values.get("precision"),
            status=values.get("status", STATUS_UNKNOWN),
            is_unknown=values.get("is_unknown", not intervals),
            source_field=values.get("source_field"),
            source_data_type=values.get("source_data_type"),
            event_data_identifier=values.get("event_data_identifier"),
            event_data_stream_identifier=values.get("event_data_stream_identifier"),
        )

    def CopyToDict(self):
        """Copies the time uncertainty to a serializable dictionary.

        Returns:
            dict[str, object]: serializable dictionary.
        """
        return {
            "event_data_identifier": self.event_data_identifier,
            "event_data_stream_identifier": self.event_data_stream_identifier,
            "intervals": [interval.CopyToDict() for interval in self.intervals],
            "is_unknown": self.is_unknown,
            "precision": self.precision,
            "raw_string": self.raw_string,
            "raw_value": _MakeJSONSafe(self.raw_value),
            "source_data_type": self.source_data_type,
            "source_field": self.source_field,
            "status": self.status,
            "time_zone": self.time_zone,
            "time_zone_source": self.time_zone_source,
        }

    def GetEarliestTimestamp(self):
        """Retrieves the earliest possible UTC timestamp.

        Returns:
            int: timestamp in microseconds since the POSIX epoch or None if unknown.
        """
        if not self.intervals:
            return None
        return min(interval.start_timestamp for interval in self.intervals)

    def GetLatestTimestamp(self):
        """Retrieves the latest possible UTC timestamp.

        Returns:
            int: timestamp in microseconds since the POSIX epoch or None if unknown.
        """
        if not self.intervals:
            return None
        return max(interval.end_timestamp for interval in self.intervals)

    def GetTimestampIntervals(self):
        """Retrieves the UTC time intervals.

        Returns:
            list[tuple[int, int]]: start and end timestamp, both inclusive, in
                    microseconds since the POSIX epoch.
        """
        return [
            (interval.start_timestamp, interval.end_timestamp)
            for interval in self.intervals
        ]

    def GetIntervals(self):
        """Retrieves the UTC time intervals.

        Returns:
            list[tuple[int, int]]: start and end timestamp, both inclusive.
        """
        return self.GetTimestampIntervals()

    def GetUTCIntervals(self):
        """Retrieves the UTC time intervals.

        Returns:
            list[tuple[int, int]]: start and end timestamp, both inclusive.
        """
        return self.GetTimestampIntervals()

    def IntersectsInterval(self, start_timestamp, end_timestamp):
        """Determines if the time uncertainty intersects with an interval.

        Args:
            start_timestamp (int): inclusive start of the interval.
            end_timestamp (int): inclusive end of the interval.

        Returns:
            bool: True if one of the UTC intervals intersects the interval.
        """
        if self.is_unknown:
            return False

        return any(
            interval.Intersects(UTCTimeInterval(start_timestamp, end_timestamp))
            for interval in self.intervals
        )

    def IntersectsTimeRange(self, time_range):
        """Determines if the time uncertainty intersects with a time range.

        Args:
            time_range (TimeRange): time range with inclusive endpoints.

        Returns:
            bool: True if one of the UTC intervals intersects the time range.
        """
        if time_range is None:
            return True

        return self.IntersectsInterval(
            time_range.start_timestamp, time_range.end_timestamp
        )

    def Intersects(self, time_range):
        """Determines if the time uncertainty intersects with a time range.

        Args:
            time_range (TimeRange): time range with inclusive endpoints.

        Returns:
            bool: True if one of the UTC intervals intersects the time range.
        """
        return self.IntersectsTimeRange(time_range)

    def IsBefore(self, other):
        """Determines if the time is strictly before another time.

        Args:
            other (TimeUncertainty): other time uncertainty.

        Returns:
            bool: True if every UTC interval of this time is before every UTC
                    interval of the other time.
        """
        if self.is_unknown or other.is_unknown:
            return False

        return self.GetLatestTimestamp() < other.GetEarliestTimestamp()

    def IsAfter(self, other):
        """Determines if the time is strictly after another time.

        Args:
            other (TimeUncertainty): other time uncertainty.

        Returns:
            bool: True if every UTC interval of this time is after every UTC
                    interval of the other time.
        """
        return other.IsBefore(self)

    @classmethod
    def CreateFromDateTime(
        cls,
        date_time,
        time_zone=None,
        time_zone_source=None,
        source_field=None,
        source_data_type=None,
        event_data_identifier=None,
        event_data_stream_identifier=None,
        raw_value=None,
        raw_string=None,
    ):
        """Creates a time uncertainty from dfDateTime values.

        Args:
            date_time (dfdatetime.DateTimeValues): date and time values.
            time_zone (Optional[datetime.tzinfo]): time zone basis for local time.
            time_zone_source (Optional[str]): source of the time zone basis.
            source_field (Optional[str]): name of the event data attribute the
                    timestamp was derived from.
            source_data_type (Optional[str]): data type of the event data.
            event_data_identifier (Optional[str]): identifier of the event data.
            event_data_stream_identifier (Optional[str]): identifier of the event data
                    stream.
            raw_value (Optional[object]): original serializable date and time
                    representation.
            raw_string (Optional[str]): original date and time string.

        Returns:
            TimeUncertainty: time uncertainty.
        """
        precision = getattr(date_time, "precision", None)
        precision_microseconds = GetPrecisionMicroseconds(precision)

        if raw_value is None:
            raw_value = _CopyDateTimeToSerializableValue(date_time)

        if raw_string is None:
            try:
                raw_string = date_time.CopyToDateTimeString()
            except (AttributeError, TypeError, ValueError):
                raw_string = None

        common_values = {
            "raw_value": raw_value,
            "raw_string": raw_string,
            "precision": precision,
            "source_field": source_field,
            "source_data_type": source_data_type,
            "event_data_identifier": event_data_identifier,
            "event_data_stream_identifier": event_data_stream_identifier,
        }

        if (
            date_time is None
            or isinstance(date_time, dfdatetime_semantic_time.SemanticTime)
            or getattr(date_time, "is_delta", False)
        ):
            return cls(status=STATUS_UNKNOWN, is_unknown=True, **common_values)

        try:
            timestamp = date_time.GetPlasoTimestamp()
        except (AttributeError, TypeError, ValueError, decimal.InvalidOperation):
            timestamp = None

        if timestamp is None:
            return cls(
                status=STATUS_UNKNOWN,
                is_unknown=True,
                time_zone=_GetTimeZoneName(time_zone),
                time_zone_source=time_zone_source or TIME_ZONE_SOURCE_UNKNOWN,
                **common_values,
            )

        time_zone_offset = getattr(date_time, "time_zone_offset", None)
        if time_zone_offset is not None:
            # dfDateTime already applied the offset when calculating the normalized
            # timestamp, so do not subtract it again.
            offsets = [datetime.timedelta(0)]
            time_zone_name = _FormatTimeZoneOffset(time_zone_offset)
            time_zone_source = time_zone_source or TIME_ZONE_SOURCE_EVIDENCE_OFFSET
            status = STATUS_EXACT

        elif getattr(date_time, "is_local_time", False):
            if time_zone is None:
                return cls(
                    status=STATUS_UNKNOWN_TIME_ZONE,
                    is_unknown=True,
                    time_zone=None,
                    time_zone_source=TIME_ZONE_SOURCE_UNKNOWN,
                    **common_values,
                )

            naive_date_time = _TimestampToNaiveDateTime(timestamp)
            offsets, status = _LocalizeNaiveDateTime(naive_date_time, time_zone)

            time_zone_name = _GetTimeZoneName(time_zone)
            time_zone_source = time_zone_source or TIME_ZONE_SOURCE_EVIDENCE_TIME_ZONE

            if status in (STATUS_AMBIGUOUS, STATUS_NONEXISTENT):
                pass

            elif status != STATUS_EXACT:
                return cls(
                    status=STATUS_UNKNOWN,
                    is_unknown=True,
                    time_zone=time_zone_name,
                    time_zone_source=time_zone_source,
                    **common_values,
                )

        else:
            offsets = [datetime.timedelta(0)]
            time_zone_name = _GetTimeZoneName(time_zone) or "UTC"
            time_zone_source = time_zone_source or TIME_ZONE_SOURCE_UTC
            status = STATUS_EXACT

        if status == STATUS_NONEXISTENT:
            return cls(
                status=STATUS_NONEXISTENT,
                is_unknown=True,
                time_zone=time_zone_name,
                time_zone_source=time_zone_source,
                **common_values,
            )

        intervals = []
        seen_intervals = set()
        for utc_offset in offsets:
            offset_microseconds = int(
                utc_offset.total_seconds() * MICROSECONDS_PER_SECOND
            )
            utc_timestamp = timestamp - offset_microseconds
            interval = UTCTimeInterval(
                utc_timestamp, utc_timestamp + precision_microseconds - 1
            )
            if interval not in seen_intervals:
                intervals.append(interval)
                seen_intervals.add(interval)

        if not intervals:
            status = STATUS_UNKNOWN

        return cls(
            intervals=intervals,
            time_zone=time_zone_name,
            time_zone_source=time_zone_source,
            status=status,
            is_unknown=not intervals,
            **common_values,
        )


def _CopyDateTimeToSerializableValue(date_time):
    """Copies date and time values to a JSON-safe serializable value.

    Args:
        date_time (dfdatetime.DateTimeValues): date and time values.

    Returns:
        object: serializable value or None if not available.
    """
    if date_time is None:
        return None

    try:
        raw_value = date_time.CopyToSerializableDict()
    except (AttributeError, TypeError, ValueError):
        return None

    return _MakeJSONSafe(raw_value)


def _FormatTimeZoneOffset(offset_minutes):
    """Formats a time zone offset.

    Args:
        offset_minutes (int): offset in minutes from UTC.

    Returns:
        str: time zone offset, for example "UTC+01:00".
    """
    sign = "+" if offset_minutes >= 0 else "-"
    hours, minutes = divmod(abs(offset_minutes), 60)
    return f"UTC{sign:s}{hours:02d}:{minutes:02d}"


def _GetTimeZoneName(time_zone):
    """Retrieves a human readable name of a time zone.

    Args:
        time_zone (datetime.tzinfo): time zone or None.

    Returns:
        str: time zone name or None if not available.
    """
    if time_zone is None:
        return None

    for attribute_name in ("zone", "key"):
        attribute_value = getattr(time_zone, attribute_name, None)
        if attribute_value:
            return str(attribute_value)

    return str(time_zone)


def _GetTimeZoneOffsetsFromZoneInfo(naive_date_time, time_zone):
    """Retrieves possible UTC offsets using the zoneinfo fold attribute.

    Args:
        naive_date_time (datetime.datetime): date and time without time zone.
        time_zone (datetime.tzinfo): time zone.

    Returns:
        tuple[list[datetime.timedelta], str]: UTC offsets and status.
    """
    offsets = []
    for fold in (0, 1):
        aware_date_time = naive_date_time.replace(tzinfo=time_zone, fold=fold)
        utc_offset = aware_date_time.utcoffset()
        if utc_offset is None:
            continue

        # Verify the offset round trips. For a gap the local time does not exist
        # and the round trip will not return the original wall clock time.
        utc_date_time = (naive_date_time - utc_offset).replace(
            tzinfo=datetime.timezone.utc
        )
        round_trip_date_time = utc_date_time.astimezone(time_zone).replace(tzinfo=None)
        if round_trip_date_time == naive_date_time and utc_offset not in offsets:
            offsets.append(utc_offset)

    if len(offsets) == 2:
        return offsets, STATUS_AMBIGUOUS
    if len(offsets) == 1:
        return offsets, STATUS_EXACT
    return [], STATUS_NONEXISTENT


def _LocalizeNaiveDateTime(naive_date_time, time_zone):
    """Determines the possible UTC offsets of a local date and time.

    Args:
        naive_date_time (datetime.datetime): local date and time without time zone.
        time_zone (datetime.tzinfo): time zone basis.

    Returns:
        tuple[list[datetime.timedelta], str]: UTC offsets and status.
    """
    if pytz is not None and hasattr(time_zone, "localize"):
        try:
            localized_date_time = time_zone.localize(naive_date_time, is_dst=None)
            return [localized_date_time.utcoffset()], STATUS_EXACT

        except pytz.AmbiguousTimeError:
            offsets = []
            for is_dst in (True, False):
                localized_date_time = time_zone.localize(naive_date_time, is_dst=is_dst)
                utc_offset = localized_date_time.utcoffset()
                if utc_offset not in offsets:
                    offsets.append(utc_offset)
            return offsets, STATUS_AMBIGUOUS

        except pytz.NonExistentTimeError:
            return [], STATUS_NONEXISTENT

        except (AttributeError, TypeError, ValueError):
            return [], STATUS_UNKNOWN

    return _GetTimeZoneOffsetsFromZoneInfo(naive_date_time, time_zone)


def _MakeJSONSafe(value):
    """Converts a value into a JSON-safe representation.

    Args:
        value (object): value.

    Returns:
        object: JSON-safe value.
    """
    if value is None or isinstance(value, (bool, float, int, str)):
        return value

    if isinstance(value, decimal.Decimal):
        return str(value)

    if isinstance(value, (datetime.date, datetime.datetime, datetime.time)):
        return value.isoformat()

    if isinstance(value, dict):
        return {
            str(key): _MakeJSONSafe(item_value) for key, item_value in value.items()
        }

    if isinstance(value, (list, tuple, set)):
        return [_MakeJSONSafe(item_value) for item_value in value]

    return str(value)


def _TimestampToNaiveDateTime(timestamp):
    """Converts a POSIX timestamp to a naive date and time.

    Args:
        timestamp (int): timestamp in microseconds since the POSIX epoch.

    Returns:
        datetime.datetime: date and time without time zone.
    """
    return datetime.datetime(1970, 1, 1) + datetime.timedelta(microseconds=timestamp)


def GetEventBounds(event):
    """Retrieves the bounds of the UTC intervals of an event.

    Args:
        event (EventObject): event.

    Returns:
        tuple[int, int]: earliest and latest possible timestamp or (None, None) if
                the time is unknown.
    """
    intervals = GetEventTimestampIntervals(event)
    if not intervals:
        return None, None

    return (
        min(start_timestamp for start_timestamp, _ in intervals),
        max(end_timestamp for _, end_timestamp in intervals),
    )


def GetEventDeduplicationKey(event, event_data=None):
    """Retrieves a key used to deduplicate events.

    The key includes the structured event values hash, which contains the
    evidence path specification, as well as the source field and the original
    time representation of the timestamp. Events with a similar display time and
    text but a different evidence source or timestamp source are therefore not
    merged into a single fact.

    Args:
        event (EventObject): event.
        event_data (Optional[EventData]): event data.

    Returns:
        tuple: deduplication key.
    """
    event_values_hash = None
    event_data_identifier = None
    event_data_stream_identifier = None
    if event_data is not None:
        event_values_hash = getattr(event_data, "_event_values_hash", None)

        if event_values_hash is None:
            event_data_identifier = GetEventSourceIdentifier(event)
            identifier = event_data.GetEventDataStreamIdentifier()
            if identifier:
                try:
                    event_data_stream_identifier = identifier.CopyToString()
                except AttributeError:
                    event_data_stream_identifier = None

    uncertainty = getattr(event, "time_uncertainty", None)
    if uncertainty is not None:
        intervals = tuple(uncertainty.GetTimestampIntervals())
        raw_string = uncertainty.raw_string
    else:
        intervals = None
        raw_string = None

    return (
        getattr(event, "timestamp_desc", None),
        event_values_hash,
        getattr(event, "timestamp_source", None),
        getattr(event, "timestamp_source_data_type", None),
        raw_string,
        intervals,
        event_data_identifier,
        event_data_stream_identifier,
    )


def GetEventSourceIdentifier(event):
    """Retrieves the evidence identifier associated with an event.

    Args:
        event (EventObject): event.

    Returns:
        str: identifier of the event data or None if not available.
    """
    event_data_identifier = event.GetEventDataIdentifier()
    if not event_data_identifier:
        return None

    try:
        return event_data_identifier.CopyToString()
    except AttributeError:
        return None


def GetEventSortKey(event, event_index=0):
    """Retrieves a stable display sort key for an event.

    The key does not assert that the event is ordered relative to other events.
    It only provides a deterministic display order for events with intersecting
    or unknown time intervals. Use IsEventBefore to determine if the order is
    proven.

    Args:
        event (EventObject): event.
        event_index (Optional[int]): index of the event used as final tie breaker.

    Returns:
        tuple: sort key.
    """
    timestamp_desc = getattr(event, "timestamp_desc", None) or ""
    source_identifier = GetEventSourceIdentifier(event) or ""

    if IsEventTimeUnknown(event):
        return (1, 0, 0, timestamp_desc, source_identifier, event_index)

    earliest_timestamp, latest_timestamp = GetEventBounds(event)
    return (
        0,
        earliest_timestamp,
        latest_timestamp,
        timestamp_desc,
        source_identifier,
        event_index,
    )


def GetEventTimestampIntervals(event):
    """Retrieves the UTC time intervals of an event.

    Events that predate the time uncertainty representation are treated as
    precise events with a single point interval.

    Args:
        event (EventObject): event.

    Returns:
        list[tuple[int, int]]: start and end timestamp, both inclusive.
    """
    time_uncertainty = getattr(event, "time_uncertainty", None)
    if time_uncertainty is not None:
        return time_uncertainty.GetTimestampIntervals()

    timestamp = getattr(event, "timestamp", None)
    if timestamp is None:
        return []

    return [(timestamp, timestamp)]


def GetPrecisionMicroseconds(precision):
    """Retrieves the number of microseconds covered by a precision.

    Args:
        precision (str): dfDateTime precision value.

    Returns:
        int: number of microseconds, at least 1.
    """
    value = PRECISION_MICROSECONDS.get(precision)
    if not value:
        return 1
    return max(1, int(value))


def IsEventBefore(event, other):
    """Determines if an event is strictly before another event.

    Args:
        event (EventObject): event.
        other (EventObject): other event.

    Returns:
        bool: True only if every UTC interval of the event ends before every UTC
                interval of the other event starts.
    """
    event_intervals = GetEventTimestampIntervals(event)
    other_intervals = GetEventTimestampIntervals(other)
    if not event_intervals or not other_intervals:
        return False

    return max(end for _, end in event_intervals) < min(
        start for start, _ in other_intervals
    )


def IsEventTimeUnknown(event):
    """Determines if the UTC time of an event is unknown.

    Args:
        event (EventObject): event.

    Returns:
        bool: True if the UTC time is unknown.
    """
    time_uncertainty = getattr(event, "time_uncertainty", None)
    if time_uncertainty is not None:
        return bool(time_uncertainty.is_unknown)

    return getattr(event, "timestamp", None) is None


def EventIntersectsTimeRange(event, time_range):
    """Determines if an event intersects with a time range.

    Args:
        event (EventObject): event.
        time_range (TimeRange): time range with inclusive endpoints or None.

    Returns:
        bool: True if one of the UTC intervals of the event intersects the time
                range. Unknown times never intersect a time range.
    """
    if time_range is None:
        return True

    time_uncertainty = getattr(event, "time_uncertainty", None)
    if time_uncertainty is not None:
        return time_uncertainty.IntersectsTimeRange(time_range)

    intervals = GetEventTimestampIntervals(event)
    if not intervals:
        return False

    return any(
        start_timestamp <= time_range.end_timestamp
        and end_timestamp >= time_range.start_timestamp
        for start_timestamp, end_timestamp in intervals
    )


def MarkTimeOrderProven(events):
    """Marks for each event if its time order relative to all others is proven.

    Events with unknown time, or events whose possible UTC intervals interleave
    with another event, are marked as not proven.

    Args:
        events (list[EventObject]): events.
    """
    import heapq

    bounds = []
    has_unknown_time = False
    for event_index, event in enumerate(events):
        earliest_timestamp, latest_timestamp = GetEventBounds(event)
        if earliest_timestamp is None:
            event.time_order_proven = False
            has_unknown_time = True
        else:
            event.time_order_proven = True
            bounds.append((earliest_timestamp, latest_timestamp, event_index))

    if has_unknown_time:
        # An event with an unknown UTC time cannot be proven to be before or after
        # any other event.
        for event in events:
            event.time_order_proven = False
        return

    bounds.sort()
    active_events = []
    for earliest_timestamp, latest_timestamp, event_index in bounds:
        while active_events and active_events[0][0] < earliest_timestamp:
            heapq.heappop(active_events)

        if active_events:
            events[event_index].time_order_proven = False
            for _, other_event_index in active_events:
                events[other_event_index].time_order_proven = False

        heapq.heappush(active_events, (latest_timestamp, event_index))


def SortEvents(events, time_range=None):
    """Sorts events using a stable display order.

    Args:
        events (list[EventObject]): events.
        time_range (Optional[TimeRange]): time range with inclusive endpoints.

    Returns:
        list[EventObject]: sorted and filtered events.
    """
    indexed_events = []
    for event_index, event in enumerate(events):
        if not EventIntersectsTimeRange(event, time_range):
            continue

        indexed_events.append((event_index, event))

    indexed_events.sort(key=lambda item: GetEventSortKey(item[1], item[0]))

    sorted_events = [event for _, event in indexed_events]
    MarkTimeOrderProven(sorted_events)
    return sorted_events
