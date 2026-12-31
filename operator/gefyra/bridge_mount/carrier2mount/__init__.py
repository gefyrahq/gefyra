from copy import deepcopy
import datetime
from functools import partial
from typing import Callable, List, Tuple, Union
import uuid
from kopf import TemporaryError
import kopf
import kubernetes as k8s
from kubernetes.client import (
    V1Deployment,
    V1HorizontalPodAutoscaler,
    V1HorizontalPodAutoscalerList,
    V1StatefulSet,
    V1PodList,
    V1Pod,
    ApiException,
    V1Service,
    V1ObjectMeta,
    V1ServiceSpec,
    V1Probe,
    AutoscalingV2Api,
)
import asyncio  # Added asyncio import

from gefyra.bridge_mount.abstract import AbstractGefyraBridgeMountProvider
from gefyra.bridge_mount.carrier2mount.restore import (
    CARRIER2_ORIGINAL_CONFIGMAP,
    RESTORED_ANNOTATION,
    is_carrier_image,
    original_config,
    record_key,
    record_token,
    save_original_config,
)
from gefyra.configuration import OperatorConfiguration

from gefyra.bridge.carrier2.config import Carrier2Config, Carrier2Proxy, CarrierProbe
from gefyra.bridge_mount.utils import (
    _get_tls_from_provider_parameters,
    inject_tls_file,
    _tls_cert_from_k8s_secret,
    _tls_key_from_k8s_secret,
    generate_duplicate_workload_name,
    generate_duplicate_svc_name,
    generate_k8s_conform_name,
    get_all_probes,
    get_ports_for_workload,
    get_upstreams_for_svc,
    update_tls_file,
)
from gefyra.utils import async_all, async_any, wait_until_condition
from gefyra.bridge.carrier2.utils import read_carrier2_config
from gefyra.bridge.exceptions import BridgeInstallException
from gefyra.bridge_mount.exceptions import (
    BridgeMountException,
    BridgeMountInstallException,
    BridgeMountRolloutInProgress,
    BridgeMountTargetException,
)

app = k8s.client.AppsV1Api()
core_v1_api = k8s.client.CoreV1Api()
custom_object_api = k8s.client.CustomObjectsApi()
autoscaling_api = AutoscalingV2Api()


