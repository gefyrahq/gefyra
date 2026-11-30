"""Carrier2 restore records shared by installation and background maintenance."""

import asyncio
import hashlib
import json
import uuid

import kubernetes as k8s
from kopf import TemporaryError

from gefyra.bridge_mount.exceptions import BridgeMountInstallException


CARRIER2_ORIGINAL_CONFIGMAP = "gefyra-carrier2-restore-configmap"
RESTORED_ANNOTATION = "gefyra.dev/carrier2-restored"
MAX_UPDATE_ATTEMPTS = 3
API_TIMEOUT = 30


def record_key(namespace: str, pod_name: str) -> str:
    # Retain the existing key format for installations upgrading from 2.5.1.
    return f"{namespace}-{pod_name}"


def record_token(content: str) -> str:
    return hashlib.sha256(content.encode()).hexdigest()


def container_config(container) -> dict:
    return {
        "image": container.image,
        "command": container.command,
        "args": container.args,
    }


def is_carrier_image(image: str, carrier_image: str) -> bool:
    def repository(value):
        # Only the last path component can contain an image tag (registries
        # may have a port). Recognize older Carrier2 tags and digests too.
        path, _, name = value.partition("@")[0].rpartition("/")
        return path, name.partition(":")[0]

    return repository(image) == repository(carrier_image)


def original_config(content: str, pod, container_name: str, carrier_image: str):
    """Read legacy records too, but never restore another Pod's configuration."""
    try:
        record = json.loads(content)
        original = record["originalConfig"]
        valid = (
            isinstance(original, dict)
            and isinstance(original.get("image"), str)
            and bool(original["image"])
            and "command" in original
            and "args" in original
            and not is_carrier_image(original["image"], carrier_image)
            and record.get("podUid", pod.metadata.uid) == pod.metadata.uid
            and record.get("namespace", pod.metadata.namespace)
            == pod.metadata.namespace
            and record.get("podName", pod.metadata.name) == pod.metadata.name
            and record.get("container", container_name) == container_name
        )
    except (TypeError, ValueError, KeyError, AttributeError):
        valid = False
    if not valid:
        raise BridgeMountInstallException(
            f"No valid original configuration for Pod {pod.metadata.namespace}/"
            f"{pod.metadata.name}, container {container_name}; preserving the restore record"
        )
    return original


async def save_original_config(api, operator_namespace, pod, container, carrier_image):
    """Save before patching the Pod, preserving the original across retries.

    A fresh revision invalidates any completion marker from an earlier restore.
    Conditional writes prevent a concurrent writer or pruner from being lost.
    No garbage collection runs in this operational path.
    """
    key = record_key(pod.metadata.namespace, pod.metadata.name)
    for _ in range(MAX_UPDATE_ATTEMPTS):
        try:
            configmap = await asyncio.to_thread(
                api.read_namespaced_config_map,
                CARRIER2_ORIGINAL_CONFIGMAP,
                operator_namespace,
                _request_timeout=API_TIMEOUT,
            )
        except k8s.client.ApiException as exc:
            if exc.status != 404:
                raise
            configmap = None

        content = (configmap.data or {}).get(key) if configmap else None
        already_carrier = is_carrier_image(container.image, carrier_image)
        original = container_config(container)
        if content is not None:
            try:
                identity = json.loads(content)
            except (TypeError, ValueError):
                identity = {}
            if isinstance(identity, dict) and any(
                field in identity and identity[field] != expected
                for field, expected in (
                    ("namespace", pod.metadata.namespace),
                    ("podName", pod.metadata.name),
                    ("container", container.name),
                )
            ):
                raise BridgeMountInstallException(
                    f"Restore-record key {key} belongs to another Pod or container; "
                    "preserving its backup"
                )
            try:
                saved = original_config(content, pod, container.name, carrier_image)
            except BridgeMountInstallException:
                if already_carrier:
                    raise
                # A replacement Pod (e.g. a StatefulSet with the same name)
                # supplies its own original config before being intercepted.
            else:
                original = saved
                # Legacy records have no UID. Also start a fresh backup after
                # a completed restore (the application may have changed since).
                if not already_carrier and (
                    "podUid" not in identity
                    or (pod.metadata.annotations or {}).get(RESTORED_ANNOTATION)
                    == record_token(content)
                ):
                    original = container_config(container)
        elif already_carrier:
            raise BridgeMountInstallException(
                f"Missing original configuration for Carrier2 Pod "
                f"{pod.metadata.namespace}/{pod.metadata.name}"
            )

        value = json.dumps(
            {
                "podUid": pod.metadata.uid,
                "namespace": pod.metadata.namespace,
                "podName": pod.metadata.name,
                "container": container.name,
                "revision": str(uuid.uuid4()),
                "originalConfig": original,
            }
        )
        try:
            if configmap is None:
                await asyncio.to_thread(
                    api.create_namespaced_config_map,
                    namespace=operator_namespace,
                    body=k8s.client.V1ConfigMap(
                        metadata=k8s.client.V1ObjectMeta(
                            name=CARRIER2_ORIGINAL_CONFIGMAP
                        ),
                        data={key: value},
                    ),
                    _request_timeout=API_TIMEOUT,
                )
            else:
                body = [
                    {
                        "op": "test",
                        "path": "/metadata/resourceVersion",
                        "value": configmap.metadata.resource_version,
                    }
                ]
                if configmap.data is None:
                    body.append({"op": "add", "path": "/data", "value": {key: value}})
                else:
                    body.append({"op": "add", "path": f"/data/{key}", "value": value})
                await asyncio.to_thread(
                    api.patch_namespaced_config_map,
                    name=CARRIER2_ORIGINAL_CONFIGMAP,
                    namespace=operator_namespace,
                    body=body,
                    _request_timeout=API_TIMEOUT,
                )
            return
        except k8s.client.ApiException as exc:
            if exc.status not in (404, 409, 422):
                raise
    raise TemporaryError("Concurrent Carrier2 restore-record update; retrying", delay=5)


