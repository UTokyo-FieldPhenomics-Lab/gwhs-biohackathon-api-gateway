# Cloud backends, and no overlay

**2026-12-07.** Serving moves to rented cloud hardware: the AWS gateway and a Vast.ai GPU instance.
Nothing reaches into a private network, and no VPN client runs on either side. The overlay the pool
used until today is gone — package, node key and node entry — and it is not coming back.

## The rule this record supports

An earlier draft had the backend open `ssh -R` to the gateway. That needs a listening sshd on the
gateway that accepts a rented host, and the SSM-only administration exists precisely to avoid one.
The direction was inverted: **the gateway is the SSH client**, and with it the gateway gains no
inbound surface and the machine needs nothing but the sshd it already runs.

## Three links, and who initiates each

| Link | Who initiates | What the other end can do back |
|---|---|---|
| operator → gateway | SSM Session Manager; the agent on the gateway dials out to AWS | nothing: the gateway holds no listening door and no route to the operator |
| operator → GPU instance | SSH client from the development machine | nothing: a client connection does not hand over its own network |
| gateway → GPU instance | SSH client from the gateway, `-L` per model port | nothing, given the hardening below |

The gateway dials `127.0.0.1:<port>` and `models.json` names loopback, so a backend never appears on
the gateway's interfaces. The instance exposes its sshd and no backend port.

## What makes a path back impossible

Not the topology, but the flags and the server configuration:

- `-R` is never used toward a trusted host, and `-A` never at all: a forwarded agent on a rented
  machine can sign anything the operator's key can.
- The instance's sshd allows local forwarding to the model ports only (`AllowTcpForwarding local`,
  `PermitOpen` on those ports), so it cannot ask the gateway to listen for it. `PermitTunnel no`,
  `AllowAgentForwarding no`, `X11Forwarding no`, `GatewayPorts no`, key-only authentication.
- One dedicated key per role, never shared between the gateway and an instance, and the operator's
  key is not placed on a rented host.
- The development machines reach both ends as clients and are reachable from neither.

## The environment rule did not change, only its wording

"Models run in containers" was always about the environment: one locked dependency set per model, one
port, one declaration, reproducible from a lock file and a pinned weight revision. A Vast.ai instance
is itself a container, so a container inside it is not available and a virtual machine is the only way
to get one. Running each model from the same Dockerfile's `uv` lock, the same weight fetch and the
same entry point, under a supervisor, keeps every property the rule protects and drops only the
runtime. The rule says that in those words, and still forbids an unsupervised process.

## Measured, 2026-12-07

One model, one environment, on a rented RTX PRO 6000 (Server Edition, 97887 MiB, driver 580.196.07,
compute capability 12.0) through the loopback tunnel, as a rehearsal of the path:

- the image already carried Python 3.12 and `uv`, so nothing had to be installed before the sync;
- `uv sync --frozen --no-install-project` took 2 min 20 s and produced `torch 2.10.0+cu128` with the
  card visible, from a lock written by an older `uv` — the lock, not the tool version, decided;
- the weight fetch verified byte count and digest, 256 MB;
- `serve.py` reported ready after 0.38 s with an admission budget of 2.1 GB against 95.6 GB free;
- a segmentation call over the tunnel answered 200 in 1.2 s with a real RLE mask;
- the instance ran nine minutes for about $0.23 and was then stopped, not destroyed, so the disk keeps
  the environment for the next pass.

## What is still open

`models.json` carries the campus URLs until a rented backend is registered; they answer
`timeout at connect` and the pool marks them failed. The alias-to-address map for the rented machines
is local state, not this record.
