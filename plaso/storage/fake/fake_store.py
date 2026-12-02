"""Fake (in-memory only) store for testing."""

from acstore import fake_store as acstore_fake_store

from plaso.containers import events
from plaso.containers import time_uncertainty as time_uncertainty_module
from plaso.storage.fake import event_heap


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

        generator = self.GetAttributeContainers(self._CONTAINER_TYPE_EVENT)
        sorted_events = event_heap.EventHeap()

        for event_index, event in enumerate(generator):
            if not time_uncertainty_module.EventMatchesTimeRange(event, time_range):
                continue

            # The event index is used to ensure to sort events with the same date and
            # time and description in the order they were added to the store.
            sorted_events.PushEvent(event, event_index)

        return iter(sorted_events.PopEvents())

    def SetSerializersProfiler(self, serializers_profiler):
        """Sets the serializers profiler.

        Args:
          serializers_profiler (SerializersProfiler): serializers profiler.
        """
        self._serializers_profiler = serializers_profiler
