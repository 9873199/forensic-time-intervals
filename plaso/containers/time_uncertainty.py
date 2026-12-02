"""Time uncertainty representation for forensic timeline events.

A single microsecond timestamp forces every date and time value into one
absolute instant, even when the source only provides a second-precision local
wall clock, omits the time zone or describes a local time that occurs twice
(daylight saving time overlap) or not at all (DST gap).

This module preserves the information needed to reason about the ordering of
such evidence without inventing a more precise answer:

* the original time representation as found in the source field;
* the source time zone basis (explicit offset, named zone, operator configured
  zone, evidence system configuration or unknown);
* the precision of the source value;
* the derivable UTC interval or intervals. A DST overlap can yield several
  candidate intervals; a value that cannot be converted is explicitly marked
  unknown.

The interval algebra in this module uses integer microseconds since the
POSIX epoch (the Plaso timestamp unit) with explicit endpoint inclusivity.
Ordering is only asserted as proven when the possible interval sets of two
events are disjoint. Overlapping or unknown interval sets only support a
stable display order that must be reported as an unproven temporal relation.

The module deliberately never consults the host local time zone or the rules
of the day the analysis is executed. Time zone rules are only applied for an
explicitly provided :class:`pytz` time zone object.
"""

import datetime

import pytz

from acstore.containers import interface as containers_interface
from acstore.containers import manager as containers_manager

from dfdatetime import definitions as dfdatetime_definitions

#: The source field carried an explicit numeric UTC offset.
TIME_ZONE_BASIS_EXPLICIT_OFFSET = "explicit_offset"

#: The source carried an explicit time zone name or hint.
TIME_ZONE_BASIS_NAMED_ZONE = "named_zone"

#: The time zone was provided by the operator through the extraction options.
TIME_ZONE_BASIS_RUN_CONFIGURATION = "run_configuration"

#: The time zone was derived from the evidence system configuration.
TIME_ZONE_BASIS_SYSTEM_CONFIGURATION = "system_configuration"

#: The source timestamp is an inherently absolute UTC value (POSIX, FILETIME,
#: etc.) or a value that dfDateTime normalizes against UTC.
TIME_ZONE_BASIS_ABSOLUTE_UTC = "absolute_utc"

#: No trustworthy time zone basis is available; the value must not be guessed
#: from the host time zone.
TIME_ZONE_BASIS_UNKNOWN = "unknown"

#: Exactly one UTC interval can be derived.
TIME_UNCERTAINTY_STATUS_RESOLVED = "resolved"

#: Several candidate UTC intervals can be derived (for example a DST overlap).
TIME_UNCERTAINTY_STATUS_AMBIGUOUS = "ambiguous"

#: No UTC interval can be derived.
TIME_UNCERTAINTY_STATUS_UNKNOWN = "unknown"

#: No unknown reason was recorded.
UNKNOWN_REASON_NONE = ""

#: The local time has no time zone basis.
UNKNOWN_REASON_TIME_ZONE = "timezone_unknown"

#: The local wall time does not exist in the resolved time zone (DST gap).
UNKNOWN_REASON_NONEXISTENT_LOCAL_TIME = "nonexistent_local_time"

#: The time elements or underlying date time value are invalid.
UNKNOWN_REASON_INVALID_TIME = "invalid_time"

#: The first event is provably before the second event.
ORDER_RELATION_BEFORE = "proven_before"

#: The first event is provably after the second event.
ORDER_RELATION_AFTER = "proven_after"

#: The possible interval sets overlap or interleave; order is not proven.
ORDER_RELATION_OVERLAP = "unproven_overlap"

#: At least one event has no derivable interval; order cannot be determined.
ORDER_RELATION_UNKNOWN = "unknown"

_MICROSECONDS_PER_SECOND = 1000000

_EPOCH_UTC = datetime.datetime(1970, 1, 1, tzinfo=pytz.UTC)

# Precision identifiers (the string values of dfdatetime.definitions
# PRECISION_* constants) mapped to the width of the precision bucket in
# microseconds. Sub-microsecond precision is represented by a single Plaso
# microsecond bucket.
_PRECISION_MICROSECONDS = {
    "1ns": 1,
    # dfdatetime defines PRECISION_10_NANOSECONDS with the identifier "10s".
    "10s": 1,
    "100ns": 1,
    "1us": 1,
    "10us": 10,
    "100us": 100,
    "1ms": 1000,
    "10ms": 10000,
    "100ms": 100000,
    "1s": 1000000,
    "2s": 2000000,
    "1min": 60000000,
    "1h": 3600000000,
    "1d": 86400000000,
}

_PRECISION_UNIT_MICROSECONDS = {
    "ns": 0,
    "us": 1,
    "ms": 1000,
    "s": 1000000,
    "min": 60000000,
    "h": 3600000000,
    "d": 86400000000,
}


