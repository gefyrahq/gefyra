# flake8: noqa
import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from gefyra.types import GefyraInstallOptions


def data(params: "GefyraInstallOptions") -> list[dict]:
    stowaway_env = [
        {
            "name": "GEFYRA_STOWAWAY_NODE_SELECTOR",
            "value": json.dumps(params.stowaway_node_selector),
        },
        {
            "name": "GEFYRA_STOWAWAY_TOLERATIONS",
            "value": json.dumps(params.stowaway_tolerations),
        },
        {
            "name": "GEFYRA_STOWAWAY_POD_LABELS",
            "value": json.dumps(params.stowaway_pod_labels),
        },
        {
            "name": "GEFYRA_STOWAWAY_STARTUP_PROBE_FAILURE_THRESHOLD",
            "value": str(params.stowaway_startup_probe_failure_threshold),
        },
    ]
    return [
        {
            "apiVersion": "apps/v1",
            "kind": "Deployment",
            "metadata": {
                "name": "gefyra-operator",
                "namespace": params.namespace,
                "labels": {
                    "gefyra.dev/app": "gefyra-operator",
                    "gefyra.dev/role": "operator",
                },
            },
            "spec": {
                "replicas": 1,
                "selector": {
                    "matchLabels": {
                        "gefyra.dev/app": "gefyra-operator",
                        "gefyra.dev/role": "operator",
                    }
                },
                "template": {
                    "metadata": {
                        "labels": {
                            "gefyra.dev/app": "gefyra-operator",
                            "gefyra.dev/role": "operator",
                        }
                    },
                    "spec": {
                        "serviceAccountName": "gefyra-operator",
                        "containers": [
                            {
                                "name": "gefyra",
                                "image": f"{params.registry}/operator:{params.version}",
                                "imagePullPolicy": "IfNotPresent",
                                "ports": [{"containerPort": 9443}],
                                "env": [
                                    *stowaway_env,
                                    {
                                        "name": "GEFYRA_STOWAWAY_IMAGE",
                                        "value": f"{params.registry}/stowaway",
                                    },
                                    {
                                        "name": "GEFYRA_STOWAWAY_TAG",
                                        "value": params.version,
                                    },
                                    {
                                        "name": "GEFYRA_CARRIER_IMAGE",
                                        "value": f"{params.registry}/carrier",
                                    },
                                    {
                                        "name": "GEFYRA_CARRIER_IMAGE_TAG",
                                        "value": params.version,
                                    },
                                    {
                                        "name": "GEFYRA_STOWAWAY_STORAGE",
                                        "value": str(params.stowaway_storage),
                                    },
                                    {
                                        "name": "GEFYRA_STOWAWAY_RESTART_GRACE_PERIOD",
                                        "value": str(
                                            params.stowaway_restart_grace_period
                                        ),
                                    },
                                    {
                                        "name": "GEFYRA_STOWAWAY_MAX_CONNECTION_AGE",
                                        "value": str(
                                            params.max_client_connection_age or -1
                                        ),
                                    },
                                    {
                                        "name": "GEFYRA_CARRIER2_IMAGE",
                                        "value": f"{params.registry}/carrier2",
                                    },
                                    {
                                        "name": "GEFYRA_CARRIER2_IMAGE_TAG",
                                        "value": params.version,
                                    },
                                    {
                                        "name": "GEFYRA_CARRIER2_DEBUG",
                                        "value": str(params.bridge_debug),
                                    },
                                    {
                                        "name": "GEFYRA_DISABLE_CLIENT_SA_MANAGEMENT",
                                        "value": str(
                                            params.disable_client_sa_management
                                        ),
                                    },
                                ],
                            }
                        ],
                    },
                },
            },
        },
        {
            "apiVersion": "apps/v1",
            "kind": "Deployment",
            "metadata": {
                "name": "gefyra-operator-webhook",
                "namespace": params.namespace,
                "labels": {
                    "gefyra.dev/app": "gefyra-operator",
                    "gefyra.dev/role": "webhook",
                },
            },
            "spec": {
                "replicas": 1,
                "selector": {
                    "matchLabels": {
                        "gefyra.dev/app": "gefyra-operator",
                        "gefyra.dev/role": "webhook",
                    }
                },
                "template": {
                    "metadata": {
                        "labels": {
                            "gefyra.dev/app": "gefyra-operator",
                            "gefyra.dev/role": "webhook",
                        }
                    },
                    "spec": {
                        "serviceAccountName": "gefyra-operator",
                        "containers": [
                            {
                                "name": "gefyra",
                                "image": f"{params.registry}/operator:{params.version}",
                                "imagePullPolicy": "IfNotPresent",
                                "ports": [{"containerPort": 9443}],
                                "env": [
                                    *stowaway_env,
                                    {"name": "OP_MODE", "value": "webhook"},
                                    {
                                        "name": "GEFYRA_STOWAWAY_IMAGE",
                                        "value": f"{params.registry}/stowaway",
                                    },
                                    {
                                        "name": "GEFYRA_STOWAWAY_TAG",
                                        "value": params.version,
                                    },
                                    {
                                        "name": "GEFYRA_CARRIER_IMAGE",
                                        "value": f"{params.registry}/carrier",
                                    },
                                    {
                                        "name": "GEFYRA_CARRIER_IMAGE_TAG",
                                        "value": params.version,
                                    },
                                    {
                                        "name": "GEFYRA_STOWAWAY_STORAGE",
                                        "value": str(params.stowaway_storage),
                                    },
                                    {
                                        "name": "GEFYRA_STOWAWAY_RESTART_GRACE_PERIOD",
                                        "value": str(
                                            params.stowaway_restart_grace_period
                                        ),
                                    },
                                    {
                                        "name": "GEFYRA_STOWAWAY_MAX_CONNECTION_AGE",
                                        "value": str(
                                            params.max_client_connection_age or -1
                                        ),
                                    },
                                    {
                                        "name": "GEFYRA_DISABLE_CLIENT_SA_MANAGEMENT",
                                        "value": str(
                                            params.disable_client_sa_management
                                        ),
                                    },
                                ],
                                "livenessProbe": {
                                    "exec": {
                                        "command": [
                                            "python",
                                            "gefyra/healthcheck.py",
                                        ]
                                    },
                                    "initialDelaySeconds": 5,
                                    "periodSeconds": 5,
                                    "timeoutSeconds": 3,
                                },
                            }
                        ],
                    },
                },
            },
        },
    ]
