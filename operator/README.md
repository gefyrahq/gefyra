# Gefyra Operator

The **Gefyra Operator** runs inside your Kubernetes cluster to manage all cluster-side development infrastructure, including the Stowaway gateway and Carrier2 sidecars.

The operator is deployed into a dedicated namespace (`gefyra`) by the Gefyra CLI (`gefyra up` or `gefyra install`).

---

## Core Architecture & Responsibilities

The Operator is built with Python's [Kopf framework](https://kopf.readthedocs.io/en/stable/) and [python-statemachine](https://python-statemachine.readthedocs.io/), orchestrating cluster state through three decoupled Custom Resource Definitions (CRDs):

1. **`GefyraClient` (`gefyraclients.gefyra.dev`):**
   - Tracks individual developer connections and WireGuard IP assignments.
   - Manages developer ServiceAccounts and credential distribution.

2. **`GefyraBridgeMount` (`gefyrabridgemounts.gefyra.dev`):**
   - Intercepts target pods, deployments, or statefulsets using **Carrier2** (powered by Cloudflare Pingora).
   - Manages shadow pod duplicates, rollout synchronization, and port-specific TLS terminations.

3. **`GefyraBridge` (`gefyrabridges.gefyra.dev`):**
   - Connects an active `GefyraBridgeMount` to a specific `GefyraClient`.
   - Injects traffic matching rules (path prefix/exact, headers) and forwards matching traffic to the client's local container.

---

## Tasks

- Deploys and manages the **Stowaway** WireGuard gateway deployment and `NodePort` or `LoadBalancer` service.
- Provisions and rotates WireGuard connection secrets and client configurations.
- Injects and configures **Carrier2** proxy sidecars in target workloads without terminating underlying deployments.
- Synchronizes with Kubernetes workload rollouts and manages shadow pod retries.
- Performs automated, self-healing rollbacks and cleans up cluster footprints upon `gefyra down`.

<p align="center">
  <img src="../docs/static/img/gefyra-operator.png" alt="Gefyra Operator Architecture" width="550"/>
</p>

---

## Testing

Run unit tests via Poetry:

```sh
poetry run pytest tests/unit
```

Run integration/end-to-end tests:

```sh
poetry run pytest tests/e2e
```
