"""Event attribute containers."""

import hashlib
import re

from acstore.containers import interface
from acstore.containers import manager

from dfdatetime import interface as dfdatetime_interface

from plaso.lib import time_uncertainty


def CalculateEventDataStreamHashAttributes(event_data_stream):
    """Calculates the event data stream portion of the event values hash.

    The returned strings are byte-identical for every event data that shares
    the same event data stream, so they can be calculated once and reused.

    Args:
      event_data_stream (EventDataStream): event data stream.

    Returns:
      list[str]: event data stream attribute strings used to calculate the
          event values hash.

    Raises:
      RuntimeError: if the event values hash cannot be determined.
    """
    attributes = []

    for attribute_name, attribute_value in sorted(event_data_stream.GetAttributes()):
        if attribute_name == "path_spec":
            attribute_value = attribute_value.comparable

        elif not isinstance(attribute_value, (bool, float, int, list, str)):
            raise RuntimeError(
                f"Unsupported attribute: {attribute_name:s} value type: "
                f"{type(attribute_value)!s}"
            )

        try:
            attributes.append(f"{attribute_name:s}: {attribute_value!s}")
        except UnicodeDecodeError:
            raise RuntimeError(f"Failed to decode attribute {attribute_name:s}")

    return attributes


def CalculateEventValuesHash(
    event_data, event_data_stream, event_data_stream_attributes=None
):
    """Calculates a digest hash of the event values.

    Args:
      event_data (EventData): event data.
      event_data_stream (EventDataStream): an event data stream or None if not
          available.
      event_data_stream_attributes (Optional[list[str]]): precomputed event
          data stream attribute strings, as returned by
          CalculateEventDataStreamHashAttributes, to reuse across event data
          that share the same event data stream. If None the strings are
          calculated from event_data_stream.

    Returns:
      str: digest hash of the event values content.

    Raises:
      RuntimeError: if the event values hash cannot be determined.
    """
    attributes = [f"data_type: {event_data.data_type:s}"]

    for attribute_name, attribute_value in sorted(event_data.GetAttributes()):
        if attribute_value is None or attribute_name in (
            "_corrupted",
            "_event_data_stream_identifier",
            "_event_values_hash",
            "_parser_chain",
            "_recovered",
            "data_type",
        ):
            continue

        # Ignore date and time values.
        if isinstance(attribute_value, dfdatetime_interface.DateTimeValues):
            continue

        if (
            isinstance(attribute_value, list)
            and attribute_value
            and isinstance(attribute_value[0], dfdatetime_interface.DateTimeValues)
        ):
            continue

        if not isinstance(attribute_value, (bool, float, int, list, str)):
            raise RuntimeError(
                f"Unsupported attribute: {attribute_name:s} value type: "
                f"{type(attribute_value)!s}"
            )

        try:
            attributes.append(f"{attribute_name:s}: {attribute_value!s}")
        except UnicodeDecodeError:
            raise RuntimeError(f"Failed to decode attribute {attribute_name:s}")

    if event_data_stream:
        if event_data_stream_attributes is None:
            event_data_stream_attributes = CalculateEventDataStreamHashAttributes(
                event_data_stream
            )

        attributes.extend(event_data_stream_attributes)

    content = ", ".join(attributes)
    content_data = content.encode("utf-8")

    md5_context = hashlib.md5(content_data)

    return md5_context.hexdigest()