def PrecisionToMicroseconds(precision):
    """Maps a dfDateTime precision identifier to a bucket width in microseconds.

    Args:
      precision (Optional[str]): dfDateTime precision identifier, such as
          ``"1s"`` or ``"1us"``.

    Returns:
      int: precision bucket width in microseconds, at least 1.
    """
    if not precision:
        return _MICROSECONDS_PER_SECOND

    if precision in _PRECISION_MICROSECONDS:
        return _PRECISION_MICROSECONDS[precision]

    for unit, unit_microseconds in _PRECISION_UNIT_MICROSECONDS.items():
        if precision.endswith(unit):
            try:
                multiplier = int(precision[: -len(unit)])
            except ValueError:
                return _MICROSECONDS_PER_SECOND
            width = multiplier * unit_microseconds
            return max(1, width)

    return _MICROSECONDS_PER_SECOND


class TimeInterval:
    """A contiguous interval of UTC microsecond timestamps.

    The interval is expressed on the Plaso timestamp grid: integer
    microseconds since January 1, 1970, 00:00:00 UTC. Endpoint inclusivity is
    explicit so that half-open precision buckets and inclusive query ranges
    can both be represented without ambiguity.

    Attributes:
      start_timestamp (int): start of the interval in microseconds since the
          POSIX epoch.
      end_timestamp (int): end of the interval in microseconds since the
          POSIX epoch.
      start_inclusive (bool): True if ``start_timestamp`` is part of the
          interval.
      end_inclusive (bool): True if ``end_timestamp`` is part of the interval.
    """

    def __init__(
        self,
        start_timestamp,
        end_timestamp,
        start_inclusive=True,
        end_inclusive=False,
    ):
        """Initializes a time interval.

        Args:
          start_timestamp (int): start of the interval in microseconds.
          end_timestamp (int): end of the interval in microseconds.
          start_inclusive (Optional[bool]): whether the start boundary is
              included.
          end_inclusive (Optional[bool]): whether the end boundary is
              included.

        Raises:
          ValueError: if the bounds are not integers or the start is after the
              end for the given endpoint semantics.
        """
        if isinstance(start_timestamp, bool) or not isinstance(start_timestamp, int):
            raise ValueError(
                "start_timestamp must be an integer number of microseconds"
            )
        if isinstance(end_timestamp, bool) or not isinstance(end_timestamp, int):
            raise ValueError("end_timestamp must be an integer number of microseconds")

        self.start_timestamp = start_timestamp
        self.end_timestamp = end_timestamp
        self.start_inclusive = bool(start_inclusive)
        self.end_inclusive = bool(end_inclusive)

        if self._lower_bound() > self._upper_bound_exclusive():
            raise ValueError(
                f"Invalid time interval: [{start_timestamp:d}, {end_timestamp:d}] "
                f"with inclusivity start={start_inclusive!s} "
                f"end={end_inclusive!s}"
            )

    def _lower_bound(self):
        """Returns the first microsecond grid index covered by the interval."""
        if self.start_inclusive:
            return self.start_timestamp
        return self.start_timestamp + 1

    def _upper_bound_exclusive(self):
        """Returns the one-past-last microsecond grid index covered."""
        if self.end_inclusive:
            return self.end_timestamp + 1
        return self.end_timestamp

    def GetDurationMicroseconds(self):
        """Retrieves the duration covered by the interval in microseconds.

        Returns:
          int: duration in microseconds, or 0 for an empty interval.
        """
        return max(0, self._upper_bound_exclusive() - self._lower_bound())

    def Intersects(self, other):
        """Determines whether this interval intersects another interval.

        Intersection uses the explicit endpoint semantics on the microsecond
        grid. Two intervals that only touch at a boundary with matching
        inclusivity do not share a microsecond and are considered disjoint.

        Args:
          other (TimeInterval): interval to compare against.

        Returns:
          bool: True if the intervals share at least one microsecond.
        """
        return max(self._lower_bound(), other._lower_bound()) < min(
            self._upper_bound_exclusive(), other._upper_bound_exclusive()
        )

    def IsBefore(self, other):
        """Determines whether this interval is entirely before another.

        Args:
          other (TimeInterval): interval to compare against.

        Returns:
          bool: True if every microsecond of this interval precedes every
              microsecond of the other interval.
        """
        return self._upper_bound_exclusive() <= other._lower_bound()

    def IsAfter(self, other):
        """Determines whether this interval is entirely after another.

        Args:
          other (TimeInterval): interval to compare against.

        Returns:
          bool: True if every microsecond of this interval follows every
              microsecond of the other interval.
        """
        return other._upper_bound_exclusive() <= self._lower_bound()

    def ToDict(self):
        """Serializes the interval to a JSON-friendly dictionary."""
        return {
            "end_inclusive": self.end_inclusive,
            "end_timestamp": self.end_timestamp,
            "start_inclusive": self.start_inclusive,
            "start_timestamp": self.start_timestamp,
        }

    @classmethod
    def FromDict(cls, interval_dict):
        """Deserializes an interval from a dictionary.

        Args:
          interval_dict (dict[str, object]): serialized interval.

        Returns:
          TimeInterval: interval object.
        """
        return cls(
            interval_dict["start_timestamp"],
            interval_dict["end_timestamp"],
            start_inclusive=interval_dict.get("start_inclusive", True),
            end_inclusive=interval_dict.get("end_inclusive", False),
        )

    def __eq__(self, other):
        if not isinstance(other, TimeInterval):
            return NotImplemented
        return self.ToDict() == other.ToDict()

    def __hash__(self):
        return hash(
            (
                self.start_timestamp,
                self.end_timestamp,
                self.start_inclusive,
                self.end_inclusive,
            )
        )

    def __repr__(self):
        start_bracket = "[" if self.start_inclusive else "("
        end_bracket = "]" if self.end_inclusive else ")"
        return (
            f"TimeInterval({start_bracket}{self.start_timestamp:d}, "
            f"{self.end_timestamp:d}{end_bracket})"
        )


