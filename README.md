<div id="top"></div>

<!-- PROJECT SHIELDS -->
[![Release][release-shield]][release-url]
[![Apache 2.0 License][license-shield]][license-url]
[![Contributors][contributors-shield]][contributors-url]
[![Stargazers][stars-shield]][stars-url]
[![Issues][issues-shield]][issues-url]
[![Coverage Information][coveralls-shield]][coveralls-url]
[![Discord][discord-shield]][discord-url]

<!-- PROJECT LOGO -->
<br />
<div align="center">
  <a href="https://github.com/gefyrahq/gefyra">
    <img src="docs/static/img/logo.png" alt="Gefyra Logo" width="320"/>
  </a>

  <h1 align="center">Gefyra</h1>

  <p align="center">
    <strong>Ship verified Kubernetes features in seconds. No image builds. No CI waiting loops.</strong>
    <br />
    Bridge your local machine and AI coding agents directly into your live Kubernetes cluster.
    <br />
    <br />
    <a href="https://gefyra.dev/en/quickstart"><strong>Read the 2-Minute Quickstart »</strong></a>
    ·
    <a href="https://gefyra.dev/en/ai-agents/cluster-ground-truth">Connect AI Agents</a>
    ·
    <a href="https://gefyra.dev/en/reference/cli">CLI Reference</a>
    ·
    <a href="https://discord.gg/8NTPMVPaKy">Join Discord</a>
    ·
    <a href="https://github.com/gefyrahq/gefyra/issues">Report Issue</a>
  </p>
</div>

---

## Life is too short to wait for CI/CD loops

Let's be honest: daily Kubernetes development shouldn't feel like an endurance sport.

```
  The "Classic" Inner Loop:
  Change 1 line ➔ git commit -m "debug 4" ➔ git push ➔ 
  Wait 15 mins for CI ➔ Build 2GB container ➔ Push to registry ➔ 
  Helm upgrade ➔ CrashLoopBackOff ➔ Stare into the void ➔ Repeat until 2 AM
```

**Gefyra cuts the cord on this madness.** 

Write code in your favorite local IDE, hit **Save**, and watch your changes execute instantly inside your real staging cluster—with live access to private databases, internal CoreDNS (`*.svc.cluster.local`), and adjacent microservices.

- 🔕 **Your laptop fans can finally rest:** You don't need to melt your CPU running 40 pods locally in Minikube just to test a single frontend or API service. Keep your lightweight local container while your cluster does the heavy lifting.
- 🛑 **Real breakpoints that actually pause time:** Attach your IDE debugger (VS Code, PyCharm, GoLand) directly to your local container and step through live cluster requests line by line.
- 🤖 **AI coding agents stop hallucinating:** When you ask Cursor, Claude Code, or Gemini CLI to fix an endpoint, they don't have to guess what your staging schema looks like or build brittle mocks. Gefyra plugs them straight into the cluster network so they test against reality.
- ⚡ **Feedback in 2 seconds, not 2 coffees:** Slashing your code-to-test cycle down to standard hot-reloading speeds. Verified locally, live in the cluster, shipped with confidence.

---

## ⚡ The 2-Minute Quickstart (Zero-Dependency)

Get up and running with **zero image builds, zero custom Dockerfiles, and zero registry pushes**.

### 1. Install Gefyra CLI

::code-group
```bash
# Linux / macOS (One-Liner)
curl -sSL https://raw.githubusercontent.com/gefyrahq/gefyra/main/install.sh | sh
```

```bash
# Homebrew (macOS / Linux)
brew tap gefyrahq/gefyra && brew install gefyra
```

```powershell
# Windows (PowerShell)
iwr -useb https://raw.githubusercontent.com/gefyrahq/gefyra/main/install.ps1 | iex
```

### 2. Connect to Your Kubernetes Cluster

Ensure your `kubectl` context points to your local or remote cluster (k3d, Minikube, EKS, GKE), then connect:

```bash
gefyra up
```

Gefyra establishes an encrypted WireGuard tunnel (`Cargo` sidecar) and deploys the lightweight cluster operator.