class Carrier2BridgeMount(AbstractGefyraBridgeMountProvider):
    provider_type = "carrier2mount"

    def __init__(
        self,
        configuration: OperatorConfiguration,
        name: str,
        target_namespace: str,
        target: str,
        target_container: str,
        post_event_function: Callable[[str, str, str], None],
        logger,
        **kwargs,
    ) -> None:
        self.configuration = configuration
        self.namespace = target_namespace
        self.target = target
        self.container = target_container
        self.name = name
        self.post_event = post_event_function
        self.logger = logger
        self.params = kwargs.get("parameter", {})

    def _get_duplication_labels(self, labels: dict[str, str]) -> dict[str, str]:
        duplication_labels = {}
        for key in labels:
            duplication_labels[key] = generate_k8s_conform_name(
                f"{labels[key]}", "-gefyra"
            )
        return duplication_labels

    def _clean_annotations(self, annotations: dict[str, str]) -> dict[str, str]:
        ANNOTATION_FILTER = [
            "kubectl.kubernetes.io/last-applied-configuration",
            "deployment.kubernetes.io/revision",
        ]
        return {
            key: value
            for key, value in annotations.items()
            if key not in ANNOTATION_FILTER
        }

    @property
    def _carrier_image(self):
        return f"{self.configuration.CARRIER2_IMAGE}:{self.configuration.CARRIER2_IMAGE_TAG}"

    @property
    def _gefyra_workload_name(self) -> str:
        name, _ = self._split_target_type_name(self.target)
        return f"{name}-gefyra"

    @property
    def _gefyra_workload_type(self) -> str:
        _, type_ = self._split_target_type_name(self.target)
        if type_ is V1Deployment:
            return "deployment"
        elif type_ is V1StatefulSet:
            return "statefulset"
        else:
            return "pod"

    def _read_namespaced_(self, type_) -> Callable:
        type_name = type_.__name__ if hasattr(type_, "__name__") else str(type_)
        func = {
            "V1Deployment": app.read_namespaced_deployment,
            "V1StatefulSet": app.read_namespaced_stateful_set,
            "V1Pod": core_v1_api.read_namespaced_pod,
        }.get(type_name)
        if not func:
            raise BridgeMountTargetException(
                f"Cannot select correct Kubernetes API read-op for type '{type_}'"
            )
        return func

    def _create_namespaced_(self, type_) -> Callable:
        type_name = type_.__name__ if hasattr(type_, "__name__") else str(type_)
        func = {
            "V1Deployment": app.create_namespaced_deployment,
            "V1StatefulSet": app.create_namespaced_stateful_set,
            "V1Pod": core_v1_api.create_namespaced_pod,
            "V1HorizontalPodAutoscaler": autoscaling_api.create_namespaced_horizontal_pod_autoscaler,
        }.get(type_name)
        if not func:
            raise BridgeMountInstallException(
                f"Cannot select correct Kubernetes API create-op for type '{type_}'"
            )
        return func

    def _patch_namespaced_(self, type_) -> Callable:
        type_name = type_.__name__ if hasattr(type_, "__name__") else str(type_)
        func = {
            "V1Deployment": app.patch_namespaced_deployment,
            "V1StatefulSet": app.patch_namespaced_stateful_set,
            "V1Pod": core_v1_api.patch_namespaced_pod,
            "V1HorizontalPodAutoscaler": autoscaling_api.patch_namespaced_horizontal_pod_autoscaler,
        }.get(type_name)
        if not func:
            raise BridgeMountInstallException(
                f"Cannot select correct Kubernetes API patch-op for type '{type_}'"
            )
        return func

    def _delete_namespaced_(self, type_) -> Callable:
        type_name = type_.__name__ if hasattr(type_, "__name__") else str(type_)
        func = {
            "V1Deployment": app.delete_namespaced_deployment,
            "V1StatefulSet": app.delete_namespaced_stateful_set,
            "V1Pod": core_v1_api.delete_namespaced_pod,
        }.get(type_name)
        if not func:
            raise BridgeMountInstallException(
                f"Cannot select correct Kubernetes API delete-op for type '{type_}'"
            )
        return func

    def _split_target_type_name(
        self, target
    ) -> Tuple[str, Union["V1Deployment", "V1StatefulSet", "V1Pod"]]:
        parts = target.split("/", 1)
        if len(parts) == 2:
            kind, name = parts[0].lower(), parts[1]
        else:
            raise BridgeMountTargetException(
                f"Target format is not correctly specified: {target}"
            )

        if kind in ("deployment", "deploy", "deployments"):
            type_ = V1Deployment
        elif kind in ("statefulset", "sts", "statefulsets"):
            type_ = V1StatefulSet
        elif kind in ("pod", "po", "pods"):
            type_ = V1Pod
        else:
            raise BridgeMountException(
                f"Unsupported workload kind '{kind}' in reference {target}"
            )
        return name, type_

    def _clone_workload_structure(
        self, workload: V1Deployment | V1StatefulSet | V1Pod
    ) -> V1Deployment | V1StatefulSet | V1Pod:
        new_workload = deepcopy(workload)

        # Update labels to add -gefyra suffix
        labels = self._get_duplication_labels(new_workload.metadata.labels or {})
        new_workload.metadata.labels = labels
        new_workload.metadata.resource_version = None
        new_workload.metadata.uid = None

        new_workload.metadata.name = generate_duplicate_workload_name(
            workload.metadata.name
        )

        if isinstance(workload, (V1Deployment, V1StatefulSet)):
            pod_labels = self._get_duplication_labels(
                new_workload.spec.template.metadata.labels or {}
            )
            # we use this for svc selector
            pod_labels["bridge.gefyra.dev/duplication-id"] = str(uuid.uuid4())
            new_workload.spec.template.metadata.labels = pod_labels

            match_labels = self._get_duplication_labels(
                new_workload.spec.selector.match_labels or {}
            )
            new_workload.spec.selector.match_labels = match_labels
        else:
            # we use this for svc selector
            labels["bridge.gefyra.dev/duplication-id"] = str(uuid.uuid4())
            new_workload.metadata.labels = labels

        new_workload.metadata.annotations = self._clean_annotations(
            new_workload.metadata.annotations or {}
        )
        return new_workload

    def _get_svc_for_workload(
        self, workload: V1Deployment | V1StatefulSet | V1Pod
    ) -> V1Service:
        name, _ = self._split_target_type_name(self.target)
        if isinstance(workload, (V1Deployment, V1StatefulSet)):
            selector_ = {
                "bridge.gefyra.dev/duplication-id": workload.spec.template.metadata.labels[
                    "bridge.gefyra.dev/duplication-id"
                ]
            }
        else:
            selector_ = {
                "bridge.gefyra.dev/duplication-id": workload.metadata.labels[
                    "bridge.gefyra.dev/duplication-id"
                ]
            }
        return V1Service(
            metadata=V1ObjectMeta(
                name=generate_duplicate_svc_name(
                    workload_name=name, container_name=self.container
                ),
                labels=workload.metadata.labels,
            ),
            spec=V1ServiceSpec(
                selector=selector_,
                ports=get_ports_for_workload(
                    workload=workload, container_name=self.container
                ),
            ),
        )

    async def _find_hpa_for_deployment(
        self, deployment_name, namespace="default"
    ) -> V1HorizontalPodAutoscaler | None:
        try:
            hpas: V1HorizontalPodAutoscalerList = await asyncio.to_thread(
                autoscaling_api.list_namespaced_horizontal_pod_autoscaler, namespace
            )
            hpa: V1HorizontalPodAutoscaler
            for hpa in hpas.items:
                target = hpa.spec.scale_target_ref
                if target.kind == "Deployment" and target.name == deployment_name:
                    return hpa
            return None

        except ApiException as e:
            print(
                f"Exception when calling AutoscalingV2Api->list_namespaced_horizontal_pod_autoscaler: {e}"
            )
            return None

    async def _handle_hpa_for_deployment(
        self, deployment: V1Deployment, new_deployment: V1Deployment
    ) -> None:
        hpa = await self._find_hpa_for_deployment(
            deployment.metadata.name, self.namespace
        )
        if hpa:
            self.logger.info(
                f"Found HPA '{hpa.metadata.name}' for Deployment '{deployment.metadata.name}', duplicating it for the shadow deployment."
            )
            new_hpa = deepcopy(hpa)
            new_hpa.metadata.name = generate_k8s_conform_name(
                deployment.metadata.name, "-gefyra"
            )
            new_hpa.metadata.resource_version = None
            new_hpa.metadata.uid = None
            new_hpa.spec.scale_target_ref.name = new_deployment.metadata.name
            try:
                self._create_namespaced_(V1HorizontalPodAutoscaler)(
                    self.namespace, new_hpa
                )
            except ApiException as e:
                if e.status == 409:
                    self._patch_namespaced_(V1HorizontalPodAutoscaler)(
                        name=new_hpa.metadata.name,
                        namespace=self.namespace,
                        body=new_hpa,
                    )
                else:
                    raise BridgeMountInstallException(
                        f"Exception when creating HPA for shadow deployment: {e}"
                    ) from e

    async def _keep_duplication_id(
        self, new_workload: V1Deployment | V1StatefulSet
    ) -> None:
        """
        Reuse the duplication ID of the existing shadow if its Pod template is otherwise
        unchanged. A changed template keeps the new ID, so that Pods from before the
        refresh can't be mistaken for refreshed ones.
        """
        existing = await asyncio.to_thread(
            self._read_namespaced_(new_workload.__class__),
            new_workload.metadata.name,
            self.namespace,
        )
        duplication_id = (existing.spec.template.metadata.labels or {}).get(
            "bridge.gefyra.dev/duplication-id"
        )
        if not duplication_id:
            return
        template = deepcopy(new_workload.spec.template)
        template.metadata.labels["bridge.gefyra.dev/duplication-id"] = duplication_id
        if template == existing.spec.template:
            new_workload.spec.template = template

    async def _duplicate_workload(self) -> None:
        workload = await self._get_workload(self.target, self.namespace)

        # Create a copy of the workload

        new_workload = self._clone_workload_structure(workload)
        new_svc = self._get_svc_for_workload(new_workload)
        if isinstance(workload, V1Deployment):
            await self._handle_hpa_for_deployment(workload, new_workload)

        # Create the new workload
        try:
            await asyncio.to_thread(
                self._create_namespaced_(workload.__class__),
                self.namespace,
                new_workload,
            )
            await self.post_event(
                "Cluster upstream",
                f"Created cluster upstream '{new_workload.metadata.name}' "
                f"for target workload '{workload.metadata.name}' in namespace '{self.namespace}'.",
                "Normal",
            )
        except ApiException as e:
            if e.status == 409:
                if isinstance(new_workload, (V1Deployment, V1StatefulSet)):
                    # a new ID in the Pod template would trigger a rollout
                    await self._keep_duplication_id(new_workload)
                    new_svc = self._get_svc_for_workload(new_workload)
                await asyncio.to_thread(
                    self._patch_namespaced_(workload.__class__),
                    name=new_workload.metadata.name,
                    namespace=self.namespace,
                    body=new_workload,
                )
            else:
                raise BridgeInstallException(f"Exception when creating workload: {e}")
        try:
            await asyncio.to_thread(
                core_v1_api.create_namespaced_service,
                self.namespace,
                new_svc,
            )
            await self.post_event(
                "Cluster upstream service",
                f"Created cluster upstream service '{new_svc.metadata.name}' "
                f"in namespace '{self.namespace}'.",
                "Normal",
            )
        except ApiException as e:
            if e.status == 409:
                await asyncio.to_thread(
                    core_v1_api.patch_namespaced_service,
                    name=new_svc.metadata.name,
                    namespace=self.namespace,
                    body=new_svc,
                )
            else:
                raise BridgeInstallException(f"Exception when creating service: {e}")

    async def _get_workload(
        self, target: str, namespace: str
    ) -> V1Deployment | V1StatefulSet | V1Pod:
        name, type_ = self._split_target_type_name(target)
        try:
            result = await asyncio.to_thread(
                self._read_namespaced_(type_), name, namespace
            )
        except ApiException as e:
            if e.status == 404:
                raise BridgeMountTargetException(
                    f"Workload target {target} (type '{type_.__name__}') in namespace '{namespace}' not found."
                )
            raise RuntimeError(f"Exception when calling Kubernetes API: {e}") from e
        return result

    async def prepare(self):
        try:
            # Wait before rotating the shadow's duplication ID during a rollout.
            self._check_pod_controllers(await self._original_pods)
            await self._duplicate_workload()
        except BridgeMountRolloutInProgress:
            raise
        except Exception as e:
            raise BridgeMountInstallException(e)

    @property
    async def _gefyra_pods(self) -> V1PodList:
        _, type_ = self._split_target_type_name(self.target)
        return await self.get_pods_workload(
            name=f"{self._gefyra_workload_type}/{self._gefyra_workload_name}",
            namespace=self.namespace,
        )

    @property
    async def _original_pods(self) -> V1PodList:
        return await self.get_pods_workload(
            name=self.target,
            namespace=self.namespace,
        )

    async def get_pods_workload(self, name: str, namespace: str) -> V1PodList:
        API_EXCEPTION_MSG = "Exception when calling Kubernetes API: {}"
        NOT_FOUND_MSG = f"Target {name} not found in namespace '{namespace}'."
        try:
            workload = await self._get_workload(name, namespace)
        except ApiException as e:
            if e.status == 404:
                raise BridgeMountTargetException(NOT_FOUND_MSG)
            raise RuntimeError(API_EXCEPTION_MSG.format(e)) from e

        # use workloads metadata uuid for owner references with field selector to get pods
        if isinstance(workload, (V1Deployment, V1StatefulSet)):
            v1_label_selector = dict(workload.spec.selector.match_labels)
            # Old shadow Pods must not satisfy readiness for the refreshed shadow.
            duplication_id = (workload.spec.template.metadata.labels or {}).get(
                "bridge.gefyra.dev/duplication-id"
            )
            if duplication_id:
                v1_label_selector["bridge.gefyra.dev/duplication-id"] = duplication_id
        else:
            v1_label_selector = workload.metadata.labels

        label_selector = ",".join(
            [f"{key}={value}" for key, value in v1_label_selector.items()]
        )

        if not label_selector:
            # TODO better exception typing here
            raise Exception(f"No label selector set for {self.target}.")
        pods = await asyncio.to_thread(
            core_v1_api.list_namespaced_pod,
            namespace=namespace,
            label_selector=label_selector,
        )
        return pods

    async def _default_upstream(self, rport: int) -> List[str]:
        name, _ = self._split_target_type_name(self.target)
        svc_name = generate_duplicate_svc_name(
            workload_name=name, container_name=self.container
        )
        svc = await asyncio.to_thread(
            core_v1_api.read_namespaced_service, svc_name, self.namespace
        )
        return get_upstreams_for_svc(svc=svc, rport=rport)

    async def _set_carrier_upstream(
        self, upstream_ports: list[int], probes: List[V1Probe]
    ) -> Carrier2Config:
        carrier_config = Carrier2Config()

        for upstream_port in upstream_ports:
            carrier_config.proxy.append(
                Carrier2Proxy(
                    port=upstream_port,
                    clusterUpstream=await self._default_upstream(upstream_port),
                    tls=_get_tls_from_provider_parameters(self.params, upstream_port),
                )
            )

        if probes:
            carrier_config.probes = CarrierProbe(
                httpGet=list(
                    set(
                        probe.http_get.port
                        for probe in probes
                        if probe.http_get.port not in upstream_ports
                        and (
                            not probe.http_get.scheme
                            or probe.http_get.scheme.lower() == "http"
                        )
                    )
                ),
                httpsGet=list(
                    set(
                        probe.http_get.port
                        for probe in probes
                        if probe.http_get.port not in upstream_ports
                        and (
                            probe.http_get.scheme
                            and probe.http_get.scheme.lower() == "https"
                        )
                    )
                ),
            )
        return carrier_config

    def _check_probe_compatibility(self, probe: k8s.client.V1Probe) -> bool:
        """
        Check if this type of probe is compatible with Gefyra Carrier
        :param probe: instance of k8s.client.V1Probe
        :return: bool if this is compatible
        """
        if probe is None:
            return True
        elif probe._exec:
            # exec is not supported
            return False
        elif probe.tcp_socket:
            # tcp sockets are not yet supported
            return False
        elif probe.http_get:
            return True
        else:
            return True

    def _check_pod_controllers(self, pods: V1PodList) -> None:
        if (
            len(
                set(
                    pod.metadata.owner_references[0].name
                    for pod in pods.items
                    if pod.metadata.owner_references
                )
            )
            > 1
        ):
            # there is probably an update in progress
            raise BridgeMountRolloutInProgress(
                "Cannot install Gefyra Carrier2 on pods controlled by more than one controller.",
                delay=10,
            )

    async def install(self):
        upstream_ports = []
        pods = await self._original_pods
        # Recheck in case a rollout started after shadow preparation.
        self._check_pod_controllers(pods)
        for idx, pod in enumerate(pods.items):
            if pod.status.phase == "Terminating":
                continue
            for container in pod.spec.containers:
                patch_required = True
                if container.name == self.container:
                    upstream_ports = [port.container_port for port in container.ports]
                    probes = get_all_probes(container)
                    if not all(
                        map(
                            self._check_probe_compatibility,
                            probes,
                        )
                    ):
                        self.logger.error(
                            "Not all of the probes to be handled are currently"
                            " supported by Gefyra"
                        )
                        # Returning False, pod is not possible in async, either raise or return None and handle it
                        raise BridgeInstallException("Probes not compatible")
                    if container.image == self._carrier_image:
                        # this pod/container is already running Carrier
                        patch_required = False
                        self.logger.info(
                            f"The container {self.container} in Pod {pod.metadata.name} is already"
                            " running Carrier2"
                        )
                    if patch_required:
                        await self._store_pod_original_config(container, pod)
                    container.image = self._carrier_image
                    break
            else:
                raise BridgeInstallException(
                    f"Container {self.container} not found in Pod {pod}"
                )

            if patch_required:
                await self.post_event(
                    "Patching target pod",
                    f"Now patching Pod {pod.metadata.name} ({idx + 1} of {len(pods.items)} Pod(s)); container {self.container} with Carrier2",
                    "Normal",
                )
                try:
                    await asyncio.to_thread(
                        core_v1_api.patch_namespaced_pod,
                        name=pod.metadata.name,
                        namespace=self.namespace,
                        body=pod,
                    )
                except ApiException as e:
                    self.logger.warning(
                        f"Failed to patch Pod {pod.metadata.name} with Carrier2: {e.reason} (status {e.status})"
                    )
                    raise TemporaryError(
                        f"Failed to patch Pod {pod.metadata.name} with Carrier2: {e.reason} (status {e.status})",
                        delay=10,
                    )

            # wait for the container restart to become effective
            read_func = partial(
                core_v1_api.read_namespaced_pod_status,
                pod.metadata.name,
                self.namespace,
            )
            try:
                await asyncio.to_thread(
                    wait_until_condition,
                    read_func,
                    lambda s: (
                        next(
                            filter(
                                lambda c: c.name == self.container,
                                s.status.container_statuses,
                            )
                        ).restart_count
                        > 0
                    ),
                    timeout=120,
                    backoff=0.2,
                )
            except RuntimeError:
                raise BridgeInstallException(
                    f"Timeout waiting for condition: container '{self.container}' in  Pod '{pod.metadata.name}' took too long to restart after patch."
                )

            carrier_config = await self._set_carrier_upstream(upstream_ports, probes)
            await carrier_config.add_bridge_rules_for_mount(
                self.name, self.configuration.NAMESPACE, None, None
            )
            await self.post_event(
                "Update Carrier2",
                f"Commiting Carrier2 config to Pod {pod.metadata.name} ({idx + 1} of {len(pods.items)} Pod(s))",
                "Normal",
            )

            # injected TLS files if requested
            for upstream_port in upstream_ports:
                if self.params and _tls_cert_from_k8s_secret(
                    self.params, upstream_port
                ):
                    # inject certificate from k8s secret
                    await inject_tls_file(
                        self.logger,
                        pod.metadata.name,
                        container.name,
                        self.namespace,
                        "certificate",
                        self.params,
                        upstream_port,
                    )
                if self.params and _tls_key_from_k8s_secret(self.params, upstream_port):
                    # inject key from k8s secret
                    await inject_tls_file(
                        self.logger,
                        pod.metadata.name,
                        container.name,
                        self.namespace,
                        "key",
                        self.params,
                        upstream_port,
                    )

            self.logger.debug(f"Carrier2 config: {carrier_config}")
            try:
                await carrier_config.commit(
                    self.logger,
                    pod.metadata.name,
                    self.container,
                    self.namespace,
                    debug=self.configuration.CARRIER2_DEBUG,
                )
            except RuntimeError:
                raise BridgeInstallException(
                    f"Timeout waiting for condition: could not commit GefyraBridgeMount config successfully. Please check the log of the patched Pod '{pod.metadata.name}'"
                    f" and container '{self.container}' in namespace '{self.namespace}' for more information."
                )

    @property
    async def _carrier_installed(self):
        res = True
        pods = await self._original_pods  # Await the async property
        for pod in pods.items:
            for container in pod.spec.containers:
                if container.name == self.container:
                    res = res and container.image == self._carrier_image
        return res

    def _pod_is_running(self, pod: V1Pod) -> bool:
        return pod.status.phase == "Running"

    # TODO this util exists in the client aswell and Carrier2
    # maybe refactor
    async def pod_ready_and_healthy(self, pod: V1Pod, container_name: str) -> bool:
        if not pod.status.container_statuses:
            return False
        container_idx = next(
            i
            for i, container_status in enumerate(pod.status.container_statuses)
            if container_status.name == container_name
        )
        return bool(
            self._pod_is_running(pod)
            and pod.status.container_statuses[container_idx].ready
            and pod.status.container_statuses[container_idx].started
            and pod.status.container_statuses[container_idx].state.running
            and pod.status.container_statuses[container_idx].state.running.started_at
        )

    @property
    async def _original_pods_ready(self):
        pods = await self._original_pods  # Await the async property
        return await async_all(
            await self.pod_ready_and_healthy(pod, self.container) for pod in pods.items
        )

    @property
    async def _duplicated_pods_ready(self):
        pods = await self._gefyra_pods
        return await async_any(
            await self.pod_ready_and_healthy(pod, self.container) for pod in pods.items
        )

    @property
    async def _upstream_set(self) -> bool:
        pods = await self._original_pods  # Await the async property
        if not pods.items:
            self.logger.error("Cannot determine original pods")
            return False
        for pod in pods.items:
            for container in pod.spec.containers:
                if container.name == self.container:
                    upstream_ports = [port.container_port for port in container.ports]

                    config_str_list = await asyncio.to_thread(
                        read_carrier2_config,
                        self.logger,
                        pod.metadata.name,
                        self.namespace,
                        container.name,
                    )
                    config_str = "\n".join(config_str_list)
                    pod_config = Carrier2Config.from_string(config_str)
                    if not any(p.clusterUpstream for p in pod_config.proxy):
                        return False

                    # check if injected TLS files need updates
                    upstream_ports = [port.container_port for port in container.ports]
                    updated = False
                    for upstream_port in upstream_ports:
                        if self.params and _tls_cert_from_k8s_secret(
                            self.params, upstream_port
                        ):
                            updated = await update_tls_file(
                                self.logger,
                                pod.metadata.name,
                                container.name,
                                self.namespace,
                                "certificate",
                                self.params,
                                upstream_port,
                            )
                        if self.params and _tls_key_from_k8s_secret(
                            self.params, upstream_port
                        ):
                            updated = updated or await update_tls_file(
                                self.logger,
                                pod.metadata.name,
                                container.name,
                                self.namespace,
                                "key",
                                self.params,
                                upstream_port,
                            )
                    if updated:
                        try:
                            await pod_config.commit(
                                self.logger,
                                pod.metadata.name,
                                self.container,
                                self.namespace,
                                debug=self.configuration.CARRIER2_DEBUG,
                            )
                        except RuntimeError:
                            raise BridgeInstallException(
                                f"Timeout waiting for condition: could not commit GefyraBridgeMount config successfully. Please check the log of the patched Pod '{pod.metadata.name}'"
                                f" and container '{self.container}' in namespace '{self.namespace}' for more information."
                            )
        return True

    async def restore_original_workload(
        self,
    ) -> Union["V1Deployment", "V1StatefulSet", "V1Pod"]:
        _, type_ = self._split_target_type_name(self.target)
        workload = await self._get_workload(self.target, self.namespace)
        if hasattr(workload.spec, "template") and workload.spec.template is not None:
            workload.spec.template.metadata.annotations = {
                "kubectl.kubernetes.io/restartedAt": datetime.datetime.now().isoformat()
            }
            new_workload = await asyncio.to_thread(
                self._patch_namespaced_(type_),
                name=workload.metadata.name,
                namespace=self.namespace,
                body=workload,
            )
        else:
            new_workload = await self._patch_pod_with_original_config(
                workload.metadata.name
            )
        return new_workload

    async def prepared(self):
        gefyra_pods = await self._gefyra_pods
        original_pods = await self._original_pods
        if len(gefyra_pods.items) != len(original_pods.items):
            self.logger.info(
                f"Replica count differs: original={len(original_pods.items)}, "
                f"gefyra={len(gefyra_pods.items)}. This might be caused by a HPA."
            )

        any_pods_ready = await self._duplicated_pods_ready
        if not any_pods_ready:
            self.logger.info(
                "Not all duplicated pods are ready yet for the GefyraBridgeMount."
            )
        return any_pods_ready

    async def ready(self):
        ready = (
            await self._duplicated_pods_ready
            and await self._carrier_installed
            and await self._original_pods_ready
            and await self._upstream_set
        )
        gefyra_pod_len = len((await self._gefyra_pods).items)
        original_pod_len = len((await self._original_pods).items)
        if not ready:
            self.logger.info(
                "GefyraBridgeMount is not ready yet: "
                f"duplicated pods ready: {await self._duplicated_pods_ready}, "
                f"carrier installed: {await self._carrier_installed}, "
                f"original pods ready: {await self._original_pods_ready}, "
                f"upstream set: {await self._upstream_set},"
                f"original pod count: {original_pod_len}, "
                f"Gefyra pod count: {gefyra_pod_len}"
            )
        return ready

    async def validate(self, bridge_request, hints):
        required_fields = ["target", "targetNamespace", "targetContainer"]
        for required_field in required_fields:
            if (
                required_field not in bridge_request
                or bridge_request[required_field] == ""
            ):
                raise kopf.AdmissionError(
                    f"The field '{required_field}' must not be empty"
                )

        # we cannot allow more GefyraBridgeMounts for the same workload
        # e.g. deploy/a deployment/a sts/b and others
        try:
            target = bridge_request["target"]
            self._split_target_type_name(target)  # expect RuntimeError if malformed
            target_namespace = bridge_request["targetNamespace"]

            bridge_mounts = await asyncio.to_thread(
                custom_object_api.list_namespaced_custom_object,
                group="gefyra.dev",
                version="v1",
                plural="gefyrabridgemounts",
                namespace=self.configuration.NAMESPACE,
            )
        except Exception as e:
            raise kopf.AdmissionError(f"Cannot read GefyraBridgeMounts: {e}")
        for bridge_mount in bridge_mounts.get("items"):
            if (
                bridge_mount["target"] == target
                and bridge_mount["targetNamespace"] == target_namespace
            ):
                raise kopf.AdmissionError(
                    f"A GefyraBridgeMount already exists for target '{target}' in namespace '{target_namespace}':"
                    f"'{bridge_mount['metadata']['name']}' in state '{bridge_mount['state']}'"
                )

    async def uninstall_service(self) -> None:
        gefyra_svc_name = self.gefyra_svc_name()
        try:
            await asyncio.to_thread(
                core_v1_api.delete_namespaced_service, gefyra_svc_name, self.namespace
            )
        except ApiException as e:
            if e.status == 404:
                self.logger.warning(
                    f"Service {gefyra_svc_name} not found in namespace {self.namespace}."
                )
            else:
                self.logger.error(
                    f"Exception when deleting service {gefyra_svc_name}: {e}"
                )
                raise e

    def gefyra_svc_name(self):
        name, _ = self._split_target_type_name(self.target)
        gefyra_svc_name = generate_duplicate_svc_name(name, self.container)
        return gefyra_svc_name

    async def uninstall_duplicated_workload(self) -> None:
        _, type_ = self._split_target_type_name(self.target)
        gefyra_deployment_name = self._gefyra_workload_name
        try:
            await asyncio.to_thread(
                self._delete_namespaced_(type_), gefyra_deployment_name, self.namespace
            )
            hpa = await self._find_hpa_for_deployment(
                gefyra_deployment_name, self.namespace
            )
            if hpa:
                await asyncio.to_thread(
                    autoscaling_api.delete_namespaced_horizontal_pod_autoscaler,
                    name=hpa.metadata.name,
                    namespace=self.namespace,
                )
        except ApiException as e:
            if e.status == 404:
                self.logger.warning(
                    f"Workload {type_.__name__}/{gefyra_deployment_name} not found in namespace {self.namespace}."
                )
            else:
                self.logger.error(
                    f"Exception when deleting workload {type_.__name__}/{gefyra_deployment_name}: {e}"
                )
                raise e

    async def _store_pod_original_config(
        self, container: k8s.client.V1Container, pod: V1Pod
    ) -> None:
        await save_original_config(
            core_v1_api,
            self.configuration.NAMESPACE,
            pod,
            container,
            self._carrier_image,
        )

    async def _patch_pod_with_original_config(self, pod_name: str) -> V1Pod:
        pod = await asyncio.to_thread(
            core_v1_api.read_namespaced_pod, name=pod_name, namespace=self.namespace
        )
        configmap = await asyncio.to_thread(
            core_v1_api.read_namespaced_config_map,
            name=CARRIER2_ORIGINAL_CONFIGMAP,
            namespace=self.configuration.NAMESPACE,
        )
        content = (configmap.data or {}).get(record_key(self.namespace, pod_name))

        for container in pod.spec.containers:
            if container.name == self.container:
                if (
                    content is None
                    and (pod.metadata.annotations or {}).get(RESTORED_ANNOTATION)
                    and not is_carrier_image(container.image, self._carrier_image)
                ):
                    # A retry after the background task removed a completed
                    # restore's backup must leave the restored Pod unchanged.
                    return pod
                original = original_config(
                    content, pod, self.container, self._carrier_image
                )
                for k, v in original.items():
                    setattr(container, k, v)
                break
        else:
            raise RuntimeError(
                f"Could not find container {self.container} in Pod {pod_name}: cannot"
                " patch with original state"
            )

        # Record completion in the same conditional Pod patch. Only the
        # background task deletes the backup, after observing this exact record
        # token and the original configuration on the Pod. A new installation
        # changes the token before patching the Pod, invalidating this marker.
        pod.metadata.annotations = dict(pod.metadata.annotations or {})
        pod.metadata.annotations[RESTORED_ANNOTATION] = record_token(content)

        self.logger.info(
            f"Now patching Pod {pod_name}; container {self.container} with original"
            " state"
        )
        return await asyncio.to_thread(
            core_v1_api.patch_namespaced_pod,
            name=pod_name,
            namespace=self.namespace,
            body=pod,
        )

    async def target_exists(self) -> bool:
        try:
            await asyncio.to_thread(core_v1_api.read_namespace, self.namespace)
        except ApiException as e:
            if e.status == 404:
                return False
            raise
        try:
            await self._get_workload(self.target, self.namespace)
        except BridgeMountTargetException:
            return False
        return True

    async def uninstall(self):
        await self.uninstall_duplicated_workload()
        await self.uninstall_service()
        try:
            await self.restore_original_workload()
        except Exception as e:
            self.logger.error(
                f"Could not restore original workload for {self.name} due to: {e}"
            )
