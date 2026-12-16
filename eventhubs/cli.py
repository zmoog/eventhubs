import signal
import sys
from datetime import datetime
from typing import List, Optional, TextIO, Union

import click

from azure.eventhub import EventData, EventDataBatch
from azure.eventhub.exceptions import EventHubError

from eventhubs.auth import make_consumer, make_producer
from eventhubs.config import (
    VALID_CREDENTIAL_TYPES,
    load_config,
    save_config,
    get_current_context,
    get_context,
)
from eventhubs import config as config_module
from eventhubs.export import ExportError, export_events, parse_starting_position, parse_timestamp


def _resolve_settings(ctx: click.Context) -> dict:
    """Merge config-file context with CLI flags/env vars.

    Precedence (highest wins):
      1. CLI flags / env vars (if explicitly provided)
      2. Named context (--context flag)
      3. current-context from config file
    """
    cfg = load_config()

    context_name = ctx.params.get("context")
    if context_name:
        context_values = get_context(cfg, context_name)
        if context_values is None:
            raise click.ClickException(f"context '{context_name}' not found in config")
    else:
        context_values = get_current_context(cfg) or {}

    key_map = {
        "connection-string": "connection_string",
        "fully-qualified-namespace": "fully_qualified_namespace",
        "credential": "credential",
        "eventhub-name": "name",
        "consumer-group": "consumer_group",
    }

    settings = {}
    for config_key, settings_key in key_map.items():
        settings[settings_key] = context_values.get(config_key)

    cli_source = ctx.get_parameter_source
    params = ctx.params
    overrides = {
        "connection_string": "connection_string",
        "fully_qualified_namespace": "fully_qualified_namespace",
        "credential": "credential",
        "name": "name",
        "consumer_group": "consumer_group",
    }
    for param_name, settings_key in overrides.items():
        source = cli_source(param_name)
        if source in (
            click.core.ParameterSource.COMMANDLINE,
            click.core.ParameterSource.ENVIRONMENT,
        ):
            settings[settings_key] = params[param_name]
        elif source == click.core.ParameterSource.DEFAULT and settings.get(settings_key) is None:
            settings[settings_key] = params[param_name]

    return settings


def _validate_settings(settings: dict) -> None:
    has_conn_str = bool(settings.get("connection_string"))
    has_fqns = bool(settings.get("fully_qualified_namespace"))
    has_credential = bool(settings.get("credential"))

    if has_conn_str and has_fqns:
        raise click.ClickException(
            "--connection-string and --fully-qualified-namespace are mutually exclusive"
        )

    if not has_conn_str and not has_fqns:
        raise click.ClickException(
            "either --connection-string or --fully-qualified-namespace is required "
            "(via flag, env var, or config context)"
        )

    if has_fqns and not has_credential:
        raise click.ClickException(
            "--credential is required when using --fully-qualified-namespace"
        )

    if not settings.get("name"):
        raise click.ClickException(
            "--name is required (via flag, env var, or config context)"
        )


def _event_settings(ctx: click.Context) -> dict:
    settings = _resolve_settings(ctx.find_root())
    _validate_settings(settings)
    return settings


# ---------------------------------------------------------------------------
# Root CLI group
# ---------------------------------------------------------------------------

@click.group()
@click.version_option()
@click.option(
    "--connection-string",
    required=False,
    envvar="EVENTHUB_CONNECTION_STRING",
    default=None,
    help="Event Hub connection string.",
)
@click.option(
    "--fully-qualified-namespace",
    required=False,
    envvar="EVENTHUB_FULLY_QUALIFIED_NAMESPACE",
    default=None,
    help="Event Hub namespace (e.g. mynamespace.servicebus.windows.net).",
)
@click.option(
    "--credential",
    required=False,
    envvar="EVENTHUB_CREDENTIAL",
    default=None,
    type=click.Choice(VALID_CREDENTIAL_TYPES, case_sensitive=False),
    help="Credential type for token-based auth.",
)
@click.option(
    "--consumer-group",
    required=False,
    default="$Default",
    envvar="EVENTHUB_CONSUMER_GROUP",
)
@click.option(
    "--name",
    required=False,
    default=None,
    envvar="EVENTHUB_NAME",
    help="Event Hub name.",
)
@click.option(
    "--context",
    "context",
    required=False,
    default=None,
    help="Use a named context from the config file.",
)
@click.option(
    "-v",
    "--verbose",
    is_flag=True,
    help="Enables verbose mode.",
    default=False,
    envvar="EVENTHUB_VERBOSE",
)
@click.pass_context
def cli(
    ctx: click.Context,
    connection_string: Optional[str],
    fully_qualified_namespace: Optional[str],
    credential: Optional[str],
    consumer_group: str,
    name: Optional[str],
    context: Optional[str],
    verbose: bool,
):
    """CLI tool to send and receive event data from Azure Event Hubs."""
    ctx.ensure_object(dict)
    ctx.obj["verbose"] = verbose

