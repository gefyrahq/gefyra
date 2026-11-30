from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest


def pod(uid, *, ready=True, deleting=False):
    return SimpleNamespace(
        metadata=SimpleNamespace(
            name="gefyra-stowaway-0",
            namespace="gefyra",
            uid=uid,
            deletion_timestamp="2026-01-01T00:00:00Z" if deleting else None,
        ),
        status=SimpleNamespace(container_statuses=[SimpleNamespace(ready=ready)]),
    )


@pytest.fixture
def stowaway(monkeypatch):
    import gefyra.connection.stowaway as module
    from gefyra.configuration import OperatorConfiguration

    monkeypatch.delenv("GEFYRA_STOWAWAY_RESTART_GRACE_PERIOD", raising=False)
    configuration = OperatorConfiguration()
    configuration.CONNECTION_PROVIDER_STARTUP_TIMEOUT = 5
    provider = module.Stowaway(configuration, Mock())
    api = Mock()
    monkeypatch.setattr(module, "core_v1_api", api)
    monkeypatch.setattr(module.asyncio, "sleep", AsyncMock())
    return module, provider, api


@pytest.mark.parametrize("grace_period", [None, 0, 5])
async def test_restart_waits_for_ready_replacement(stowaway, grace_period):
    module, provider, api = stowaway
    if grace_period is not None:
        provider.configuration.STOWAWAY_RESTART_GRACE_PERIOD = grace_period
    old_pod = pod("old")
    provider._get_stowaway_pod = AsyncMock(
        side_effect=[
            old_pod,
            old_pod,
            None,
            pod("new", ready=False),
            pod("new", deleting=True),
            pod("new"),
        ]
    )

    await provider._restart_stowaway()

    api.delete_namespaced_pod.assert_called_once_with(
        "gefyra-stowaway-0",
        "gefyra",
        grace_period_seconds=1 if grace_period is None else grace_period,
    )
    assert module.asyncio.sleep.await_count == 4
    provider.logger.error.assert_not_called()


@pytest.mark.parametrize("current", [None, pod("old"), pod("new", ready=False)])
async def test_restart_stops_waiting_at_startup_timeout(stowaway, current):
    module, provider, _ = stowaway
    provider._get_stowaway_pod = AsyncMock(side_effect=[pod("old")] + [current] * 5)

    assert await provider._restart_stowaway() is None
    assert module.asyncio.sleep.await_count == 5
    provider.logger.error.assert_called_once_with(
        "Stowaway restart timed out waiting for a ready replacement Pod for "
        "gefyra/gefyra-stowaway-0 (CONNECTION_PROVIDER_STARTUP_TIMEOUT=5s)."
    )


async def test_restart_requires_existing_pod(stowaway):
    _, provider, api = stowaway
    provider._get_stowaway_pod = AsyncMock(return_value=None)

    with pytest.raises(RuntimeError, match="No Stowaway Pod"):
        await provider._restart_stowaway()

    api.delete_namespaced_pod.assert_not_called()


async def test_restart_preserves_delete_error(stowaway):
    module, provider, api = stowaway
    provider._get_stowaway_pod = AsyncMock(return_value=pod("old"))
    error = module.k8s.client.ApiException(status=403, reason="forbidden")
    api.delete_namespaced_pod.side_effect = error

    with pytest.raises(module.k8s.client.ApiException) as raised:
        await provider._restart_stowaway()

    assert raised.value is error


@pytest.mark.parametrize("value", ["0", "1", "30"])
def test_restart_grace_period_environment(monkeypatch, value):
    from gefyra.configuration import OperatorConfiguration

    monkeypatch.setenv("GEFYRA_STOWAWAY_RESTART_GRACE_PERIOD", value)

    assert OperatorConfiguration().STOWAWAY_RESTART_GRACE_PERIOD == int(value)


@pytest.mark.parametrize("value", ["-1", "1.5", "invalid", ""])
def test_invalid_restart_grace_period_environment(monkeypatch, value):
    from gefyra.configuration import OperatorConfiguration

    monkeypatch.setenv("GEFYRA_STOWAWAY_RESTART_GRACE_PERIOD", value)

    with pytest.raises(ValueError):
        OperatorConfiguration()
