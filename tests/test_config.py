from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner

from eventhubs.cli import cli
from eventhubs.config import load_config, save_config


@pytest.fixture(autouse=True)
def isolated_config(monkeypatch, tmp_path):
    """Point config to a temp directory so tests don't touch real config."""
    config_path = str(tmp_path / "config.yaml")
    monkeypatch.setenv("EVENTHUB_CONFIG", config_path)
    return config_path


@pytest.fixture
def runner():
    return CliRunner()


class TestConfigSetContext:
    def test_create_context_with_credential(self, runner):
        result = runner.invoke(cli, [
            "config", "set-context", "dev",
            "--fully-qualified-namespace", "dev.servicebus.windows.net",
            "--eventhub-name", "events",
            "--credential", "default",
        ])
        assert result.exit_code == 0
        assert result.stdout == ""
        assert "Context 'dev' updated." in result.stderr

        cfg = load_config()
        ctx = cfg["contexts"]["dev"]
        assert ctx["fully-qualified-namespace"] == "dev.servicebus.windows.net"
        assert ctx["eventhub-name"] == "events"
        assert ctx["credential"] == "default"

    def test_create_context_with_connection_string(self, runner):
        result = runner.invoke(cli, [
            "config", "set-context", "prod",
            "--connection-string", "Endpoint=sb://prod.servicebus.windows.net/;SharedAccessKeyName=key;SharedAccessKey=val",
            "--eventhub-name", "telemetry",
        ])
        assert result.exit_code == 0

        cfg = load_config()
        ctx = cfg["contexts"]["prod"]
        assert ctx["connection-string"].startswith("Endpoint=")
        assert ctx["eventhub-name"] == "telemetry"

    def test_update_existing_context_merges(self, runner):
        runner.invoke(cli, [
            "config", "set-context", "dev",
            "--fully-qualified-namespace", "dev.servicebus.windows.net",
            "--credential", "default",
            "--eventhub-name", "events",
        ])
        runner.invoke(cli, [
            "config", "set-context", "dev",
            "--consumer-group", "processors",
        ])

        cfg = load_config()
        ctx = cfg["contexts"]["dev"]
        assert ctx["fully-qualified-namespace"] == "dev.servicebus.windows.net"
        assert ctx["consumer-group"] == "processors"

    def test_conflicting_auth_options_leave_saved_context_intact(self, runner):
        save_config({"contexts": {"dev": {"connection-string": "original"}}})
        result = runner.invoke(cli, [
            "config", "set-context", "dev",
            "--connection-string", "replacement",
            "--fully-qualified-namespace", "dev.servicebus.windows.net",
        ])
        assert result.exit_code != 0
        assert "mutually exclusive" in result.output
        assert load_config()["contexts"]["dev"] == {"connection-string": "original"}

    @pytest.mark.parametrize("old_auth, options, new_auth", [
        (
            {"connection-string": "original"},
            ["--fully-qualified-namespace", "dev.servicebus.windows.net", "--credential", "default"],
            {"fully-qualified-namespace": "dev.servicebus.windows.net", "credential": "default"},
        ),
        (
            {"fully-qualified-namespace": "dev.servicebus.windows.net", "credential": "default"},
            ["--connection-string", "replacement"],
            {"connection-string": "replacement"},
        ),
    ])
    def test_switching_auth_removes_previous_auth_fields(self, runner, old_auth, options, new_auth):
        save_config({"contexts": {"dev": {"eventhub-name": "hub", **old_auth}}})
        result = runner.invoke(cli, ["config", "set-context", "dev", *options])
        assert result.exit_code == 0, result.output
        assert load_config()["contexts"]["dev"] == {"eventhub-name": "hub", **new_auth}


class TestConfigGetContexts:
    def test_empty(self, runner):
        result = runner.invoke(cli, ["config", "get-contexts"])
        assert result.exit_code == 0
        assert result.stdout == ""
        assert "No contexts configured." in result.stderr

    def test_lists_contexts(self, runner):
        runner.invoke(cli, [
            "config", "set-context", "a",
            "--fully-qualified-namespace", "a.servicebus.windows.net",
            "--credential", "azurecli",
            "--eventhub-name", "hub-a",
        ])
        runner.invoke(cli, [
            "config", "set-context", "b",
            "--connection-string", "Endpoint=sb://b/",
            "--eventhub-name", "hub-b",
        ])

        result = runner.invoke(cli, ["config", "get-contexts"])
        assert result.exit_code == 0
        assert "hub-a" in result.stdout
        assert "hub-b" in result.stdout
        assert "azurecli@a.servicebus.windows.net" in result.stdout
        assert "connection-string" in result.stdout
        assert result.stderr == ""