# ---------------------------------------------------------------------------
# events command group
# ---------------------------------------------------------------------------

@cli.group()
def events():
    """Send and receive events."""


def _parse_position(ctx, param, value):
    if value is not None:
        try:
            return parse_starting_position(value)
        except ValueError as exc:
            raise click.BadParameter(str(exc), ctx=ctx, param=param) from exc


def _parse_time(ctx, param, value):
    if value is not None:
        try:
            return parse_timestamp(value)
        except ValueError as exc:
            raise click.BadParameter(str(exc), ctx=ctx, param=param) from exc


@events.command(name="receive")
@click.option(
    "--starting-position",
    default="-1",
    callback=_parse_position,
    help="Earliest, latest, an offset, or an RFC 3339 enqueue timestamp.",
)
@click.pass_context
def receive(ctx: click.Context, starting_position: Union[str, datetime]):
    """Receive event data from Azure Event Hubs."""
    settings = _event_settings(ctx)
    consumer = make_consumer(settings)

    def on_event(partition_context, event: EventData):
        if event is None:
            return
        if ctx.obj["verbose"]:
            click.echo(f"Received event from partition {partition_context.partition_id}", err=True)
        sys.stdout.write(event.body_as_str() + "\n")
        sys.stdout.flush()
        partition_context.update_checkpoint(event)

    def on_error(partition_context, error: Exception):
        where = f" on partition {partition_context.partition_id}" if partition_context is not None else ""
        click.echo(f"Receive error{where}: {error}", err=True)

    # Receive blocks until interrupted. Give SIGTERM the same cleanup path as Ctrl-C.
    previous_sigterm = signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        with consumer:
            if ctx.obj["verbose"]:
                click.echo(f"Receiving events from {settings['name']}", err=True)
            consumer.receive(
                on_event=on_event,
                on_error=on_error,
                starting_position=starting_position,
                starting_position_inclusive=isinstance(starting_position, datetime),
                max_wait_time=5,
            )
    except KeyboardInterrupt:
        return
    finally:
        signal.signal(signal.SIGTERM, previous_sigterm)


@events.command(name="export")
@click.option(
    "--starting-position",
    callback=_parse_position,
    help="Read cursor: earliest, latest, an offset, or an RFC 3339 enqueue timestamp.",
)
@click.option("--enqueued-from", callback=_parse_time, help="Include messages enqueued at or after this timestamp.")
@click.option("--enqueued-before", callback=_parse_time, help="Exclude messages enqueued at or after this timestamp.")
@click.option("--partition-id", help="Export one partition. By default, export all partitions.")
@click.option("--idle-timeout", type=click.IntRange(min=1), default=30, show_default=True,
              help="Fail after this many seconds without progress in a partition that has not finished.")
@click.pass_context
def export(ctx, starting_position, enqueued_from, enqueued_before, partition_id, idle_timeout):
    """Export a finite snapshot of Event Hubs messages to stdout as NDJSON."""
    if enqueued_from is not None and enqueued_before is not None and enqueued_from >= enqueued_before:
        raise click.BadParameter("must be later than --enqueued-from", param_hint="--enqueued-before")
    start = starting_position if starting_position is not None else (enqueued_from or "-1")
    settings = _event_settings(ctx)
    try:
        with make_consumer(settings) as consumer:
            export_events(consumer, sys.stdout, start, enqueued_from, enqueued_before, idle_timeout, partition_id)
    except (EventHubError, ExportError) as exc:
        raise click.ClickException(str(exc)) from exc


@events.command(name="send")
@click.option("--text", required=False)
@click.option("--partition-key", required=False)
@click.pass_context
def send(ctx: click.Context, text: Union[str, TextIO], partition_key: Optional[str] = None):
    """Send a single event."""
    settings = _event_settings(ctx)
    producer = make_producer(settings)

    if text:
        event = text
    else:
        event = sys.stdin.read()

    if not isinstance(event, str):
        raise TypeError(f"only 'str' is supported (found: {type(event)})")

    with producer:
        if ctx.obj["verbose"]:
            click.echo(f"Sending one event to {settings['name']}", err=True)

        producer.send_event(EventData(event), partition_key=partition_key)

        if ctx.obj["verbose"]:
            click.echo("event sent successfully", err=True)


@events.command(name="send-batch")
@click.option("--text", required=False, multiple=True, default=None)
@click.option(
    "--lines-from-text-file",
    help="Text file to read lines from. If not provided, stdin will be used.",
    type=click.Path(file_okay=True, dir_okay=False, allow_dash=True),
    default="-",
)
@click.option("--batch-size", type=click.IntRange(min=1), default=10, show_default=True,
              help="Maximum number of events per batch.")
