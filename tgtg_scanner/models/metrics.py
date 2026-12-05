import logging
from threading import Thread
from wsgiref.simple_server import WSGIServer

from prometheus_client import CollectorRegistry, Counter, Gauge, start_http_server

from tgtg_scanner.models.item import Item

log = logging.getLogger("tgtg")


class Metrics:
    """Provides a prometheus metrics client."""

    def __init__(self, port: int = 8000):
        self.port = port
        self._server: WSGIServer | None = None
        self._thread: Thread | None = None
        self.registry = CollectorRegistry()
        self.item_count = Gauge(
            "tgtg_item_count", "Currently available Magic Bags", ["item_id", "display_name"], registry=self.registry
        )
        self.item_price = Gauge("tgtg_item_price", "Price for a Magic Bag", ["item_id", "display_name"], registry=self.registry)
        self.item_value = Gauge("tgtg_item_value", "Value for a Magic Bag", ["item_id", "display_name"], registry=self.registry)
        self.get_favorites_errors = Counter(
            "tgtg_get_favorites_errors",
            "Count of request errors fetching tgtg favorites",
            registry=self.registry,
        )
        self.send_notifications = Counter(
            "tgtg_send_notifications",
            "Count of send notifications",
            ["item_id", "display_name"],
            registry=self.registry,
        )

    def enable_metrics(self) -> None:
        """Start the metrics http server."""
        if self._server is not None:
            return
        self._server, self._thread = start_http_server(self.port, registry=self.registry)
        self.port = self._server.server_port
        log.info("Metrics server started on port %s", self.port)

    def stop(self) -> None:
        """Stop the metrics server and release its socket."""
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            if self._thread is not None:
                self._thread.join()
            self._server = None
            self._thread = None

    def update(self, item: Item) -> None:
        """Update the metrics."""
        try:
            self.item_count.labels(item.item_id, item.display_name).set(item.items_available)
            self.item_price.labels(item.item_id, item.display_name).set(item._price)
            self.item_value.labels(item.item_id, item.display_name).set(item._value)
        except ValueError as err:
            log.warning("Error updating metrics: %s", err)
