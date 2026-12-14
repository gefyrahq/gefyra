# Gefyra Operator

The Gefyra _Operator_ (name of the component) is installed in any Kubernetes development cluster to set up 
all required Gefyra cluster-side components. The operator runs as a Kubernetes deployment by its own.

## Tasks
Operator is responsible for the following tasks within the cluster:
- install the Kubernetes service of type `nodeport` (protocol `UDP`) for the local environment to connect to the cluster
- install Gefyra's [Stowaway](../stowaway) (Kubernetes deployment) in the matching version
- extract connection details and secrets from Stowaway
- process container intercept requests (a Kubernetes custom resource definition) using Carrier
  - watch intercept requests (InterceptRequest)
  - create a Kubernetes service for each intercept that translates to the local app container 
  - create a reverse proxy route in Stowaway 
  - edit the target Pod, install Carrier with matching configuration reading the Pod definition
  - reset everything once the intercept request was deleted
- monitor all tasks and communicate errors and warnings
- heartbeat Cargo
- reset the cluster to original state if requested or upon connection disruption; removes everything and itself  

<p align="center">
  <img src="../docs/static/img/gefyra-operator.png" alt="Operator runs the cluster-side components"/>
</p>

## Basics
The Operator is written with the [Kopf framework](https://kopf.readthedocs.io/en/stable/). This framework utilizes
Python's _asyncio_ features.  
It will be _applied_ to the Kubernetes development cluster as a deployment by Gefyra's local client in a dedicated K8s 
namespace. Once running as container within the cluster, Operator will organize the cluster-side infrastructure using 
the Kubernetes API and wait for the Gefyra client to request intercepts. For that, Operator creates a custom resource 
definition (CRD): the _InterceptRequest_. Objects of that type are created by Gefyra to request container traffic 
interception.

## Boot up (init phase)
During the startup, Operator runs the following:
1) install the Stowaway as Kubernetes deployment (running _Wireguard_)
2) create and attach Stowaway's proxy routes configmap
3) install the `NodePort` Kubernetes service, reads the requested node port from its own environment (set by Gefyra 
   client)
4) create a service for Carriers to connect   
6) wait for Stowaway to become ready
7) extract ad-hoc generated connection details (secrets, IP range, etc.) from Stowaway and create a well-known secret 
   (for Gefyra to process)
8) register _InterceptionRequest_ custom resource definition, clusterroles and bindings
   
The following problems must be handled during the startup phase:
- another Gefyra (already, not yet terminated) running in that namespace
- the requested node port is busy already
- insufficient privileges granted for Stowaway, Stowaway not able to start successfully
- timeouts pulling container images (Operator, Stowaway)
- K8s service already present
- \[to be continued]

## Standby (standby phase)
Once the init phase is successfully complete, Operator enters the standby phase and reconciles the _InterceptionRequest_
custom resource definition.

## Creation of an interception route (interception phase)
Gefyra creates a InterceptionRequest object. Upon creation, Operator reads in the object's details. That is:
- namespace of Pod
- source Pod
- source container in Pod
- target IP address and port of the local container (the intercepted traffic's destination)

Gefyra pulls the environment of the target container in order to provide a copy to the local container instance. #Todo check permissions for different namespaces

Operator performs the following steps:
1) select a free reverse proxy route in Stowaway
2) add the route to Stowaway's proxy routes configmap
   - resolve target Pod's ip address
   - read the local container ip address and port
   - add proxy route to Stowaway: (source Pod's ip) -- proxy_pass --> (target ip and port)
3) create a service for Carrier in the target namespace (#todo check if required)
4) store target's container image and tag on the InterceptionRequest to restore it afterwards 
4) rewrite target Pod's container to use Carrier instead
5) configure Carrier to listen on the originally defined serving port (in order to forward traffic from that port)
6) set the InterceptionRequest object to `active` 

Once the route has been established, Operator gets back to the standby phase. 

## Carrier2 restore-record maintenance

The operator runs a dedicated background task at startup and every five minutes
to prune `gefyra-carrier2-restore-configmap`. Installation, restoration and
uninstallation do not run pruning. Maintenance does not depend on Stowaway
readiness or bridge-mount state and does not restart workloads.

The task lists all Pods, including every page and terminating Pods, before
removing records for departed Pods. New records include the Pod UID, so a
replacement using the same name does not retain its predecessor's backup.
Legacy records remain readable; their namespace/Pod keys are matched against
the complete inventory without splitting hyphenated names. Ambiguous matches
and backups for existing Pods are retained conservatively.

For direct Pod restoration, the successful Pod update records a completion token
in `gefyra.dev/carrier2-restored`. The task removes that backup only when both
the token and original container configuration match. A subsequent interception
changes the record token before patching the Pod. Deployment and StatefulSet
restoration replaces Pods; their old records are removed after those Pods vanish.
Retries preserve the original configuration instead of overwriting it with
Carrier2's image.

Cleanup uses a ConfigMap resource-version precondition. Concurrent changes cause
a fresh inventory and retry; inventory/API failures preserve records and are
retried on a later pass. Existing oversized ConfigMaps use the same cleanup path:
all verified obsolete entries are removed in one atomic patch. Take a private
backup before upgrading an affected installation, for example:

```sh
kubectl -n gefyra get configmap gefyra-carrier2-restore-configmap -o json > carrier2-restore-backup.json
```

Check operator logs for `Pruned ... Carrier2 restore records`, verify that
`etcdserver: request is too large` errors stop, and verify affected mounts recover.
The task never evicts backups for intercepted Pods to meet a size limit. Clusters
with enough simultaneous interceptions to exhaust the ConfigMap limit still need
a sharded storage design. Older backups that were already overwritten with a
Carrier2 configuration cannot be reconstructed by this change.

## Stowaway restart grace period

`GEFYRA_STOWAWAY_RESTART_GRACE_PERIOD` controls the Kubernetes pod deletion
grace period used when the operator restarts Stowaway after peer changes. It is
a non-negative integer in seconds and defaults to `1`. This replaces the previous
hard-coded value of `0`.

A positive value uses coordinated pod deletion: the old pod remains in the API
while kubelet terminates it and cleans up its resources before replacement.
This value does not limit the total time allowed for resource cleanup. Setting
`0` restores immediate API deletion, allowing the replacement pod to start while
the old pod's network and volume resources are still being cleaned up.

Set the value when generating the installation manifests:

```sh
gefyra install --stowaway-restart-grace-period 1
```

Alternatively, set `GEFYRA_STOWAWAY_RESTART_GRACE_PERIOD` in the operator
Deployment's environment. This setting applies to the shared Stowaway instance
for all clients in the installation. The operator waits for a ready replacement
pod with a different UID, up to `CONNECTION_PROVIDER_STARTUP_TIMEOUT`.
If this limit is reached, it logs an error and returns without raising an exception.

## Testing

Run unit tests via:

```sh
poetry run pytest tests/unit
```
