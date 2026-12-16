import signal
from unittest.mock import MagicMock

import pytest
from azure.eventhub import EventData, EventDataBatch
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


def run_receive(*options):
    return CliRunner().invoke(cli, [
        "--connection-string", "test",
        "--name", "hub",
        *options, "events", "receive",
    ])


def test_receive_reports_errors_without_a_partition(receive_client):
    def receive(on_error, **kwargs):
        on_error(None, RuntimeError("load-balancing failed"))

    receive_client.receive.side_effect = receive
    result = run_receive()
    assert result.exit_code == 0, result.output
    assert result.stdout == ""
    assert "Receive error: load-balancing failed" in result.stderr


def test_verbose_receive_keeps_event_bodies_on_stdout(receive_client):
    partition = MagicMock(partition_id="3")
    body = '{"message":"test"}'
    event = EventData(body)

    def receive(on_event, **kwargs):
        on_event(partition, event)

    receive_client.receive.side_effect = receive
    result = run_receive("--verbose")
    assert result.exit_code == 0, result.output
    assert result.stdout == body + "\n"
    assert result.stderr.splitlines() == [
        "Receiving events from hub",
        "Received event from partition 3",
    ]
    partition.update_checkpoint.assert_called_once_with(event)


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


class RecordingBatch(EventDataBatch):
    def __init__(self):
        super().__init__(max_size_in_bytes=512)
        self.bodies = []

    def add(self, event):
        super().add(event)
        self.bodies.append(event.body_as_str())


@pytest.fixture
def sent_batches(monkeypatch, tmp_path):
    monkeypatch.setenv("EVENTHUB_CONFIG", str(tmp_path / "config.yaml"))
    producer = MagicMock()
    producer.__enter__.return_value = producer
    producer.create_batch.side_effect = RecordingBatch
    sent = []
    producer.send_batch.side_effect = lambda batch: sent.append(batch.bodies.copy())
    monkeypatch.setattr("eventhubs.cli.make_producer", lambda _: producer)
    return sent


def run_send_batch(*args, input=None, verbose=False):
    options = ["--verbose"] if verbose else []
    return CliRunner().invoke(cli, [
        "--connection-string", "test",
        "--name", "hub",
        *options, "events", "send-batch", *args,
    ], input=input)


def test_send_batch_retries_overflow_and_respects_count_limit(sent_batches):
    first, second = "a" * 300, "b" * 300
    result = run_send_batch("--batch-size", "2", input="\n".join([first, second, "c", "d", "e", "f"]))

    assert result.exit_code == 0, result.output
    assert sent_batches == [[first], [second, "c"], ["d", "e"], ["f"]]


@pytest.mark.parametrize("prefix", [[], ["already sent"]])
def test_send_batch_reports_event_too_large_for_empty_batch(sent_batches, prefix):
    args = [arg for body in [*prefix, "x" * 600, "after"] for arg in ("--text", body)]
    result = run_send_batch(*args)

    assert result.exit_code == 1, result.output
    assert f"event {len(prefix) + 1} exceeds the Event Hubs batch size limit (512 bytes)" in result.stderr
    assert sent_batches == ([prefix] if prefix else [])


@pytest.mark.parametrize("batch_size", ["0", "-1"])
def test_send_batch_rejects_nonpositive_count_limit(sent_batches, batch_size):
    result = run_send_batch("--batch-size", batch_size, "--text", "a")

    assert result.exit_code == 2, result.output
    assert "Invalid value for '--batch-size'" in result.stderr
    assert sent_batches == []


def test_send_batch_reports_progress_on_stderr(sent_batches):
    result = run_send_batch("--text", "a", "--text", "b", verbose=True)

    assert result.exit_code == 0, result.output
    assert result.stdout == ""
    assert result.stderr.splitlines() == [
        "Sending 2 events to hub",
        "sending batch of 2 events",
        "batch sent successfully",
    ]
    assert sent_batches == [["a", "b"]]
