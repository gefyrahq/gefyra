import asyncio
from copy import deepcopy
import json
import logging
from types import SimpleNamespace
from threading import Event
from unittest.mock import Mock, patch

import pytest


LOGGER = logging.getLogger(__name__)
CARRIER = "quay.io/gefyra/carrier2:latest"


def pod(name="app-0", namespace="default", uid="pod-uid", image="app:v1", **metadata):
    import kubernetes as k8s

    return k8s.client.V1Pod(
        metadata=k8s.client.V1ObjectMeta(
            name=name, namespace=namespace, uid=uid, resource_version="1", **metadata
        ),
        spec=k8s.client.V1PodSpec(
            containers=[
                k8s.client.V1Container(
                    name="app", image=image, command=["run"], args=["--serve"]
                )
            ]
        ),
    )


def record(target, **extra):
    from gefyra.bridge_mount.carrier2mount.restore import container_config

    return json.dumps(
        {
            "originalConfig": container_config(target.spec.containers[0]),
            **extra,
        }
    )


class StoreAPI:
    """In-memory API enforcing atomic JSON Patch and resource-version checks."""

    def __init__(self, data=None, pods=(), missing=False):
        import kubernetes as k8s
        from gefyra.bridge_mount.carrier2mount.restore import (
            CARRIER2_ORIGINAL_CONFIGMAP,
        )

        self.cm = (
            None
            if missing
            else k8s.client.V1ConfigMap(
                metadata=k8s.client.V1ObjectMeta(
                    name=CARRIER2_ORIGINAL_CONFIGMAP,
                    namespace="gefyra",
                    resource_version="1",
                ),
                data=deepcopy(data),
            )
        )
        self.pods = list(pods)
        self.patches = []
        self.after_read = None
        self.on_page = None
        self.on_patch = None
        self.list_calls = []

    def read_namespaced_config_map(self, *args, **kwargs):
        import kubernetes as k8s

        if self.cm is None:
            raise k8s.client.ApiException(status=404)
        result = deepcopy(self.cm)
        if self.after_read:
            callback, self.after_read = self.after_read, None
            callback(self)
        return result

    def create_namespaced_config_map(self, namespace, body, **kwargs):
        import kubernetes as k8s

        if self.cm is not None:
            raise k8s.client.ApiException(status=409)
        self.cm = deepcopy(body)
        self.cm.metadata.resource_version = "1"

    def patch_namespaced_config_map(self, name, namespace, body, **kwargs):
        import kubernetes as k8s

        self.patches.append(deepcopy(body))
        if len(body) > 10000:
            raise k8s.client.ApiException(
                status=413, reason="Too many patch operations"
            )
        if self.on_patch:
            callback, self.on_patch = self.on_patch, None
            callback(self)
        if self.cm is None:
            raise k8s.client.ApiException(status=404)
        updated = deepcopy(self.cm)
        for op in body:
            if op["op"] == "test":
                if op["value"] != self.cm.metadata.resource_version:
                    raise k8s.client.ApiException(status=422, reason="test failed")
            elif op["path"] == "/data":
                updated.data = deepcopy(op["value"])
            else:
                key = (
                    op["path"]
                    .removeprefix("/data/")
                    .replace("~1", "/")
                    .replace("~0", "~")
                )
                if op["op"] == "add":
                    updated.data[key] = op["value"]
                else:
                    del updated.data[key]
        updated.metadata.resource_version = str(
            int(self.cm.metadata.resource_version) + 1
        )
        self.cm = updated
        return deepcopy(updated)

    def list_pod_for_all_namespaces(self, limit, _continue, **kwargs):
        import kubernetes as k8s

        self.list_calls.append(_continue)
        if self.on_page:
            self.on_page(self, _continue)
        start = int(_continue or 0)
        items = self.pods[start : start + limit]
        next_page = str(start + limit) if start + limit < len(self.pods) else None
        return k8s.client.V1PodList(
            items=deepcopy(items), metadata=k8s.client.V1ListMeta(_continue=next_page)
        )


