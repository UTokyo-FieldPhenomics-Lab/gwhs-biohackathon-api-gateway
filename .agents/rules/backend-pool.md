# Backend Pool Rules

The machines that serve a model, and the constraints that keep them reachable without an overlay.
Bringing one up inside the gateway's VPC is [`../../deploy/gpu-backends-aws.md`](../../deploy/gpu-backends-aws.md);
the rented Vast.ai path, and the SSH security model both share, is
[the decision](../references/202612072130_cloud-backends-without-an-overlay.md);
repo-wide invariants are in [`project.md`](project.md) and are not repeated here.

- **A backend outside the gateway's VPC is reached by a tunnel the gateway opens.** The gateway runs
  `ssh -L 127.0.0.1:<port>:127.0.0.1:<port>` to the machine's own sshd and dials `127.0.0.1`; it holds
  no route into the machine's network, and the machine listens for no backend port beyond its sshd.
  Never `ssh -R` or `ssh -A` from a trusted host to a rented one, never forward a subnet, and never
  accept an inbound port on the gateway for a backend. The machine's sshd allows local forwarding to
  the model ports only, so it cannot ask the gateway to listen for it.
  [The decision](../references/202612072130_cloud-backends-without-an-overlay.md).
- **One locked environment per model, one port each.** A host that can run containers runs them; a
  host that is itself one container — a rented Vast.ai instance — runs the same Dockerfile's locked
  environment as one supervised process per model, from the same lock file and the same pinned weight
  revision. The environment and its verification are what this rule protects, not the runtime. Do not
  require a VPN client, and do not leave a model process unsupervised.
- **A managed-API family may share one loopback port with path prefixes.** One process on the gateway
  host serves `nano-banana-3`, `nano-banana-2.1`, `nano-banana-2` and `nano-banana-pro` on
  `127.0.0.1:8010`, each prefix its own base URL and declaration, because one process owns one
  upstream quota and one ledger. A GPU container keeps one host port per model.
  [Runbook](../../deploy/nanobanana.md).
- **A rented node arrives by one of two paths, and neither is an overlay.** Inside the gateway's own
  VPC (`eu-central-1`) a security group scopes the backend ports to the gateway; anywhere else — the
  Vast.ai case — the gateway opens the tunnel of the first bullet to the instance. No instance runs by
  default: a machine is a backend only while its instance exists.
  [Rented path](../../deploy/gpu-backends-aws.md), [rehearsal](../references/20261027_aws-gpu-backend.md).
- **Require a request credential, not a caller-address allowlist.** NAT and Docker proxy paths
  change the visible source; rebuilding the gateway must not change backend authorization.
- **Set the container's machine label on its run line.** `SAM31_MACHINE` supplies stable
  `computed_by.machine`; a random container hostname is not reproducible provenance.
  [Run configuration](../../deploy/gpu-backends-aws.md).
- **A machine is a backend only when it appears in the gateway's `models.json`.** The list is what
  may serve; the gateway scores those URLs by expected wait.
- **Assign one host port per model consistently across machines.** `12711` is `sam3.1-meta`,
  `12712` is `gwfss-segformer-b4`, `12713` is `tasselnetv4`, `12714` is `dinov3-vitl16`, `12715` is
  `dinov3-vith16plus`, `12716` is `internvl-u`, `12717` is
  `yolo11x-head-structure-seg-allviews`, `12718` is `yolo11x-head-structure-seg-sideviews`, `12719`
  is `sprout-l-gwfss`, `12720` is `wevisone-vl-4b`, `12721` is `sprout2-semantic`, `12722` is
  `sprout2-instance`, `12723` is `gwhs-mask2former-structure`, `12724` is `gwhs-mask2former-symptom`,
  `12725` is `yolo11x-head-detect`, `12726` is `yolo26m-head-detect`, `12727` is
  `yolo11l-head-detect`, `12728` is `gwhs-head-view-cls`; internal container ports remain `12711` in
  separate namespaces.
- **On a multi-card host the port is `12700 + 10 × card + model slot`, and each card is its own
  machine.** One address cannot tell two cards apart, and a name shared by four containers makes the
  gateway count four queues as one. Card 1 lands on `12711`–`12720`; card 0 on `12701`–`12710` and
  card 2 on `12721`–`12730`.
- **Enforce card capacity minus 1 GB on the run line.** The reserve applies across everything else
  the host runs, not independently per container. [Admission](project.md#architecture-and-identity).

**Re-measure resident memory before using a card's declaration as a placement reference.** Do not
assume a measurement copied from another GPU describes this one.