class DateLessLogHelper(interface.AttributeContainer):
    """Attribute container to assist with logs without full dates.

    Attributes:
      earliest_date (list[int, int, int]): earliest possible date the event data
          stream was created. The date is a tuple of year, month and day of month.
      granularity (str): granularity of the date-less log format.
      last_relative_date (list[int, int, int]): last relative date determined by
          the date-less log helper. The date is a tuple of year, month and day of
          month.
      latest_date (List[int]): latest possible date the event data stream was
          created. The date is a tuple of year, month and day of month.
    """

    CONTAINER_TYPE = "date_less_log_helper"

    SCHEMA = {
        "_event_data_stream_identifier": "AttributeContainerIdentifier",
        "earliest_date": "List[int]",
        "granularity": "str",
        "last_relative_date": "List[int]",
        "latest_date": "List[int]",
    }

    _SERIALIZABLE_PROTECTED_ATTRIBUTES = ["_event_data_stream_identifier"]

    # The date-less log format only supports time.
    GRANULARITY_NO_DATE = "d"

    # The date-less log format only supports month and day of month.
    GRANULARITY_NO_YEAR = "y"

    def __init__(self):
        """Initializes a date-less log helper attribute container."""
        super().__init__()
        self._event_data_stream_identifier = None
        self.earliest_date = None
        self.granularity = self.GRANULARITY_NO_YEAR
        self.last_relative_date = None
        self.latest_date = None

    def GetEarliestDate(self):
        """Retrieves the earliest date adjusted to the granularity.

        Returns:
          tuple[int, int, int]: earliest date as tuple of year, month and day of
              month or None if not available.
        """
        if self.earliest_date and self.granularity == self.GRANULARITY_NO_YEAR:
            return self.earliest_date[0], 0, 0

        return self.earliest_date

    def GetEventDataStreamIdentifier(self):
        """Retrieves the identifier of the associated event data stream.

        The event data stream identifier is a storage specific value that requires
        special handling during serialization.

        Returns:
          AttributeContainerIdentifier: event data stream or None when not set.
        """
        return self._event_data_stream_identifier

    def GetLastRelativeDate(self):
        """Retrieves the last relative date adjusted to the granularity.

        Returns:
          tuple[int, int, int]: last relative date as tuple of year, month and day
              of month or None if not available.
        """
        if self.last_relative_date and self.granularity == self.GRANULARITY_NO_YEAR:
            return self.last_relative_date[0], 0, 0

        return self.last_relative_date

    def GetLatestDate(self):
        """Retrieves the latest date adjusted to the granularity.

        Returns:
          tuple[int, int, int]: latest date as tuple of year, month and day of
              month or None if not available.
        """
        if self.latest_date and self.granularity == self.GRANULARITY_NO_YEAR:
            return self.latest_date[0], 0, 0

        return self.latest_date

    def SetEventDataStreamIdentifier(self, event_data_stream_identifier):
        """Sets the identifier of the associated event data stream.

        The event data stream identifier is a storage specific value that requires
        special handling during serialization.

        Args:
          event_data_stream_identifier (AttributeContainerIdentifier): event data
              stream identifier.
        """
        self._event_data_stream_identifier = event_data_stream_identifier


class EventData(interface.AttributeContainer):
    """Event data attribute container.

    The event data attribute container represents the attributes of an entity, such as
    a database record or log line.

    Attributes:
      data_type (str): event data type indicator.
    """

    CONTAINER_TYPE = "event_data"

    SCHEMA = {
        "_corrupted": "bool",
        "_event_data_stream_identifier": "AttributeContainerIdentifier",
        "_event_values_hash": "str",
        "_parser_chain": "str",
        "_recovered": "bool",
        "data_type": "str",
    }

    _SERIALIZABLE_PROTECTED_ATTRIBUTES = [
        "_corrupted",
        "_event_data_stream_identifier",
        "_event_values_hash",
        "_parser_chain",
        "_recovered",
    ]

    def __init__(self, data_type=None):
        """Initializes an event data attribute container.

        Args:
          data_type (Optional[str]): event data type indicator.
        """
        super().__init__()
        self._corrupted = False
        self._event_data_stream_identifier = None
        self._event_values_hash = None
        self._parser_chain = None
        self._recovered = False

        self.data_type = data_type

    def GetAttributeValuesString(self):
        """Retrieves a comparable string of the attribute values.

        Returns:
          str: comparable string of the attribute values.

        Raises:
          TypeError: if the attribute value type is not supported.
        """
        attributes = []
        for attribute_name, attribute_value in sorted(self.__dict__.items()):
            # Not using startswith to improve performance.
            if attribute_name[0] == "_" or attribute_value is None:
                continue

            if isinstance(attribute_value, bytes):
                raise TypeError(
                    f"Attribute: {attribute_name:s} value of type bytes not supported."
                )

            if isinstance(attribute_value, dict):
                raise TypeError(
                    f"Attribute: {attribute_name:s} value of type dict not supported."
                )

            attributes.append(f"{attribute_name:s}: {attribute_value!s}")

        return ", ".join(attributes)

    def GetEventDataStreamIdentifier(self):
        """Retrieves the identifier of the associated event data stream.

        The event data stream identifier is a storage specific value that requires
        special handling during serialization.

        Returns:
          AttributeContainerIdentifier: event data stream or None when not set.
        """
        return self._event_data_stream_identifier

    def SetEventDataStreamIdentifier(self, event_data_stream_identifier):
        """Sets the identifier of the associated event data stream.

        The event data stream identifier is a storage specific value that requires
        special handling during serialization.

        Args:
          event_data_stream_identifier (AttributeContainerIdentifier): event data
              stream identifier.
        """
        self._event_data_stream_identifier = event_data_stream_identifier