def test_prunes_incident_sized_map_and_preserves_every_live_record():
    from gefyra.bridge_mount.carrier2mount.restore import (
        prune_restore_records,
        record_key,
    )

    # 6,370 stale records and 47 live records, as in the reported incident.
    live = [pod(name=f"live-{i}", uid=f"uid-{i}") for i in range(47)]
    # Include Pending/terminating Pods and enough unrelated Pods for pagination.
    live[0].metadata.deletion_timestamp = "2026-11-30T09:00:00Z"
    pods = live + [pod(name=f"unrelated-{i}") for i in range(500)]
    preserved = {
        record_key(p.metadata.namespace, p.metadata.name): record(p) for p in live
    }
    stale = {f"default-removed-{i}": record(pod()) for i in range(6370)}
    api = StoreAPI({**preserved, **stale}, pods)

    prune_restore_records(api, "gefyra", LOGGER)

    assert api.cm.data == preserved
    assert api.list_calls == [None, "500"]
    assert len(api.patches) == 1
    # A second pass is a no-op.
    prune_restore_records(api, "gefyra", LOGGER)
    assert len(api.patches) == 1


def test_prunes_ten_thousand_stale_records_in_one_atomic_update():
    from gefyra.bridge_mount.carrier2mount.restore import prune_restore_records

    target = pod()
    preserved = {"default-app-0": record(target)}
    stale = {f"default-gone-{i}": record(target) for i in range(10000)}
    data = {**preserved, **stale}
    # This many small legacy backups fit within the ConfigMap data limit.
    assert sum(
        len(key.encode()) + len(value.encode()) for key, value in data.items()
    ) < (1024 * 1024)
    api = StoreAPI(data, [target])

    prune_restore_records(api, "gefyra", LOGGER)

    assert api.cm.data == preserved
    assert len(api.patches) == 1


def test_retains_ambiguous_legacy_keys_and_malformed_live_records():
    from gefyra.bridge_mount.carrier2mount.restore import prune_restore_records

    pods = [pod(namespace="a-b", name="c"), pod(namespace="a", name="b-c"), pod()]
    data = {"a-b-c": record(pods[0], podUid="old"), "default-app-0": "not json"}
    api = StoreAPI(data, pods)
    prune_restore_records(api, "gefyra", LOGGER)
    assert api.cm.data == data
    assert not api.patches


def test_prunes_replaced_uid_but_retains_legacy_same_name_backup():
    from gefyra.bridge_mount.carrier2mount.restore import prune_restore_records

    current = pod(uid="new-uid")
    api = StoreAPI({"default-app-0": record(current, podUid="old-uid")}, [current])
    prune_restore_records(api, "gefyra", LOGGER)
    assert api.cm.data == {}
    legacy = {"default-app-0": record(current)}
    api = StoreAPI(legacy, [current])
    prune_restore_records(api, "gefyra", LOGGER)
    assert api.cm.data == legacy


@pytest.mark.parametrize("status", [403, 410, 500])
def test_incomplete_inventory_does_not_delete_anything(status):
    import kubernetes as k8s
    from gefyra.bridge_mount.carrier2mount.restore import prune_restore_records

    api = StoreAPI(
        {"default-gone": record(pod())}, [pod(name=f"p-{i}") for i in range(501)]
    )

    def fail_second_page(api, continuation):
        if continuation:
            raise k8s.client.ApiException(status=status)

    api.on_page = fail_second_page
    with pytest.raises(k8s.client.ApiException):
        prune_restore_records(api, "gefyra", LOGGER)
    assert api.cm.data
    assert not api.patches


def test_conflict_rechecks_records_and_pods_before_removal():
    from gefyra.bridge_mount.carrier2mount.restore import prune_restore_records

    api = StoreAPI({"default-new": record(pod())})

    def concurrent_install(api):
        api.cm.data["default-new"] = record(pod(name="new"), podUid="new-uid")
        api.cm.metadata.resource_version = "2"
        api.pods = [pod(name="new", uid="new-uid")]

    api.on_patch = concurrent_install
    prune_restore_records(api, "gefyra", LOGGER)
    assert "default-new" in api.cm.data
    assert api.list_calls == [None, None]
    assert len(api.patches) == 1  # Recomputed second pass has nothing to delete.