class TimeSourceProvenance:
    """Parser-provided provenance for a source date and time value.

    Parsers attach an instance to the ``dfdatetime.DateTimeValues`` object they
    produce using :func:`SetTimeSourceProvenance`. The timeliner consumes it
    while building the :class:`TimeUncertainty` and it is not serialized as
    part of the date time value itself.

    Attributes:
      original_time (Optional[str]): original time representation as it
          appeared in the source field.
      source_format (Optional[str]): name of the source format or parser
          plugin that produced the value.
    """

    def __init__(self, original_time=None, source_format=None):
        """Initializes source provenance.

        Args:
          original_time (Optional[str]): original time representation.
          source_format (Optional[str]): source format identifier.
        """
        self.original_time = original_time
        self.source_format = source_format


_PROVENANCE_ATTRIBUTE_NAME = "plaso_time_source_provenance"


def SetTimeSourceProvenance(date_time, original_time=None, source_format=None):
    """Attaches source provenance to a dfDateTime date and time value.

    Args:
      date_time (dfdatetime.DateTimeValues): date and time value produced by a
          parser.
      original_time (Optional[str]): original time representation as found in
          the source field.
      source_format (Optional[str]): source format or parser plugin name.
    """
    provenance = TimeSourceProvenance(
        original_time=original_time, source_format=source_format
    )
    setattr(date_time, _PROVENANCE_ATTRIBUTE_NAME, provenance)


def GetTimeSourceProvenance(date_time):
    """Retrieves source provenance attached to a date and time value.

    Args:
      date_time (dfdatetime.DateTimeValues): date and time value.

    Returns:
      Optional[TimeSourceProvenance]: provenance or None if not attached.
    """
    return getattr(date_time, _PROVENANCE_ATTRIBUTE_NAME, None)


class TimeZoneBasis:
    """Explicit time zone basis used to derive UTC intervals.

    Attributes:
      basis (str): one of the ``TIME_ZONE_BASIS_*`` constants.
      reference (Optional[str]): human readable time zone reference, such as
          ``"America/New_York"`` or ``"UTC-05:00"``.
      time_zone (Optional[pytz.tzinfo.tzfile]): resolved time zone rule used
          for DST candidate enumeration, or None for offset/absolute bases.
    """

    def __init__(self, basis, reference=None, time_zone=None):
        """Initializes a time zone basis.

        Args:
          basis (str): basis identifier.
          reference (Optional[str]): time zone reference string.
          time_zone (Optional[pytz tzinfo]): explicit time zone rule.
        """
        self.basis = basis
        self.reference = reference
        self.time_zone = time_zone


