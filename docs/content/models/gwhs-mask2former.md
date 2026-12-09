# GWHS Mask2Former

<!-- models: gwhs-mask2former-structure gwhs-mask2former-symptom -->

Two fine-tunes of [Mask2Former](https://arxiv.org/abs/2112.01527) with a ResNet-50 backbone, trained on
[GWHS v1.0](../datasets/gwhs.md) and served as one family. **`gwhs-mask2former-structure`** names where
each spikelet sits on the ear; **`gwhs-mask2former-symptom`** names its colour. Both are instance
segmenters: one object in the answer is one instance, with its own box and COCO RLE mask — a
spikelet, or the peduncle the structure head also names — not a class map of the whole ear.

## At a glance

| field | value |
|---|---|
| Task | spikelet instance segmentation on one wheat ear: one id for position, one for symptom |
| Input | a dataset image or upload; no prompt |
| Output | `objects` with `category`, `bbox`, `score`, `area` and a COCO `rle` mask |
| Runs at | shortest side 800 px, longest side at most 1333; masks at your image's size |
| Typical wait | ~0.09 s for a 1 MP frame, ~0.38 s for a 6.8 MP ear |
| License | [MIT / Apache-2.0](#references); the fine-tuned weights declare no separate licence |

![The two GWHS heads on one ear: the image, the structure classes, the symptom classes](../static/images/models/gwhs-mask2former-tasks.jpg)

`gwhs-temp` image 9 (`row` 9): the photograph, `gwhs-mask2former-structure` (7 classes) and
`gwhs-mask2former-symptom` (5 classes). The masks are the models' own COCO RLE, decoded by the client;
each object carries its own outline so neighbouring spikelets stay tellable apart.

### The two ids

| property | `gwhs-mask2former-structure` | `gwhs-mask2former-symptom` |
|---|---|---|
| one object is | one spikelet's place on the ear, or the peduncle | one spikelet's colour class |
| classes | 7 | 5 |
| source vocabulary | the dataset's `category` values | the dataset's `attributes` values |
| upstream test mask AP50 | 79.6 | 88.4 |
| upstream test mask AP50-95 | 55.5 | 63.3 |

Both are the same 44 M parameter network at fp32, fine-tuned for 6,000 iterations from the COCO
instance checkpoint on GWHS v1.0's 2,520 training images, with 540 for validation and 540 for test;
only the class head's width differs. The weights are the upstream repository's own
`R50_structure_all_best.pth` and `R50_symptom_all_best.pth`.

**[Try it](https://api.global-wheat.com/play?model=gwhs-mask2former-structure)** — the picker groups
both ids under **GWHS Mask2Former**, and the second control chooses the symptom head.

## When to use it

**Good at**

- **One ear, every spikelet.** A single-ear photograph from `gwhs`, or your own close-up: one mask
  per spikelet, with a count and an area each.
- **Ear architecture (`structure`).** Which spikelets are terminal, on side 1 or side 2,
  underdeveloped, and where the peduncle is.
- **Disease severity (`symptom`).** The colour class of each spikelet, so the share of bleached,
  brown or blackened area is a per-ear severity figure rather than a judgement.
- **Both heads on one ear.** They answer the same instances with different vocabularies, so pairing
  their masks by IoU gives each spikelet a position and a health class from one pair of calls (see
  [What you can do with it](#what-you-can-do-with-it)).
- **A fast answer.** A single ear is about 0.08 s of model time; the largest published ear is about
  0.2 s.

**Not for**

- **A dense canopy.** A `gwhd` plot frame at `confidence_threshold=0.5` answers very few objects:
  the model was trained on one ear filling the frame, not on a canopy of small heads. Use
  [`sam3.1-meta`](sam3.1-meta.md) for a phrase or a box, or [`gwfss-segformer-b4`](gwfss-segformer-b4.md)
  for organ pixels.
- **A semantic organ map.** There is no background object and no "all head pixels" extent; every
  object is one instance. Use [`gwfss-segformer-b4`](gwfss-segformer-b4.md) or
  [`sprout2-semantic`](sprout.md) for class maps.
- **A head count in a plot.** Counting the answer counts the spikelets one frame resolved, which is
  not a plot-level count.
- **A score on `gwhs-temp`.** Ten development images. The released `gwhs` is one `train` split, so a
  score measured there is a training score.

**Limits**

- **Fixed vocabularies.** There is no `prompt`: the class list is the checkpoint's, and a query
  parameter the model does not declare is a `400` rather than being ignored.
- **One threshold.** `confidence_threshold` filters the answer; it does not change what the network
  computed and it cannot fix a domain the model was not trained on.
- **At most 100 instances per image**, the query set's width. A dense frame is capped there before
  the threshold is applied.
- **At most 30 megapixels per upload.** A larger frame is refused with a `400` naming the limit; the
  network discards detail above 1333 px on the long side anyway.
- **Duplicates are kept.** The model can predict the same spikelet twice, under one class or two,
  and the answer carries both entries (see [Using it](#using-it)).
- **The two heads do not agree on the count.** `symptom` excludes the peduncle and every spikelet
  whose symptom label is absent or ambiguous, so its objects are a subset of `structure`'s
  spikelets.

## Call it

With the client from [Clients](../api/clients/index.md) set up, or the `API` and `KEY` variables from [Raw HTTP](../api/http/index.md#five-calls):

=== "Python"

    ```python
    structure = client.predict("gwhs-mask2former-structure", "gwhs", 3440)
    symptom = client.predict("gwhs-mask2former-symptom", "gwhs", 3440)
    ```

=== "JavaScript"

    ```js
    const structure = await client.predict("gwhs-mask2former-structure", "gwhs", 3440);
    const symptom = await client.predict("gwhs-mask2former-symptom", "gwhs", 3440);
    ```

=== "Java"

    ```java
    Map<String, Object> structure = client.predict("gwhs-mask2former-structure", "gwhs", 3440);
    Map<String, Object> symptom = client.predict("gwhs-mask2former-symptom", "gwhs", 3440);
    ```

=== "HTTP"

    ```bash
    curl -s -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
      -d '{"dataset": "gwhs", "row": 3440}' \
      "$API/models/gwhs-mask2former-structure/predict"

    curl -s -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
      -d '{"dataset": "gwhs", "row": 3440}' \
      "$API/models/gwhs-mask2former-symptom/predict"
    ```

`gwhs` image 3440 (`row` 3440) is the release's copy of the development sample's image 9, so the two
calls answer the ear the figure uses.

## Parameters

Both ids declare the same one parameter, and it rides in the **query string** beside the address:

<!-- The tables below are written from the recorded GET /models answer; see docs/scripts/make_models.py. -->

### `gwhs-mask2former-structure`

<!-- parameters:gwhs-mask2former-structure:start -->
| parameter | default | accepts | what it does |
|---|---|---|---|
| `confidence_threshold` | `0.5` | `0` – `1` | Keep an instance only when its score is greater than this. 0.5 is the trained models' published operating point; lower it to see weaker predictions. |
<!-- parameters:gwhs-mask2former-structure:end -->

### `gwhs-mask2former-symptom`

<!-- parameters:gwhs-mask2former-symptom:start -->
| parameter | default | accepts | what it does |
|---|---|---|---|
| `confidence_threshold` | `0.5` | `0` – `1` | Keep an instance only when its score is greater than this. 0.5 is the trained models' published operating point; lower it to see weaker predictions. |
<!-- parameters:gwhs-mask2former-symptom:end -->

`confidence_threshold` is the upstream's own operating point: the repository reports its results at
`score > 0.5`, and `0.5` is the default here. It is a filter applied after the network has produced
its masks, so the threshold never changes a mask's shape, only whether it appears in `objects`. A
value outside `0`–`1` is a `400`.

There is no `imgsz`, no `prompt` and no class list: the resize is fixed by the model, and the
vocabulary by the checkpoint.

## Using it

### The class vocabularies

`gwhs-mask2former-structure` answers the dataset's `category` strings. One object is one spikelet, or
the peduncle:

| `category` | what it names |
|---|---|
| `spikelet_-_side1` | a spikelet on one face of the ear |
| `spikelet_-_side2` | a spikelet on the other face |
| `spikelet_-_terminal` | the terminal spikelet at the tip |
| `spikelet_-_terminal_underdeveloped` | an underdeveloped terminal spikelet |
| `spikelet _-_underdeveloped_side1` | an underdeveloped spikelet on side 1 |
| `spikelet _-_underdeveloped_side2` | an underdeveloped spikelet on side 2 |
| `peduncle` | the stalk below the ear, not a spikelet |

`gwhs-mask2former-symptom` answers the dataset's `attributes` strings:

| `category` | what it names |
|---|---|
| `Green-Spikelet` | green, with no visible symptom |
| `Bleached-Spikelet` | bleached |
| `Bleached-spikelet-black-spots` | bleached with black spots |
| `Brown-Spikelet` | brown |
| `Blackened-Spikelet` | blackened |

**Spell these strings exactly.** The upstream vocabulary is not normalised: two structure classes
carry a space before the hyphen (`spikelet _-_underdeveloped_side1`, `spikelet _-_underdeveloped_side2`),
while the other five do not; the symptom names are capitalised, and one is not
(`Bleached-spikelet-black-spots`). A comparison written from the pattern of the other names silently
matches nothing, and a case-insensitive one folds classes the model keeps apart.

### Tuning the threshold

- **A crowded or partly occluded ear:** lower it, to about `0.3`–`0.5`, to keep the spikelets the
  model is less sure about. Expect more duplicates and a lower precision.
- **A clean single ear:** `0.5`, the upstream operating point, is the place to start; raise it toward
  `0.7` if the answer carries entries that are clearly not spikelets.
- **A dense `gwhd` canopy:** no value fixes it. The threshold changes which instances survive; it
  does not add resolution to heads the network never learned to separate.

### Duplicates and overlapping predictions

The query set can answer the same spikelet twice, under one class or under two. Both entries are
kept: the contract has no merge rule, and merging in the gateway would hide the model's own
uncertainty. For a count that must be one per spikelet, deduplicate by **mask** IoU and keep the
higher score. A box IoU is not a substitute: two spikelets on opposite faces of a tall ear can share
a box and never share a pixel.

Deduplicate before pairing the two heads, or one duplicate will pair twice and inflate the symptom
count.

### Pairing the two heads

Run both ids on the same image. The two heads see the same instances with different vocabularies, so
the symptom answer can be attached to the structure answer by mask IoU. The symptom set is smaller:
there is no peduncle, and no spikelet whose symptom label is missing or ambiguous. Some structure
entries therefore have no match; report them separately rather than calling them healthy.

### Your own photograph

An upload takes the same parameters and answers the same shape:
`client.predict_file("gwhs-mask2former-structure", "ear.jpg")`. The 30-megapixel ceiling applies, and
the client pre-resizes an upload's longest side to the declared `1333`.

## What comes back

One object per instance, in the same shape a dataset's annotations arrive in:

- **`category`** is one of the seven structure strings or five symptom strings above.
- **`bbox`** is `[x, y, width, height]` in your image's pixels, measured from the mask. It is the
  mask's own extent, so the box cannot disagree with the mask beside it.
- **`score`** is the instance's confidence in `0`–`1`; `confidence_threshold` filters on it.
- **`area`** is the decoded mask's pixel count.
- **`rle`** is COCO's compressed counts at the image's `[height, width]`. The client decodes it to a
  row-major `mask` and keeps the raw `rle` beside it, so `area` stays checkable.
- **`resolution_used`** is `1333`, the published long-side resize. The masks are upsampled back to
  your image, so `area` is in your pixels, not the network's.

`objects` is empty when the ear resolves to no instance above the threshold. The envelope and
`computed_by` are the shared ones.

## What you can do with it

### One spikelet's position and health, from one pair of calls

The two heads answer the same instances, so one pass over both answers gives each spikelet a position
and a symptom: a count per structure class, and a severity share per ear. This is ordinary NumPy over
the decoded masks; nothing is sent but the two calls.

```python
from collections import Counter

import numpy as np


def iou(left, right):
    """Intersection over union of two masks of the same image."""
    union = np.logical_or(left, right).sum()
    return np.logical_and(left, right).sum() / union if union else 0.0


def deduplicate(objects, overlap=0.5):
    """Keep the higher-scoring entry when two masks cover the same spikelet."""
    kept = []
    for obj in sorted(objects, key=lambda entry: entry["score"], reverse=True):
        if all(iou(obj["mask"], other["mask"]) < overlap for other in kept):
            kept.append(obj)
    return kept


# gwhs image 3440 is the release's copy of sample image 9, the ear in the figure.
structure = deduplicate(
    client.predict("gwhs-mask2former-structure", "gwhs", 3440)["objects"]
)
symptom = deduplicate(
    client.predict("gwhs-mask2former-symptom", "gwhs", 3440)["objects"]
)

spikelets = [obj for obj in structure if obj["category"] != "peduncle"]
print(f"{len(spikelets)} spikelets, {len(symptom)} symptom instances")

# Attach the symptom mask each spikelet overlaps most; 0.3 is a starting point.
pairs = []
for spikelet in spikelets:
    match, best = None, 0.3
    for spot in symptom:
        overlap = iou(spikelet["mask"], spot["mask"])
        if overlap >= best:
            match, best = spot, overlap
    pairs.append((spikelet, match))

matched = sum(spot is not None for _, spot in pairs)
print(f"{matched} spikelets have a symptom match")
print("positions:", dict(Counter(obj["category"] for obj, _ in pairs)))
print("symptoms: ", dict(Counter(spot["category"] for _, spot in pairs if spot)))

green = sum(spot["area"] for _, spot in pairs if spot and spot["category"] == "Green-Spikelet")
matched_area = sum(spot["area"] for _, spot in pairs if spot)
if matched_area:
    print(f"green share of matched spikelet area: {green / matched_area:.1%}")
```

Three choices the example makes, and why:

- **Deduplication is by mask IoU, not by box.** Two spikelets on opposite faces of a tall ear can
  share a box and never share a pixel; a box-based rule would delete a real instance. `0.5` is a
  starting point, not a constant of the model.
- **The pairing threshold is separate from `confidence_threshold`.** One decides which instances
  survive; the other decides whether two surviving masks are the same object. Lower the second if
  the two heads disagree about boundaries.
- **The green share is over matched symptom objects only**, not the ear's area: a spikelet the
  symptom head did not label, and a symptom object that matched no spikelet, are both outside it.
  Report the unmatched share beside the number rather than reading it as health.

## Performance

### Quality

The upstream repository reports these on its own 540-image test split, at the default `score > 0.5`:

| id | classes | Precision | Recall | mask AP50 | mask AP50-95 |
|---|---|---|---|---|---|
| `gwhs-mask2former-structure` | 7 | 64.8 | 82.6 | 79.6 | 55.5 |
| `gwhs-mask2former-symptom` | 5 | 75.9 | 88.5 | 88.4 | 63.3 |

These are the checkpoints' own numbers, not a measurement of this container: the container adds
geometry and a socket, not accuracy. Both favour recall over precision, so read a count as an upper
bound before deduplication, and expect some false positives on a crowded ear.

### Speed

| frame | megapixels | warm latency |
|---|---|---|
| 1024×1024, a `gwhd`-sized frame | 1.05 | 93 ms |
| 667×2182, a `gwhs` ear | 1.46 | 127 ms |
| 2048×2048 | 4.19 | 176 ms |
| 1601×4263, the largest published ear | 6.83 | 377 ms |
| 3712×6754, the largest GWHS test image | 25.07 | 1.23 s |

One call is ~0.09–0.38 s on an RTX 3090 (fp32, default threshold) for frames up to 6.8 MP, and ~1.2 s
at 25 MP, with the gateway's round trip and dataset image fetch on top. The frame is resized to a
1333-pixel long side, so a larger upload buys no detail above that, only more mask encoding time.

## References

- **Paper** — Cheng et al., “Masked-attention Mask Transformer for Universal Image Segmentation,”
  CVPR 2022. [arXiv:2112.01527](https://arxiv.org/abs/2112.01527)
- **Code** — [facebookresearch/Mask2Former](https://github.com/facebookresearch/Mask2Former), with
  [Detectron2](https://github.com/facebookresearch/detectron2) for the training recipe and the
  test-time resize.
- **Weights** — the GWHS fine-tunes in
  [KevinCaffe/GWHS_BioHackthon](https://huggingface.co/KevinCaffe/GWHS_BioHackthon) at commit
  `a441f11a`: `R50_structure_all_best.pth` (7 classes) and `R50_symptom_all_best.pth` (5 classes),
  both fp32.
- **License** — [MIT](https://github.com/facebookresearch/Mask2Former/blob/main/LICENSE) for
  Mask2Former and [Apache-2.0](https://github.com/facebookresearch/detectron2/blob/main/LICENSE) for
  Detectron2. The fine-tuned GWHS checkpoints declare no separate licence.
