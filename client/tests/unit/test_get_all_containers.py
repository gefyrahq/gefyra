import unittest
from unittest.mock import MagicMock, Mock

from gefyra.local.bridge import get_all_containers


class TestGetAllContainers(unittest.TestCase):
    def test_container_without_dns_search(self):
        config = MagicMock()
        config.NETWORK_NAME = "gefyra"

        container = Mock()
        container.id = "container-id"
        container.short_id = "container"
        container.name = "abc-nginx-5005"
        container.attrs = {
            "NetworkSettings": {
                "Networks": {
                    "gefyra": {"IPAddress": "172.18.0.5/16"},
                },
            },
            "HostConfig": {"DnsSearch": []},
        }
        config.DOCKER.networks.get.return_value.containers = [container]

        containers = get_all_containers(config)

        self.assertEqual(len(containers), 1)
        self.assertEqual(containers[0].name, "abc-nginx-5005")
        self.assertEqual(containers[0].address, "172.18.0.5")
        self.assertEqual(containers[0].namespace, "unknown")
