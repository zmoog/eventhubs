import json
from datetime import datetime, timezone
from types import SimpleNamespace

from click.testing import CliRunner

from eventhubs.cli import cli


START = "2025-01-15T09:00:00Z"
END = "2025-01-15T09:30:00Z"


def event(sequence, minute, body="{}", hour=9):
    return SimpleNamespace(
        sequence_number=sequence,
        offset=str(sequence * 100),
        enqueued_time=datetime(2025, 1, 15, hour, minute, tzinfo=timezone.utc),
        body_as_str=lambda: body,
    )


class Consumer:
    def __init__(self, partitions, deliveries, error=None, exclusive_time_seek=False):
        self.partitions = partitions
        self.deliveries = deliveries
        self.error = error
        self.exclusive_time_seek = exclusive_time_seek
        self.closed = False
        self.options = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def get_partition_ids(self):
        return list(self.partitions)

    def get_partition_properties(self, partition_id):
        tail = self.partitions[partition_id]
        if tail is None:
            return {"is_empty": True}
        return {
            "is_empty": False,
            "last_enqueued_sequence_number": tail.sequence_number,
            "last_enqueued_offset": tail.offset,
            "last_enqueued_time_utc": tail.enqueued_time,
        }

    def receive(self, on_event, on_error, **options):
        self.options = options
        for partition, message in self.deliveries:
            if self.closed:
                break
            start = options["starting_position"]
            if self.exclusive_time_seek and message is not None and message.enqueued_time <= start:
                continue
            context = SimpleNamespace(
                partition_id=partition,
                fully_qualified_namespace="source.servicebus.windows.net",
                eventhub_name="logs",
            )
            on_event(context, message)
        if self.error is not None and not self.closed:
            on_error(None, self.error)

    def close(self):
        self.closed = True


def run_export(monkeypatch, consumer, *args):
    monkeypatch.setattr("eventhubs.cli.make_consumer", lambda settings: consumer)
    monkeypatch.setattr("eventhubs.cli.load_config", lambda: {})
    return CliRunner().invoke(cli, [
        "--connection-string", "test",
        "--name", "logs",
        "--consumer-group", "replay-export",
        "events", "export", *args,
    ])


def test_export_preserves_original_batch_and_finishes_each_partition(monkeypatch):
    body = '{\n  "records": [{"time":"a"}, {"time":"b"}]\n}'
    message = event(10, 0, body)
    at_cutoff = event(11, 30)
    quiet_tail = event(21, 21)
    consumer = Consumer(
        {"0": event(12, 31), "1": quiet_tail, "2": None, "3": event(6, 59, hour=8)},
        [("0", message), ("0", at_cutoff), ("1", quiet_tail)],
        exclusive_time_seek=True,
    )
    result = run_export(monkeypatch, consumer, "--enqueued-from", START, "--enqueued-before", END)
    assert result.exit_code == 0, result.output
    assert consumer.closed
    assert consumer.options["starting_position_inclusive"] is True
    rows = [json.loads(line) for line in result.output.splitlines()]
    assert sorted(row["sequence_number"] for row in rows) == [10, 21]
    assert rows[0] == {
        "namespace": "source.servicebus.windows.net", "eventhub": "logs", "partition_id": "0",
        "sequence_number": 10, "offset": "1000", "enqueued_time": "2025-01-15T09:00:00+00:00",
        "body": body,
    }
    assert consumer.options["starting_position"] < message.enqueued_time


def test_explicit_offset_sets_cursor_without_overriding_export_filters(monkeypatch):
    before = event(10, 59, hour=8)
    tail = event(11, 1)
    consumer = Consumer({"0": tail}, [("0", before), ("0", tail)])
    result = run_export(monkeypatch, consumer, "--starting-position", "900", "--partition-id", "0",
                        "--enqueued-from", START)
    assert result.exit_code == 0, result.output
    assert consumer.options["starting_position"] == "900"
    assert consumer.options["starting_position_inclusive"] is False
    assert consumer.options["partition_id"] == "0"
    assert json.loads(result.output)["sequence_number"] == 11


def test_export_accepts_named_context_with_token_auth(monkeypatch):
    context = {
        "fully-qualified-namespace": "source.servicebus.windows.net",
        "credential": "azurecli",
        "eventhub-name": "logs",
        "consumer-group": "replay-export",
    }
    monkeypatch.setattr("eventhubs.cli.load_config", lambda: {"contexts": {"replay": context}})
    consumer = Consumer({"0": None}, [])
    received_settings = []

    def make_consumer(settings):
        received_settings.append(settings)
        return consumer

    monkeypatch.setattr("eventhubs.cli.make_consumer", make_consumer)
    result = CliRunner().invoke(cli, ["--context", "replay", "events", "export"])
    assert result.exit_code == 0, result.output
    assert received_settings == [{
        "connection_string": None,
        "fully_qualified_namespace": "source.servicebus.windows.net",
        "credential": "azurecli",
        "name": "logs",
        "consumer_group": "replay-export",
    }]


def test_export_uses_exact_timestamp_after_sdk_rounding(monkeypatch):
    before = event(10, 0)
    tail = event(11, 1)
    consumer = Consumer({"0": tail}, [("0", before), ("0", tail)])
    result = run_export(monkeypatch, consumer, "--starting-position", "2025-01-15T10:00:00.000500+01:00")
    assert result.exit_code == 0, result.output
    assert consumer.options["starting_position"].isoformat() == "2025-01-15T08:59:59.999500+00:00"
    assert json.loads(result.output)["sequence_number"] == 11


def test_export_rejects_reversed_window(monkeypatch):
    consumer = Consumer({}, [])
    result = run_export(monkeypatch, consumer, "--enqueued-from", END, "--enqueued-before", START)
    assert result.exit_code != 0
    assert "must be later than --enqueued-from" in result.output
    assert consumer.options is None


def test_export_fails_if_partition_stalls_before_its_tail(monkeypatch):
    clock = iter([0, 2])
    monkeypatch.setattr("eventhubs.export.time.monotonic", lambda: next(clock))
    consumer = Consumer({"0": event(11, 1)}, [("0", None), ("0", None)])
    result = run_export(monkeypatch, consumer, "--idle-timeout", "1")
    assert result.exit_code != 0
    assert "export incomplete in partition 0: timed out" in result.output
    assert consumer.closed


def test_export_reports_sdk_error_after_partial_output(monkeypatch):
    consumer = Consumer({"0": event(11, 1)}, [("0", event(10, 0))], error=RuntimeError("test error"))
    result = run_export(monkeypatch, consumer)
    assert result.exit_code != 0
    assert '"sequence_number": 10' in result.stdout
    assert "export incomplete: test error" in result.stderr
