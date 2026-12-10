"""Tests for scanner-specific tgtg glue (not the upstream package itself)."""

import json
import pathlib
from os import getenv
from typing import Any
from urllib.parse import urljoin

import pytest
import requests
import responses
import tgtg
from pytest_mock.plugin import MockerFixture

from tgtg_scanner.models import Config, Item
from tgtg_scanner.tgtg_client import (
    API_ITEM_ENDPOINT,
    TgtgClient,
    extract_datadome,
    normalize_cookie,
    resolve_user_agent,
)

BASE_URL = tgtg.BASE_URL


def _datadome_sdk():
    responses.add(
        responses.POST,
        "https://api-sdk.datadome.co/sdk/",
        json={"status": 200, "cookie": "datadome=testdd;"},
        status=200,
    )


def test_cookie_helpers():
    assert normalize_cookie(None) is None
    assert normalize_cookie("abc") == "datadome=abc"
    assert normalize_cookie("datadome=xyz; Path=/") == "datadome=xyz; Path=/"
    assert normalize_cookie("abc==") == "datadome=abc=="


def test_configured_cookie_uses_session_jar():
    client = TgtgClient(cookie=normalize_cookie("old-cookie"), user_agent="TGTG/test")
    request = client.session.prepare_request(requests.Request("POST", urljoin(BASE_URL, tgtg.REFRESH_ENDPOINT)))

    assert request.headers["Cookie"] == "datadome=old-cookie"
    assert client.session.cookies.get("datadome") == "old-cookie"
    assert "Cookie" not in client._headers
    assert "Cookie" not in client.session.headers


@responses.activate
def test_rejected_cookie_is_replaced_on_retry():
    _datadome_sdk()
    sent_cookies = []

    def refresh(request):
        sent_cookies.append(request.headers.get("Cookie"))
        if request.headers.get("Cookie") != "datadome=testdd":
            return 403, {}, '{"error": "stale cookie"}'
        return 200, {"Set-Cookie": "datadome=newdd; Path=/"}, json.dumps({"access_token": "new-at", "refresh_token": "new-rt"})

    responses.add_callback(responses.POST, urljoin(BASE_URL, tgtg.REFRESH_ENDPOINT), callback=refresh)
    client = TgtgClient(
        email="test@example.com",
        access_token="old-at",
        refresh_token="old-rt",
        cookie=normalize_cookie("old-cookie"),
        user_agent="TGTG/test",
    )

    client.login()

    assert sent_cookies == ["datadome=old-cookie", "datadome=testdd"]
    assert client.access_token == "new-at"
    assert extract_datadome(client) == "newdd"


@responses.activate
def test_refresh_rotates_cookie_without_sending_set_cookie_attributes():
    responses.add(
        responses.POST,
        urljoin(BASE_URL, tgtg.REFRESH_ENDPOINT),
        json={"access_token": "new-at", "refresh_token": "new-rt"},
        headers={"Set-Cookie": "datadome=new-cookie; Domain=.apptoogoodtogo.com; Path=/; Secure; HttpOnly"},
    )
    responses.add(
        responses.POST,
        urljoin(BASE_URL, API_ITEM_ENDPOINT),
        json={"items": []},
    )
    client = TgtgClient(
        email="test@example.com",
        access_token="old-at",
        refresh_token="old-rt",
        cookie=normalize_cookie("old-cookie"),
        user_agent="TGTG/test",
    )

    client.login()
    client.get_favorites()

    assert responses.calls[-1].request.headers["Cookie"] == "datadome=new-cookie"
    assert responses.calls[-1].request.headers["authorization"] == "Bearer new-at"
    assert extract_datadome(client) == "new-cookie"


def test_default_user_agent_uses_current_android_device(mocker: MockerFixture):
    mocker.patch("tgtg.get_last_apk_version", return_value="26.11.20")

    client = TgtgClient()

    assert client.user_agent.startswith("TGTG/26.11.20 ")
    assert "Android 17; Pixel 8 Pro" in client.user_agent
    assert client.version == "26.11.20"


def test_custom_user_agent_keeps_sdk_version_in_sync():
    client = TgtgClient(user_agent=resolve_user_agent(apk_version="26.11.20"))

    assert client.version == "26.11.20"


def test_resolve_user_agent():
    assert resolve_user_agent() is None
    assert resolve_user_agent(user_agent="Custom") == "Custom"
    assert resolve_user_agent(apk_version="22.11.11").startswith("TGTG/22.11.11 ")


