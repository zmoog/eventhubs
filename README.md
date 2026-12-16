# eventhubs

[![PyPI](https://img.shields.io/pypi/v/eventhubs.svg)](https://pypi.org/project/eventhubs/)
[![Changelog](https://img.shields.io/github/v/release/zmoog/eventhubs?include_prereleases&label=changelog)](https://github.com/zmoog/eventhubs/releases)
[![Tests](https://github.com/zmoog/eventhubs/workflows/Test/badge.svg)](https://github.com/zmoog/eventhubs/actions?query=workflow%3ATest)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](https://github.com/zmoog/eventhubs/blob/main/LICENSE)

CLI tool to send and receive event data from Azure Event Hubs

## Installation

Install this tool using `pip` with Python 3.10 or later:

    pip install eventhubs

Upgrading from v0.4? See the [v0.5 migration guide](https://github.com/zmoog/eventhubs/blob/main/MIGRATION-0.4-to-0.5.md).

## Usage

Event bodies from `events receive`, NDJSON from `events export`, and configuration
query results go to stdout. Progress, confirmations, warnings, and errors go to
stderr. Enabling `--verbose` keeps piped event data intact.

### Receiving

To receive events from an event hub, run:

    eh events receive

This command starts at the earliest retained event by default and keeps
listening until you stop it. To listen only for new events, run:

    eh events receive --starting-position latest

### Export an enqueue-time window

Use the `events export` command with a dedicated Event Hubs consumer group and
your usual connection settings. You can use a named context, Azure Identity, or
a connection string through `EVENTHUB_CONNECTION_STRING` or `--connection-string`.

```sh
eh --name example-hub --consumer-group replay-export events export \
  --enqueued-from 2025-01-15T09:00:00Z \
  --enqueued-before 2025-01-15T09:30:00Z > eventhub-export.ndjson
```

The export includes the lower bound and excludes the upper bound. These
timestamps describe when Event Hubs accepted each message. If your time window is based
on when events occurred, allow for delivery delays and check the timestamps
inside the exported payloads.

By default, the exporter seeks to `--enqueued-from` or to the earliest retained
message if you omit that filter. Use `--starting-position` to choose an explicit
cursor without changing the export filters. For an offset, use
`--partition-id` to select the partition that supplied it. The exporter
captures a tail sequence number for each partition at startup and stops at
that sequence or the upper time bound, whichever it encounters first.
`--starting-position latest` yields an empty snapshot.

Each NDJSON line contains the original UTF-8 message body as a string, plus
its Event Hubs namespace, hub, partition ID, sequence number, offset, and
enqueue time. The export keeps batches intact. To extract the original bodies
for republishing, read the `body` string from each NDJSON line.

Check the command's exit status before using the file. If a read fails or a
partition stops making progress before reaching its bound, the command exits
with an error and stdout can contain a partial export.

### Sending

To send a single event to an event hub, run:

    eh events send --text '{"message": "Hello"}'

To send multiple events in a batch, repeat `--text`:

    eh events send-batch --text '{"message": "Hello"}' --text '{"message": "Hello again"}'

To send each line of a text file as an event, run:

    eh events send-batch --lines-from-text-file multiline.txt

To send one event per line from stdin, run:

    eh events send-batch < multiline.txt

`--batch-size` sets the maximum number of events per batch. If adding an event
would exceed the Event Hubs byte limit, `send-batch` sends the current batch and
retries that event in a fresh batch. If the event is too large for an empty
batch, the command exits with an error. Event Hubs may already have accepted
earlier batches.

### Configuration

Put global options such as `--connection-string`, `--name`, and `--context`
before the command group:

    eh --connection-string "Endpoint=sb://..." --name "example-hub" events receive

You can also use environment variables and override them with flags:

    export EVENTHUB_CONNECTION_STRING="Endpoint=sb://..."
    export EVENTHUB_NAME="example-hub"

    eh events receive
    eh --name "another-hub" events receive

See the [migration guide](https://github.com/zmoog/eventhubs/blob/main/MIGRATION-0.4-to-0.5.md#new-features)
for Azure Identity authentication and named configuration contexts.

`events receive` prints event bodies to stdout. If the bodies contain JSON, you
can pipe them to `jq` even with verbose logging enabled:

    eh --verbose events receive | jq '.records[].tenantId'

Verbose messages such as `Received event from partition 0` go to stderr.

For help, run:

    eh --help

You can also use:

    python -m eventhubs --help

## Development

To contribute to this tool, first checkout the code. Then create a new virtual environment:

    cd eventhubs
    python -m venv venv
    source venv/bin/activate

Now install the dependencies and test dependencies:

    pip install -e '.[test]'

To run the tests:

    pytest