class TimeUncertainty(containers_interface.AttributeContainer):
    """Uncertainty-preserving time representation attached to an event.

    The container keeps the original source representation and its provenance
    together with the precision and the derivable UTC interval set. It is
    serialized through the attribute container schema and therefore survives
    storage write/read cycles.

    Attributes:
      original_time (str): original time representation from the source
          field.
      source_field (str): name of the EventData attribute that generated the
          timestamp.
      source_event_data_identifier (str): storage identifier of the EventData
          record, linking the timestamp to its source record.
      evidence_identifier (str): storage identifier of the EventDataStream
          (evidence stream) the record belongs to.
      evidence_location (str): best effort location of the evidence, such as
          the source file path specification location.
      timezone_basis (str): one of the ``TIME_ZONE_BASIS_*`` constants.
      timezone_reference (str): time zone name or offset reference.
      precision (str): dfDateTime precision identifier.
      status (str): one of the ``TIME_UNCERTAINTY_STATUS_*`` constants.
      unknown_reason (str): one of the ``UNKNOWN_REASON_*`` constants when
          status is unknown.
      intervals (list[TimeInterval]): derivable UTC intervals, possibly empty
          for unknown values and possibly several for DST overlap.
    """

    CONTAINER_TYPE = "time_uncertainty"

    SCHEMA = {
        "evidence_identifier": "str",
        "evidence_location": "str",
        "intervals": "List[TimeInterval]",
        "original_time": "str",
        "precision": "str",
        "source_event_data_identifier": "str",
        "source_field": "str",
        "status": "str",
        "timezone_basis": "str",
        "timezone_reference": "str",
        "unknown_reason": "str",
    }

    def __init__(self):
        """Initializes a time uncertainty container."""
        super().__init__()
        self.original_time = None
        self.source_field = None
        self.source_event_data_identifier = None
        self.evidence_identifier = None
        self.evidence_location = None
        self.timezone_basis = TIME_ZONE_BASIS_UNKNOWN
        self.timezone_reference = None
        self.precision = None
        self.status = TIME_UNCERTAINTY_STATUS_UNKNOWN
        self.unknown_reason = UNKNOWN_REASON_NONE
        self.intervals = []

    def AddInterval(self, interval):
        """Adds a derivable UTC interval.

        Args:
          interval (TimeInterval): interval to add.
        """
        if not isinstance(interval, TimeInterval):
            raise TypeError("interval must be a TimeInterval instance")
        self.intervals.append(interval)

    def GetIntervals(self):
        """Retrieves the derivable UTC intervals.

        Returns:
          list[TimeInterval]: intervals in derivation order.
        """
        return list(self.intervals)

    def GetEarliestStartTimestamp(self):
        """Retrieves the earliest interval start in microseconds.

        Returns:
          Optional[int]: earliest start timestamp or None when no interval is
              available.
        """
        if not self.intervals:
            return None
        return min(interval.start_timestamp for interval in self.intervals)

    def GetLatestEndTimestamp(self):
        """Retrieves the latest interval end in microseconds.

        Returns:
          Optional[int]: latest end timestamp or None when no interval is
              available.
        """
        if not self.intervals:
            return None
        return max(interval.end_timestamp for interval in self.intervals)

    def GetDisplayAnchorTimestamp(self):
        """Retrieves a deterministic display anchor in microseconds.

        The anchor is the earliest derivable interval start. It is only used
        for stable display ordering and legacy-compatible numeric sorting;
        it must not be interpreted as a proven instant.

        Returns:
          Optional[int]: display anchor or None for unknown values.
        """
        return self.GetEarliestStartTimestamp()

    def HasKnownIntervals(self):
        """Determines whether at least one UTC interval is derivable."""
        return bool(self.intervals)

    def IntersectsTimeRange(
        self,
        start_timestamp=None,
        end_timestamp=None,
        start_inclusive=True,
        end_inclusive=True,
    ):
        """Determines whether the uncertainty intersects a query time range.

        Uses intersection semantics with explicit endpoints. A value without
        derivable intervals never intersects a range under this strict
        semantics; callers that need to retain unplaceable records should
        treat :attr:`status` separately.

        Args:
          start_timestamp (Optional[int]): range start in microseconds or
              None for negative infinity.
          end_timestamp (Optional[int]): range end in microseconds or None
              for positive infinity.
          start_inclusive (Optional[bool]): whether the range start is
              included.
          end_inclusive (Optional[bool]): whether the range end is included.

        Returns:
          bool: True if any derivable interval intersects the range.
        """
        if not self.intervals:
            return False

        query_lower = (
            None
            if start_timestamp is None
            else (start_timestamp if start_inclusive else start_timestamp + 1)
        )
        query_upper_exclusive = (
            None
            if end_timestamp is None
            else (end_timestamp + 1 if end_inclusive else end_timestamp)
        )

        for interval in self.intervals:
            interval_lower = interval._lower_bound()  # pylint: disable=protected-access
            interval_upper = (
                interval._upper_bound_exclusive()
            )  # pylint: disable=protected-access

            intersects_lower = query_upper_exclusive is None or (
                interval_lower < query_upper_exclusive
            )
            intersects_upper = query_lower is None or (query_lower < interval_upper)
            if intersects_lower and intersects_upper:
                return True

        return False

    def CompareTo(self, other):
        """Compares the possible UTC interval sets with another uncertainty.

        Args:
          other (TimeUncertainty): uncertainty to compare against.

        Returns:
          str: one of the ``ORDER_RELATION_*`` constants.
        """
        if (
            not isinstance(other, TimeUncertainty)
            or self.status == TIME_UNCERTAINTY_STATUS_UNKNOWN
            or other.status == TIME_UNCERTAINTY_STATUS_UNKNOWN
            or not self.intervals
            or not other.intervals
        ):
            return ORDER_RELATION_UNKNOWN

        self_upper = max(
            interval._upper_bound_exclusive()  # pylint: disable=protected-access
            for interval in self.intervals
        )
        other_lower = min(
            interval._lower_bound()  # pylint: disable=protected-access
            for interval in other.intervals
        )
        if self_upper <= other_lower:
            return ORDER_RELATION_BEFORE

        other_upper = max(
            interval._upper_bound_exclusive()  # pylint: disable=protected-access
            for interval in other.intervals
        )
        self_lower = min(
            interval._lower_bound()  # pylint: disable=protected-access
            for interval in self.intervals
        )
        if other_upper <= self_lower:
            return ORDER_RELATION_AFTER

        return ORDER_RELATION_OVERLAP

    def ToDict(self):
        """Serializes the uncertainty container to a JSON-friendly dictionary."""
        return {
            "__container_type__": self.CONTAINER_TYPE,
            "__type__": "AttributeContainer",
            "evidence_identifier": self.evidence_identifier,
            "evidence_location": self.evidence_location,
            "intervals": [interval.ToDict() for interval in self.intervals],
            "original_time": self.original_time,
            "precision": self.precision,
            "source_event_data_identifier": self.source_event_data_identifier,
            "source_field": self.source_field,
            "status": self.status,
            "timezone_basis": self.timezone_basis,
            "timezone_reference": self.timezone_reference,
            "unknown_reason": self.unknown_reason,
        }

    @classmethod
    def FromDict(cls, uncertainty_dict):
        """Deserializes an uncertainty container from a dictionary.

        Args:
          uncertainty_dict (dict[str, object]): serialized uncertainty.

        Returns:
          TimeUncertainty: uncertainty container.
        """
        uncertainty = cls()
        uncertainty.original_time = uncertainty_dict.get("original_time")
        uncertainty.source_field = uncertainty_dict.get("source_field")
        uncertainty.source_event_data_identifier = uncertainty_dict.get(
            "source_event_data_identifier"
        )
        uncertainty.evidence_identifier = uncertainty_dict.get("evidence_identifier")
        uncertainty.evidence_location = uncertainty_dict.get("evidence_location")
        uncertainty.timezone_basis = uncertainty_dict.get(
            "timezone_basis", TIME_ZONE_BASIS_UNKNOWN
        )
        uncertainty.timezone_reference = uncertainty_dict.get("timezone_reference")
        uncertainty.precision = uncertainty_dict.get("precision")
        uncertainty.status = uncertainty_dict.get(
            "status", TIME_UNCERTAINTY_STATUS_UNKNOWN
        )
        uncertainty.unknown_reason = uncertainty_dict.get(
            "unknown_reason", UNKNOWN_REASON_NONE
        )
        intervals = uncertainty_dict.get("intervals") or []
        for interval_dict in intervals:
            uncertainty.AddInterval(TimeInterval.FromDict(interval_dict))
        return uncertainty