class TestConfigUseContext:
    def test_switch_context(self, runner):
        runner.invoke(cli, [
            "config", "set-context", "dev",
            "--fully-qualified-namespace", "dev.servicebus.windows.net",
            "--credential", "default",
            "--eventhub-name", "events",
        ])

        result = runner.invoke(cli, ["config", "use-context", "dev"])
        assert result.exit_code == 0
        assert result.stdout == ""
        assert "Switched to context 'dev'" in result.stderr

        result = runner.invoke(cli, ["config", "current-context"])
        assert result.exit_code == 0
        assert result.stdout == "dev\n"
        assert result.stderr == ""

    def test_use_nonexistent_context_fails(self, runner):
        result = runner.invoke(cli, ["config", "use-context", "nope"])
        assert result.exit_code != 0
        assert "not found" in result.output


class TestConfigDeleteContext:
    def test_delete_existing(self, runner):
        runner.invoke(cli, [
            "config", "set-context", "temp",
            "--connection-string", "Endpoint=sb://temp/",
            "--eventhub-name", "hub",
        ])
        result = runner.invoke(cli, ["config", "delete-context", "temp"])
        assert result.exit_code == 0
        assert result.stdout == ""
        assert "deleted" in result.stderr

        cfg = load_config()
        assert "temp" not in cfg["contexts"]

    def test_delete_current_clears_current(self, runner):
        runner.invoke(cli, [
            "config", "set-context", "temp",
            "--connection-string", "Endpoint=sb://temp/",
            "--eventhub-name", "hub",
        ])
        runner.invoke(cli, ["config", "use-context", "temp"])
        runner.invoke(cli, ["config", "delete-context", "temp"])

        cfg = load_config()
        assert cfg["current-context"] == ""

    def test_delete_nonexistent_fails(self, runner):
        result = runner.invoke(cli, ["config", "delete-context", "nope"])
        assert result.exit_code != 0
        assert "not found" in result.output


class TestConfigCurrentContext:
    def test_no_current(self, runner):
        result = runner.invoke(cli, ["config", "current-context"])
        assert result.exit_code == 0
        assert result.stdout == ""
        assert "No current context is set." in result.stderr


class TestSettingsResolution:
    def test_connection_string_flag_still_works(self, runner, monkeypatch):
        """Backward compat: --connection-string + --name works without config."""
        factory = MagicMock()
        monkeypatch.setattr("eventhubs.cli.make_producer", factory)
        connection_string = "Endpoint=sb://test.servicebus.windows.net/;SharedAccessKeyName=k;SharedAccessKey=v"
        result = runner.invoke(cli, [
            "--connection-string", connection_string,
            "--name", "hub",
            "--verbose", "events", "send", "--text", "payload",
        ])
        assert result.exit_code == 0, result.output
        assert result.stdout == ""
        assert result.stderr.splitlines() == ["Sending one event to hub", "event sent successfully"]
        settings = factory.call_args.args[0]
        assert settings["connection_string"] == connection_string
        assert settings["name"] == "hub"

    def test_requires_some_auth(self, runner):
        result = runner.invoke(cli, [
            "--name", "hub",
            "events", "receive",
        ])
        assert result.exit_code != 0
        assert "either --connection-string or --fully-qualified-namespace" in result.output

    def test_mutual_exclusion(self, runner):
        result = runner.invoke(cli, [
            "--connection-string", "Endpoint=sb://test/;SharedAccessKeyName=k;SharedAccessKey=v",
            "--fully-qualified-namespace", "test.servicebus.windows.net",
            "--credential", "default",
            "--name", "hub",
            "events", "receive",
        ])
        assert result.exit_code != 0
        assert "mutually exclusive" in result.output

    def test_credential_required_with_fqns(self, runner):
        result = runner.invoke(cli, [
            "--fully-qualified-namespace", "test.servicebus.windows.net",
            "--name", "hub",
            "events", "receive",
        ])
        assert result.exit_code != 0
        assert "--credential is required" in result.output

    @pytest.mark.parametrize("args", [["events", "--help"], ["events", "receive", "--help"]])
    def test_help_requires_no_auth(self, runner, args):
        result = runner.invoke(cli, args)
        assert result.exit_code == 0, result.output
        assert "Usage:" in result.output
