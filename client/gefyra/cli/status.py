import dataclasses
import json

import click

from gefyra.api import status
from gefyra.cli.utils import standard_error_handler


def _status_as_dict(_status) -> dict:
    # StatusSummary is a str-Enum, so the asdict result is JSON serializable
    result = dataclasses.asdict(_status)
    if _status.summary is not None:
        result["summary"] = _status.summary.value
    return result


@click.command("status", help="Get Gefyra's status")
@click.option(
    "--cluster",
    "cluster_only",
    help="Only check the cluster side components (operator, stowaway, ...)",
    is_flag=True,
    default=False,
)
@click.option(
    "--client",
    "client_only",
    help="Only check the local client side components (cargo, network, ...)",
    is_flag=True,
    default=False,
)
@click.option(
    "--connection-name",
    help="The Gefyra connection to check (defaults to the 'default' connection)",
    type=str,
    default="",
)
@click.option(
    "-o",
    "--output",
    help="Output format",
    type=click.Choice(["text", "json"], case_sensitive=False),
    default="text",
)
@standard_error_handler
def status_command(cluster_only, client_only, connection_name, output):
    # passing both flags is the same as passing none: check everything
    include_cluster = cluster_only or not client_only
    include_client = client_only or not cluster_only
    _status = status(
        connection_name=connection_name,
        include_cluster=include_cluster,
        include_client=include_client,
    )
    if output.lower() == "json":
        click.echo(json.dumps(_status_as_dict(_status), indent=2))
    else:
        print(_status)
