from copy import deepcopy
import json
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, DEFAULT, patch

from kubernetes.client import V1Deployment, V1Probe

import logging

from tests.utils import post_event_noop

from ..factories import (
    NginxDeploymentFactory,
    NginxPodFactory,
    V1ConfigMapFactory,
    V1HPAFactoryList,
    V1PodListFactory,
    V1ProbeFactory,
    V1ServiceFactory,
)

from gefyra.configuration import OperatorConfiguration

logger = logging.getLogger(__name__)


class TestBridgeMountSync(TestCase):
    def test_bridge_mount_label_duplication(self):
        from gefyra.bridge_mount.carrier2mount import Carrier2BridgeMount

        mount = Carrier2BridgeMount(
            name="test",
            configuration=None,
            target_namespace="default",
            target="deploy/nginx",
            target_container="nginx",
            post_event_function=post_event_noop,
            logger=None,
        )

        labels = mount._get_duplication_labels({"app": "nginx"})
        self.assertEqual(labels, {"app": "nginx-gefyra"})

    def test_bridge_mount_deployment_cloning(self):
        from gefyra.bridge_mount.carrier2mount import Carrier2BridgeMount
        from kubernetes.client import (
            V1Deployment as _V1Deployment,
            V1DeploymentSpec,
            V1ObjectMeta,
            V1LabelSelector,
            V1PodTemplateSpec,
            V1PodSpec,
            V1Container,
            V1ContainerPort,
        )

        mount = Carrier2BridgeMount(
            name="test",
            configuration=None,
            target_namespace="default",
            target="deploy/nginx",
            target_container="nginx",
            post_event_function=post_event_noop,
            logger=None,
        )

        # Build deployment from the same kubernetes module version as
        # carrier2mount to avoid isinstance mismatch after module reload
        deployment = _V1Deployment(
            metadata=V1ObjectMeta(name="nginx", labels={"app": "nginx"}),
            spec=V1DeploymentSpec(
                selector=V1LabelSelector(match_labels={"app": "nginx"}),
                template=V1PodTemplateSpec(
                    metadata=V1ObjectMeta(name="", labels={"app": "nginx"}),
                    spec=V1PodSpec(
                        containers=[
                            V1Container(
                                name="nginx",
                                image="nginx",
                                ports=[V1ContainerPort(container_port=80)],
                            )
                        ]
                    ),
                ),
            ),
        )

        new_workload = mount._clone_workload_structure(deployment)
        self.assertEqual(new_workload.metadata.name, "nginx-gefyra")
        self.assertIn(("app", "nginx-gefyra"), new_workload.metadata.labels.items())
        self.assertIn(
            ("app", "nginx-gefyra"), new_workload.spec.selector.match_labels.items()
        )
        self.assertIn(
            ("app", "nginx-gefyra"),
            new_workload.spec.template.metadata.labels.items(),
        )

    def test_cleaning_annotations(self):
        from gefyra.bridge_mount.carrier2mount import Carrier2BridgeMount

        mount = Carrier2BridgeMount(
            name="test",
            configuration=None,
            target_namespace="default",
            target="deploy/nginx",
            target_container="nginx",
            post_event_function=post_event_noop,
            logger=None,
        )

        annotations = {
            "kubectl.kubernetes.io/last-applied-configuration": "some-value",
            "deployment.kubernetes.io/revision": "some-value",
            "some-other-key": "some-value",
        }

        cleaned_annotations = mount._clean_annotations(annotations)
        self.assertEqual(cleaned_annotations, {"some-other-key": "some-value"})


