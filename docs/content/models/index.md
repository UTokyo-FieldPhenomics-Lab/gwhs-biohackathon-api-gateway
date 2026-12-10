# Models

Eleven models answer today — twenty-two ids, because SPROUT is served across three checkpoints (v1
`sprout-l-gwfss`, v2 `sprout2-semantic` and `sprout2-instance`), DINOv3 at two checkpoints, Nano
Banana at four tiers, GWHS Mask2Former across two heads, and YOLO across five fine-tunes: two GWHS
structure segmenters and three GWHD head detectors.

Five are general-purpose: text- and geometry-prompted segmentation, open-vocabulary instance masks,
prose and picture answers, feature backbones, and hosted image generation.

Six are specialized for wheat and plant phenotyping. `gwfss-segformer-b4` and SPROUT v1
(`sprout-l-gwfss`) label every pixel of a wheat canopy as head, stem or leaf, SPROUT v2
(`sprout2-semantic`, `sprout2-instance`) adds open-vocabulary semantic and instance segmentation
across crops and single-ear symptoms, `gwhs-head-view-cls` names the view of one ear before a
structure model is chosen, GWHS Mask2Former (`gwhs-mask2former-structure`,
`gwhs-mask2former-symptom`) separates each spikelet of one ear by position or symptom, YOLO11x-seg
(`yolo11x-head-structure-seg-allviews`, `yolo11x-head-structure-seg-sideviews`) answers the same
spikelet structure from two Ultralytics fine-tunes, the GWHD-trained `yolo11l-head-detect`,
`yolo11x-head-detect` and `yolo26m-head-detect` find the heads themselves in a canopy photograph, and
`tasselnetv4` counts what you show it an example of.

Most calls send an image address, or your own photograph, and get the answer back. The Nano Banana
ids also take a prompt with no image at all, through `POST /models/<id>/generate`. No weights travel to
you and nothing runs on your machine.

## Choose by task

| what you want | start with |
|---|---|
| masks for a phrase, a box or a point | [`sam3.1-meta`](sam3.1-meta.md) |
| open-vocabulary instance masks | [`wevisone-vl-4b`](wevisone-vl-4b.md) |
| every pixel labelled as head, stem or leaf | [`gwfss-segformer-b4`](gwfss-segformer-b4.md) or [`SPROUT`](sprout.md) |
| open-vocabulary crop or single-ear masks | [`sprout2-semantic`](sprout.md) or [`sprout2-instance`](sprout.md) |
| the view of one ear, before a structure model | [`gwhs-head-view-cls`](gwhs-head-view-cls.md) |
| the position or symptom of each spikelet on one ear | [`GWHS Mask2Former`](gwhs-mask2former.md) (both heads) or [`YOLO`](yolo.md) (structure) |
| a wheat head count in a canopy photograph | [`yolo11l-head-detect`](yolo.md) for recall, [`yolo11x-head-detect`](yolo.md) for a strict GWHD baseline, or [`yolo26m-head-detect`](yolo.md) for speed |
| a count, from a few example boxes | [`tasselnetv4`](tasselnetv4.md) |
| dense features or one descriptor per picture | [`dinov3-vitl16`](dinov3.md) or [`dinov3-vith16plus`](dinov3.md) |
| a description of a picture | [`internvl-u`](internvl-u.md) |
| a new picture, or an edit of one | [`nano-banana-3`](nano-banana.md) |

Each link goes to the page that covers the id. The sections below say what each model is and where it
runs.

## The models

### General models

These are upstream checkpoints, not trained on this project's data: they answer about any picture.

