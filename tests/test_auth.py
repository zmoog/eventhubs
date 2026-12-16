from unittest.mock import MagicMock

from eventhubs.auth import make_producer


def test_producer_socket_timeout_with_connection_string(monkeypatch):
    client = MagicMock()
    monkeypatch.setattr("eventhubs.auth.EventHubProducerClient", client)

    producer = make_producer({"connection_string": "test-connection-string", "name": "hub"})

    client.from_connection_string.assert_called_once_with(
        "test-connection-string", eventhub_name="hub", socket_timeout=5.0
    )
    assert producer is client.from_connection_string.return_value


def test_producer_socket_timeout_with_token_credential(monkeypatch):
    client = MagicMock()
    credential = object()
    monkeypatch.setattr("eventhubs.auth.EventHubProducerClient", client)
    make_credential = MagicMock(return_value=credential)
    monkeypatch.setattr("eventhubs.auth._make_credential", make_credential)

    producer = make_producer({
        "fully_qualified_namespace": "test.servicebus.windows.net",
        "credential": "azurecli",
        "name": "hub",
    })

    make_credential.assert_called_once_with("azurecli")
    client.assert_called_once_with(
        fully_qualified_namespace="test.servicebus.windows.net",
        eventhub_name="hub",
        credential=credential,
        socket_timeout=5.0,
    )
    assert producer is client.return_value