def obsolete_record(key, content, pods_by_key):
    matches = pods_by_key.get(key, [])
    if not matches:
        return True
    # Namespace and Pod names can both contain hyphens. Never split the legacy
    # key or discard an ambiguous match to a currently existing Pod.
    if len(matches) != 1:
        return False
    pod = matches[0]
    try:
        record = json.loads(content)
        if not isinstance(record, dict):
            return False
        if record.get("podUid") and record["podUid"] != pod.metadata.uid:
            return True
        if (pod.metadata.annotations or {}).get(RESTORED_ANNOTATION) != record_token(
            content
        ):
            return False
        original = record["originalConfig"]
        # A completion marker alone is insufficient if the Pod was subsequently
        # changed. Failed or in-progress restores retain their backup.
        return any(
            (not record.get("container") or record["container"] == container.name)
            and container_config(container) == original
            for container in pod.spec.containers
        )
    except (TypeError, ValueError, KeyError):
        return False


def prune_restore_records(api, operator_namespace, logger, stopped=None):
    """One maintenance pass. Inventory failure performs no writes."""

    def stopping():
        return stopped is not None and stopped.is_set()

    for _ in range(MAX_UPDATE_ATTEMPTS):
        if stopping():
            return
        try:
            # Read records BEFORE the inventory: any new backup written while
            # listing Pods invalidates our conditional patch.
            configmap = api.read_namespaced_config_map(
                CARRIER2_ORIGINAL_CONFIGMAP,
                operator_namespace,
                _request_timeout=API_TIMEOUT,
            )
        except k8s.client.ApiException as exc:
            if exc.status == 404:
                return
            raise
        if not configmap.data:
            return

        pods_by_key = {}
        continuation = None
        while True:
            if stopping():
                return
            page = api.list_pod_for_all_namespaces(
                limit=500, _continue=continuation, _request_timeout=API_TIMEOUT
            )
            for pod in page.items:
                key = record_key(pod.metadata.namespace, pod.metadata.name)
                if key in configmap.data:
                    pods_by_key.setdefault(key, []).append(pod)
            continuation = page.metadata._continue
            if not continuation:
                break

        obsolete = [
            key
            for key, content in configmap.data.items()
            if obsolete_record(key, content, pods_by_key)
        ]
        if not obsolete or stopping():
            return
        body = [
            {
                "op": "test",
                "path": "/metadata/resourceVersion",
                "value": configmap.metadata.resource_version,
            }
        ]
        body.extend(
            {
                "op": "remove",
                "path": "/data/" + key.replace("~", "~0").replace("/", "~1"),
            }
            for key in obsolete
        )
        try:
            # Remove all obsolete entries in one atomic patch. In particular,
            # the first write must shrink an already oversized object enough.
            api.patch_namespaced_config_map(
                name=CARRIER2_ORIGINAL_CONFIGMAP,
                namespace=operator_namespace,
                body=body,
                _request_timeout=API_TIMEOUT,
            )
        except k8s.client.ApiException as exc:
            if exc.status in (404, 409, 422):
                continue
            raise
        logger.info(
            "Pruned %s Carrier2 restore records; retained %s",
            len(obsolete),
            len(configmap.data) - len(obsolete),
        )
        return
    logger.warning(
        "Carrier2 restore records kept changing; deferring cleanup to the next pass"
    )
