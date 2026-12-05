from unittest.mock import MagicMock

import pytest

from tgtg_scanner.models.item import Item
from tgtg_scanner.models.reservations import Order, Reservation, Reservations


@pytest.fixture(scope="function")
def reservations():
    mock_client = MagicMock()
    return Reservations(mock_client)


def test_reserve(reservations: Reservations):
    reservations.reserve("123", "Test Item")
    assert len(reservations.reservation_query) == 1


def test_make_orders(reservations: Reservations, tgtg_item: dict):
    callback_mock = MagicMock()
    reservations.reserve("123", "Test Item")
    reservations.make_orders({"123": Item(tgtg_item)}, callback_mock)
    assert len(reservations.active_orders) == 1
    assert len(reservations.reservation_query) == 0
    callback_mock.assert_called_once_with(Reservation("123", 1, "Test Item"))


def test_update_active_orders(reservations: Reservations):
    order = Order("1", "123", 1, "Test Item")
    reservations.client.get_order_status.return_value = {"state": "RESERVED"}  # type: ignore[attr-defined]
    reservations.active_orders = {order.id: order}
    reservations.update_active_orders()
    assert len(reservations.active_orders) == 1
    reservations.client.get_order_status.return_value = {"state": "CANELLED"}  # type: ignore[attr-defined]
    reservations.update_active_orders()
    assert len(reservations.active_orders) == 0


def test_cancel_order(reservations: Reservations):
    order = Order("1", "123", 1, "Test Item")
    reservations.active_orders = {order.id: order}
    reservations.cancel_order(order.id)


def test_cancel_all_orders(reservations: Reservations):
    order1 = Order("1", "123", 1, "Test Item 1")
    order2 = Order("2", "123", 2, "Test Item 2")
    reservations.active_orders = {order1.id: order1, order2.id: order2}
    reservations.cancel_all_orders()


def test_notification_failure_does_not_repeat_order(reservations: Reservations, test_item: Item):
    reservations.client.create_order.return_value = {"id": "order-1"}
    callback = MagicMock(side_effect=RuntimeError("Notifier unavailable"))
    reservations.reserve(test_item.item_id, test_item.display_name)

    reservations.make_orders({test_item.item_id: test_item}, callback)
    reservations.make_orders({test_item.item_id: test_item}, callback)

    reservations.client.create_order.assert_called_once_with(test_item.item_id, 1)
    assert reservations.reservation_query == []
    assert "order-1" in reservations.active_orders


def test_failed_order_stays_queued(reservations: Reservations, test_item: Item):
    reservations.client.create_order.side_effect = RuntimeError("API unavailable")
    callback = MagicMock()
    reservations.reserve(test_item.item_id, test_item.display_name)

    reservations.make_orders({test_item.item_id: test_item}, callback)

    assert len(reservations.reservation_query) == 1
    assert reservations.active_orders == {}
    callback.assert_not_called()


def test_order_without_id_is_not_confirmed(reservations: Reservations, test_item: Item):
    reservations.client.create_order.return_value = {}
    callback = MagicMock()
    reservations.reserve(test_item.item_id, test_item.display_name)

    reservations.make_orders({test_item.item_id: test_item}, callback)

    assert len(reservations.reservation_query) == 1
    assert reservations.active_orders == {}
    callback.assert_not_called()
