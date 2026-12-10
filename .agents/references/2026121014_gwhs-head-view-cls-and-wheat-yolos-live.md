# The head-view classifier and the wheat YOLOs, live

**2026-12-10.** The last two model changes reached the public pool in one cutover: the five wheat YOLO
fine-tunes replaced the retired COCO `yolo26` pair, and `gwhs-head-view-cls` added a classification
answer shape to the contract. `GET /models` answers **22 ids, all `declared: true`, all
`backends_up: 1`**.

## A classification answer on the shared body

A classifier names one class for the whole picture, so it has no geometry to return. The answer keeps
the shared envelope and adds three flat fields beside an empty object list:

```json
{"model": "gwhs-head-view-cls", "resolution_used": 320, "objects": [],
 "label": "side_view", "confidence": 0.994,
 "scores": {"side_view": 0.994, "frontal_view": 0.002, "intermediate_view": 0.004}}
```

- **`label`** is the winning class, or `uncertain` when the model's own `min_confidence` rejects it.
- **`confidence`** is that class's probability in `0.0..1.0`; a rejected answer still carries the
  number that was rejected.
- **`scores`** is the full distribution under the checkpoint's own class names, relayed as the backend
  wrote it. The gateway does not recompute a softmax or renormalise what the backend wrote.
- **`objects`** stays present and empty, which is what lets one client parse every answer shape.

`ModelPrediction` gained the three optional fields, and the gateway's classification test covers
pass-through, the empty list and the bounds refusal. The three client files pass `label`, `confidence`
and `scores` through unchanged — there is no decoded layer for a flat field — and each language's
tests assert the same body. `/play` draws a classification preset with a label, the confidence and one
bar per class, and its preset for this model names `gwhs-temp` image 9.

The wire contract is documented on `api/http/index.md` § Classification results. The model page adds
the participant-facing half: what a view label is for, the three classes, and the detector → crop →
classifier → segmenter chain.

## Why the classifier is a CPU container

The checkpoint is a ResNet18 at 320 px square: 44,781,963 B, experiment `A_mask`, file
`restnet18-view-cls.pt`. It was fine-tuned from torchvision's ResNet18 on GWHS v1.0. The checkpoint's
vocabulary replaced an earlier `others` label with a trained third class, `intermediate_view`, so the
answer names an oblique view rather than declining to choose.

A GPU container was measured first and rejected for capacity, not accuracy. The card already served
the deployed models at **93.9 of 97.9 GiB**, and the classifier's GPU process would have claimed a
slice of the remaining 4 GiB on a card whose declarations are admitted against capacity minus the
1 GB desktop reserve. The CPU process holds **0 VRAM**, leaves every admitted GPU declaration
untouched, and answers in the same order of magnitude as the network pass:

| input | CPU latency |
|---|---|
| a 320 × 320 crop | 12.4 ms |
| a 2048 × 2048 photograph | 60.7 ms |

The photograph's extra time is the resize, not the forward pass. With three clients calling at once,
`OMP_NUM_THREADS=32` oversubscribed the host and pushed the tail; `OMP_NUM_THREADS=16` was the stable
setting and is pinned on the run line. The container therefore has one tuning fact that belongs to
deployment, not to the participant: thread count. It is set where the process starts, and the model
declaration exposes only `min_confidence`.

The process is reached on `127.0.0.1:12728` through the gateway's loopback-only tunnel, like every
other backend. The machine alias its answers carry is the rented host already in the pool,
`vast-pro6000`.

## The five wheat YOLOs replace two COCO ids

`yolo26-ultralytics` and `yolo26-seg-ultralytics` were COCO checkpoints: none of their classes was a
wheat class, their `/play` examples had to upload a `dev/` photograph, and an upload cannot be
answered from the prediction cache. Both ids are retired.

Five wheat fine-tunes took their places, on the same host ports the pool rules assign:

| port | id | task |
|---|---|---|
| `12717` | `yolo11x-head-structure-seg-allviews` | spikelet structure, all views |
| `12718` | `yolo11x-head-structure-seg-sideviews` | spikelet structure, profile ears |
| `12725` | `yolo11x-head-detect` | GWHD head detection, strict baseline |
| `12726` | `yolo26m-head-detect` | GWHD head detection, faster checkpoint |
| `12727` | `yolo11l-head-detect` | GWHD head detection, highest recall |

The detectors answer one class, `wheat_head`, with a box per head and no `rle`; the segmenters answer
the seven-class GWHS structure vocabulary with a mask per instance. `12728` is the classifier. The
gateway's family metadata groups the five YOLO ids under one picker entry, and `/play` gained the
`yolo11l-head-detect` and `gwhs-head-view-cls` presets in the same change.

## The cutover

The gateway runs on EC2 and reaches the rented GPU host through the tunnel it opens; it holds no route
into that host's network. The cutover was one restart after two edits on the gateway host: the five
YOLO tunnel forwards and the classifier forward were present, and `models.json` listed the new
loopback URLs. No inbound port was opened for a backend, and the participant key never reaches one.

Verification after the restart:

- `GET /models` → 22 entries, every one `declared: true`, every one `backends_up: 1`.
- `GET /health` → 200 without a key; the directory and the framed pages answer.
- A published-row call per new id answers a real body; the classifier returns `label`, `confidence`
  and `scores` with `objects: []`.
- The five YOLO ids answer on `gwhd` frames or `gwhs-temp` ears, and the classifier names all three
  classes across `gwhs-temp` images 0, 1, 2 and 9.

The docs change that lands with the deployment refreshes `model-directory.json` from the live answer,
generates the classifier figure from three published development rows, adds the model page and its
navigation entry, and updates the model index and quickstart catalogue. `make_models.py` and
`zensical build --strict` are the checks; the figure's card is covered by the client's figure test.

## The record stays public

What this record may name is the public alias `vast-pro6000`, the loopback ports and the checkpoint's
byte count. What it must not name stays where it was: the tunnel endpoints and host addresses in host
state, the participant tokens in the gateway's token file, and the weight-store links and Drive ids in
the private `models/` tree. `scripts/check-private-data.sh` found no host address or private prefix in
the staged change, and a scan of the parent tree found no token value and no Drive id outside
`models/`.

## What not to repeat

- **Do not put this classifier on a card because it is small.** A 44 MB ResNet still needs a CUDA
  context, and the card had 4 GiB of headroom against declarations that already assume the reserve.
  The CPU answer is faster to operate and costs the GPUs nothing.
- **Do not copy a thread count from a workstation.** `OMP_NUM_THREADS` above the host's available
  parallelism made three concurrent clients slower, not faster.
- **Do not keep a COCO id alive for a participant who asks for it.** Neither retired checkpoint had a
  wheat class, and a model with no published-row example cannot answer from cache when the GPU is
  stopped.
