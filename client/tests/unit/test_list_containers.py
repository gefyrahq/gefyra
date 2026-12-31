"""Tests for gefyra.local.bridge.get_all_containers (see gefyrahq/gefyra#766)."""

from unittest.mock import MagicMock

from docker.errors import NotFound
from gefyra.local import CARGO_LABEL
from gefyra.local.bridge import get_all_containers

NETWORK = "gefyra-default"


def _container(cid, name, labels=None, ip="10.0.0.2/24", dns=("ns.svc",)):
    c = MagicMock()
    c.id = cid
    c.short_id = cid[:10]
    c.name = name
    c.attrs = {
        "Config": {"Labels": labels},
        "NetworkSettings": {"Networks": {NETWORK: {"IPAddress": ip}}},
        "HostConfig": {"DnsSearch": list(dns) if dns is not None else None},
    }
    return c


def _config(containers, cargo_name="gefyra-cargo-default", missing=()):
    config = MagicMock()
    config.NETWORK_NAME = NETWORK
    config.CARGO_CONTAINER_NAME = cargo_name
    network = MagicMock()
    network.attrs = {"Containers": {c.id: {} for c in containers}}
    config.DOCKER.networks.get.return_value = network
    by_id = {c.id: c for c in containers}

    def get(cid):
        if cid in missing:
            raise NotFound(f"{cid} not found")
        return by_id[cid]

    config.DOCKER.containers.get.side_effect = get
    return config


def test_cargo_excluded_by_label():
    cargo = _container(
        "cargo000000", "my-custom-cargo", labels={CARGO_LABEL[0]: CARGO_LABEL[1]}
    )
    app = _container("app00000000", "abc")
    result = get_all_containers(_config([cargo, app]))
    assert [c.name for c in result] == ["abc"]


def test_user_container_with_cargo_like_name_is_listed():
    # previously hidden because its name starts with "gefyra-cargo"
    cargo = _container(
        "cargo000000",
        "gefyra-cargo-default",
        labels={CARGO_LABEL[0]: CARGO_LABEL[1]},
    )
    lookalike = _container("look0000000", "gefyra-cargo-debugger")
    result = get_all_containers(_config([cargo, lookalike]))
    assert [c.name for c in result] == ["gefyra-cargo-debugger"]


def test_legacy_cargo_without_label_excluded_by_exact_name():
    cargo = _container("cargo000000", "gefyra-cargo-default", labels=None)
    app = _container("app00000000", "abc")
    result = get_all_containers(_config([cargo, app]))
    assert [c.name for c in result] == ["abc"]


def test_similar_container_names_are_all_listed():
    # reproduction from #766: 'abc' and 'abc-nginx-5005' on the network
    a = _container("a0000000000", "abc", ip="10.0.0.2/24")
    b = _container("b0000000000", "abc-nginx-5005", ip="10.0.0.3/24")
    result = get_all_containers(_config([a, b]))
    assert sorted((c.name, c.address) for c in result) == [
        ("abc", "10.0.0.2"),
        ("abc-nginx-5005", "10.0.0.3"),
    ]


def test_container_vanishing_during_listing_is_skipped():
    a = _container("a0000000000", "abc")
    gone = _container("gone0000000", "gone")
    result = get_all_containers(_config([a, gone], missing={"gone0000000"}))
    assert [c.name for c in result] == ["abc"]


def test_missing_network_returns_empty_list():
    config = MagicMock()
    config.DOCKER.networks.get.side_effect = NotFound("no network")
    assert get_all_containers(config) == []


def test_missing_namespace_and_address_are_unknown():
    c = _container("a0000000000", "abc", dns=None)
    c.attrs["NetworkSettings"] = {}
    [result] = get_all_containers(_config([c]))
    assert result.namespace == "unknown"
    assert result.address == "unknown"
