import json
import unittest
from unittest.mock import MagicMock, patch

from click.testing import CliRunner
from gefyra.api.status import status
from gefyra.cli.status import status_command
from gefyra.types import (
    GefyraClientStatus,
    GefyraClusterStatus,
    GefyraStatus,
    StatusSummary,
)


def _cluster_status(**overrides) -> GefyraClusterStatus:
    values = {
        "connected": True,
        "operator": True,
        "operator_image": "gefyra/operator:2.6.0",
        "stowaway": True,
        "stowaway_image": "gefyra/stowaway:2.6.0",
        "namespace": True,
        "operator_webhook": True,
    }
    values.update(overrides)
    return GefyraClusterStatus(**values)


def _client_status(**overrides) -> GefyraClientStatus:
    values = {
        "version": "2.6.0",
        "cargo": True,
        "cargo_image": "gefyra/cargo:2.6.0",
        "network": True,
        "connection": True,
        "containers": 1,
        "bridges": 0,
        "kubeconfig": "/kubeconfig",
        "context": "kind",
        "cargo_endpoint": "127.0.0.1:31820",
    }
    values.update(overrides)
    return GefyraClientStatus(**values)


@patch("gefyra.api.status.ClientConfiguration", MagicMock())
class TestStatusIncludeFlags(unittest.TestCase):
    @patch("gefyra.api.status._get_client_status")
    @patch("gefyra.api.status._get_cluster_status")
    def test_cluster_only_skips_client_checks(self, mock_cluster, mock_client):
        mock_cluster.return_value = _cluster_status()

        result = status(include_client=False)

        mock_client.assert_not_called()
        self.assertEqual(result.cluster, mock_cluster.return_value)
        self.assertIsNone(result.client)
        self.assertIsNone(result.summary)

    @patch("gefyra.api.status._get_client_status")
    @patch("gefyra.api.status._get_cluster_status")
    def test_client_only_skips_cluster_checks(self, mock_cluster, mock_client):
        mock_client.return_value = _client_status()

        result = status(include_cluster=False)

        mock_cluster.assert_not_called()
        self.assertEqual(result.client, mock_client.return_value)
        self.assertIsNone(result.cluster)
        self.assertIsNone(result.summary)

    @patch("gefyra.api.status._get_client_status")
    @patch("gefyra.api.status._get_cluster_status")
    def test_default_checks_both_and_summarizes(self, mock_cluster, mock_client):
        mock_cluster.return_value = _cluster_status()
        mock_client.return_value = _client_status()

        result = status()

        mock_cluster.assert_called_once()
        mock_client.assert_called_once()
        self.assertEqual(result.summary, StatusSummary.UP)

    def test_skipping_everything_is_rejected(self):
        with self.assertRaises(ValueError):
            status(include_cluster=False, include_client=False)


class TestStatusCommand(unittest.TestCase):
    def _invoke(self, args, result_status=None):
        result_status = result_status or GefyraStatus(
            summary=StatusSummary.UP,
            cluster=_cluster_status(),
            client=_client_status(),
        )
        with patch(
            "gefyra.cli.status.status", return_value=result_status
        ) as mock_status:
            result = CliRunner().invoke(status_command, args)
        return result, mock_status

    def test_no_flags_checks_everything(self):
        result, mock_status = self._invoke([])
        self.assertEqual(result.exit_code, 0, result.output)
        mock_status.assert_called_once_with(
            connection_name="", include_cluster=True, include_client=True
        )

    def test_cluster_flag(self):
        result, mock_status = self._invoke(["--cluster"])
        self.assertEqual(result.exit_code, 0, result.output)
        mock_status.assert_called_once_with(
            connection_name="", include_cluster=True, include_client=False
        )

    def test_client_flag_with_connection_name(self):
        result, mock_status = self._invoke(["--client", "--connection-name", "dev"])
        self.assertEqual(result.exit_code, 0, result.output)
        mock_status.assert_called_once_with(
            connection_name="dev", include_cluster=False, include_client=True
        )

    def test_both_flags_check_everything(self):
        result, mock_status = self._invoke(["--client", "--cluster"])
        self.assertEqual(result.exit_code, 0, result.output)
        mock_status.assert_called_once_with(
            connection_name="", include_cluster=True, include_client=True
        )

    def test_json_output(self):
        result, _ = self._invoke(["-o", "json"])
        self.assertEqual(result.exit_code, 0, result.output)
        data = json.loads(result.output)
        self.assertEqual(data["summary"], StatusSummary.UP.value)
        self.assertTrue(data["cluster"]["operator"])
        self.assertEqual(data["client"]["cargo_endpoint"], "127.0.0.1:31820")

    def test_json_output_partial(self):
        partial = GefyraStatus(summary=None, cluster=None, client=_client_status())
        result, _ = self._invoke(["--client", "--output", "JSON"], partial)
        self.assertEqual(result.exit_code, 0, result.output)
        data = json.loads(result.output)
        self.assertIsNone(data["summary"])
        self.assertIsNone(data["cluster"])
        self.assertTrue(data["client"]["connection"])
