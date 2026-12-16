# eventhubs

[![PyPI](https://img.shields.io/pypi/v/eventhubs.svg)](https://pypi.org/project/eventhubs/)
[![Changelog](https://img.shields.io/github/v/release/zmoog/eventhubs?include_prereleases&label=changelog)](https://github.com/zmoog/eventhubs/releases)
[![Tests](https://github.com/zmoog/eventhubs/workflows/Test/badge.svg)](https://github.com/zmoog/eventhubs/actions?query=workflow%3ATest)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](https://github.com/zmoog/eventhubs/blob/master/LICENSE)

CLI tool to send and receive event data from Azure Event Hubs

## Installation

Install this tool using `pip`:

    pip install eventhubs

## Usage

Event bodies from `events receive`, NDJSON from `events export`, and configuration
query results go to stdout. Progress, confirmations, warnings, and errors go to
stderr. Enabling `--verbose` keeps piped event data intact.

### Receiving

For receiving data to an event hub, run:

    eh eventdata receive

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

For sending a single event to an event hub, run:

    eh eventdata send-event --text '{"message": "Hello Spank"}'

You can also send multiple events in a batch by using the `send-batch` command with `--text` multiple times:

    eh eventdata send-batch --text '{"message": "Hello Spank"}' --text '{"message": "Hello Spank (yes, again)"}'

For sending the lines in a text files as event, run:

    eh eventdata send-batch --lines-from-text-file multiline.txt

For sending the lines from `stdin` as event, run:

    cat multiline.txt | eh eventdata send-batch

`--batch-size` sets the maximum number of events per batch. If adding an event
would exceed the Event Hubs byte limit, `send-batch` sends the current batch and
retries that event in a fresh batch. If the event is too large for an empty
batch, the command exits with an error. Event Hubs may already have accepted
earlier batches.

### Configuration

You can set up the connection string and event hub name using the command line options:

    eh eventdata receive --connection-string "Endpoint=.." --name "application-insights"

or the environment variables (or a mix of both):

    export EVENTHUB_CONNECTION_STRING="Endpoint=sb://...="
    export EVENTHUB_NAME="application-insights"

    eh eventdata receive

    eh eventdata receive --name "another-name"

Defaults to printing the message payload only, so it is easier to combine output with other tools, like `jq`:

    $ eh eventdata receive | jq '.records[].tenantId' 
    "1de2b364-21e1-4866-bb46-7804f17c417d"
    "1de2b364-21e1-4866-bb46-7804f17c417d"
    "1de2b364-21e1-4866-bb46-7804f17c417d"

But you can still turn on verbose and get more information about what's going on:

    $ eh --verbose eventdata receive
    Receiving events from mbranca
    Received event from partition 0: {"records": [{....

For help, run:

    eventhubs --help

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
