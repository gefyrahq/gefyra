"""Exercise restore-record JSON patches against the Kubernetes API, without exec."""

import json
import logging
import uuid
from unittest.mock import Mock

import pytest


@pytest.fixture
def restore_api(k3d):
    import kubernetes as k8s

    config = k8s.client.Configuration()
    k8s.config.load_kube_config(
        config_file=str(k3d.kubeconfig), client_configuration=config
    )
    with k8s.client.ApiClient(config) as client:
        api = k8s.client.CoreV1Api(client)
        namespace = "restore-test-" + uuid.uuid4().hex[:8]
        api.create_namespace(
            k8s.client.V1Namespace(metadata=k8s.client.V1ObjectMeta(name=namespace))
        )
        try:
            yield api, namespace
        finally:
            api.delete_namespace(namespace)


def create_pending_pod(api, namespace, name):
    import kubernetes as k8s

    # No scheduler handles this name. An impossible node selector would still
    # let the default scheduler update PodScheduled and race our API assertions.
    # This test needs API objects, not running containers or a WireGuard tunnel.
    return api.create_namespaced_pod(
        namespace,
        k8s.client.V1Pod(
            metadata=k8s.client.V1ObjectMeta(name=name),
            spec=k8s.client.V1PodSpec(
                scheduler_name="gefyra-restore-test",
                containers=[k8s.client.V1Container(name="app", image="nginx:stable")],
            ),
        ),
    )


async def test_direct_pod_restore_retained_until_background_pruning(
    restore_api, monkeypatch
):
    import gefyra.bridge_mount.carrier2mount as provider
    from gefyra.bridge_mount.carrier2mount.restore import (
        CARRIER2_ORIGINAL_CONFIGMAP,
        RESTORED_ANNOTATION,
        prune_restore_records,
        record_key,
        save_original_config,
    )
    from gefyra.configuration import OperatorConfiguration

    api, namespace = restore_api
    logger = logging.getLogger(__name__)
    target = create_pending_pod(api, namespace, "app")
    key = record_key(namespace, "app")
    config = OperatorConfiguration()
    config.NAMESPACE = namespace
    carrier = f"{config.CARRIER2_IMAGE}:{config.CARRIER2_IMAGE_TAG}"
    await save_original_config(
        api, namespace, target, target.spec.containers[0], carrier
    )

    target = api.patch_namespaced_pod(
        "app",
        namespace,
        [
            {"op": "test", "path": "/metadata/uid", "value": target.metadata.uid},
            {"op": "test", "path": "/spec/containers/0/name", "value": "app"},
            {
                "op": "test",
                "path": "/spec/containers/0/image",
                "value": target.spec.containers[0].image,
            },
            {"op": "replace", "path": "/spec/containers/0/image", "value": carrier},
        ],
    )
    await save_original_config(
        api, namespace, target, target.spec.containers[0], carrier
    )
    cm = api.read_namespaced_config_map(CARRIER2_ORIGINAL_CONFIGMAP, namespace)
    assert json.loads(cm.data[key])["originalConfig"]["image"] == "nginx:stable"
    prune_restore_records(api, namespace, logger)
    assert api.read_namespaced_config_map(CARRIER2_ORIGINAL_CONFIGMAP, namespace).data

    mount = provider.Carrier2BridgeMount(
        config, "mount", namespace, "pod/app", "app", None, logger
    )
    monkeypatch.setattr(provider, "core_v1_api", api)
    restored = await mount._patch_pod_with_original_config("app")
    assert restored.spec.containers[0].image == "nginx:stable"
    assert RESTORED_ANNOTATION in restored.metadata.annotations
    assert api.read_namespaced_config_map(CARRIER2_ORIGINAL_CONFIGMAP, namespace).data
    prune_restore_records(api, namespace, logger)
    assert not api.read_namespaced_config_map(
        CARRIER2_ORIGINAL_CONFIGMAP, namespace
    ).data


async def test_pruning_retries_real_resource_version_conflict(restore_api):
    from gefyra.bridge_mount.carrier2mount.restore import (
        CARRIER2_ORIGINAL_CONFIGMAP,
        prune_restore_records,
        record_key,
        save_original_config,
    )

    api, namespace = restore_api
    target = create_pending_pod(api, namespace, "app")
    key = record_key(namespace, "app")
    await save_original_config(
        api,
        namespace,
        target,
        target.spec.containers[0],
        "quay.io/gefyra/carrier2:latest",
    )
    api.patch_namespaced_config_map(
        CARRIER2_ORIGINAL_CONFIGMAP,
        namespace,
        [{"op": "add", "path": "/data/default-departed", "value": "legacy backup"}],
    )
    original = api.read_namespaced_config_map(
        CARRIER2_ORIGINAL_CONFIGMAP, namespace
    ).data[key]
    wrapped = Mock(wraps=api)
    first = True

    def concurrent_write(**kwargs):
        nonlocal first
        if first:
            first = False
            api.patch_namespaced_config_map(
                CARRIER2_ORIGINAL_CONFIGMAP,
                namespace,
                [{"op": "add", "path": f"/data/{key}", "value": original + " "}],
            )
        return api.patch_namespaced_config_map(**kwargs)

    wrapped.patch_namespaced_config_map.side_effect = concurrent_write
    prune_restore_records(wrapped, namespace, logging.getLogger(__name__))
    assert wrapped.patch_namespaced_config_map.call_count == 2
    assert api.read_namespaced_config_map(
        CARRIER2_ORIGINAL_CONFIGMAP, namespace
    ).data == {key: original + " "}