### 3. Deploy a Target Workload in the Cluster

Deploy an off-the-shelf Nginx workload directly from Docker Hub:

```bash
kubectl create deployment hello-nginx --image=nginxdemos/hello --port=80
kubectl expose deployment hello-nginx --port=80 --target-port=80
```

### 4. Run Your Local Container

Run an official Python container in the background—no Dockerfile required:

```bash
mkdir -p ./quickstart-app
echo "<h1>⚡ Hello from Gefyra Local Bridge!</h1>" > ./quickstart-app/index.html

gefyra run \
  -i python:3.12-alpine \
  -N local-hello \
  -v $(pwd)/quickstart-app:/app \
  -c "python3 -m http.server 8080 -d /app" \
  -d
```

### 5. Mount and Bridge the Workload

Gefyra 2.6+ decouples workload mounting from traffic routing, allowing safe multi-developer collaboration:

```bash
# 1. Mount the deployment with Carrier2 proxy
gefyra mount create --target deployment/hello-nginx/hello-nginx --name hello-mount

# 2. Bridge incoming cluster traffic to your local container
gefyra bridge create \
  --mount hello-mount \
  -p 80:8080 \
  -t local-hello \
  --match-path-prefix /
```

### 6. Verify Live Interception

Send a request from within the cluster:

```bash
kubectl run test-curl --rm -it --restart=Never --image=curlimages/curl -- curl -s http://hello-nginx
```

**Output:**
```html
<h1>⚡ Hello from Gefyra Local Bridge!</h1>
```

Edit `./quickstart-app/index.html` on your machine, run the curl command again, and see your code update **instantly without rebuilding or redeploying**.

### 7. Clean Teardown

```bash
# Remove the bridge and restore original cluster pod
gefyra bridge list
gefyra bridge delete <bridge-id>
gefyra mount delete hello-mount

# Disconnect Gefyra
gefyra down
```

---

## 🤖 Supercharge Local AI Coding Agents

Modern engineers build with local AI agents such as **Cursor, Claude Code, Gemini CLI, and Aider**. However, local AI agents operate blind to runtime cluster state—they cannot query internal Kubernetes DNS (`*.svc.cluster.local`), private staging databases, or gRPC services.

**Gefyra gives AI agents runtime ground truth:**
1. Connect your workspace to the cluster with `gefyra up` and `gefyra run`.
2. Give your AI agent real endpoints (e.g. `http://auth-service.staging.svc.cluster.local:8080`).
3. Let your agent run tests, detect 500 errors from real APIs, refactor code, and verify fixes against live databases—**all within seconds and with zero hallucinations.**