containers_manager.AttributeContainersManager.RegisterAttributeContainer(
    TimeUncertainty
)


def _MicrosecondsFromAwareDateTime(date_time_object):
    """Converts a timezone-aware datetime to integer POSIX microseconds."""
    utc_date_time = date_time_object.astimezone(pytz.UTC)
    delta = utc_date_time - _EPOCH_UTC
    return (delta.days * 86400 + delta.seconds) * _MICROSECONDS_PER_SECOND + (
        delta.microseconds
    )


def _GetTimeElementsTuple(date_time):
    """Retrieves the time elements tuple from a dfDateTime time elements value.

    Args:
      date_time (dfdatetime.DateTimeValues): date and time value.

    Returns:
      tuple[int, ...]|None: time elements, typically
          ``(year, month, day, hour, minute, second[, microsecond])``.
    """
    time_elements_tuple = getattr(date_time, "_time_elements_tuple", None)
    if time_elements_tuple is None:
        get_time_elements_tuple = getattr(date_time, "GetTimeElementsTuple", None)
        if callable(get_time_elements_tuple):
            try:
                time_elements_tuple = get_time_elements_tuple()
            except Exception:  # pylint: disable=broad-except
                time_elements_tuple = None
    return time_elements_tuple


def _RenderOriginalTime(date_time):
    """Renders a best-effort original time representation from a dfDateTime.

    Parser-attached provenance is preferred; this fallback produces an ISO 8601
    representation for absolute values and the naive elements for local time
    values.

    Args:
      date_time (dfdatetime.DateTimeValues): date and time value.

    Returns:
      Optional[str]: rendered original representation or None.
    """
    copy_to_iso = getattr(date_time, "CopyToDateTimeStringISO8601", None)
    if callable(copy_to_iso):
        try:
            iso_string = copy_to_iso()
            if iso_string:
                return iso_string
        except Exception:  # pylint: disable=broad-except
            pass
    return str(date_time) if date_time is not None else None