def test_missing_configmap_is_a_noop():
    from gefyra.bridge_mount.carrier2mount.restore import prune_restore_records

    api = StoreAPI(missing=True)
    prune_restore_records(api, "gefyra", LOGGER)
    assert not api.list_calls


def test_shutdown_during_inventory_prevents_cleanup_write():
    from gefyra.bridge_mount.carrier2mount.restore import prune_restore_records

    stopped = Event()
    api = StoreAPI({"default-gone": record(pod())})
    api.on_page = lambda *_: stopped.set()
    prune_restore_records(api, "gefyra", LOGGER, stopped)
    assert api.cm.data
    assert not api.patches


async def test_retries_and_operator_restart_preserve_true_original():
    from gefyra.bridge_mount.carrier2mount.restore import (
        save_original_config,
        record_token,
    )

    target = pod()
    api = StoreAPI(missing=True)
    original = record(target)
    await save_original_config(
        api, "gefyra", target, target.spec.containers[0], CARRIER
    )
    first = api.cm.data["default-app-0"]
    target.spec.containers[0].image = CARRIER
    for _ in range(3):
        # No process-local cache is involved: a fresh invocation reads the API.
        await save_original_config(
            api, "gefyra", target, target.spec.containers[0], CARRIER
        )
    saved = json.loads(api.cm.data["default-app-0"])
    assert saved["originalConfig"] == json.loads(original)["originalConfig"]
    assert saved["podUid"] == target.metadata.uid
    assert record_token(first) != record_token(api.cm.data["default-app-0"])


async def test_retry_after_application_update_refreshes_original_backup():
    from gefyra.bridge_mount.carrier2mount.restore import (
        container_config,
        save_original_config,
    )

    target = pod(image="app:v1")
    api = StoreAPI(missing=True)
    await save_original_config(
        api, "gefyra", target, target.spec.containers[0], CARRIER
    )
    # The Carrier2 Pod patch failed, then the application's image changed on
    # the same Pod before installation retried. There is no restore marker.
    target.spec.containers[0].image = "app:v2"
    await save_original_config(
        api, "gefyra", target, target.spec.containers[0], CARRIER
    )

    saved = json.loads(api.cm.data["default-app-0"])
    assert saved["originalConfig"] == container_config(target.spec.containers[0])
    assert saved["podUid"] == target.metadata.uid


async def test_save_conflict_preserves_other_pods_records():
    from gefyra.bridge_mount.carrier2mount.restore import save_original_config

    target = pod()
    api = StoreAPI({})

    def concurrent_writer(api):
        api.cm.data["other-pod"] = "other backup"
        api.cm.metadata.resource_version = "2"

    api.on_patch = concurrent_writer
    await save_original_config(
        api, "gefyra", target, target.spec.containers[0], CARRIER
    )
    assert api.cm.data["other-pod"] == "other backup"
    assert "default-app-0" in api.cm.data


@pytest.mark.parametrize(
    "image",
    [CARRIER, "quay.io/gefyra/carrier2:2.5.1", "quay.io/gefyra/carrier2@sha256:abc"],
)
async def test_missing_or_corrupted_carrier_backup_is_not_overwritten(image):
    from gefyra.bridge_mount.carrier2mount.restore import save_original_config
    from gefyra.bridge_mount.exceptions import BridgeMountInstallException

    target = pod(image=image)
    for data in ({}, {"default-app-0": record(target)}):
        api = StoreAPI(data)
        with pytest.raises(BridgeMountInstallException):
            await save_original_config(
                api, "gefyra", target, target.spec.containers[0], CARRIER
            )
        assert api.cm.data == data
        assert not api.patches


