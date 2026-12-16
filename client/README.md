<p align="center">
  <img src="https://raw.githubusercontent.com/gefyrahq/gefyra/main/docs/static/img/logo.png" alt="Gefyra Logo" width="300"/>
</p>

# Gefyra Client

The **Gefyra Client** is a Python library and CLI (`gefyra`) providing the local developer workstation components of Gefyra's Kubernetes development environment.

It manages local WireGuard network interfaces (`Cargo` sidecar), Docker and Podman container integrations, and communication with the in-cluster Gefyra Operator.

For full documentation, visit: **[https://gefyra.dev](https://gefyra.dev)**

---

## Key CLI Commands

- `up`: Connect local workstation to the Kubernetes cluster and initialize the WireGuard link
- `down`: Disconnect Gefyra and clean up local sidecars and cluster components
- `run`: Run a local development container connected directly to the Kubernetes network fabric
- `mount`: Manage in-cluster workload mounts (`create`, `delete`, `list`, `inspect`) using the Carrier2 proxy
- `bridge`: Manage traffic redirection rules (`create`, `delete`, `list`, `inspect`) between cluster mounts and local containers
- `clients`: Manage `GefyraClient` objects and connection configs for team environments
- `connections`: Connect and disconnect from clusters using generated client configurations
- `list`: List running development containers and their network endpoints
- `status`: Show the operational status of local sidecars and cluster operator components
- `version`: Display the client and cluster operator versions

---

## Development Workflow

### 1. Connect
```bash
gefyra up
```

### 2. Run Local Development Container
```bash
gefyra run -i python:3.12-alpine -N local-service -v $(pwd):/app -c "python3 -m http.server 8080 -d /app" -d
```

### 3. Mount Target Workload
```bash
gefyra mount create --target deployment/my-service/app --name my-mount
```

### 4. Bridge Traffic
```bash
gefyra bridge create --mount my-mount -p 80:8080 -t local-service --match-path-prefix /
```

### 5. Clean Teardown
```bash
gefyra bridge delete <bridge-id>
gefyra mount delete my-mount
gefyra down
```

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
