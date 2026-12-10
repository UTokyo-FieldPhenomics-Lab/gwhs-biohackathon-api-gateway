# GWHS Head View Classifier

<!-- models: gwhs-head-view-cls -->

**`gwhs-head-view-cls`** names the view of **one wheat head**: `side_view`, `frontal_view` or
`intermediate_view`. It is a ResNet18 classifier fine-tuned on [GWHS v1.0](../datasets/gwhs.md), not a
detector and not a segmenter — it answers one label for the crop it is given, with the probability of
every class. It is the cheap first question before a structure model: is this ear a profile the
profile-only segmenter learned, or does it need the all-views one?

## At a glance

| field | value |
|---|---|
| Task | wheat-head view classification: `side_view`, `frontal_view` or `intermediate_view` |
| Input | one ear — a dataset image or upload; no prompt |
| Output | `label`, `confidence` and `scores` for all three classes; `objects` is empty |
| Runs at | 320 px square, letterboxed |
| Typical wait | ~15 ms for a 320 px crop; ~60 ms for a 2048 px photograph |
| License | [BSD-3-Clause](#references) for torchvision's ResNet18; the fine-tuned weights declare no separate licence |

![Three single ears and the classifier's answer to each: the label, its confidence, and a bar per class](../static/images/models/gwhs-head-view-cls.jpg)

`gwhs-temp` images 0, 1 and 9 (`row` 0, 1 and 9), one per class, each a single call at the declared
default: `frontal_view` at 0.999, `intermediate_view` at 0.939, `side_view` at 0.994. Each panel is the
image the request carried and the answer it got; the bars are the `scores` the model sent, not a
second computation. The classifier sees the whole image letterboxed to 320 × 320, so a tall ear is
padded rather than cropped.

**[Try it](https://api.global-wheat.com/play?model=gwhs-head-view-cls)** — the model is already
selected, with a published ear on the picture and the label and its three probabilities above it.

## When to use it

**Good at**

- **Routing a single ear to the right structure model.** `yolo11x-head-structure-seg-sideviews` was
  trained on profile ears only; `gwhs-mask2former-structure` and
  `yolo11x-head-structure-seg-allviews` answer every view. A `side_view` label says the narrower
  fine-tune is applicable; a frontal or intermediate label says to use an all-views model.
- **Sorting detector crops.** A canopy detector answers dozens of boxes; cropping each and asking for
  a view puts every head in a batch into one of three piles before the expensive per-ear calls.
- **Checking a batch.** Count how many ears of a delivery are profile, frontal or oblique in one cheap
  pass, instead of reading them by eye.
- **A fast first answer.** One 320-pixel pass, a label and three numbers; no mask to encode and no
  object list to page through.

**Not for**

- **A whole plot frame or a canopy photograph.** The model learned one head filling its crop. A
  `gwhd` frame of forty small heads is outside that domain: run a detector first, then classify each
  crop ([`yolo11l-head-detect`](yolo.md) for recall, or `yolo11x-head-detect` for the strict
  baseline).
- **Counting heads.** It returns one label for the picture; it cannot say how many heads are in it.
  Use a detector, or [`tasselnetv4`](tasselnetv4.md) for exemplar counting.
- **Spikelet geometry.** There is no mask, box or class per spikelet. Use
  [`gwhs-mask2former-structure`](gwhs-mask2former.md) or a [YOLO segmenter](yolo.md).
- **A symptom.** It answers view only; use [`gwhs-mask2former-symptom`](gwhs-mask2former.md) for
  colour classes.
- **A second opinion on a two-class label.** The checkpoint's vocabulary replaced an earlier
  `others` label with `intermediate_view`; a score from a model that answered `others` is not
  comparable with this one.

**Limits**

- **Three trained classes, and `uncertain` is not a fourth.** `uncertain` appears only when
  `min_confidence` is above `0` and rejects the winning class. The trained label set is
  `side_view`, `frontal_view`, `intermediate_view`.
- **The crop should be one head.** A box that clips the ear, or one that carries two heads, is not
  what the checkpoint was trained on; the label is then a statement about the crop, not about a head.
- **320 px square.** A larger upload is resized before the network sees it, so it buys no detail; a
  smaller crop is upscaled. The tall aspect of an ear is letterboxed, not stretched.
- **One label is not a measurement.** The validation split reports 74.6 % macro F1 over the three
  classes ([Performance](#quality)); a confident answer is still the model's estimate.
- **No prompt and no `imgsz`.** The vocabulary and the side are the checkpoint's. A query parameter
  the model does not declare is a `400` rather than being ignored.

## Call it

With the client from [Clients](../api/clients/index.md) set up, or the `API` and `KEY` variables from [Raw HTTP](../api/http/index.md#five-calls):

=== "Python"

    ```python
    view = client.predict("gwhs-head-view-cls", "gwhs", 3440)
    print(view["label"], round(view["confidence"], 3))

    rejected = client.predict(
        "gwhs-head-view-cls", "gwhs-temp", 2, min_confidence=0.9,
    )
    print(rejected["label"], round(rejected["confidence"], 3))
    ```

=== "JavaScript"

    ```js
    const view = await client.predict("gwhs-head-view-cls", "gwhs", 3440);
    console.log(view.label, view.confidence.toFixed(3));

    const rejected = await client.predict("gwhs-head-view-cls", "gwhs-temp", 2, {
      min_confidence: 0.9,
    });
    console.log(rejected.label, rejected.confidence.toFixed(3));
    ```

=== "Java"

    ```java
    Map<String, Object> view = client.predict("gwhs-head-view-cls", "gwhs", 3440);
    Map<String, Object> rejected = client.predict(
        "gwhs-head-view-cls", "gwhs-temp", 2,
        Map.of("min_confidence", 0.9));
    ```

=== "HTTP"

    ```bash
    curl -s -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
      -d '{"dataset": "gwhs", "row": 3440}' \
      "$API/models/gwhs-head-view-cls/predict"

    curl -s -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
      -d '{"dataset": "gwhs-temp", "row": 2}' \
      "$API/models/gwhs-head-view-cls/predict?min_confidence=0.9"
    ```

`gwhs` image 3440 (`row` 3440) is the release's copy of the development sample's image 9, the profile
ear in the figure; it answers `side_view` at 0.994. `gwhs-temp` image 2 is the borderline ear: it
answers `side_view` at 0.687 with `intermediate_view` at 0.312, so at `min_confidence=0.9` the label
becomes `uncertain`, with both numbers still in the answer.

## Parameters

One parameter, and it rides in the **query string** beside the address:

<!-- parameters:start -->
| parameter | default | accepts | what it does |
|---|---|---|---|
| `min_confidence` | `0` | `0` – `1` | Treat a prediction as rejected when the winning class's probability is below this. The answer then says label `uncertain`, and still carries the confidence and the full score distribution. |
<!-- parameters:end -->

The default `0` never rejects: `label` is always the highest-scoring class. Raise it when the label
feeds an automatic decision — routing an ear to the profile-only segmenter, say — so an ambiguous crop
is held for a person instead of being sent down the wrong branch. `0.6`–`0.9` is a starting range; the
right value depends on how much a wrong route costs. A value outside `0`–`1` is a `400`.

There is no `imgsz`, no `prompt` and no class list: the resize is fixed by the checkpoint, and the
vocabulary by the training data.

## Using it

### The three classes

| `label` | what it names |
|---|---|
| `side_view` | the ear in profile, spikelets in two vertical ranks — the view `yolo11x-head-structure-seg-sideviews` learned |
| `frontal_view` | the ear face-on, spikelets across the width |
| `intermediate_view` | an oblique ear between the two; a trained class, not a catch-all |

`intermediate_view` is the checkpoint's third class, served with the other two and reported with its
own probability. It is not a refusal: a model that answers `intermediate_view` is naming a view it
learned. Only `uncertain` is a refusal, and only `min_confidence` produces it.

### Detector, classifier, segmenter

The chain a plot photograph needs: find the heads, crop each one, ask its view, then send only the
crops a structure model is suited to. The classifier takes the crop as bytes; no file has to be
written.

```python
import io

from PIL import Image

photo = Image.open(io.BytesIO(client.image_bytes("gwhd", 4)))
heads = client.predict("yolo11x-head-detect", "gwhd", 4, imgsz=1024)["objects"]

for index, head in enumerate(heads[:12]):
    x, y, width, height = head["bbox"]
    crop = photo.crop((x, y, x + width, y + height))
    buffer = io.BytesIO()
    crop.save(buffer, format="JPEG", quality=95)

    view = client.predict_file("gwhs-head-view-cls", buffer.getvalue())
    print(index, view["label"], round(view["confidence"], 3))
```

A `side_view` crop can go to `yolo11x-head-structure-seg-sideviews` for left/right symmetry; a
frontal or intermediate crop belongs to `yolo11x-head-structure-seg-allviews` or
[`gwhs-mask2former-structure`](gwhs-mask2former.md). A crop the classifier calls `uncertain` is the
one to look at, not to route.

The crop's box is the detector's, so a head clipped by its own box is classified as clipped. Pad the
box by a few pixels when the detector's boxes sit tight, or crop from an annotation's mask extent
where one exists.

### Rejecting an unsure answer

`min_confidence` changes the label, not the underlying answer. On the borderline ear above,
`confidence` stays 0.687 and `scores` keeps all three probabilities; only `label` becomes `uncertain`.
That means a caller can log the rejection and still sort by the distribution, and a human reviewer
sees the two close classes rather than a bare refusal.

Do not use `min_confidence` to make the model more accurate. It cannot change which class won; it
only decides whether the answer is reported or held.

## What comes back

A classification answer: a label for the whole picture, its probability, and the distribution.

```json
{"model": "gwhs-head-view-cls", "resolution_used": 320,
 "objects": [],
 "label": "side_view",
 "confidence": 0.994,
 "scores": {"side_view": 0.994, "frontal_view": 0.002, "intermediate_view": 0.004},
 "computed_by": {"machine": "…", "dtype": "float32"}}
```

- **`label`** is the winning class, or `uncertain` when `min_confidence` rejected it.
- **`confidence`** is the winning class's probability in `0.0`–`1.0`; on an `uncertain` answer it is
  the probability that was rejected.
- **`scores`** carries every class's probability under the model's own names. The gateway relays the
  distribution as the backend wrote it and does not renormalise or recompute it.
- **`objects`** is present and empty, so one client parses this answer and a segmenter's with the same
  code.
- **`resolution_used`** is `320`, the square the network ran at. It does not change with the upload's
  size.
- **`computed_by`** names the machine and the runtime that answered. The envelope, `cached` and
  `warnings` are the shared ones.

The wire contract for classification answers is on
[Raw HTTP § Classification results](../api/http/index.md#classification-results); the clients pass
`label`, `confidence` and `scores` through unchanged.

## Performance

### Quality

The checkpoint's validation split — one unified three-class split, not a two-class relabel — reports
**74.6 % macro F1** over `side_view`, `frontal_view` and `intermediate_view`. Macro F1 averages the
three classes equally, so every class counts the same in the figure.

That is the checkpoint's own validation figure, not a measurement of this container: the container
adds a resize and a socket, not accuracy. Read a single label as the model's estimate, and use
`min_confidence` when a wrong route costs more than a held answer.

### Speed

| input | warm latency |
|---|---|
| 320 × 320 crop | 12 ms |
| 2048 × 2048 photograph | 61 ms |

The pass is a 320-pixel square after letterboxing, so a larger upload spends its extra time in the
resize, not in the network; upload and round trip sit on top of both figures.

## References

- **Paper** — He, Zhang, Ren and Sun, “Deep Residual Learning for Image Recognition,” CVPR 2016.
  [arXiv:1512.03385](https://arxiv.org/abs/1512.03385) ·
  [doi:10.1109/CVPR.2016.90](https://doi.org/10.1109/CVPR.2016.90)
- **Code** — [`torchvision.models.resnet18`](https://github.com/pytorch/vision/blob/main/torchvision/models/resnet.py),
  the upstream implementation the checkpoint was fine-tuned from.
- **Weights** — the GWHS consortium's ResNet18 view classifier, experiment `A_mask`
  (`restnet18-view-cls.pt`, 44,781,963 B), trained with the three view classes this page names. The
  checkpoint is private; no public download is offered.
- **License** — [BSD-3-Clause](https://github.com/pytorch/vision/blob/main/LICENSE) for torchvision's
  ResNet18 implementation. The fine-tuned GWHS weights carry no separate public distribution licence
  yet.