Check out our dedicated guide: [Giving AI Agents Live Kubernetes Context](https://gefyra.dev/en/ai-agents/cluster-ground-truth).

---

## Core Architecture

Gefyra operates through a coordinated balance of lightweight client and cluster components:

- **Client (`gefyra` CLI):** A modern Click/Python CLI managing local WireGuard networking and Docker/Podman integration.
- **Cargo:** A lightweight local WireGuard sidecar container establishing the encrypted link to the cluster.
- **Stowaway:** The cluster gateway managing WireGuard connections and routing between developer clients and cluster pods.
- **Carrier2:** A high-performance, low-latency stream proxy written in **Rust** (powered by Cloudflare's **Pingora** framework) injected into bridged workloads for sub-millisecond traffic interception.
- **Operator:** An asynchronous Kubernetes operator managing `GefyraClient`, `GefyraBridgeMount`, and `GefyraBridge` custom resources with automatic cleanup and self-healing rollbacks.

```
+------------------------------------+           +------------------------------------------+
|          DEVELOPER MACHINE         |           |            KUBERNETES CLUSTER            |
|                                    |           |                                          |
|  +--------------+  +------------+  | WireGuard |  +------------+     +-----------------+  |
|  | Local Docker |  |   Cargo    |==|===========|==|  Stowaway  |<--->| CoreDNS / Svc   |  |
|  |  Container   |  | (WireGuard)|  |  Tunnel   |  | (Gateway)  |     +-----------------+  |
|  +-------^------+  +------------+  |           +-------+----+                             |
|          |                         |                   |                                  |
|          +--- Intercepted Traffic <+-------------------+                                  |
|                                    |               Target Pod                             |
|                                    |             +-----+-----------------------------+    |
|                                    |             |  Carrier2 Proxy (Rust/Pingora)    |    |
|                                    |             |  [Intercepts matching path/header]|    |
|                                    |             +-----------------------------------+    |
+------------------------------------+           +------------------------------------------+
```

---

## Built With

- [Pingora](https://github.com/cloudflare/pingora) — High-performance Rust HTTP/network proxy framework by Cloudflare.
- [WireGuard](https://www.wireguard.com) — Fast, modern, and secure kernel-level VPN tunneling.
- [CoreDNS](https://coredns.io) — In-cluster service and database name resolution.
- [Kopf](https://kopf.readthedocs.io) — Python Kubernetes operator framework.
- [Click](https://click.palletsprojects.com/) & [Rich](https://rich.readthedocs.io/) — Modern command-line interface and terminal formatting.

---

## Enterprise RBAC & Security

Gefyra provides flexible access control for enterprise and multi-tenant environments:
- For shared clusters, install Gefyra with `--disable-client-sa-management` to prevent automatic cluster-wide role generation.
- Provision namespace-scoped `Role` and `RoleBinding` objects to strictly restrict developers and AI agents to their designated namespaces.

Read the [Multi-Tenant Security & RBAC Hardening Guide](https://gefyra.dev/en/team-and-enterprise/rbac-and-security).

---

## Community & Contributing

- **Documentation:** [https://gefyra.dev](https://gefyra.dev)
- **Discord:** [Join our Discord community](https://discord.gg/8NTPMVPaKy)
- **Issues & Discussions:** [GitHub Issues](https://github.com/gefyrahq/gefyra/issues)
- **Contributing:** Contributions are welcome! Feel free to open a PR or suggest improvements.

---

## Why "Gefyra"?

**Gefyra** (Γέφυρα) is the Greek word for **Bridge**, perfectly complementing Kubernetes' nautical heritage.

Doge is excited about that.

<p align="center">
  <img src="docs/static/img/doge.jpg" alt="Doge is excited" width="300"/>
</p>

---

## License

Distributed under the **Apache License 2.0**. See [`LICENSE`](LICENSE) for details.

<!-- MARKDOWN LINKS & IMAGES -->
[release-shield]: https://img.shields.io/github/v/release/gefyrahq/gefyra?style=for-the-badge&color=2563eb
[release-url]: https://github.com/gefyrahq/gefyra/releases
[license-shield]: https://img.shields.io/badge/License-Apache%202.0-blue.svg?style=for-the-badge
[license-url]: https://github.com/gefyrahq/gefyra/blob/main/LICENSE
[contributors-shield]: https://img.shields.io/github/contributors/gefyrahq/gefyra.svg?style=for-the-badge
[contributors-url]: https://github.com/gefyrahq/gefyra/graphs/contributors
[forks-shield]: https://img.shields.io/github/forks/gefyrahq/gefyra.svg?style=for-the-badge
[forks-url]: https://github.com/gefyrahq/gefyra/network/members
[stars-shield]: https://img.shields.io/github/stars/gefyrahq/gefyra.svg?style=for-the-badge
[stars-url]: https://github.com/gefyrahq/gefyra/stargazers
[issues-shield]: https://img.shields.io/github/issues/gefyrahq/gefyra.svg?style=for-the-badge
[issues-url]: https://github.com/gefyrahq/gefyra/issues
[coveralls-shield]: https://img.shields.io/coveralls/github/gefyrahq/gefyra/main?style=for-the-badge
[coveralls-url]: https://coveralls.io/github/gefyrahq/gefyra
[discord-shield]: https://img.shields.io/badge/Discord-%235865F2.svg?style=for-the-badge&logo=discord&logoColor=white
[discord-url]: https://discord.gg/8NTPMVPaKy
