"""Tests for bot error handling, Conflict detection, and graceful shutdown."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from telegram.error import Conflict, NetworkError

from kamudan.bot import (
    _CONFLICT_YIELD_AFTER,
    error_handler,
    get_consecutive_conflicts,
    reset_consecutive_conflicts,
)


@pytest.fixture(autouse=True)
def clean_conflict_state():
    reset_consecutive_conflicts()
    yield
    reset_consecutive_conflicts()


@pytest.mark.asyncio
async def test_conflict_backs_off_and_only_stops_after_sustained_fight():
    """Brief Conflict overlaps must not kill every copy; stop only after sustained fight."""
    mock_app = MagicMock()
    mock_app.stop_running = MagicMock()

    mock_context = MagicMock()
    mock_context.application = mock_app
    mock_context.error = Conflict("Conflict: terminated by other getUpdates request")

    with (
        patch("kamudan.bot.logger") as mock_logger,
        patch("kamudan.bot.asyncio.sleep", new_callable=AsyncMock) as mock_sleep,
    ):
        for i in range(1, 4):
            await error_handler(None, mock_context)
            assert get_consecutive_conflicts() == i
            mock_logger.error.assert_not_called()
            mock_app.stop_running.assert_not_called()

        assert mock_sleep.await_count == 3
        assert "getUpdates" in mock_logger.warning.call_args.args[0]

        mock_logger.reset_mock()
        mock_sleep.reset_mock()
        for _ in range(3, _CONFLICT_YIELD_AFTER):
            await error_handler(None, mock_context)

        assert get_consecutive_conflicts() == _CONFLICT_YIELD_AFTER
        mock_app.stop_running.assert_called_once()
        mock_logger.error.assert_not_called()


@pytest.mark.asyncio
async def test_non_conflict_error_resets_counter_and_logs_traceback():
    """Non-conflict exceptions reset consecutive counter and log standard error with exc_info."""
    mock_context = MagicMock()
    mock_context.application = MagicMock()

    mock_context.error = Conflict("Conflict")
    with patch("kamudan.bot.asyncio.sleep", new_callable=AsyncMock):
        await error_handler(None, mock_context)
    assert get_consecutive_conflicts() == 1

    mock_context.error = NetworkError("Connection timed out")
    with patch("kamudan.bot.logger") as mock_logger:
        await error_handler(None, mock_context)
        assert get_consecutive_conflicts() == 0
        mock_logger.error.assert_called_once()
        assert mock_logger.error.call_args[1].get("exc_info") == mock_context.error