async def test_same_name_replacement_saves_its_own_original():
    from gefyra.bridge_mount.carrier2mount.restore import save_original_config

    target = pod(uid="new-uid", image="app:v2")
    api = StoreAPI({"default-app-0": record(pod(), podUid="old-uid")})
    await save_original_config(
        api, "gefyra", target, target.spec.containers[0], CARRIER
    )
    saved = json.loads(api.cm.data["default-app-0"])
    assert saved["originalConfig"]["image"] == "app:v2"
    assert saved["podUid"] == "new-uid"


@pytest.mark.parametrize("patch_fails", [False, True])
async def test_direct_restore_pruned_only_after_successful_pod_patch(patch_fails):
    import kubernetes as k8s
    from gefyra.bridge_mount.carrier2mount import Carrier2BridgeMount
    from gefyra.bridge_mount.carrier2mount.restore import (
        prune_restore_records,
        RESTORED_ANNOTATION,
    )
    from gefyra.configuration import OperatorConfiguration

    target = pod()
    content = record(target)  # Upgrade compatibility: restoration of a legacy backup.
    target.spec.containers[0].image = CARRIER
    target.metadata.annotations = {"keep": "annotation"}
    api = StoreAPI({"default-app-0": content}, [target])
    api.read_namespaced_pod = Mock(side_effect=lambda **_: deepcopy(api.pods[0]))

    def patch_pod(**kwargs):
        if patch_fails:
            raise k8s.client.ApiException(status=409)
        api.pods[0] = deepcopy(kwargs["body"])
        return deepcopy(api.pods[0])

    api.patch_namespaced_pod = Mock(side_effect=patch_pod)
    mount = Carrier2BridgeMount(
        OperatorConfiguration(), "mount", "default", "pod/app-0", "app", None, LOGGER
    )
    with patch("gefyra.bridge_mount.carrier2mount.core_v1_api", api):
        if patch_fails:
            with pytest.raises(k8s.client.ApiException):
                await mount._patch_pod_with_original_config("app-0")
        else:
            await mount._patch_pod_with_original_config("app-0")
    assert api.cm.data  # No synchronous deletion in either path.
    prune_restore_records(api, "gefyra", LOGGER)
    assert bool(api.cm.data) is patch_fails
    if not patch_fails:
        assert api.pods[0].metadata.annotations["keep"] == "annotation"
        assert RESTORED_ANNOTATION in api.pods[0].metadata.annotations
        # Repeated uninstall/restore is harmless after asynchronous pruning.
        with patch("gefyra.bridge_mount.carrier2mount.core_v1_api", api):
            restored = await mount._patch_pod_with_original_config("app-0")
        assert restored.spec.containers[0].image == "app:v1"
        assert api.patch_namespaced_pod.call_count == 1


async def test_new_interception_invalidates_old_restore_marker():
    from gefyra.bridge_mount.carrier2mount.restore import (
        prune_restore_records,
        record_token,
        RESTORED_ANNOTATION,
        save_original_config,
    )

    target = pod()
    content = record(target, podUid=target.metadata.uid)
    target.metadata.annotations = {RESTORED_ANNOTATION: record_token(content)}
    api = StoreAPI({"default-app-0": content}, [target])
    # Before the new Carrier Pod patch, the container still matches the original.
    await save_original_config(
        api, "gefyra", target, target.spec.containers[0], CARRIER
    )
    prune_restore_records(api, "gefyra", LOGGER)
    assert api.cm.data


async def test_new_interception_after_restore_backs_up_updated_application():
    from gefyra.bridge_mount.carrier2mount.restore import (
        record_token,
        RESTORED_ANNOTATION,
        save_original_config,
    )

    target = pod()
    content = record(target, podUid=target.metadata.uid)
    target.metadata.annotations = {RESTORED_ANNOTATION: record_token(content)}
    target.spec.containers[0].image = "app:v2"
    api = StoreAPI({"default-app-0": content}, [target])
    await save_original_config(
        api, "gefyra", target, target.spec.containers[0], CARRIER
    )
    assert (
        json.loads(api.cm.data["default-app-0"])["originalConfig"]["image"] == "app:v2"
    )


