from unittest.mock import Mock

import pytest
import yaml
from click.testing import CliRunner


@pytest.mark.parametrize(
    "arguments, expected",
    [
        ([], "1"),
        (["--stowaway-restart-grace-period", "0"], "0"),
        (["--stowaway-restart-grace-period", "5"], "5"),
        (["--preset", "aws", "--stowaway-restart-grace-period", "0"], "0"),
    ],
)
def test_install_renders_restart_grace_period(monkeypatch, arguments, expected):
    from gefyra.cli.main import cli

    monkeypatch.setattr("gefyra.configuration.ClientConfiguration", Mock())

    result = CliRunner().invoke(
        cli, ["install", "--component", "deployment", *arguments]
    )

    assert result.exit_code == 0, result.output
    deployments = list(yaml.safe_load_all(result.output))
    assert {deployment["metadata"]["name"] for deployment in deployments} == {
        "gefyra-operator",
        "gefyra-operator-webhook",
    }
    for deployment in deployments:
        environment = {
            item["name"]: item["value"]
            for item in deployment["spec"]["template"]["spec"]["containers"][0]["env"]
        }
        assert environment["GEFYRA_STOWAWAY_RESTART_GRACE_PERIOD"] == expected


@pytest.mark.parametrize("value", ["-1", "1.5", "invalid"])
def test_install_rejects_invalid_restart_grace_period(monkeypatch, value):
    from gefyra.cli.main import cli

    monkeypatch.setattr("gefyra.configuration.ClientConfiguration", Mock())

    result = CliRunner().invoke(
        cli, ["install", "--stowaway-restart-grace-period", value]
    )

    assert result.exit_code != 0
    assert "error:" in result.output.lower()


@pytest.mark.parametrize("value", [-1, 1.5, "invalid"])
def test_install_options_reject_invalid_restart_grace_period(value):
    from gefyra.types import GefyraInstallOptions

    with pytest.raises(ValueError, match="non-negative integer"):
        GefyraInstallOptions(stowaway_restart_grace_period=value)
