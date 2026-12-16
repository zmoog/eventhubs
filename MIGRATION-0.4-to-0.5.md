# Migration guide: v0.4 to v0.5

This guide covers all breaking changes and new features introduced in v0.5.

## Breaking changes

### Command group renamed: `eventdata` → `events`

The `eventdata` subcommand group has been renamed to `events`.

```diff
- eh eventdata receive
+ eh events receive
```

```diff
- eh eventdata send-batch --text '{"msg": "hi"}'
+ eh events send-batch --text '{"msg": "hi"}'
```

### Send command renamed: `send-event` → `send`

The `send-event` command is now simply `send`.

```diff
- eh eventdata send-event --text '{"msg": "hello"}'
+ eh events send --text '{"msg": "hello"}'
```

### `--connection-string` is no longer required

Event commands still need authentication. Supply either a connection string or
a fully qualified namespace and an Azure Identity credential. You can provide
these settings through global flags, environment variables, or a named context.
Existing `--connection-string` flags and `EVENTHUB_CONNECTION_STRING` values
still work.

### The hub name can come from a context

Event commands still need a hub name. Set it with the global `--name` flag,
`EVENTHUB_NAME`, or the context's `eventhub-name`. Global flags go before
`events`, for example `eh --name my-hub events receive`.

## New features

### Token-based authentication (Azure Identity)

You can now authenticate without a connection string by using `--fully-qualified-namespace` and `--credential`:

```bash
eh --fully-qualified-namespace mynamespace.servicebus.windows.net \
   --credential default \
   --name my-hub \
   events receive
```

Supported credential types:

| Value              | Azure Identity class         |
|--------------------|------------------------------|
| `default`          | `DefaultAzureCredential`     |
| `azurecli`         | `AzureCliCredential`         |
| `environment`      | `EnvironmentCredential`      |
| `managedidentity`  | `ManagedIdentityCredential`  |

The corresponding env vars are `EVENTHUB_FULLY_QUALIFIED_NAMESPACE` and `EVENTHUB_CREDENTIAL`.

The resolved settings must not contain both a connection string and a fully
qualified namespace. For example, unset `EVENTHUB_CONNECTION_STRING` before
using a token-based context.

### Configuration file and named contexts

v0.5 adds a YAML config file (`~/.config/eventhubs/config.yaml`) with kubectl-style named contexts, so you no longer need to pass connection details on every invocation.

#### Create a context

```bash
eh config set-context prod \
  --connection-string "Endpoint=sb://..." \
  --eventhub-name my-hub \
  --consumer-group '$Default'
```

Or with token-based auth:

```bash
eh config set-context dev \
  --fully-qualified-namespace mynamespace.servicebus.windows.net \
  --credential azurecli \
  --eventhub-name my-hub
```

#### Switch contexts

```bash
eh config use-context prod
```

#### List and inspect contexts

```bash
eh config get-contexts       # list all contexts (* marks the active one)
eh config current-context    # print the active context name
```

#### Delete a context

```bash
eh config delete-context old-env
```

#### Use a one-off context without switching

```bash
eh --context dev events receive
```

#### Precedence

For each setting, a CLI flag overrides its environment variable, which
overrides the value in the selected context. If you pass `--context`, it
selects that context instead of `current-context`; the two contexts are not
merged.

For example, with no environment overrides:

```bash
eh config use-context prod
eh events receive                       # uses settings from "prod"
eh --name other-hub events receive      # overrides just the hub name
```

#### Custom config file location

Set the `EVENTHUB_CONFIG` env var to use a config file in a non-default location:

```bash
export EVENTHUB_CONFIG=/path/to/my/config.yaml
```

### New dependencies

v0.5 adds two new dependencies:

- `azure-identity` — required for token-based authentication
- `pyyaml` — required for the config file

Both are installed automatically when you upgrade:

```bash
pip install --upgrade eventhubs
```

## Quick migration checklist

1. Replace `eventdata` with `events` in all scripts and aliases.
2. Replace `send-event` with `send`.
3. (Optional) Set up a config context to stop passing `--connection-string` and `--name` on every call.
4. (Optional) Switch from connection strings to token-based auth for better security.