async def test_namespace_or_container_collision_does_not_overwrite_backup():
    from gefyra.bridge_mount.carrier2mount.restore import save_original_config
    from gefyra.bridge_mount.exceptions import BridgeMountInstallException

    target = pod(namespace="a-b", name="c")
    content = record(target, namespace="a", podName="b-c")
    api = StoreAPI({"a-b-c": content})
    with pytest.raises(BridgeMountInstallException, match="belongs to another"):
        await save_original_config(
            api, "gefyra", target, target.spec.containers[0], CARRIER
        )
    assert api.cm.data == {"a-b-c": content}
    assert not api.patches


async def test_save_retries_configmap_creation_race_and_initializes_missing_data():
    import kubernetes as k8s
    from gefyra.bridge_mount.carrier2mount.restore import save_original_config

    target = pod()
    api = StoreAPI(missing=True)

    def another_creator(namespace, body, **kwargs):
        api.cm = k8s.client.V1ConfigMap(
            metadata=k8s.client.V1ObjectMeta(resource_version="1"), data=None
        )
        raise k8s.client.ApiException(status=409)

    api.create_namespaced_config_map = another_creator
    await save_original_config(
        api, "gefyra", target, target.spec.containers[0], CARRIER
    )
    assert "default-app-0" in api.cm.data


def test_restore_marker_does_not_delete_backup_if_container_is_still_carrier():
    from gefyra.bridge_mount.carrier2mount.restore import (
        record_token,
        RESTORED_ANNOTATION,
        prune_restore_records,
    )

    target = pod()
    content = record(target, podUid=target.metadata.uid)
    target.metadata.annotations = {RESTORED_ANNOTATION: record_token(content)}
    target.spec.containers[0].image = CARRIER
    api = StoreAPI({"default-app-0": content}, [target])
    prune_restore_records(api, "gefyra", LOGGER)
    assert api.cm.data


async def test_record_count_stays_bounded_across_rollouts_and_scaling():
    from gefyra.bridge_mount.carrier2mount.restore import (
        prune_restore_records,
        save_original_config,
    )

    api = StoreAPI({})
    # Repeated generations plus scale-out/scale-in; all live backups must survive.
    for generation, replicas in enumerate([1, 4, 2, 5, 1]):
        api.pods = [
            pod(name=f"app-{generation}-{i}", uid=f"{generation}-{i}")
            for i in range(replicas)
        ]
        for target in api.pods:
            await save_original_config(
                api, "gefyra", target, target.spec.containers[0], CARRIER
            )
            target.spec.containers[0].image = CARRIER
        prune_restore_records(api, "gefyra", LOGGER)
        assert len(api.cm.data) == replicas
        assert {json.loads(value)["podUid"] for value in api.cm.data.values()} == {
            target.metadata.uid for target in api.pods
        }


async def test_background_failure_retries_and_shutdown_cancels_task():
    from gefyra.handler import restore_records as handler

    memo = SimpleNamespace()
    asleep = asyncio.Event()
    resume = asyncio.Event()
    calls = []

    def prune_once(logger, stopped):
        calls.append(True)
        if len(calls) == 1:
            raise RuntimeError("API unavailable")

    async def sleep(interval):
        assert interval == handler.RESTORE_RECORD_RECONCILIATION
        asleep.set()
        await resume.wait()
        resume.clear()

    with (
        patch.object(handler, "_prune_once", side_effect=prune_once),
        patch.object(handler.asyncio, "sleep", sleep),
    ):
        await handler.start_restore_record_cleanup(LOGGER, memo)
        task = memo.restore_record_cleanup
        await asyncio.wait_for(asleep.wait(), 5)
        assert not task.done()
        asleep.clear()
        resume.set()
        await asyncio.wait_for(asleep.wait(), 5)
        assert len(calls) == 2
        await handler.stop_restore_record_cleanup(memo)
        assert task.cancelled()