| model | what it is | tags | runs at |
|---|---|---|---|
| [`sam3.1-meta`](sam3.1-meta.md) | SAM 3.1 — text-prompted segmentation, [Meta's own code and checkpoint](https://github.com/facebookresearch/sam3) | `segmentation` · `detection` | 672 / 784 / 896 / 1008 px square |
| [`wevisone-vl-4b`](wevisone-vl-4b.md) | WeVisOne-VL-4B — text-prompted **instance** masks from [Tencent's own code and checkpoint](https://github.com/Tencent/WeVisOne-VL); the phrase you type is the class, and there is no confidence score | `segmentation` · `open-vocabulary` | your image's own size, up to 4 MP; masks decoded on a 1024 canvas |
| [`internvl-u`](internvl-u.md) | InternVL-U — a 4B unified multimodal model, [MIT weights](https://huggingface.co/InternVL-U/InternVL-U); answers in prose, or produces and edits a picture | `vision-language` · `text-to-image` · `image-editing` | 1024 px on the longer side at most; `text` takes no size |
| **Nano Banana** — [`nano-banana-3`](nano-banana.md) · [`nano-banana-2.1`](nano-banana.md) · [`nano-banana-2`](nano-banana.md) · [`nano-banana-pro`](nano-banana.md) | Google's hosted image models, served through Vertex AI: a picture from a prompt, or an edit of one you send | `text-to-image` · `image-editing` | 512 px – 2K on the longer side, depending on the id |
| **DINOv3** — [`dinov3-vitl16`](dinov3.md) · [`dinov3-vith16plus`](dinov3.md) | [ViT-L/16](https://huggingface.co/facebook/dinov3-vitl16-pretrain-lvd1689m) and [ViT-H+/16](https://huggingface.co/facebook/dinov3-vith16plus-pretrain-lvd1689m) — one backbone at two checkpoints for dense features and a CLS descriptor, both LVD-1689M; no head, no classes | `features` | 224–768 px (L) / 224–640 px (H+) on the longer side; defaults 512 / 384 |

**Built with DINOv3.** The two DINOv3 backbones are served under the [DINOv3
License](https://ai.meta.com/resources/models-and-libraries/dinov3-license/), which requires this
notice when the models are made available to a third party.

### Specialized models

These were trained for a wheat or plant task.

| model | what it is | tags | runs at |
|---|---|---|---|
| [`gwfss-segformer-b4`](gwfss-segformer-b4.md) | the GWFSS dataset's own SegFormer-B4 baseline — semantic organ segmentation, [CC-BY-4.0 weights](https://huggingface.co/GlobalWheat/GWFSS_Segformer_b4), no parameters | `segmentation` | 512 px square |
| **SPROUT** — [`sprout-l-gwfss`](sprout.md) · [`sprout2-semantic`](sprout.md) · [`sprout2-instance`](sprout.md) | the laboratory's diffusion family across v1 (`sprout-l-gwfss`, fixed GWFSS organs at 361 M, [Apache-2.0](https://github.com/UTokyo-FieldPhenomics-Lab/SPROUT)) and v2 (`sprout2-semantic` 1–9 open-vocab classes, `sprout2-instance` up to 31 instances at 1.73 B, supporting `gwfss`, `gwhd`, `gwhs` symptoms and other crops) | `segmentation` · `open-vocabulary` | 512 px square (`v2` gray centre-pad) |
| **GWHS Mask2Former** — [`gwhs-mask2former-structure`](gwhs-mask2former.md) · [`gwhs-mask2former-symptom`](gwhs-mask2former.md) | Mask2Former R50 fine-tuned on GWHS v1.0 — one instance per spikelet: the structure head names its place on the ear (7 classes), the symptom head its colour (5 classes), both in the dataset's own vocabulary | `segmentation` | shortest side 800 px, longest at most 1333 px |
| [`gwhs-head-view-cls`](gwhs-head-view-cls.md) | ResNet18 fine-tuned on GWHS v1.0 — names the view of one wheat head (`side_view`, `frontal_view`, `intermediate_view`) before structure segmentation, with a probability for each | `classification` | 320 px square |
| **YOLO** — [`yolo11l-head-detect`](yolo.md) · [`yolo11x-head-detect`](yolo.md) · [`yolo26m-head-detect`](yolo.md) · [`yolo11x-head-structure-seg-allviews`](yolo.md) · [`yolo11x-head-structure-seg-sideviews`](yolo.md) | Ultralytics fine-tunes on two annotations: the **GWHD detectors** (25 M, 57 M and 22 M) answer one box per wheat head in a canopy, a single `wheat_head` class; the **GWHS segmenters** (62 M) answer one instance per spikelet in the dataset's 7-class structure vocabulary, one id from every view and one from profile ears only | `detection` · `segmentation` | 1024 px square; 640 optional |
| [`tasselnetv4`](tasselnetv4.md) | TasselNetV4 — class-agnostic plant counting, [the paper's code and checkpoint](https://arxiv.org/abs/2509.20857); you show exemplar boxes and it answers a number | `counting` | 384 px tall, tiled |

An id names **whose weights these are**, not where they run: a collaborator's fine-tune of the same
model appears as an id of its own, named after the data it was trained on. A model with no machine
behind it reports `backends_up: 0`, and a call is refused rather than queued.

`GET /models` is the live answer for what is running. `backends_up` is how many machines answered the
last probe, and `checked_seconds_ago` is how long ago that was — a verdict with an age rather than a
promise. A `backends_up` of `0` means a call is refused rather than queued. Every answer also names the
machine that produced it in `computed_by`, and [the live demo](../examples/demo.md) shows both numbers
above its run button.

## What the API fixes for you

Two things are fixed by the service rather than left to the request.

**Each model runs at a side it was measured at.** `sam3.1-meta` runs at one of `672`, `784`, `896` or
`1008` pixels square, 1008 the default and the ceiling. `gwfss-segformer-b4` runs at the `512` it was
trained at and offers no choice at all. `tasselnetv4` resizes every picture to `384` px tall and tiles
it, because that is the training crop. The square-input task models do not preserve aspect ratio; the
two backbones and `internvl-u` do.

The two backbones are the exception: `side` is the longer side and the shorter one follows the aspect
ratio, each dimension floored to 16, so a 4:6 photograph at 512 runs at 336 × 512. `internvl-u`
generates one megapixel at most, and an edit is no exception: a photograph larger than that is re-run
at the ceiling and answered smaller, with a warning saying so.

The answer reports `resolution_used`, so you can tell how coarse a result is at full size. A value
above the published ceiling is not an error: the model runs at the ceiling and says so in `warnings`.
A smaller one is faster and worse on small objects; the model page says what was measured. A task
model accepts only a resolution it was run at; a backbone accepts the range it declares.

**Three inferences in flight per key, no queue.** Over it, `429`. The three are three across the whole
team, not three per person. Only inference takes one of them — the two predict routes and `generate`.
A dataset listing or the model directory is answered from memory and never queues behind a GPU; see
[Limits](../api/http/index.md#limits).

**What is not a parameter, and why.** `device`, `half` and any per-request precision or memory switch
describe the machine, not the model: they belong to the deployment, and a caller who could set them
would decide how much of a GPU one request takes. A knob is exposed only when it cannot raise that
figure. `imgsz` passes that test downwards only, which is why it has a ceiling rather than a range,
and why a value above it is clamped instead of honoured. A backbone's `side` is the one range: it
changes the grid and the answer's size, and its ceiling is what the container was measured at, so it
cannot raise a request beyond the memory the model was admitted with.

## When to use your own

The API is here so that nobody has to own a GPU for the event, not because it is the only way. Run it
yourself when:

- **You are processing thousands of images.** Each call is a round trip; a loop over a whole dataset is
  faster on a card you hold. The dataset images and the upstream checkpoints this service runs are
  public; a hosted model such as Nano Banana is only reachable through this API.
- **You are fine-tuning.** This service only runs inference, and only the checkpoints it publishes.
  The two backbones are the ones to fine-tune; the task models are already trained.
- **You need a different checkpoint.** A fine-tune of your own is a model id we would have to host; on
  your own machine it is a path.
- **You need to work without a key**, or you want results to be reproducible on your own hardware.

Everything on this site still applies: the datasets and the annotation formats are the same, and the
clients speak to any host — `GLOBAL_WHEAT_API` in the environment points a client at yours.