def BuildTimeUncertainty(
    date_time,
    source_field,
    timezone_basis,
    source_event_data_identifier=None,
    evidence_identifier=None,
    evidence_location=None,
    original_time=None,
):
    """Builds a :class:`TimeUncertainty` from a dfDateTime value.

    All time zone rule evaluation uses the explicit ``timezone_basis``; the
    host local time zone is never consulted.

    Args:
      date_time (dfdatetime.DateTimeValues): parsed date and time value.
      source_field (str): EventData attribute name that generated the event
          timestamp.
      timezone_basis (TimeZoneBasis): resolved source time zone basis.
      source_event_data_identifier (Optional[str]): EventData storage
          identifier string.
      evidence_identifier (Optional[str]): EventDataStream storage identifier
          string.
      evidence_location (Optional[str]): evidence location string.
      original_time (Optional[str]): explicit original representation; when
          omitted parser provenance or a rendered representation is used.

    Returns:
      TimeUncertainty: uncertainty representation.
    """
    uncertainty = TimeUncertainty()
    uncertainty.source_field = source_field or None
    uncertainty.source_event_data_identifier = source_event_data_identifier
    uncertainty.evidence_identifier = evidence_identifier
    uncertainty.evidence_location = evidence_location
    uncertainty.timezone_basis = (
        timezone_basis.basis if timezone_basis is not None else TIME_ZONE_BASIS_UNKNOWN
    )
    uncertainty.timezone_reference = (
        timezone_basis.reference if timezone_basis is not None else None
    )
    uncertainty.precision = (
        getattr(date_time, "precision", None)
        or dfdatetime_definitions.PRECISION_1_SECOND
    )

    provenance = GetTimeSourceProvenance(date_time)
    if original_time is None and provenance is not None:
        original_time = provenance.original_time
    if original_time is None:
        original_time = _RenderOriginalTime(date_time)
    uncertainty.original_time = original_time

    if timezone_basis is None or timezone_basis.basis == TIME_ZONE_BASIS_UNKNOWN:
        uncertainty.status = TIME_UNCERTAINTY_STATUS_UNKNOWN
        uncertainty.unknown_reason = UNKNOWN_REASON_TIME_ZONE
        return uncertainty

    precision_width = PrecisionToMicroseconds(uncertainty.precision)

    try:
        if timezone_basis.basis == TIME_ZONE_BASIS_EXPLICIT_OFFSET or (
            timezone_basis.basis in (TIME_ZONE_BASIS_ABSOLUTE_UTC,)
        ):
            anchor_timestamp = date_time.GetPlasoTimestamp()
            if anchor_timestamp is None:
                raise ValueError("date time has no normalized timestamp")
            uncertainty.AddInterval(
                TimeInterval(
                    anchor_timestamp,
                    anchor_timestamp + precision_width,
                    start_inclusive=True,
                    end_inclusive=False,
                )
            )
            uncertainty.status = TIME_UNCERTAINTY_STATUS_RESOLVED
            return uncertainty

        time_elements_tuple = _GetTimeElementsTuple(date_time)
        if not time_elements_tuple or len(time_elements_tuple) < 6:
            raise ValueError("date time has no time elements")

        year, month, day_of_month, hours, minutes, seconds = time_elements_tuple[:6]
        microseconds = time_elements_tuple[6] if len(time_elements_tuple) > 6 else 0
        naive_date_time = datetime.datetime(
            year,
            month,
            day_of_month,
            hours,
            minutes,
            seconds,
            microsecond=microseconds,
        )

        time_zone = timezone_basis.time_zone
        if time_zone is None:
            time_zone = pytz.UTC

        try:
            localized = time_zone.localize(naive_date_time, is_dst=None)
            candidates = [localized]
        except pytz.AmbiguousTimeError:
            # The local wall time occurs twice (DST overlap): keep both
            # possible instants instead of silently choosing one offset.
            candidates = [
                time_zone.localize(naive_date_time, is_dst=True),
                time_zone.localize(naive_date_time, is_dst=False),
            ]
        except pytz.NonExistentTimeError:
            uncertainty.status = TIME_UNCERTAINTY_STATUS_UNKNOWN
            uncertainty.unknown_reason = UNKNOWN_REASON_NONEXISTENT_LOCAL_TIME
            return uncertainty

        for candidate in candidates:
            anchor_timestamp = _MicrosecondsFromAwareDateTime(candidate)
            uncertainty.AddInterval(
                TimeInterval(
                    anchor_timestamp,
                    anchor_timestamp + precision_width,
                    start_inclusive=True,
                    end_inclusive=False,
                )
            )

        uncertainty.status = (
            TIME_UNCERTAINTY_STATUS_AMBIGUOUS
            if len(uncertainty.intervals) > 1
            else TIME_UNCERTAINTY_STATUS_RESOLVED
        )
        return uncertainty

    except (ValueError, TypeError, OverflowError, pytz.UnknownTimeZoneError):
        uncertainty.status = TIME_UNCERTAINTY_STATUS_UNKNOWN
        uncertainty.unknown_reason = UNKNOWN_REASON_INVALID_TIME
        return uncertainty


