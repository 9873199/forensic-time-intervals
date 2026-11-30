"""Fake (in-memory only) store for testing."""

from acstore import fake_store as acstore_fake_store

from plaso.containers import events
from plaso.lib import time_uncertainty


class FakeStore(acstore_fake_store.FakeAttributeContainerStore):
    """Fake (in-memory only) store for testing.

    Attributes:
      serialization_format (str): serialization format.
    """

    _CONTAINER_TYPE_EVENT = events.EventObject.CONTAINER_TYPE

    def __init__(self):
        """Initializes a fake (in-memory only) store."""
        super().__init__()
        self._serializers_profiler = None
        self.serialization_format = None

    def GetSortedEvents(self, time_range=None):
        """Retrieves the events in increasing chronological order.

        Args:
          time_range (Optional[TimeRange]): time range used to filter events
              that fall in a specific period.

        Returns:
          generator(EventObject): event generator.

        Raises:
          OSError: when the storage writer is closed.
        """
        if not self._is_open:
            raise OSError("Unable to read from closed storage writer.")

        events = list(self.GetAttributeContainers(self._CONTAINER_TYPE_EVENT))
        return iter(time_uncertainty.SortEvents(events, time_range=time_range))

    def SetSerializersProfiler(self, serializers_profiler):
        """Sets the serializers profiler.

        Args:
          serializers_profiler (SerializersProfiler): serializers profiler.
        """
        self._serializers_profiler = serializers_profiler
