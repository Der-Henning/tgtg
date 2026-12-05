import requests

from tgtg_scanner.models.metrics import Metrics


def test_metrics_instances_are_independent(test_item):
    first = Metrics()
    second = Metrics()
    first.update(test_item)

    assert (
        first.registry.get_sample_value("tgtg_item_count", {"item_id": test_item.item_id, "display_name": test_item.display_name})
        == test_item.items_available
    )
    assert (
        second.registry.get_sample_value(
            "tgtg_item_count", {"item_id": test_item.item_id, "display_name": test_item.display_name}
        )
        is None
    )


def test_metrics(test_item):
    metrics = Metrics(0)
    try:
        metrics.update(test_item)
        metrics.enable_metrics()
        port = metrics.port
        metrics.enable_metrics()
        assert metrics.port == port
        res = requests.get(f"http://localhost:{port}", timeout=10)

        assert res.ok
        assert "tgtg_item_count" in res.text
        assert test_item.item_id in res.text
    finally:
        metrics.stop()
    assert metrics._server is None
    metrics.stop()