def BuildUnknownTimeUncertainty(
    source_field,
    reason=UNKNOWN_REASON_INVALID_TIME,
    source_event_data_identifier=None,
    evidence_identifier=None,
    evidence_location=None,
    original_time=None,
    precision=None,
):
    """Builds an explicitly unknown uncertainty container.

    Args:
      source_field (str): EventData attribute name.
      reason (Optional[str]): one of the ``UNKNOWN_REASON_*`` constants.
      source_event_data_identifier (Optional[str]): EventData identifier.
      evidence_identifier (Optional[str]): EventDataStream identifier.
      evidence_location (Optional[str]): evidence location.
      original_time (Optional[str]): original representation.
      precision (Optional[str]): precision identifier.

    Returns:
      TimeUncertainty: unknown uncertainty container.
    """
    uncertainty = TimeUncertainty()
    uncertainty.source_field = source_field or None
    uncertainty.source_event_data_identifier = source_event_data_identifier
    uncertainty.evidence_identifier = evidence_identifier
    uncertainty.evidence_location = evidence_location
    uncertainty.timezone_basis = TIME_ZONE_BASIS_UNKNOWN
    uncertainty.precision = precision
    uncertainty.status = TIME_UNCERTAINTY_STATUS_UNKNOWN
    uncertainty.unknown_reason = reason
    uncertainty.original_time = original_time
    return uncertainty


def EventMatchesTimeRange(event, time_range):
    """Applies intersection semantics for a storage time range.

    Events carrying a :class:`TimeUncertainty` are matched by interval
    intersection with explicit endpoints. Legacy events without uncertainty
    are matched by their single ``timestamp`` using the range endpoints.

    Args:
      event (plaso.containers.events.EventObject): event to match.
      time_range (Optional[plaso.storage.time_range.TimeRange]): time range
          or None to match all events.

    Returns:
      bool: True if the event matches the range.
    """
    if time_range is None:
        return True

    start_timestamp = getattr(time_range, "start_timestamp", None)
    end_timestamp = getattr(time_range, "end_timestamp", None)
    start_inclusive = getattr(time_range, "start_inclusive", True)
    end_inclusive = getattr(time_range, "end_inclusive", True)

    uncertainty = getattr(event, "time_uncertainty", None)
    if isinstance(uncertainty, TimeUncertainty):
        return uncertainty.IntersectsTimeRange(
            start_timestamp=start_timestamp,
            end_timestamp=end_timestamp,
            start_inclusive=start_inclusive,
            end_inclusive=end_inclusive,
        )

    timestamp = getattr(event, "timestamp", None)
    if timestamp is None:
        return False

    if start_timestamp is not None:
        if start_inclusive:
            if timestamp < start_timestamp:
                return False
        elif timestamp <= start_timestamp:
            return False

    if end_timestamp is not None:
        if end_inclusive:
            if timestamp > end_timestamp:
                return False
        elif timestamp >= end_timestamp:
            return False

    return True


def CompareEventOrdering(event_a, event_b):
    """Determines the proven temporal relation between two events.

    Args:
      event_a (plaso.containers.events.EventObject): first event.
      event_b (plaso.containers.events.EventObject): second event.

    Returns:
      str: one of the ``ORDER_RELATION_*`` constants. Legacy events without
      uncertainty are compared by their single timestamp.
    """
    uncertainty_a = getattr(event_a, "time_uncertainty", None)
    uncertainty_b = getattr(event_b, "time_uncertainty", None)

    if isinstance(uncertainty_a, TimeUncertainty) and isinstance(
        uncertainty_b, TimeUncertainty
    ):
        return uncertainty_a.CompareTo(uncertainty_b)

    timestamp_a = getattr(event_a, "timestamp", None)
    timestamp_b = getattr(event_b, "timestamp", None)
    if timestamp_a is None or timestamp_b is None:
        return ORDER_RELATION_UNKNOWN
    if timestamp_a < timestamp_b:
        return ORDER_RELATION_BEFORE
    if timestamp_a > timestamp_b:
        return ORDER_RELATION_AFTER
    return ORDER_RELATION_OVERLAP


def EventDisplaySortKey(event):
    """Builds a deterministic, host-time-zone-independent display sort key.

    The key uses the earliest derivable interval anchor (or the legacy
    timestamp) followed by provenance coordinates and the event identifier so
    that overlapping or unknown events still get a stable total order. The
    order produced by this key is a display order, not a proven chronological
    assertion.

    Args:
      event (plaso.containers.events.EventObject): event.

    Returns:
      tuple: comparable sort key.
    """
    uncertainty = getattr(event, "time_uncertainty", None)
    if isinstance(uncertainty, TimeUncertainty):
        anchor = uncertainty.GetDisplayAnchorTimestamp()
        evidence = (
            uncertainty.evidence_identifier
            or uncertainty.source_event_data_identifier
            or uncertainty.evidence_location
            or ""
        )
        source_field = uncertainty.source_field or ""
        original_time = uncertainty.original_time or ""
        timezone_basis = uncertainty.timezone_basis or ""
    else:
        anchor = getattr(event, "timestamp", None)
        evidence = ""
        source_field = ""
        original_time = ""
        timezone_basis = ""

    if anchor is None:
        anchor = getattr(event, "timestamp", None) or 0

    identifier = event.GetIdentifier() if hasattr(event, "GetIdentifier") else None
    identifier_string = identifier.CopyToString() if identifier is not None else ""

    return (
        int(anchor),
        getattr(event, "timestamp_desc", None) or "",
        evidence,
        source_field,
        timezone_basis,
        original_time,
        identifier_string,
    )


