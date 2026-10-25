"""Tests for bot error handling, Conflict detection, and graceful shutdown."""

from unittest.mock import AsyncMock, MagicMock, patch
import pytest
from telegram.error import Conflict, NetworkError

from kamudan.bot import (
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
async def test_conflict_warning_no_traceback_and_stop_after_3():
    """Verify Conflict logs single-line warning, avoids tracebacks, and shuts down after 3 consecutive occurrences."""
    mock_app = MagicMock()
    mock_app.stop_running = MagicMock()

    mock_context = MagicMock()
    mock_context.application = mock_app
    mock_context.error = Conflict("Conflict: terminated by other getUpdates request")

    with patch("kamudan.bot.logger") as mock_logger:
        # Conflict 1
        await error_handler(None, mock_context)
        assert get_consecutive_conflicts() == 1
        mock_logger.warning.assert_called_with("Başka bir bot kopyası çalışıyor, bu kopya kapatılıyor")
        mock_logger.error.assert_not_called()
        mock_app.stop_running.assert_not_called()

        # Conflict 2
        mock_logger.reset_mock()
        await error_handler(None, mock_context)
        assert get_consecutive_conflicts() == 2
        mock_logger.warning.assert_called_with("Başka bir bot kopyası çalışıyor, bu kopya kapatılıyor")
        mock_logger.error.assert_not_called()
        mock_app.stop_running.assert_not_called()

        # Conflict 3
        mock_logger.reset_mock()
        await error_handler(None, mock_context)
        assert get_consecutive_conflicts() == 3
        assert mock_logger.warning.call_count >= 1
        mock_logger.error.assert_not_called()
        mock_app.stop_running.assert_called_once()


@pytest.mark.asyncio
async def test_non_conflict_error_resets_counter_and_logs_traceback():
    """Non-conflict exceptions reset consecutive counter and log standard error with exc_info."""
    mock_context = MagicMock()
    mock_context.application = MagicMock()

    # 1 Conflict
    mock_context.error = Conflict("Conflict")
    await error_handler(None, mock_context)
    assert get_consecutive_conflicts() == 1

    # Non-conflict error
    mock_context.error = NetworkError("Connection timed out")
    with patch("kamudan.bot.logger") as mock_logger:
        await error_handler(None, mock_context)
        assert get_consecutive_conflicts() == 0
        mock_logger.error.assert_called_once()
        assert mock_logger.error.call_args[1].get("exc_info") == mock_context.error