class TestBridgeMountObject(IsolatedAsyncioTestCase):
    @patch.multiple(
        "gefyra.bridge_mount.carrier2mount",
        app=DEFAULT,
        core_v1_api=DEFAULT,
        custom_object_api=DEFAULT,
        autoscaling_api=DEFAULT,
    )
    async def test_carrier_patch(
        self, app, core_v1_api, custom_object_api, autoscaling_api
    ):  # Made async
        from gefyra.bridge_mount.carrier2mount import Carrier2BridgeMount

        app.read_namespaced_deployment.return_value = NginxDeploymentFactory()
        pod = NginxPodFactory()
        core_v1_api.read_namespaced_pod_status.return_value = pod
        core_v1_api.list_namespaced_pod.return_value = V1PodListFactory(items=[pod])
        core_v1_api.read_namespaced_config_map.return_value = V1ConfigMapFactory(
            data={}, metadata__resource_version="1"
        )
        custom_object_api.get_namespaced_custom_object.return_value = {
            "target": "nginx-deployment",
        }
        autoscaling_api.list_namespaced_horizontal_pod_autoscaler.return_value = (
            V1HPAFactoryList()
        )

        mount = Carrier2BridgeMount(
            name="test",
            configuration=OperatorConfiguration(),
            target_namespace="default",
            target="deploy/nginx",
            target_container="nginx",
            post_event_function=post_event_noop,
            logger=logger,
        )
        await mount.prepare()  # Await
        self.assertEqual(app.read_namespaced_deployment.call_count, 2)
        app.create_namespaced_deployment.assert_called_once()

        app.reset_mock()

        custom_object_api.list_namespaced_custom_object.return_value = {"items": []}
        # Mock carrier config return
        carrier_config = AsyncMock()
        carrier_config.add_bridge_rules_for_mount._return_value_ = True
        mount._set_carrier_upstream = carrier_config

        await mount.install()  # Await
        core_v1_api.patch_namespaced_pod.assert_called_once()
        args = core_v1_api.patch_namespaced_pod.call_args

        # A retry on an already-intercepted Pod must not save Carrier2 as the
        # original, or require a backup lost outside this installation attempt.
        # The mocked ConfigMap is still empty, reproducing that upgrade/retry case.
        reads = core_v1_api.read_namespaced_config_map.call_count
        await mount.install()
        self.assertEqual(core_v1_api.read_namespaced_config_map.call_count, reads)
        core_v1_api.patch_namespaced_pod.assert_called_once()

        cm = V1ConfigMapFactory()
        cm.data = {
            "default-nginx": json.dumps(
                {
                    "originalConfig": {
                        "version": 1,
                    }
                }
            )
        }
        core_v1_api.read_namespaced_config_map.return_value = cm

        core_v1_api.read_namespaced_pod.return_value = pod

        self.assertEqual(
            args[1]["body"].spec.containers[0].image, "quay.io/gefyra/carrier2:latest"
        )

        await mount.uninstall()  # Await
        app.patch_namespaced_deployment.assert_called_once()
        call_args = app.patch_namespaced_deployment.call_args
        body: V1Deployment = call_args[1]["body"]

        assert body.spec.template.metadata.annotations[
            "kubectl.kubernetes.io/restartedAt"
        ]

    @patch.multiple(
        "gefyra.bridge_mount.carrier2mount",
        app=DEFAULT,
        core_v1_api=DEFAULT,
        custom_object_api=DEFAULT,
        autoscaling_api=DEFAULT,
    )
    async def test_duplicate_already_exists_patches(  # Made async
        self, app, core_v1_api, custom_object_api, autoscaling_api
    ):
        from gefyra.bridge_mount.carrier2mount import Carrier2BridgeMount

        app.read_namespaced_deployment.return_value = NginxDeploymentFactory()
        autoscaling_api.list_namespaced_horizontal_pod_autoscaler.return_value = (
            V1HPAFactoryList()
        )
        pod = NginxPodFactory()
        core_v1_api.read_namespaced_pod_status.return_value = pod
        core_v1_api.list_namespaced_pod.return_value = V1PodListFactory(items=[pod])
        custom_object_api.get_namespaced_custom_object.return_value = {
            "target": "nginx-deployment",
        }
        from gefyra.bridge_mount import carrier2mount as duplicate_mod

        app.create_namespaced_deployment.side_effect = duplicate_mod.ApiException(
            status=409
        )
        app.patch_namespaced_deployment.return_value = True
        core_v1_api.create_namespaced_service.side_effect = duplicate_mod.ApiException(
            status=409
        )
        core_v1_api.patch_namespaced_service.return_value = True

        mount = Carrier2BridgeMount(
            name="test",
            configuration=OperatorConfiguration(),
            target_namespace="default",
            target="deploy/nginx",
            target_container="nginx",
            post_event_function=post_event_noop,
            logger=logger,
        )
        await mount.prepare()  # Await
        app.patch_namespaced_deployment.assert_called_once()
        core_v1_api.patch_namespaced_service.assert_called_once()

    async def _duplicate_with_existing_shadow(self, target="deploy/nginx", mutate=None):
        """
        Create a shadow, then duplicate again while it exists. `mutate` changes the
        shadow in between. Returns the IDs of the shadow, its patch and the Service.
        """
        from gefyra.bridge_mount import carrier2mount

        label = "bridge.gefyra.dev/duplication-id"
        kind = "stateful_set" if target.startswith("sts/") else "deployment"
        mount = carrier2mount.Carrier2BridgeMount(
            name="test",
            configuration=OperatorConfiguration(),
            target_namespace="default",
            target=target,
            target_container="nginx",
            post_event_function=post_event_noop,
            logger=logger,
        )
        spec = NginxDeploymentFactory().spec
        # isinstance checks need the kubernetes module used by carrier2mount
        model = getattr(
            carrier2mount, "V1Deployment" if kind == "deployment" else "V1StatefulSet"
        )
        original = model(
            metadata=carrier2mount.V1ObjectMeta(name="nginx", labels={"app": "nginx"}),
            spec=spec,
        )
        workloads = {"nginx": original}
        with patch.multiple(
            carrier2mount, app=DEFAULT, core_v1_api=DEFAULT, autoscaling_api=DEFAULT
        ) as api:
            app, core = api["app"], api["core_v1_api"]
            getattr(app, f"read_namespaced_{kind}").side_effect = (
                lambda name, namespace: workloads[name]
            )
            create = getattr(app, f"create_namespaced_{kind}")

            await mount._duplicate_workload()
            shadow = deepcopy(create.call_args.args[1])
            workloads["nginx-gefyra"] = shadow
            created_id = shadow.spec.template.metadata.labels[label]
            self.assertTrue(created_id)
            self.assertEqual(
                core.create_namespaced_service.call_args.args[1].spec.selector,
                {label: created_id},
            )

            if mutate:
                mutate(shadow.spec.template)
            conflict = carrier2mount.ApiException(status=409)
            create.side_effect = conflict
            core.create_namespaced_service.side_effect = conflict
            await mount._duplicate_workload()

            body = getattr(app, f"patch_namespaced_{kind}").call_args.kwargs["body"]
            svc = core.patch_namespaced_service.call_args.kwargs["body"]
        return (
            created_id,
            body.spec.template.metadata.labels[label],
            svc.spec.selector[label],
        )

    async def test_duplicate_unchanged_keeps_duplication_id(self):
        for target in ("deploy/nginx", "sts/nginx"):
            with self.subTest(target=target):
                ids = await self._duplicate_with_existing_shadow(target)
                self.assertEqual(len(set(ids)), 1)

    async def test_duplicate_changed_template_gets_new_duplication_id(self):
        def other_image(template):
            template.spec.containers[0].image = "nginx:old"

        def no_id(template):
            del template.metadata.labels["bridge.gefyra.dev/duplication-id"]

        def no_labels(template):
            template.metadata.labels = None

        for mutate in (other_image, no_id, no_labels):
            with self.subTest(mutate=mutate.__name__):
                old, new, selector = await self._duplicate_with_existing_shadow(
                    mutate=mutate
                )
                self.assertNotEqual(old, new)
                self.assertEqual(new, selector)

    @patch.multiple(
        "gefyra.bridge_mount.carrier2mount",
        core_v1_api=DEFAULT,
    )
    async def test_carrier_upstream(self, core_v1_api):  # Made async
        from gefyra.bridge_mount.carrier2mount import Carrier2BridgeMount

        mount = Carrier2BridgeMount(
            name="test",
            configuration=OperatorConfiguration(),
            target_namespace="default",
            target="deploy/nginx",
            target_container="nginx",
            post_event_function=post_event_noop,
            logger=logger,
        )
        svc = V1ServiceFactory()
        core_v1_api.read_namespaced_service.return_value = svc
        port = svc.spec.ports[0].port
        # config creation works
        probe: V1Probe = V1ProbeFactory()
        carrier_config = await mount._set_carrier_upstream(  # Await
            upstream_ports=[port], probes=[probe]
        )

        assert carrier_config.proxy[0].clusterUpstream == [
            f"nginx-service.default.svc.cluster.local:{port}"
        ]
        assert carrier_config.proxy[0].port == port
        assert carrier_config.probes.httpGet[0] == probe.http_get.port

    @patch.multiple(
        "gefyra.bridge_mount.carrier2mount",
        app=DEFAULT,
        core_v1_api=DEFAULT,
        read_carrier2_config=DEFAULT,
    )
    async def test_upstream_set_property(
        self, app, core_v1_api, read_carrier2_config
    ):  # Made async
        from gefyra.bridge_mount.carrier2mount import Carrier2BridgeMount

        mount = Carrier2BridgeMount(
            name="test",
            configuration=OperatorConfiguration(),
            target_namespace="default",
            target="deploy/nginx",
            target_container="nginx",
            post_event_function=post_event_noop,
            logger=logger,
        )

        # Mock _original_pods with two test pods
        pod1 = NginxPodFactory()
        pod1.metadata.name = "nginx-pod-1"
        pod2 = NginxPodFactory()
        pod2.metadata.name = "nginx-pod-2"

        app.read_namespaced_deployment.return_value = NginxDeploymentFactory()
        core_v1_api.list_namespaced_pod.return_value = V1PodListFactory(
            items=[pod1, pod2]
        )

        core_v1_api.read_namespaced_service.return_value = V1ServiceFactory()

        # Test case 1: no clusterUpstream set
        read_carrier2_config.return_value = [
            "version: 1",
            "threads: 4",
            "pid_file: /tmp/carrier2.pid",
            "error_log: /tmp/carrier.error.log",
            "upgrade_sock: /tmp/carrier2.sock",
            "upstream_keepalive_pool_size: 100",
            "port: 5002",
        ]

        # Await the property
        assert not await mount._upstream_set

        # Test case 2: all clusterUpstream set correctly
        read_carrier2_config.return_value = [
            "version: 1",
            "threads: 4",
            "pid_file: /tmp/carrier2.pid",
            "error_log: /tmp/carrier.error.log",
            "upgrade_sock: /tmp/carrier2.sock",
            "upstream_keepalive_pool_size: 100",
            "port: 5002",
            "proxy:",
            "  - clusterUpstream:",
            "    - 'nginx-service.default.svc.cluster.local:80'",
        ]

        assert await mount._upstream_set  # Await

    async def test_pod_ready_and_healthy(self):  # Made async
        from gefyra.bridge_mount.carrier2mount import Carrier2BridgeMount
        from kubernetes.client import V1ContainerState, V1ContainerStateRunning
        import datetime

        mount = Carrier2BridgeMount(
            name="test",
            configuration=OperatorConfiguration(),
            target_namespace="default",
            target="deploy/nginx",
            target_container="nginx",
            post_event_function=post_event_noop,
            logger=logger,
        )

        # Test case 1: Pod with no container statuses
        pod_no_status = NginxPodFactory()
        pod_no_status.status.container_statuses = None
        assert not await mount.pod_ready_and_healthy(pod_no_status, "nginx")  # Await

        # Test case 2: Pod not running
        pod_not_running = NginxPodFactory()
        pod_not_running.status.phase = "Pending"
        assert not await mount.pod_ready_and_healthy(pod_not_running, "nginx")  # Await

        # Test case 3: Container not ready
        pod_not_ready = NginxPodFactory()
        pod_not_ready.status.container_statuses[0].ready = False
        assert not await mount.pod_ready_and_healthy(pod_not_ready, "nginx")  # Await

        # Test case 4: Container not started
        pod_not_started = NginxPodFactory()
        pod_not_started.status.container_statuses[0].started = False
        assert not await mount.pod_ready_and_healthy(pod_not_started, "nginx")  # Await

        # Test case 5: Container state not running
        pod_state_not_running = NginxPodFactory()
        pod_state_not_running.status.container_statuses[0].state = V1ContainerState(
            running=True
        )
        assert not await mount.pod_ready_and_healthy(
            pod_state_not_running, "nginx"
        )  # Await

        # Test case 6: Container running but no started_at time
        pod_no_started_at = NginxPodFactory()
        running_state = V1ContainerStateRunning(started_at=None)
        pod_no_started_at.status.container_statuses[0].state = V1ContainerState(
            running=running_state
        )
        assert not await mount.pod_ready_and_healthy(
            pod_no_started_at, "nginx"
        )  # Await

        # Test case 7: Healthy pod - all conditions met
        healthy_pod = NginxPodFactory()
        healthy_pod.status.phase = "Running"
        healthy_pod.status.container_statuses[0].ready = True
        healthy_pod.status.container_statuses[0].started = True
        running_state = V1ContainerStateRunning(started_at=datetime.datetime.now())
        healthy_pod.status.container_statuses[0].state = V1ContainerState(
            running=running_state
        )
        assert await mount.pod_ready_and_healthy(healthy_pod, "nginx")  # Await
