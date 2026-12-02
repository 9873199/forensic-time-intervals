"""Storage time range objects."""


class TimeRange:
    """Date and time range with explicit endpoint semantics.

    Timestamps are integers containing the number of microseconds since
    January 1, 1970, 00:00:00 UTC. A bound of None represents negative or
    positive infinity. Endpoint inclusivity is explicit so that range queries
    can be combined with the interval intersection semantics of
    :mod:`plaso.containers.time_uncertainty`.

    Attributes:
      duration (Optional[int]): duration of the range in microseconds, or None
          when either bound is open.
      end_timestamp (Optional[int]): timestamp that marks the end of the
          range, or None for positive infinity.
      start_timestamp (Optional[int]): timestamp that marks the start of the
          range, or None for negative infinity.
      start_inclusive (bool): True if the start timestamp is included.
      end_inclusive (bool): True if the end timestamp is included.
    """

    def __init__(
        self,
        start_timestamp,
        end_timestamp,
        start_inclusive=True,
        end_inclusive=True,
    ):
        """Initializes a date and time range.

        Timestamps are integers containing the number of microseconds since
        January 1, 1970, 00:00:00 UTC.

        Args:
          start_timestamp (Optional[int]): timestamp that marks the start of
              the range or None for negative infinity.
          end_timestamp (Optional[int]): timestamp that marks the end of the
              range or None for positive infinity.
          start_inclusive (Optional[bool]): whether the start boundary is
              included.
          end_inclusive (Optional[bool]): whether the end boundary is included.

        Raises:
          ValueError: If the time range is badly formed.
        """
        if start_timestamp is None and end_timestamp is None:
            raise ValueError(
                "Time range must have at least a start or an end timestamp."
            )

        if isinstance(start_timestamp, bool) or (
            start_timestamp is not None and not isinstance(start_timestamp, int)
        ):
            raise ValueError("Start timestamp must be an integer or None.")
        if isinstance(end_timestamp, bool) or (
            end_timestamp is not None and not isinstance(end_timestamp, int)
        ):
            raise ValueError("End timestamp must be an integer or None.")

        if (
            start_timestamp is not None
            and end_timestamp is not None
            and start_timestamp > end_timestamp
        ):
            raise ValueError("Invalid start must be earlier than end timestamp.")

        super().__init__()
        self.start_inclusive = bool(start_inclusive)
        self.end_inclusive = bool(end_inclusive)
        self.end_timestamp = end_timestamp
        self.start_timestamp = start_timestamp
        self.duration = (
            end_timestamp - start_timestamp
            if start_timestamp is not None and end_timestamp is not None
            else None
        )

    def ContainsTimestamp(self, timestamp):
        """Determines whether a microsecond timestamp falls in the range.

        Args:
          timestamp (int): microsecond timestamp to test.

        Returns:
          bool: True if the timestamp is within the range according to the
              explicit endpoint semantics.
        """
        if timestamp is None:
            return False

        if self.start_timestamp is not None:
            if self.start_inclusive:
                if timestamp < self.start_timestamp:
                    return False
            elif timestamp <= self.start_timestamp:
                return False

        if self.end_timestamp is not None:
            if self.end_inclusive:
                if timestamp > self.end_timestamp:
                    return False
            elif timestamp >= self.end_timestamp:
                return False

        return True
