"""Storage time range objects."""


class TimeRange:
    """Date and time range.

    The timestamp are integers containing the number of microseconds
    since January 1, 1970, 00:00:00 UTC.

    Both the start and end timestamp are inclusive. Use IntersectsInterval to
    apply the range to an event with an uncertain time: an event matches when
    at least one of its possible UTC intervals intersects the range.

    Attributes:
      duration (int): duration of the range in microseconds.
      end_timestamp (int): timestamp that marks the end of the range.
      end_timestamp_inclusive (bool): True if the end timestamp is inclusive.
      start_timestamp (int): timestamp that marks the start of the range.
      start_timestamp_inclusive (bool): True if the start timestamp is
          inclusive.
    """

    def __init__(self, start_timestamp, end_timestamp):
        """Initializes a date and time range.

        The timestamp are integers containing the number of microseconds
        since January 1, 1970, 00:00:00 UTC.

        Args:
          start_timestamp (int): timestamp that marks the start of the range.
          end_timestamp (int): timestamp that marks the end of the range.

        Raises:
          ValueError: If the time range is badly formed.
        """
        if start_timestamp is None or end_timestamp is None:
            raise ValueError(
                "Time range must have either a start and an end timestamp."
            )

        if start_timestamp > end_timestamp:
            raise ValueError("Invalid start must be earlier than end timestamp.")

        super().__init__()
        self.duration = end_timestamp - start_timestamp
        self.end_timestamp = end_timestamp
        self.end_timestamp_inclusive = True
        self.start_timestamp = start_timestamp
        self.start_timestamp_inclusive = True

    def ContainsTimestamp(self, timestamp):
        """Determines if a timestamp is contained in the range.

        Args:
          timestamp (int): timestamp in microseconds since the POSIX epoch.

        Returns:
          bool: True if the timestamp is contained in the range.
        """
        return self.start_timestamp <= timestamp <= self.end_timestamp

    def IntersectsInterval(self, start_timestamp, end_timestamp):
        """Determines if the range intersects with an interval.

        Args:
          start_timestamp (int): inclusive start of the interval.
          end_timestamp (int): inclusive end of the interval.

        Returns:
          bool: True if the range intersects with the interval.
        """
        return (
            start_timestamp <= self.end_timestamp
            and end_timestamp >= self.start_timestamp
        )

    def IntersectsIntervals(self, intervals):
        """Determines if the range intersects with any of the intervals.

        Args:
          intervals (list[tuple[int, int]]): start and end timestamp, both
              inclusive, of each interval.

        Returns:
          bool: True if the range intersects with one of the intervals.
        """
        return any(
            self.IntersectsInterval(start_timestamp, end_timestamp)
            for start_timestamp, end_timestamp in intervals
        )
