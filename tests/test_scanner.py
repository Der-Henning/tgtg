from unittest.mock import MagicMock

import pytest

from tgtg_scanner.models import Config, Item
from tgtg_scanner.scanner import Scanner


@pytest.fixture
def client():
    client = MagicMock(cookie=None, access_token="at", refresh_token="rt")
    client.session.cookies = []
    return client


@pytest.fixture
def scanner(mocker, client):
    mocker.patch("tgtg_scanner.scanner.Scanner._build_client", return_value=client)
    mocker.patch("tgtg_scanner.scanner.Metrics")
    return Scanner(Config())


def test_empty_test_item_does_not_crash(scanner: Scanner, client: MagicMock):
    client.get_favorites.return_value = []
    client.get_items.return_value = []

    assert scanner._get_test_item() is None


def test_test_item_uses_configured_ids(scanner: Scanner, client: MagicMock, tgtg_item: dict):
    scanner.item_ids = {tgtg_item["item"]["item_id"]}
    client.get_item.return_value = tgtg_item
    client.get_favorites.return_value = []

    item = scanner._get_test_item()
    assert item is not None
    assert item.item_id == tgtg_item["item"]["item_id"]
    client.get_items.assert_not_called()


def test_load_items_deduplicates_favorites(scanner: Scanner, client: MagicMock, tgtg_item: dict):
    scanner.item_ids = {tgtg_item["item"]["item_id"]}
    client.get_item.return_value = tgtg_item
    client.get_favorites.return_value = [tgtg_item]

    items = scanner._load_items()

    assert len(items) == 1
    assert isinstance(items[0], Item)
    client.get_item.assert_not_called()


def test_run_continues_without_test_items(scanner: Scanner, client: MagicMock, mocker):
    client.get_favorites.return_value = []
    client.get_items.return_value = []
    notifiers = mocker.patch("tgtg_scanner.scanner.Notifiers").return_value
    notifiers.notifier_count = 1
    job = mocker.patch.object(scanner, "_job")
    mocker.patch("tgtg_scanner.scanner.sleep", side_effect=KeyboardInterrupt)

    with pytest.raises(KeyboardInterrupt):
        scanner.run()

    job.assert_called_once()
    notifiers.send.assert_not_called()