@responses.activate
def test_login_with_browser_pin_fallback_to_polling(mocker: MockerFixture):
    """Empty browser PIN falls through to upstream email-link polling."""
    mocker.patch("tgtg_scanner.tgtg_client.prompt_via_browser", return_value="")
    mocker.patch("tgtg.time.sleep", return_value=None)
    _datadome_sdk()
    responses.add(
        responses.POST,
        urljoin(BASE_URL, tgtg.AUTH_BY_EMAIL_ENDPOINT),
        json={"state": "WAIT", "polling_id": "poll-1"},
        status=200,
    )
    responses.add(responses.POST, urljoin(BASE_URL, tgtg.AUTH_POLLING_ENDPOINT), status=202)
    responses.add(
        responses.POST,
        urljoin(BASE_URL, tgtg.AUTH_POLLING_ENDPOINT),
        json={"access_token": "at", "refresh_token": "rt"},
        status=200,
        headers={"Set-Cookie": "datadome=dd; Path=/"},
    )
    client = TgtgClient(email="test@example.com", user_agent="TGTG/test")
    client.login()
    assert client.access_token == "at"
    assert client.refresh_token == "rt"


@responses.activate
def test_login_with_tokens_and_datadome():
    _datadome_sdk()
    responses.add(
        responses.POST,
        urljoin(BASE_URL, tgtg.REFRESH_ENDPOINT),
        json={"access_token": "new_at", "refresh_token": "new_rt"},
        status=200,
        headers={"Set-Cookie": "datadome=newdd; Path=/"},
    )
    client = TgtgClient(
        email="test@example.com",
        access_token="old_at",
        refresh_token="old_rt",
        cookie=normalize_cookie("olddd"),
        user_agent="TGTG/test",
    )
    client.login()
    assert client.access_token == "new_at"
    assert extract_datadome(client)


def test_get_url_upgrades_item_v8_to_v9_and_passes_other_paths():
    client = TgtgClient(user_agent="TGTG/test")

    assert client._get_url("item/v8/") == urljoin(BASE_URL, "item/v9/")
    assert client._get_url("item/v9/") == urljoin(BASE_URL, "item/v9/")
    assert client._get_url("order/v8/active") == urljoin(BASE_URL, "order/v8/active")


@pytest.mark.parametrize("bad_page_size", [0, -1, True, False, None, "10"])
def test_get_favorites_rejects_invalid_page_size(bad_page_size: Any):
    client = TgtgClient(
        email="test@example.com",
        access_token="at",
        refresh_token="rt",
        cookie=normalize_cookie("dd"),
        user_agent="TGTG/test",
    )
    with pytest.raises(ValueError, match="page_size"):
        client.get_favorites(page_size=bad_page_size)


@responses.activate
def test_get_favorites_loads_all_pages(tgtg_item: dict):
    responses.add(
        responses.POST,
        urljoin(BASE_URL, API_ITEM_ENDPOINT),
        json={"items": [tgtg_item] * 100},
        status=200,
    )
    responses.add(
        responses.POST,
        urljoin(BASE_URL, API_ITEM_ENDPOINT),
        json={"items": [tgtg_item] * 2},
        status=200,
    )
    client = TgtgClient(
        email="test@example.com",
        access_token="at",
        refresh_token="rt",
        cookie=normalize_cookie("dd"),
        user_agent="TGTG/test",
    )
    client.login = lambda: None  # type: ignore[method-assign]
    favorites = client.get_favorites()
    assert len(favorites) == 102
    bodies = []
    for call in responses.calls:
        if call.request.url and API_ITEM_ENDPOINT in call.request.url:
            assert isinstance(call.request.body, (str, bytes))
            bodies.append(json.loads(call.request.body))
    assert len(bodies) == 2
    assert bodies[0]["favorites_only"] is True
    assert bodies[0]["page"] == 1
    assert bodies[0]["page_size"] == 100
    assert bodies[1]["favorites_only"] is True
    assert bodies[1]["page"] == 2
    assert bodies[1]["page_size"] == 100


@responses.activate
def test_get_favorites_forwards_kwargs_and_enforces_favorites_only(tgtg_item: dict):
    responses.add(
        responses.POST,
        urljoin(BASE_URL, API_ITEM_ENDPOINT),
        json={"items": [tgtg_item]},
        status=200,
    )
    client = TgtgClient(
        email="test@example.com",
        access_token="at",
        refresh_token="rt",
        cookie=normalize_cookie("dd"),
        user_agent="TGTG/test",
    )
    client.login = lambda: None  # type: ignore[method-assign]
    favorites = client.get_favorites(radius=50, favorites_only=False, page=99, page_size=25)
    assert len(favorites) == 1
    item_calls = [c for c in responses.calls if c.request.url and API_ITEM_ENDPOINT in c.request.url]
    assert len(item_calls) == 1
    assert isinstance(item_calls[0].request.body, (str, bytes))
    body = json.loads(item_calls[0].request.body)
    assert body["favorites_only"] is True
    assert body["page"] == 1
    assert body["page_size"] == 25
    assert body["radius"] == 50