class EventDataStream(interface.AttributeContainer):
    """Event data stream attribute container.

    The event data stream attribute container represents the attributes of
    a data stream, such as the content of a file or extended attribute.

    Attributes:
      file_entropy (str): byte entropy value of the data stream.
      md5_hash (str): MD5 digest hash of the data stream.
      path_spec (dfvfs.PathSpec): path specification of the data stream.
      sha1_hash (str): SHA-1 digest hash of the data stream.
      sha256_hash (str): SHA-256 digest hash of the data stream.
      yara_match (list[str]): names of the Yara rules that matched the data
          stream.
    """

    CONTAINER_TYPE = "event_data_stream"

    SCHEMA = {
        "file_entropy": "str",
        "md5_hash": "str",
        "path_spec": "dfvfs.PathSpec",
        "sha1_hash": "str",
        "sha256_hash": "str",
        "yara_match": "List[str]",
    }

    def __init__(self):
        """Initializes an event data attribute container."""
        super().__init__()
        self.file_entropy = None
        self.md5_hash = None
        self.path_spec = None
        self.sha1_hash = None
        self.sha256_hash = None
        self.yara_match = None


class EventObject(interface.AttributeContainer):
    """Event attribute container.

    The framework is designed to parse files and create events
    from individual records, log lines or keys extracted from files.
    The event object provides an extensible data store for event
    attributes.

    Attributes:
      date_time (dfdatetime.DateTimeValues): date and time values.
      time_order_proven (bool): True if the time order of the event relative
          to all other events is proven, False if it is not, None if the time
          order has not been evaluated.
      time_uncertainty (TimeUncertainty): time uncertainty of the event.
      timestamp (int): timestamp, which contains the number of microseconds
          since January 1, 1970, 00:00:00 UTC.
      timestamp_desc (str): description of the meaning of the timestamp.
      timestamp_earliest (int): earliest possible timestamp in microseconds
          since January 1, 1970, 00:00:00 UTC.
      timestamp_is_unknown (bool): True if the UTC time is unknown.
      timestamp_latest (int): latest possible timestamp in microseconds since
          January 1, 1970, 00:00:00 UTC.
      timestamp_precision (str): precision of the date and time value.
      timestamp_source (str): name of the event data attribute the timestamp
          was derived from.
      timestamp_source_data_type (str): data type of the event data the
          timestamp was derived from.
      timestamp_time_zone (str): time zone basis of the date and time value.
      timestamp_time_zone_source (str): source of the time zone basis.
    """

    CONTAINER_TYPE = "event"

    SCHEMA = {
        "_event_data_identifier": "AttributeContainerIdentifier",
        "date_time": "dfdatetime.DateTimeValues",
        "time_uncertainty": "TimeUncertainty",
        "timestamp": "int",
        "timestamp_desc": "str",
        "timestamp_earliest": "int",
        "timestamp_is_unknown": "bool",
        "timestamp_latest": "int",
        "timestamp_precision": "str",
        "timestamp_source": "str",
        "timestamp_source_data_type": "str",
        "timestamp_time_zone": "str",
        "timestamp_time_zone_source": "str",
    }

    _SERIALIZABLE_PROTECTED_ATTRIBUTES = ["_event_data_identifier"]

    def __init__(self):
        """Initializes an event attribute container."""
        super().__init__()
        self._event_data_identifier = None
        self.date_time = None
        self.time_order_proven = None
        self.time_uncertainty = None
        self.timestamp = None
        # TODO: rename timestamp_desc to timestamp_description
        self.timestamp_desc = None
        self.timestamp_earliest = None
        self.timestamp_is_unknown = None
        self.timestamp_latest = None
        self.timestamp_precision = None
        self.timestamp_source = None
        self.timestamp_source_data_type = None
        self.timestamp_time_zone = None
        self.timestamp_time_zone_source = None

    # This method is necessary for heap sort.
    def __lt__(self, other):
        """Compares if the event attribute container is less than the other.

        Events are compared by their possible UTC time intervals. Events with
        intersecting intervals are ordered by a stable display key, which does
        not assert that the order is proven.

        Args:
          other (EventObject): event attribute container to compare to.

        Returns:
          bool: True if the event attribute container is less than the other.
        """
        return time_uncertainty.GetEventSortKey(self) < (
            time_uncertainty.GetEventSortKey(other)
        )

    def GetEarliestTimestamp(self):
        """Retrieves the earliest possible UTC timestamp.

        Returns:
          int: timestamp in microseconds since the POSIX epoch or None if the
              UTC time is unknown.
        """
        if self.time_uncertainty is not None:
            return self.time_uncertainty.GetEarliestTimestamp()

        return self.timestamp

    def GetLatestTimestamp(self):
        """Retrieves the latest possible UTC timestamp.

        Returns:
          int: timestamp in microseconds since the POSIX epoch or None if the
              UTC time is unknown.
        """
        if self.time_uncertainty is not None:
            return self.time_uncertainty.GetLatestTimestamp()

        return self.timestamp

    def GetTimestampIntervals(self):
        """Retrieves the possible UTC time intervals.

        Returns:
          list[tuple[int, int]]: start and end timestamp, both inclusive, in
              microseconds since the POSIX epoch.
        """
        return time_uncertainty.GetEventTimestampIntervals(self)

    def GetTimeIntervals(self):
        """Retrieves the possible UTC time intervals.

        Returns:
          list[tuple[int, int]]: start and end timestamp, both inclusive.
        """
        return self.GetTimestampIntervals()

    def GetUTCIntervals(self):
        """Retrieves the possible UTC time intervals.

        Returns:
          list[tuple[int, int]]: start and end timestamp, both inclusive.
        """
        return self.GetTimestampIntervals()

    def GetTimeUncertainty(self):
        """Retrieves the time uncertainty.

        Returns:
          TimeUncertainty: time uncertainty or None if not set.
        """
        return self.time_uncertainty

    def IsTimeUnknown(self):
        """Determines if the UTC time is unknown.

        Returns:
          bool: True if the UTC time is unknown.
        """
        return time_uncertainty.IsEventTimeUnknown(self)

    def GetEventDataIdentifier(self):
        """Retrieves the identifier of the associated event data.

        The event data identifier is a storage specific value that requires special
        handling during serialization.

        Returns:
          AttributeContainerIdentifier: event data identifier or None when not set.
        """
        return self._event_data_identifier

    def SetEventDataIdentifier(self, event_data_identifier):
        """Sets the identifier of the associated event data.

        The event data identifier is a storage specific value that requires special
        handling during serialization.

        Args:
          event_data_identifier (AttributeContainerIdentifier): event data
              identifier.
        """
        self._event_data_identifier = event_data_identifier

    def SetTimeUncertainty(self, time_uncertainty_value):
        """Sets the time uncertainty.

        Args:
          time_uncertainty_value (TimeUncertainty): time uncertainty or None to
              clear it.
        """
        self.time_uncertainty = time_uncertainty_value

        if time_uncertainty_value is None:
            self.timestamp_earliest = None
            self.timestamp_is_unknown = None
            self.timestamp_latest = None
            self.timestamp_precision = None
            self.timestamp_source = None
            self.timestamp_source_data_type = None
            self.timestamp_time_zone = None
            self.timestamp_time_zone_source = None
            return

        self.timestamp_earliest = time_uncertainty_value.GetEarliestTimestamp()
        self.timestamp_is_unknown = time_uncertainty_value.is_unknown
        self.timestamp_latest = time_uncertainty_value.GetLatestTimestamp()
        self.timestamp_precision = time_uncertainty_value.precision
        self.timestamp_source = time_uncertainty_value.source_field
        self.timestamp_source_data_type = time_uncertainty_value.source_data_type
        self.timestamp_time_zone = time_uncertainty_value.time_zone
        self.timestamp_time_zone_source = time_uncertainty_value.time_zone_source


