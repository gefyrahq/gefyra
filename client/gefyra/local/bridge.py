import logging
from time import sleep

from docker.models.containers import Container

from gefyra.cli import console
from gefyra.configuration import ClientConfiguration
from gefyra.exceptions import GefyraBridgeNotFound
from gefyra.local.cargo import get_cargo_ip_from_netaddress
from gefyra.types import ExactMatchHeader, GefyraLocalContainer

from .utils import handle_docker_run_container

logger = logging.getLogger(__name__)


def handle_create_gefyrabridge(config: ClientConfiguration, body, target: str):
    from kubernetes.client import ApiException

    try:
        ireq = config.K8S_CUSTOM_OBJECT_API.create_namespaced_custom_object(
            namespace=config.NAMESPACE,
            body=body,
            group="gefyra.dev",
            plural="gefyrabridges",
            version="v1",
        )
    except ApiException as e:
        if e.status == 409:
            raise RuntimeError(f"Workload {target} already bridged.")
        elif e.status == 500:
            import json

            raise RuntimeError(str(json.loads(e.body).get("message")))
        logger.error(
            f"A Kubernetes API Error occured. \nReason: {e.reason} \nBody: {e.body}"
        )
        raise e from None
    return ireq


def handle_delete_gefyrabridge(config: ClientConfiguration, name: str) -> bool:
    from kubernetes.client import ApiException

    try:
        ireq = config.K8S_CUSTOM_OBJECT_API.delete_namespaced_custom_object(
            namespace=config.NAMESPACE,
            name=name,
            group="gefyra.dev",
            plural="gefyrabridges",
            version="v1",
        )
        return ireq
    except ApiException as e:
        if e.status == 404:
            logger.debug(f"GefyraBridge {name} not found")
        else:
            logger.debug("Error removing GefyraBridge: " + str(e))
        return False


def get_all_gefyrabridges(config: ClientConfiguration) -> list:
    from kubernetes.client import ApiException

    try:
        ireq_list = config.K8S_CUSTOM_OBJECT_API.list_namespaced_custom_object(
            namespace=config.NAMESPACE,
            group="gefyra.dev",
            plural="gefyrabridges",
            version="v1",
            label_selector=f"gefyra.dev/client={config.CLIENT_ID}",
        )
        return ireq_list.get("items", [])
    except ApiException as e:
        if e.status != 404:
            logger.warning("Error getting GefyraBridges: " + str(e))
            raise e from None
        return []


def get_gefyrabridge(config: ClientConfiguration, name: str):
    from kubernetes.client import ApiException

    try:
        bridge = config.K8S_CUSTOM_OBJECT_API.get_namespaced_custom_object(
            name=name,
            namespace=config.NAMESPACE,
            group="gefyra.dev",
            plural="gefyrabridges",
            version="v1",
        )
        return bridge
    except ApiException as e:
        if e.status != 404:
            logger.warning("Error getting GefyraBridge: " + str(e))
            raise e from None
        raise GefyraBridgeNotFound(f"GefyraBridge with name '{name}' not found.")


def _is_cargo_container(config: ClientConfiguration, container: Container) -> bool:
    """
    Identify the Cargo container by its role label rather than by its name.
    Name-prefix matching misclassified user containers whose names happen to
    start like the Cargo container (see gefyrahq/gefyra#766). The exact
    configured Cargo name is kept as a fallback for Cargo containers created
    by older Gefyra versions without the role label.
    """
    from gefyra.local import CARGO_LABEL

    try:
        labels = container.attrs["Config"]["Labels"] or {}
    except (AttributeError, KeyError, TypeError):
        labels = {}
    if labels.get(CARGO_LABEL[0]) == CARGO_LABEL[1]:
        return True
    return container.name == config.CARGO_CONTAINER_NAME


def get_all_containers(config: ClientConfiguration) -> list[GefyraLocalContainer]:
    from docker.errors import NotFound

    container_information: list[GefyraLocalContainer] = []
    try:
        gefyra_net = config.DOCKER.networks.get(f"{config.NETWORK_NAME}")
    except NotFound:
        logger.debug(f"Gefyra network '{config.NETWORK_NAME}' not found")
        return container_information
    # resolve the containers attached to the network one by one, so that a
    # container being removed concurrently does not break the whole listing
    attached = (gefyra_net.attrs.get("Containers") or {}).keys()
    containers = []
    for container_id in attached:
        try:
            containers.append(config.DOCKER.containers.get(container_id))
        except NotFound:
            logger.debug(f"Container {container_id} vanished while listing")
    # filter out gefyra-cargo container as well as fields other than name and ip
    for container in containers:
        if not _is_cargo_container(config, container):
            try:
                address = container.attrs["NetworkSettings"]["Networks"][
                    config.NETWORK_NAME
                ]["IPAddress"].split("/")[0]
            except (AttributeError, KeyError, IndexError, TypeError):
                address = "unknown"
            try:
                namespace = container.attrs["HostConfig"]["DnsSearch"][0].split(".")[0]
            except (AttributeError, KeyError, IndexError, TypeError):
                namespace = "unknown"
            container_information.append(
                GefyraLocalContainer(
                    id=container.id,
                    short_id=container.short_id,
                    name=container.name,
                    address=address,
                    namespace=namespace,
                )
            )
    return container_information