@responses.activate
def test_get_favorites_handles_exact_page_boundary_and_empty_result(tgtg_item: dict):
    responses.add(
        responses.POST,
        urljoin(BASE_URL, API_ITEM_ENDPOINT),
        json={"items": [tgtg_item] * 100},
        status=200,
    )
    responses.add(
        responses.POST,
        urljoin(BASE_URL, API_ITEM_ENDPOINT),
        json={"items": []},
        status=200,
    )
    responses.add(
        responses.POST,
        urljoin(BASE_URL, API_ITEM_ENDPOINT),
        json={"items": []},
        status=200,
    )
    client = TgtgClient(
        email="test@example.com",
        access_token="at",
        refresh_token="rt",
        cookie=normalize_cookie("dd"),
        user_agent="TGTG/test",
    )
    client.login = lambda: None  # type: ignore[method-assign]

    boundary_favorites = client.get_favorites()
    assert len(boundary_favorites) == 100
    assert len([c for c in responses.calls if c.request.url and API_ITEM_ENDPOINT in c.request.url]) == 2

    empty_favorites = client.get_favorites()
    assert empty_favorites == []
    assert len([c for c in responses.calls if c.request.url and API_ITEM_ENDPOINT in c.request.url]) == 3


@responses.activate
def test_get_favorites_handles_out_of_sales_window_item_payload(tgtg_item: dict):
    out_of_window = {k: v for k, v in tgtg_item.items() if k not in {"pickup_interval", "purchase_end"}}
    out_of_window["item"] = {
        k: v for k, v in tgtg_item["item"].items() if k not in {"collection_info", "food_handling_instructions"}
    }
    out_of_window["items_available"] = 0
    out_of_window["item_card"] = {}
    responses.add(
        responses.POST,
        urljoin(BASE_URL, API_ITEM_ENDPOINT),
        json={"items": [out_of_window]},
        status=200,
    )
    client = TgtgClient(
        email="test@example.com",
        access_token="at",
        refresh_token="rt",
        cookie=normalize_cookie("dd"),
        user_agent="TGTG/test",
    )
    client.login = lambda: None  # type: ignore[method-assign]

    favorites = client.get_favorites()
    assert len(favorites) == 1
    item = Item(favorites[0])
    assert item.item_id == tgtg_item["item"]["item_id"]
    assert item.display_name == tgtg_item["display_name"]
    assert item.items_available == 0
    assert item.pickupdate == "-"


@responses.activate
def test_get_item_uses_item_v9_endpoint(tgtg_item: dict):
    responses.add(
        responses.POST,
        urljoin(BASE_URL, f"{API_ITEM_ENDPOINT}12345"),
        json=tgtg_item,
        status=200,
    )
    client = TgtgClient(
        email="test@example.com",
        access_token="at",
        refresh_token="rt",
        cookie=normalize_cookie("dd"),
        user_agent="TGTG/test",
    )
    client.login = lambda: None  # type: ignore[method-assign]

    item = client.get_item("12345")
    assert item["item"]["item_id"] == tgtg_item["item"]["item_id"]


@pytest.mark.tgtg_api
def test_tgtg_api(item_properties: dict):
    config = Config("config.ini") if pathlib.Path("config.ini").is_file() else Config()
    env_file = getenv("GITHUB_ENV")
    kwargs: dict[str, Any] = {
        "email": config.tgtg.username,
        "timeout": config.tgtg.timeout,
        "access_token_lifetime": config.tgtg.access_token_lifetime,
        "max_polling_tries": config.tgtg.max_polling_tries,
        "polling_wait_time": config.tgtg.polling_wait_time,
        "access_token": config.tgtg.access_token,
        "refresh_token": config.tgtg.refresh_token,
        "cookie": normalize_cookie(config.tgtg.datadome),
    }
    if ua := resolve_user_agent(config.tgtg.user_agent, config.tgtg.apk_version):
        kwargs["user_agent"] = ua
    client = TgtgClient(**kwargs)

    if env_file:
        creds = client.get_credentials()
        with open(env_file, "a", encoding="utf-8") as file:
            file.write(f"TGTG_ACCESS_TOKEN={creds['access_token']}\n")
            file.write(f"TGTG_REFRESH_TOKEN={creds['refresh_token']}\n")
            file.write(f"TGTG_COOKIE={creds['datadome_cookie']}\n")

    items = client.get_favorites() or client.get_items(favorites_only=True)
    assert items
    item = items[0]
    item_id = item.get("item", {}).get("item_id")
    for prop in item_properties.get("GLOBAL_PROPERTIES", []):
        assert prop in item
    for prop in item_properties.get("ITEM_PROPERTIES", []):
        assert prop in item.get("item", {})
    for prop in item_properties.get("PRICE_PROPERTIES", []):
        assert prop in item.get("item", {}).get("price_including_taxes")
    client.set_favorite(item_id, False)
    client.set_favorite(item_id, True)
    assert client.get_item(item_id).get("item", {}).get("item_id") == item_id