class EventTag(interface.AttributeContainer):
    """Event tag attribute container.

    Attributes:
      labels (list[str]): labels, such as "malware", "application_execution".
    """

    CONTAINER_TYPE = "event_tag"

    SCHEMA = {
        "_event_identifier": "AttributeContainerIdentifier",
        "labels": "List[str]",
    }

    _INVALID_LABEL_CHARACTERS_REGEX = re.compile(r"[^A-Za-z0-9_]")

    _SERIALIZABLE_PROTECTED_ATTRIBUTES = ["_event_identifier"]

    _VALID_LABEL_REGEX = re.compile(r"^[A-Za-z0-9_]+$")

    def __init__(self):
        """Initializes an event tag attribute container."""
        super().__init__()
        self._event_identifier = None
        self.labels = []

    def AddLabel(self, label):
        """Adds a label to the event tag.

        Args:
          label (str): label.

        Raises:
          TypeError: if the label provided is not a string.
          ValueError: if a label is malformed.
        """
        if not isinstance(label, str):
            raise TypeError(f"label is not a string type. Is {type(label)!s}")

        if not self._VALID_LABEL_REGEX.match(label):
            raise ValueError(
                f'Unsupported label: "{label:s}". A label must only consist of '
                f"alphanumeric characters or underscores."
            )

        if label not in self.labels:
            self.labels.append(label)

    def AddLabels(self, labels):
        """Adds labels to the event tag.

        Args:
          labels (list[str]): labels.

        Raises:
          ValueError: if a label is malformed.
        """
        for label in labels:
            if not label or not self._VALID_LABEL_REGEX.match(label):
                raise ValueError(
                    f'Unsupported label: "{label:s}". A label must only consist of '
                    f"alphanumeric characters or underscores."
                )

        for label in labels:
            if label not in self.labels:
                self.labels.append(label)

    @classmethod
    def CopyTextToLabel(cls, text, prefix=""):
        """Copies a string to a label.

        A label only supports a limited set of characters therefore
        unsupported characters are replaced with an underscore.

        Args:
          text (str): label text.
          prefix (Optional[str]): label prefix.

        Returns:
          str: label.
        """
        return cls._INVALID_LABEL_CHARACTERS_REGEX.sub("_", f"{prefix:s}{text:s}")

    def GetEventIdentifier(self):
        """Retrieves the identifier of the associated event.

        The event identifier is a storage specific value that requires special
        handling during serialization.

        Returns:
          AttributeContainerIdentifier: event identifier or None when not set.
        """
        return self._event_identifier

    def SetEventIdentifier(self, event_identifier):
        """Sets the identifier of the associated event.

        The event identifier is a storage specific value that requires special
        handling during serialization.

        Args:
          event_identifier (AttributeContainerIdentifier): event identifier.
        """
        self._event_identifier = event_identifier


class EventTriple(interface.AttributeContainer):
    """Event triple.

    Attributes:
      event (EventObject): event.
      event_data (EventData): event data.
      event_data_stream (EventDataStream): event data stream.
    """

    CONTAINER_TYPE = "event_triple"

    def __init__(self):
        """Initializes an event triple."""
        super().__init__()
        self.event = None
        self.event_data = None
        self.event_data_stream = None


manager.AttributeContainersManager.RegisterAttributeContainers(
    [
        DateLessLogHelper,
        EventData,
        EventDataStream,
        EventObject,
        EventTag,
        EventTriple,
    ]
)
