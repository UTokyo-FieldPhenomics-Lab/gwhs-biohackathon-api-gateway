# What Frankfurt will and will not give us, and when

**2026-11-06, 02:35–03:45 JST.** Probes that decide whether the event's rented card can be a g7e, an
L4, or nothing. The allocation this feeds is
[`cloud-backends-without-an-overlay`](../references/202612072130_cloud-backends-without-an-overlay.md).

## The question, and why a launch is the only way to ask it

`servicequotas:GetServiceQuota` and `ListServiceQuotas` are denied for `biohack-gpu-operator`, so the
limit cannot be read. `describe-instance-type-offerings` says only that a type exists somewhere in the
region. What decides a deployment is *capacity in an AZ at this hour*, and the only API that answers it
is `RunInstances`:

- `VcpuLimitExceeded` — the quota is the obstacle.
- `InsufficientInstanceCapacity` — the quota is fine and the AZ is empty.
- an instance id — both are fine.

An instance that launches is terminated within seconds. The whole session cost about $0.01.

## What came back

| type | 1a | 1b | 1c (the gateway's AZ) |
|---|---|---|---|
| `g7e.2xlarge` (96 GB) | no capacity | no capacity | **type not offered in this AZ** |
| `g7e.4xlarge` (96 GB) | no capacity | no capacity | type not offered |
| `g7e.2xlarge`, spot | no capacity | — | — |
| `g6.xlarge` (L4), 18:40 CET | no capacity | no capacity | no capacity |
| `g6.xlarge` (L4), 19:41 CET | no capacity | **launched** | **launched** |
| `g6e.xlarge` (L40S) | no capacity | — | no capacity |
| `g4dn.xlarge` (T4) | — | — | **launched** |

Three facts worth keeping:

- **The quota is not the obstacle.** Every refusal but one was `InsufficientInstanceCapacity`; the
  exception is the AZ that does not carry the type. The account's G/VT on-demand limit is 32 vCPU
  (case `179211256400789`), which covers a `g7e.2xlarge` (8) or a `g7e.4xlarge` (16).
- **`g7e` is absent from `eu-central-1c` entirely** — the AZ the gateway's subnet sits in — and sold
  out in `1a`/`1b` at every size, on demand and on spot. It is a Frankfurt-evening picture taken on one
  day; it is not a promise about December.
- **L4 capacity moves within the hour.** `g6.xlarge` was unavailable in all three AZs at 18:40 CET and
  available in two of them at 19:41 CET, same account, same subnets, same AMI — and unavailable again at
  19:43, two minutes later. A probe is a snapshot, not a property of the region.

## The AZ question

`1a` and `1b` are the same VPC as the gateway, so they are private: the VPC's other two /20
subnets beside the gateway's own, on the VPC's `local` route. No public
address, no NAT, no internet gateway. A security group that names the gateway's group as its source
keeps working, because group references are VPC-wide.

What it costs to be one AZ over: 0.3–1 ms of latency (noise beside the Starlink path at tens of ms) and
$0.01/GB each way for cross-AZ transfer — a 1.5 MB internvl picture is 1.5 GB per thousand calls, about
three cents. An instance that changes AZ changes its private address, so `models.json` follows it.

## The probe, and its schedule

[`deploy/probe-gpu-capacity.sh`](../../deploy/probe-gpu-capacity.sh) tries four types across the three
subnets, logs one line per attempt to `~/.local/state/gwhs/gpu-capacity.log`, and terminates anything
it launches. The subnet ids, the AMI and the security group are host-private and are not in the script:
it sources `~/.config/gwhs/gpu-probe.env` (mode 0600), so the repository carries the question and the
machine carries the identifiers. A crontab entry on the workstation runs it **every ten minutes around
the clock**, but the window is not continuous: it ran 2026-11-06 to 11-13, pauses for a deadline
(`PROBE_FROM=2026-11-17`), resumes until 2026-11-20, and then removes its own crontab entry. Between
the two halves the entry stays installed and exits before any AWS call, so the pause costs nothing. The first three
days sampled 01:00–07:00 CET only, which answered "what do the small hours look like" and left the
event's own hours — 09:00–18:00 — unmeasured; a day of all-day sampling on 2026-11-09 found no L4 at
09:49 CET although two had launched at 08:56, so the daytime is not simply "the same as the night".

    */10 * * * * <the checkout>/deploy/probe-gpu-capacity.sh

**Ten minutes after a miss, an hour after a hit.** A launch writes its timestamp to
`~/.local/state/gwhs/gpu-last-hit` and every pass inside the next hour exits without asking. The
asymmetry is the point: consecutive misses tell us capacity is absent at that minute, and a hit needs
no confirmation, so the next useful question is an hour later. What the log then holds is a
ten-minute-resolution record of when Frankfurt will take a modern GPU — which is what "how often" means.

## The first g7e is held, once, for one hour

A probe is destroyed within seconds. The **first** `g7e.*` is not: it is launched from a
Blackwell-capable Deep Learning base image — the pool's own Debian image carries driver 550, which
predates the card — with trial user-data that does the real deployment and measures it. That user-data
logs the card and driver, logs in to ECR through the instance profile, pulls the six images ECR
carries, starts all six containers on the one 96 GB card, and times one call per model. The report goes
to the serial console; the probe reads it with `get-console-output` and saves it to
`~/.local/state/gwhs/g7e-trial-<timestamp>.log`, then **destroys the instance after at most 60
minutes**, finished or not. A marker file makes every later g7e a plain probe again.

Why one hour and not "until it works": an unattended $5.72/h card is a bill, and the record of what
happened is worth more than the extra attempts. If the trial's verdict is `driver-fails-on-this-card`
or a pull failure, the next step is a decision, not another hour.

The ids a trial cannot cover — `sprout`, both `yolo26` ids (no ECR image) and the two not planned for
the rented card — are listed in the report as not tried.

## The first trial, 2026-11-06 11:20 JST

`g7e.4xlarge` in `eu-central-1a` accepted, and the trial ran and was destroyed twelve minutes later.
What it proved:

- **The card and the driver are fine.** `NVIDIA RTX PRO 6000 Blackwell Server Edition, 97887 MiB,
  driver 595.112.07, compute capability 12.0` — the Deep Learning base image answers on the first
  boot, which the pool's own Debian image (driver 550) would not.
- **ECR login through the instance profile works**, and the first image pulled in 159 s.

What it did not: every pull after the first failed, so no container started and no model was timed.
The trial AMI's root volume is **75 GB**, and the six images unpack to about **165 GB** — one image
fits, the second does not. The trial now launches with a 250 GB gp3 root, and the pull failures print
their own reason so the next attempt says what happened instead of leaving a bare FAILED.


The schedule is the point: capacity is a function of the hour, and the question that matters is what
Frankfurt's small hours look like, not what they look like while everyone is awake. A launch recorded
there says "possible", not "reserved" — if the event needs the card, it must be held from the moment it
appears, or covered by a Capacity Reservation, which can only be created while capacity exists.

## Lessons

- **A quota error and a capacity error are different diagnoses** and the same API tells them apart;
  never assume the quota case is the reason a launch failed.
- **Type availability and capacity are separate facts**: `describe-instance-type-offerings` listed
  `g7e.2xlarge` for the region while the gateway's own AZ does not carry it at all.
- **Probe, then terminate.** A successful probe costs cents; holding a card at the wrong moment costs
  dollars an hour and reserves nothing for December.

## Variant A rehearsed, 2026-11-09 16:56 JST

Two `g6.xlarge` launched in `eu-central-1b` on the first try and were destroyed 25 minutes later,
after both reports closed. Card 1 ran `sam3.1-meta`, `gwfss-segformer-b4` and `tasselnetv4`; card 2 ran
`dinov3-vitl16`, `dinov3-vith16plus` and — for a measurement the plan had only estimated — `internvl-u`.
The Blackwell-capable Deep Learning image runs unchanged on an L4 (`NVIDIA L4, 23034 MiB, 595.112.07,
compute 8.9`), so one image serves both the rented L4 and a g7e.

| model | L4 answer | note |
|---|---|---|
| `sam3.1-meta` | 0.71 s | no prompt, so an empty answer — a floor, not the real segmentation cost |
| `gwfss-segformer-b4` | 0.18 s | 26 KB |
| `tasselnetv4` | 1.84 s | first call after load |
| `dinov3-vitl16` | 1.95 s (cold) | 2.8 MB; the H+ answered in 0.12 s warm |
| `dinov3-vith16plus` | 0.12 s | 2.0 MB |
| `internvl-u` | 4.47 s | prose answer; the L4 is not slow at the prose path |

Pulls are the slow part, not the models: 100–300 s per image, 300 s for `internvl-u`, against 60–230 s
on the g7e. Two lessons for the event:

- **A freshly launched card needs minutes, not seconds, before it answers.** Both cards' health checks
  were still `000` after two minutes of polling, and the calls made a further two minutes later all
  answered — the first run unpacks the image and imports torch on a cold cache. The event's launch
  plan has to open the instance well before the first request, not at 09:00.
- **The rehearsal's own script had two artifacts, both fixed afterwards**: the readiness window was
  shorter than the real cold start, and the call block named all six models on both cards, so each card
  reported three `000`s for models living on the other one. Neither was a deployment fault.

Every instance this repository launched — two trials and two rehearsals, plus eighty probes — is
terminated; a listing afterwards shows only the gateway.
