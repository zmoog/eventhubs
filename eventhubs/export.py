"""Export a finite snapshot of Event Hubs messages as NDJSON."""

import json
import re
import time
from datetime import datetime, timedelta, timezone


class ExportError(Exception):
    """The export could not finish reading the requested window."""


def parse_timestamp(value):
    """Parse an RFC 3339 timestamp with an explicit UTC offset."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})", value):
        raise ValueError("expected an RFC 3339 timestamp with a time zone")
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    return datetime.fromisoformat(value).astimezone(timezone.utc)


def parse_starting_position(value):
    """Convert a named position or timestamp, preserving opaque SDK offsets."""
    if value == "earliest":
        return "-1"
    if value == "latest":
        return "@latest"
    if re.match(r"^\d{4}-\d{2}-\d{2}T", value):
        return parse_timestamp(value)
    return value


def export_events(consumer, output, start, enqueued_from, enqueued_before, idle_timeout, partition_id=None):
    """Write all matching messages available at the start of the export."""
    lower_bound = enqueued_from
    if isinstance(start, datetime):
        lower_bound = max(start, enqueued_from) if enqueued_from is not None else start
    if start == "@latest" or (
        lower_bound is not None and enqueued_before is not None and lower_bound >= enqueued_before
    ):
        return

    pending = {}
    partition_ids = consumer.get_partition_ids()
    if partition_id is not None:
        if partition_id not in partition_ids:
            raise ExportError(f"unknown partition {partition_id!r}")
        partition_ids = [partition_id]
    for selected_id in partition_ids:
        properties = consumer.get_partition_properties(selected_id)
        if properties["is_empty"]:
            continue
        if lower_bound is not None and properties["last_enqueued_time_utc"] < lower_bound:
            continue
        if isinstance(start, str) and start == properties["last_enqueued_offset"]:
            continue
        pending[selected_id] = properties["last_enqueued_sequence_number"]
    if not pending:
        return

    last_progress = {}
    failure = None

    def on_error(partition, error):
        nonlocal failure
        if failure is not None or not pending:
            return
        where = f" in partition {partition.partition_id}" if partition is not None else ""
        failure = ExportError(f"export incomplete{where}: {error}")
        consumer.close()

    def on_event(partition, event):
        partition_id = partition.partition_id
        if failure is not None or partition_id not in pending:
            return
        now = time.monotonic()
        if event is None:
            if now - last_progress.setdefault(partition_id, now) >= idle_timeout:
                on_error(partition, "timed out before reaching the end of the export window")
            return

        last_progress[partition_id] = now
        enqueued_time = event.enqueued_time
        sequence = event.sequence_number
        tail = pending[partition_id]
        if sequence is None or enqueued_time is None:
            on_error(partition, "received a message without its sequence number or enqueue time")
            return
        if sequence > tail:
            on_error(partition, "reached newer data before reading the captured partition tail")
            return
        reached_cutoff = enqueued_before is not None and enqueued_time >= enqueued_before
        if not reached_cutoff and (lower_bound is None or enqueued_time >= lower_bound):
            output.write(json.dumps({
                "namespace": partition.fully_qualified_namespace,
                "eventhub": partition.eventhub_name,
                "partition_id": partition_id,
                "sequence_number": sequence,
                "offset": event.offset,
                "enqueued_time": enqueued_time.isoformat(),
                "body": event.body_as_str(),
            }, ensure_ascii=False) + "\n")
        if reached_cutoff or sequence == tail:
            del pending[partition_id]
            if not pending:
                consumer.close()

    # Event Hubs can skip messages exactly at an inclusive time seek. Seek one
    # millisecond earlier and enforce the original lower bound in the callback.
    seek = start
    if isinstance(start, datetime):
        earliest = datetime(1970, 1, 1, tzinfo=timezone.utc)
        seek = start - timedelta(milliseconds=1) if start >= earliest + timedelta(milliseconds=1) else "-1"
    consumer.receive(
        on_event=on_event,
        on_error=on_error,
        partition_id=partition_id,
        starting_position=seek,
        starting_position_inclusive=isinstance(seek, datetime),
        max_wait_time=min(5, idle_timeout),
    )
    if failure is not None:
        raise failure
    if pending:
        raise ExportError("export ended before reading partitions: " + ", ".join(sorted(pending)))