def get_match_rules(
    rule_set: list[list] | None = None,
) -> list[dict[str, dict[str, str]]]:
    if rule_set is None:
        rule_set = []
    return [rule.to_dict() for rules in rule_set for rule in rules]


def get_bridge_rules(
    rules: list[ExactMatchHeader] | None = None,
) -> list[dict[str, list[dict[str, dict[str, str]]]]]:
    if rules is None:
        rules = []
    return [{"match": get_match_rules(rules)}]


def deploy_app_container(
    config: ClientConfiguration,
    image: str,
    name: str = "",
    command: str = "",
    volumes: list | None = None,
    ports: dict | None = None,
    env: dict | None = None,
    auto_remove: bool = False,
    dns_search: list[str] | None = None,
    pull: str | None = "missing",
    platform: str | None = "linux/amd64",
    cpu_quota: str | None = None,
    mem_limit: str | None = None,
    user: str | None = None,
    security_opts: list[str] | None = None,
    privileged: bool | None = None,
    extra_container_args: dict | None = None,
) -> Container:
    import docker

    if pull == "always":
        console.info(f"Pulling image {image}...")
        if ":" in image:
            repo, tag = image.split(":")
        else:
            repo, tag = image, "latest"
        config.DOCKER.images.pull(repository=repo, tag=tag, platform=platform)
        console.info(f"Pulling image {image} done.")

    if not dns_search:
        dns_search = ["default"]

    gefyra_net = config.DOCKER.networks.get(f"{config.NETWORK_NAME}")

    net_add = gefyra_net.attrs["IPAM"]["Config"][0]["Subnet"].split("/")[0]
    cargo_ip = get_cargo_ip_from_netaddress(net_add)
    all_kwargs = {
        "network": config.NETWORK_NAME,
        "name": name,
        "command": command,
        "volumes": volumes,
        "ports": ports,
        "detach": True,
        "dns": [config.STOWAWAY_IP],
        "dns_search": dns_search,
        "auto_remove": auto_remove,
        "environment": env,
        "cpu_quota": cpu_quota,
        "mem_limit": mem_limit,
        "user": user,
        "security_opt": security_opts,
        "privileged": privileged,
    }
    not_none_kwargs = {k: v for k, v in all_kwargs.items() if v is not None}

    # Merge extra container engine args (e.g. --cpu-shares, --mem-reservation).
    # Extra args override built-in defaults if there is a key conflict.
    if extra_container_args:
        _gefyra_managed_keys = {"network", "dns", "dns_search", "detach"}
        _conflicts = [
            key for key in extra_container_args if key in _gefyra_managed_keys
        ]
        if _conflicts:
            pretty = ", ".join(f"--{k.replace('_', '-')}" for k in _conflicts)
            raise ValueError(
                f"Extra arg(s) {pretty} override Gefyra-managed settings and"
                " may break container networking. Remove them from the extra"
                " arguments."
            )
        not_none_kwargs.update(extra_container_args)

    container = handle_docker_run_container(config, image, **not_none_kwargs)

    cargo = config.DOCKER.containers.get(config.CARGO_CONTAINER_NAME)

    # busy wait for the container to start
    try:
        _i = 0
        while container.status == "created" and _i < (
            config.CONTAINER_RUN_TIMEOUT * 10
        ):
            sleep(0.1)
            container = config.DOCKER.containers.get(container.id)
            _i = _i + 1
    except docker.errors.NotFound:
        raise RuntimeError(
            f"Container {container.id} is not running. Did you miss a valid startup"
            " command?"
        )

    if container.status != "running":
        raise RuntimeError(
            "Container is not running. Did you miss a valid startup command?"
        )

    exit_code, output = cargo.exec_run(
        f"bash patchContainerGateway.sh {container.name} {cargo_ip}"
    )
    if exit_code == 0:
        logger.debug(f"Gateway patch applied to '{container.name}'")

    else:
        container = config.DOCKER.containers.get(container.id)
        if container.status != "running":
            raise RuntimeError(
                f"Container {name} is not running. Check whether your command is valid"
                " for the chosen image."
            )
        raise RuntimeError(
            f"Gateway patch could not be applied to '{container.name}': {output}"
        )
    return container
