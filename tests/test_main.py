from unittest.mock import MagicMock

import pytest

from tgtg_scanner import __main__ as cli
from tgtg_scanner.errors import TgtgAPIError


@pytest.fixture
def cli_setup(mocker, tmp_path):
    mocker.patch.object(cli, "_register_signals")
    mocker.patch("sys.argv", ["scanner", "--log_file", str(tmp_path / "scanner.log")])
    return mocker.patch.object(cli, "Config")


def test_interrupt_before_scanner_exists(cli_setup):
    cli_setup.side_effect = KeyboardInterrupt

    with pytest.raises(SystemExit) as exc:
        cli.main()

    assert exc.value.code == 0


def test_scanner_stops_after_startup_failure(cli_setup, mocker):
    scanner = mocker.patch.object(cli, "Scanner").return_value
    mocker.patch.object(cli, "_run_scanner", side_effect=TgtgAPIError(500, "API unavailable"))

    with pytest.raises(SystemExit) as exc:
        cli.main()

    assert exc.value.code == 1
    scanner.stop.assert_called_once()


@pytest.mark.parametrize("body", [{}, {"tag_name": None}, {"tag_name": 42}, []])
def test_invalid_release_response_does_not_prevent_startup(body, mocker):
    mocker.patch.object(cli.requests, "get", return_value=MagicMock(json=lambda: body))

    assert cli._get_new_version() is None
