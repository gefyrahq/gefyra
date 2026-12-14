"""Periodic Carrier2 maintenance, independent of bridge and tunnel health."""

import asyncio
from contextlib import suppress
from threading import Event

import kopf
import kubernetes as k8s

from gefyra.bridge_mount.carrier2mount.restore import prune_restore_records
from gefyra.configuration import configuration


RESTORE_RECORD_RECONCILIATION = 300


def _prune_once(logger, stopped):
    # Own the API client in the worker thread, without sharing exec transports.
    with k8s.client.ApiClient() as client:
        prune_restore_records(
            k8s.client.CoreV1Api(client), configuration.NAMESPACE, logger, stopped
        )


async def reconcile_restore_records(logger):
    stopped = Event()
    try:
        while True:
            try:
                await asyncio.to_thread(_prune_once, logger, stopped)
            except Exception:
                logger.exception("Could not prune Carrier2 restore records; will retry")
            await asyncio.sleep(RESTORE_RECORD_RECONCILIATION)
    finally:
        # Cancelling to_thread cannot interrupt an in-flight HTTP request. Let
        # that request finish, but prevent the worker from starting another one.
        stopped.set()


@kopf.on.startup()
async def start_restore_record_cleanup(logger, memo, **_):
    memo.restore_record_cleanup = asyncio.create_task(reconcile_restore_records(logger))


@kopf.on.cleanup()
async def stop_restore_record_cleanup(memo, **_):
    task = getattr(memo, "restore_record_cleanup", None)
    if task is not None:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
