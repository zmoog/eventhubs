import signal
from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner
from eventhubs.cli import cli


def test_version():
    runner = CliRunner()
    with runner.isolated_filesystem():
        result = runner.invoke(cli, ["--version"])
        assert result.exit_code == 0
        assert result.output.startswith("cli, version ")


@pytest.fixture
def receive_client(monkeypatch, tmp_path):
    monkeypatch.setenv("EVENTHUB_CONFIG", str(tmp_path / "config.yaml"))
    consumer = MagicMock()
    consumer.__enter__.return_value = consumer
    monkeypatch.setattr("eventhubs.cli.make_consumer", lambda _: consumer)
    return consumer


def run_receive():
    return CliRunner().invoke(cli, [
        "--connection-string", "test",
        "--name", "hub",
        "events", "receive",
    ])


def test_receive_reports_errors_without_a_partition(receive_client):
    def receive(on_error, **kwargs):
        on_error(None, RuntimeError("load-balancing failed"))

    receive_client.receive.side_effect = receive
    result = run_receive()
    assert result.exit_code == 0, result.output
    assert "Receive error: load-balancing failed" in result.output


@pytest.mark.parametrize("signal_number", [signal.SIGINT, signal.SIGTERM])
def test_receive_closes_client_on_interrupt(receive_client, signal_number):
    def receive(**kwargs):
        signal.raise_signal(signal_number)

    sigterm_handler = signal.getsignal(signal.SIGTERM)
    receive_client.receive.side_effect = receive
    result = run_receive()
    assert result.exit_code == 0, result.output
    receive_client.__exit__.assert_called_once()
    assert signal.getsignal(signal.SIGTERM) == sigterm_handler