def SortEventsWithUncertainty(events):
    """Sorts events using the stable uncertainty-aware display key.

    The sort is deterministic and independent of the host time zone. Callers
    should use :func:`BuildOrderingReport` to label which adjacent orders are
    actually proven.

    Args:
      events (list[EventObject]): events to sort.

    Returns:
      list[EventObject]: sorted events (a new list).
    """
    return sorted(events, key=EventDisplaySortKey)


def GetEventFactIdentityKey(event, event_data=None):
    """Builds a strong identity key for an event fact.

    The key combines the evidence stream/source record coordinates, the source
    timestamp field and the original representation. It never relies on the
    displayed time string or message text alone, so records from different
    sources with similar times are not conflated.

    Args:
      event (plaso.containers.events.EventObject): event.
      event_data (Optional[plaso.containers.events.EventData]): associated
          event data, used to include the structured values hash when
          available.

    Returns:
      tuple[str, ...]: identity key.
    """
    uncertainty = getattr(event, "time_uncertainty", None)
    if isinstance(uncertainty, TimeUncertainty):
        evidence_identity = (
            uncertainty.evidence_identifier
            or uncertainty.source_event_data_identifier
            or uncertainty.evidence_location
            or ""
        )
        source_field = uncertainty.source_field or ""
        original_time = uncertainty.original_time or ""
    else:
        event_data_identifier = event.GetEventDataIdentifier()
        evidence_identity = (
            event_data_identifier.CopyToString()
            if event_data_identifier is not None
            else ""
        )
        source_field = ""
        original_time = ""

    values_hash = ""
    if event_data is not None:
        values_hash = getattr(event_data, "_event_values_hash", None) or ""

    event_identifier = event.GetIdentifier()
    event_identifier_string = (
        event_identifier.CopyToString() if event_identifier is not None else ""
    )

    return (
        evidence_identity,
        source_field,
        original_time,
        getattr(event, "timestamp_desc", None) or "",
        values_hash,
        event_identifier_string,
    )


def GetDeduplicationKey(event, event_data=None):
    """Builds the strong identity key used for deduplication.

    Unlike :func:`GetEventFactIdentityKey` the storage row identifier is not
    part of the key, so repeated copies of the same source fact can be
    recognized. The key still includes the evidence stream/source record
    coordinates, the source timestamp field, the original representation and
    the structured event values hash; it never relies on the displayed time
    string or message text alone.

    Args:
      event (plaso.containers.events.EventObject): event.
      event_data (Optional[plaso.containers.events.EventData]): associated
          event data.

    Returns:
      tuple[str, ...]: deduplication key.
    """
    fact_key = GetEventFactIdentityKey(event, event_data=event_data)
    return fact_key[:-1]


def DeduplicateEvents(events, event_data_by_identifier=None):
    """Deduplicates events using the strong fact identity key.

    The first occurrence of each identity key is retained and the original
    order is preserved. Events from different evidence sources are never
    merged because their evidence coordinates differ.

    Args:
      events (list[EventObject]): events to deduplicate.
      event_data_by_identifier (Optional[dict[str, EventData]]): mapping of
          EventData identifier strings to event data containers, used to
          include the structured values hash.

    Returns:
      list[EventObject]: deduplicated events.
    """
    deduplicated = []
    seen_keys = set()
    for event in events:
        event_data = None
        if event_data_by_identifier is not None:
            event_data_identifier = event.GetEventDataIdentifier()
            if event_data_identifier is not None:
                event_data = event_data_by_identifier.get(
                    event_data_identifier.CopyToString()
                )

        key = GetDeduplicationKey(event, event_data=event_data)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        deduplicated.append(event)
    return deduplicated


def BuildOrderingReport(ordered_events):
    """Builds an adjacent-pair ordering report for an ordered event sequence.

    Args:
      ordered_events (list[EventObject]): events already in display order.

    Returns:
      list[dict]: one entry per adjacent pair with the proven relation and
          stable identity labels.
    """
    report = []
    for index in range(len(ordered_events) - 1):
        event_a = ordered_events[index]
        event_b = ordered_events[index + 1]
        relation = CompareEventOrdering(event_a, event_b)

        uncertainty_a = getattr(event_a, "time_uncertainty", None)
        uncertainty_b = getattr(event_b, "time_uncertainty", None)

        def _label(event, uncertainty):
            if isinstance(uncertainty, TimeUncertainty):
                return {
                    "evidence_identifier": uncertainty.evidence_identifier,
                    "evidence_location": uncertainty.evidence_location,
                    "original_time": uncertainty.original_time,
                    "source_field": uncertainty.source_field,
                    "status": uncertainty.status,
                }
            return {
                "evidence_identifier": None,
                "evidence_location": None,
                "original_time": None,
                "source_field": None,
                "status": None,
            }

        report.append(
            {
                "index": index,
                "relation": relation,
                "event_a": _label(event_a, uncertainty_a),
                "event_b": _label(event_b, uncertainty_b),
            }
        )
    return report