@click.pass_context
def send_batch(ctx: click.Context, text: List[str], lines_from_text_file: Union[str, TextIO], batch_size: int):
    """Send a batch of event data to Azure Event Hubs."""
    settings = _event_settings(ctx)
    producer = make_producer(settings)

    if text:
        events = text
    else:
        if lines_from_text_file in ("-", "stdin"):
            content = sys.stdin.read()
        else:
            with open(lines_from_text_file, "r") as f:
                content = f.read()

        if not isinstance(content, str):
            raise TypeError(f"only 'str' is supported (found: {type(content)})")

        events = content.splitlines()

    verbose = ctx.obj["verbose"]

    def send_current_batch(batch: EventDataBatch) -> None:
        if verbose:
            click.echo(f"sending batch of {len(batch)} events", err=True)
        producer.send_batch(batch)
        if verbose:
            click.echo("batch sent successfully", err=True)

    with producer:
        if verbose:
            click.echo(f"Sending {len(events)} events to {settings['name']}", err=True)

        batch = None
        for index, event in enumerate(events, start=1):
            if batch is None:
                batch = producer.create_batch()

            event_data = EventData(event)
            while True:
                try:
                    batch.add(event_data)
                except ValueError as exc:
                    if len(batch) == 0:
                        raise click.ClickException(
                            f"event {index} exceeds the Event Hubs batch size limit "
                            f"({batch.max_size_in_bytes} bytes)"
                        ) from exc
                    send_current_batch(batch)
                    batch = producer.create_batch()
                else:
                    break

            if len(batch) == batch_size:
                send_current_batch(batch)
                batch = None

        if batch is not None:
            send_current_batch(batch)


# ---------------------------------------------------------------------------
# config command group
# ---------------------------------------------------------------------------

@cli.group(name="config")
def config_group():
    """Manage CLI configuration and contexts."""


@config_group.command(name="get-contexts")
def config_get_contexts():
    """List all configured contexts."""
    cfg = load_config()
    contexts = cfg.get("contexts", {})
    current = cfg.get("current-context", "")

    if not contexts:
        click.echo("No contexts configured.", err=True)
        return

    for name, values in contexts.items():
        marker = "*" if name == current else " "
        if values.get("connection-string"):
            auth = "connection-string"
        elif values.get("fully-qualified-namespace"):
            auth = f"{values.get('credential', '?')}@{values['fully-qualified-namespace']}"
        else:
            auth = "incomplete"
        click.echo(f"{marker} {name:20s}  {values.get('eventhub-name', ''):20s}  {auth}")


@config_group.command(name="current-context")
def config_current_context():
    """Show the current context name."""
    cfg = load_config()
    current = cfg.get("current-context", "")
    if not current:
        click.echo("No current context is set.", err=True)
    else:
        click.echo(current)


@config_group.command(name="use-context")
@click.argument("name")
def config_use_context(name: str):
    """Switch to a different context."""
    cfg = load_config()
    try:
        config_module.use_context(cfg, name)
    except ValueError as e:
        raise click.ClickException(str(e))
    save_config(cfg)
    click.echo(f"Switched to context '{name}'.", err=True)


@config_group.command(name="set-context")
@click.argument("name")
@click.option("--connection-string", default=None)
@click.option("--fully-qualified-namespace", default=None)
@click.option(
    "--credential",
    default=None,
    type=click.Choice(VALID_CREDENTIAL_TYPES, case_sensitive=False),
)
@click.option("--eventhub-name", default=None)
@click.option("--consumer-group", default=None)
def config_set_context(
    name: str,
    connection_string: Optional[str],
    fully_qualified_namespace: Optional[str],
    credential: Optional[str],
    eventhub_name: Optional[str],
    consumer_group: Optional[str],
):
    """Create or update a named context."""
    cfg = load_config()
    values = {
        "connection-string": connection_string,
        "fully-qualified-namespace": fully_qualified_namespace,
        "credential": credential,
        "eventhub-name": eventhub_name,
        "consumer-group": consumer_group,
    }
    try:
        config_module.set_context(cfg, name, values)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    save_config(cfg)
    click.echo(f"Context '{name}' updated.", err=True)


@config_group.command(name="delete-context")
@click.argument("name")
def config_delete_context(name: str):
    """Delete a named context."""
    cfg = load_config()
    try:
        config_module.delete_context(cfg, name)
    except ValueError as e:
        raise click.ClickException(str(e))
    save_config(cfg)
    click.echo(f"Context '{name}' deleted.", err=True)
