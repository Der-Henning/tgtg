import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ext import commands

from tgtg_scanner.models import Config
from tgtg_scanner.models.favorites import AddFavoriteRequest, RemoveFavoriteRequest
from tgtg_scanner.models.reservations import Order, Reservation
from tgtg_scanner.notifiers.discord import Discord
from tgtg_scanner.notifiers.telegram import Telegram


@pytest.mark.parametrize(
    "data",
    [
        AddFavoriteRequest("1", "Shop", True),
        RemoveFavoriteRequest("1", "Shop", True),
        Reservation("1", 1, "Shop"),
        Order("order-1", "1", 1, "Shop"),
    ],
)
def test_telegram_rejects_unauthorized_callbacks(data):
    reservations, favorites = MagicMock(), MagicMock()
    notifier = Telegram(Config(), reservations, favorites)
    notifier.chat_ids = ["123"]
    query = SimpleNamespace(data=data, answer=AsyncMock(), delete_message=AsyncMock())
    update = SimpleNamespace(
        effective_chat=SimpleNamespace(id=456),
        effective_user=SimpleNamespace(id=789),
        message=None,
        callback_query=query,
    )

    asyncio.run(notifier._callback_query_handler(update, None))

    assert reservations.mock_calls == []
    assert favorites.mock_calls == []
    query.delete_message.assert_not_awaited()


def test_telegram_accepts_authorized_callbacks():
    reservations, favorites = MagicMock(), MagicMock()
    notifier = Telegram(Config(), reservations, favorites)
    notifier.chat_ids = ["123"]
    query = SimpleNamespace(data=AddFavoriteRequest("1", "Shop", True), edit_message_text=AsyncMock())
    update = SimpleNamespace(effective_chat=SimpleNamespace(id=123), callback_query=query)

    asyncio.run(notifier._callback_query_handler(update, None))

    favorites.add_favorites.assert_called_once_with(["1"])
    query.edit_message_text.assert_awaited_once()


def test_telegram_ignores_updates_without_chat():
    notifier = Telegram(Config(), MagicMock(), MagicMock())
    assert notifier._is_my_chat(SimpleNamespace(effective_chat=None)) is False


def test_discord_commands_only_work_in_configured_channel():
    async def check_commands():
        notifier = Discord(Config(), MagicMock(), MagicMock())
        notifier.channel = 123
        async with commands.Bot(command_prefix="!", intents=discord.Intents.none()) as bot:
            notifier.bot = bot
            notifier._setup_commands()

            assert await bot.can_run(SimpleNamespace(channel=SimpleNamespace(id=123)))
            assert not await bot.can_run(SimpleNamespace(channel=SimpleNamespace(id=456)))
            assert bot.get_command("gettoken") is None

    asyncio.run(check_commands())
