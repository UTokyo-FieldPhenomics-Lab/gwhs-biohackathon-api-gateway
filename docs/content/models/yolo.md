# YOLO

<!-- models: yolo11x-head-structure-seg-allviews yolo11x-head-structure-seg-sideviews yolo11x-head-detect yolo26m-head-detect yolo11l-head-detect -->

Five fine-tunes of [Ultralytics YOLO](https://docs.ultralytics.com/models/yolo11/), served as one
family over two tasks and two annotations:

- **`yolo11l-head-detect`**, **`yolo11x-head-detect`** and **`yolo26m-head-detect`** find the heads
  themselves. All three are trained on [GWHD 2021](../datasets/gwhd.md), answer one class,
  `wheat_head`, and return one box per head in a canopy photograph.
- **`yolo11x-head-structure-seg-allviews`** and **`yolo11x-head-structure-seg-sideviews`** describe one
  ear. Both are trained on [GWHS v1.0](../datasets/gwhs.md) and answer one instance per spikelet — or
  the peduncle — in the dataset's seven structure classes, with a box and a COCO RLE mask each.

The detectors are the ones to reach for when the question is *how many heads are in this plot frame*.
The segmenters answer *where on this ear is each spikelet*, in the same vocabulary
[`gwhs-mask2former-structure`](gwhs-mask2former.md) uses.

## At a glance

| field | value |
|---|---|
| Task | wheat-head detection in a canopy (`yolo11l-head-detect`, `yolo11x-head-detect`, `yolo26m-head-detect`); spikelet instance segmentation on one ear (`…-allviews`, `…-sideviews`) |
| Input | a dataset image or upload; no prompt |
| Output | detection: `objects` with `category`, `bbox`, `score` and a box `area`, no `rle`; segmentation: the same entry with a mask `area` and a COCO `rle` mask |
| Runs at | 1024 px square, or 640; detection at most 300 objects and 50 MP per upload, segmentation at most 100 objects and 12 MP |
| Typical wait | ~0.02 s (`yolo11l-head-detect`), ~0.033 s (`yolo11x-head-detect`) or ~0.014 s (`yolo26m-head-detect`) for a 1 MP frame at `imgsz=1024`; ~0.03 s for a 1.5 MP ear and ~0.09 s for a 6.8 MP ear for the segmenters |
| License | [AGPL-3.0](#references); the GWHS fine-tunes and `OliviaZum/3DKD-wheat` declare no separate licence |

![The YOLO family's two tasks: head detection in a canopy, and structure segmentation on one ear](../static/images/models/yolo-family.jpg)

`gwhd` image 4 (`row` 4), then the same frame through each detector at `imgsz=1024`,
`confidence_threshold=0.25` — 51 heads from `yolo11l-head-detect`, 43 from `yolo11x-head-detect`, 49
from `yolo26m-head-detect`. Then `gwhs-temp` image 9 (`row` 9), then each segmenter at `imgsz=1024`,
`confidence_threshold=0.35`, with the masks decoded by the client and coloured by the structure
vocabulary. A canopy's boxes are drawn without a label each because forty overlapping tags are not
readable; the panel title counts them.

### The five ids

Two tasks, five checkpoints. The detectors first, because detection is the shallower answer: one
class, one box per head, no mask.

| property | `yolo11l-head-detect` | `yolo11x-head-detect` | `yolo26m-head-detect` |
|---|---|---|---|
| base graph | YOLO11l | YOLO11x | YOLO26m |
| parameters | 25.3 M | 56.9 M | 21.8 M |
| trained on | GWHD 2021 at 1024 px, 40 epochs, [ETH Zurich study](https://arxiv.org/abs/2605.20940) | GWHD 2021 at 640 px, 140 epochs | GWHD 2021 at 640 px, 121 epochs |
| one object is | one wheat head | the same | the same |
| classes | 1 (`wheat_head`) | 1 (`wheat_head`) | 1 (`wheat_head`) |
| official test, mAP@50 / mAP@50-95, 1024 | 89.74 / 54.24 | 75.06 / 37.66 | 71.84 / 36.07 |
| measured wait, 1 MP frame at 1024 | 20 ms | 33 ms | 14 ms |

`yolo11x` and `yolo26m` were trained and evaluated by
[DetectionBench](https://github.com/dronefreak/DetectionBench) with one recipe on the same GWHD 2021
split, so their numbers are directly comparable. `yolo11l` comes from a separate fine-tune trained
natively at 1024 px; it scores highest, but its training split is not published, so
[Performance](#quality-and-ranking) quotes it as practical quality rather than as a domain-disjoint
leaderboard entry.

The segmenters are the deeper answer: one instance per spikelet, seven classes, and a mask each.

| property | `yolo11x-head-structure-seg-allviews` | `yolo11x-head-structure-seg-sideviews` |
|---|---|---|
| one object is | one spikelet's place on the ear, or the peduncle | the same |
| classes | 7 | 7 |
| trained on | all 3,600 GWHS v1.0 images: 2,520 train / 540 val / 540 test, `frontal_view` and `side_view` | the 1,592 images tagged `side_view`: 1,121 train / 246 val / 225 test |
| own test mask AP50 / AP50-95 | 81.5 / 53.9 | — (its test split is the common one below) |
| common 225-image side-view test, mask AP50 / AP50-95 | 87.4 / 59.2 | 84.0 / 57.3 |
| F1 at the measured operating point | 93.2 at `0.465` | 92.3 at `0.42` |
| left/right asymmetry MAE | 0.644 | 0.613 |

Both are the same 62 M parameter network at the same 1024-pixel square, so the class list, the
parameters and the answer shape are identical; only the training images differ. `allviews` is the
default: it scores higher on every view, including the common side-view set, and it answers a frontal
photograph as well. `sideviews` is for one question — left/right symmetry on a profile ear — where its
narrower training set buys a lower asymmetry error and 90.2 % of ears agreeing to within one spikelet,
against 87.1 %.

**[Try a detector](https://api.global-wheat.com/play?model=yolo11l-head-detect)** ·
**[try a segmenter](https://api.global-wheat.com/play?model=yolo11x-head-structure-seg-allviews)** —
the picker groups all five ids under **YOLO**, and the second control chooses the checkpoint.

## When to use it

**Good at**

- **Counting heads in a canopy.** Any of the three detectors answers one box per head on a `gwhd`
  frame or your own plot photograph, and `len(objects)` is the count.
- **Dense small objects.** The detectors learned from a dataset whose frames hold ~45 heads on
  average and up to 129, with roughly half the boxes under 0.5 % of the image.
- **One ear, every spikelet.** A single-ear photograph from `gwhs`, or your own close-up: one mask
  per spikelet from either segmenter, with a count and an area each.
- **The GWHS structure vocabulary.** The seven strings are the dataset's own `category` values, so a
  prediction compares directly with a `gwhs` annotation, or with a
  [`gwhs-mask2former-structure`](gwhs-mask2former.md) mask, without a mapping table.
- **Choosing speed against quality.** The three detectors share a contract and differ in size,
  training side and provenance, so the same call measures all three.
- **A one-stage answer.** One forward pass, no query set, no prompt.

**Not for**

- **Spikelet structure from a detector.** `yolo11l-head-detect`, `yolo11x-head-detect` and
  `yolo26m-head-detect` know one class, `wheat_head`: there is no spikelet, no peduncle and no side.
  Use a segmenter or [`gwhs-mask2former-structure`](gwhs-mask2former.md).
- **Canopy counts from a segmenter.** The GWHS fine-tunes were trained on one ear filling the frame.
  A `gwhd` plot frame answers very few objects. Use a detector, or
  [`sam3.1-meta`](sam3.1-meta.md) / [`wevisone-vl-4b`](wevisone-vl-4b.md) for prompted instances.
- **An instance mask from a detector.** The GWHD answer is a box. Use [`sam3.1-meta`](sam3.1-meta.md),
  [`wevisone-vl-4b`](wevisone-vl-4b.md) or [`sprout2-instance`](sprout.md) when the mask is the point.
- **A semantic organ map.** There is no background object and no "all head pixels" extent; every
  object is one instance. Use [`gwfss-segformer-b4`](gwfss-segformer-b4.md) or
  [`sprout2-semantic`](sprout.md) for class maps.
- **A symptom.** This family answers structure only; there is no colour class. Use
  [`gwhs-mask2former-symptom`](gwhs-mask2former.md) for the symptom vocabulary.
- **A frontal ear through `sideviews`.** Its training images are all tagged `side_view`, so a frontal
  photograph is outside the set it learned from. Use `allviews`.
- **A score on `gwhs-temp` or `gwhs`.** Ten development images, and the released `gwhs` is one
  `train` split, so a score measured there is a training score.

**Limits**

- **A fixed vocabulary.** There is no `prompt`: the class list is the checkpoint's, and a query
  parameter the model does not declare is a `400` rather than being ignored.
- **One threshold.** `confidence_threshold` filters the answer; it cannot add resolution to heads or
  spikelets the network never learned to separate.
- **`imgsz` is 640 or 1024.** 1024 is the default and the ceiling; a larger value runs at 1024 and
  says so in `warnings`. There is no 1280 run of these images.
- **At most 100 objects for a segmenter, 300 for a detector.** The cap is applied before the
  threshold, so a dense frame is truncated rather than refused.
- **At most 12 megapixels per upload for a segmenter, 50 for a detector.** A larger frame is refused
  with a `400` naming the limit.
- **A detector's `area` is box area.** It is `width × height`, not the pixels a head covers; there is
  no mask to count. A segmenter's `area` is its mask's pixel count.
- **Axis-aligned boxes only.** A detector answers `bbox`, not an oriented box or a rotation.
- **`sideviews` is not a cheaper call.** It is the same network at the same side; it is a narrower
  training set, not a smaller model. Between the detectors, `yolo26m-head-detect` is the cheaper one.
- **One score is not a leaderboard entry.** `yolo11l-head-detect` learned from an unpublished split
  of GWHD 2021, so its test score measures this deployment in practice, not a domain-disjoint
  comparison. [Performance](#quality-and-ranking) says what that changes.

## Call it

With the client from [Clients](../api/clients/index.md) set up, or the `API` and `KEY` variables from [Raw HTTP](../api/http/index.md#five-calls):

=== "Python"

    ```python
    heads = client.predict(
        "yolo11x-head-detect", "gwhd", 4,
        imgsz=1024, confidence_threshold=0.25,
    )
    spikelets = client.predict(
        "yolo11x-head-structure-seg-allviews", "gwhs", 3440,
        imgsz=1024, confidence_threshold=0.35,
    )
    ```

=== "JavaScript"

    ```js
    const heads = await client.predict(
      "yolo11x-head-detect", "gwhd", 4,
      {imgsz: 1024, confidence_threshold: 0.25},
    );
    const spikelets = await client.predict(
      "yolo11x-head-structure-seg-allviews", "gwhs", 3440,
      {imgsz: 1024, confidence_threshold: 0.35},
    );
    ```

=== "Java"

    ```java
    Map<String, Object> heads = client.predict(
        "yolo11x-head-detect", "gwhd", 4,
        Map.of("imgsz", 1024, "confidence_threshold", 0.25));
    Map<String, Object> spikelets = client.predict(
        "yolo11x-head-structure-seg-allviews", "gwhs", 3440,
        Map.of("imgsz", 1024, "confidence_threshold", 0.35));
    ```

=== "HTTP"

    ```bash
    curl -s -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
      -d '{"dataset": "gwhd", "row": 4}' \
      "$API/models/yolo11x-head-detect/predict?imgsz=1024&confidence_threshold=0.25"

    curl -s -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
      -d '{"dataset": "gwhs", "row": 3440}' \
      "$API/models/yolo11x-head-structure-seg-allviews/predict?imgsz=1024&confidence_threshold=0.35"
    ```

`gwhd` image 4 (`row` 4) is the canopy the figure uses. `gwhs` image 3440 (`row` 3440) is the
release's copy of the development sample's image 9, so the second call answers the ear the figure
uses. Swap the id for `yolo11l-head-detect`, `yolo26m-head-detect` or
`yolo11x-head-structure-seg-sideviews` to compare checkpoints on the same address.

## Parameters

All five ids declare the same two parameters, and they ride in the **query string** beside the
address:

<!-- The tables below are written from the recorded GET /models answer; see docs/scripts/make_models.py. -->

### `yolo11l-head-detect`

<!-- parameters:yolo11l-head-detect:start -->
| parameter | default | accepts | what it does |
|---|---|---|---|
| `confidence_threshold` | `0.25` | `0` – `1` | How sure the model must be before it reports an object. |
| `imgsz` | `1024` | `640`, `1024`; a larger value runs at `1024` | The square side the network runs at. A smaller one is faster and worse on small objects; a larger one runs at the ceiling and says so in `warnings`. |
<!-- parameters:yolo11l-head-detect:end -->

### `yolo11x-head-detect`

<!-- parameters:yolo11x-head-detect:start -->
| parameter | default | accepts | what it does |
|---|---|---|---|
| `confidence_threshold` | `0.25` | `0` – `1` | How sure the model must be before it reports an object. |
| `imgsz` | `1024` | `640`, `1024`; a larger value runs at `1024` | The square side the network runs at. A smaller one is faster and worse on small objects; a larger one runs at the ceiling and says so in `warnings`. |
<!-- parameters:yolo11x-head-detect:end -->

### `yolo26m-head-detect`

<!-- parameters:yolo26m-head-detect:start -->
| parameter | default | accepts | what it does |
|---|---|---|---|
| `confidence_threshold` | `0.25` | `0` – `1` | How sure the model must be before it reports an object. |
| `imgsz` | `1024` | `640`, `1024`; a larger value runs at `1024` | The square side the network runs at. A smaller one is faster and worse on small objects; a larger one runs at the ceiling and says so in `warnings`. |
<!-- parameters:yolo26m-head-detect:end -->

### `yolo11x-head-structure-seg-allviews`

<!-- parameters:yolo11x-head-structure-seg-allviews:start -->
| parameter | default | accepts | what it does |
|---|---|---|---|
| `confidence_threshold` | `0.35` | `0` – `1` | How sure the model must be before it reports an object. |
| `imgsz` | `1024` | `640`, `1024`; a larger value runs at `1024` | The square side the network runs at. A smaller one is faster and worse on small objects; a larger one runs at the ceiling and says so in `warnings`. |
<!-- parameters:yolo11x-head-structure-seg-allviews:end -->

### `yolo11x-head-structure-seg-sideviews`

<!-- parameters:yolo11x-head-structure-seg-sideviews:start -->
| parameter | default | accepts | what it does |
|---|---|---|---|
| `confidence_threshold` | `0.35` | `0` – `1` | How sure the model must be before it reports an object. |
| `imgsz` | `1024` | `640`, `1024`; a larger value runs at `1024` | The square side the network runs at. A smaller one is faster and worse on small objects; a larger one runs at the ceiling and says so in `warnings`. |
<!-- parameters:yolo11x-head-structure-seg-sideviews:end -->

`imgsz` is the square side the network runs at, and the two values are the ones this deployment
measured. A larger value is not an error: it runs at `1024` and says so in `warnings`. A smaller one is
faster and worse on small objects.

`confidence_threshold` is the same name and the same bounds every object-answering model here
publishes. The detectors default to `0.25`, the operating point the training repository's own
inference example publishes; raise it toward `0.35`–`0.5` for fewer, surer boxes. The segmenters
default to `0.35`, a little below either id's measured F1 operating point, so a count starts on the
recall side; raise it toward `0.42`–`0.47`.

## Using it

### Choosing the task

- **A plot frame, a canopy, a drone or phone photo of many heads:** a detector. `gwhd` is its
  training domain, and the answer is boxes.
- **One ear on a bench:** a segmenter. `gwhs` is its training domain, and the answer is a mask per
  spikelet.
- **Both on one image:** call each. The two tasks share the envelope, not the object shape.

### Choosing between the detectors

- **Practical canopy inference: `yolo11l-head-detect` at `1024`.** It has the highest recall and the
  best average domain accuracy of the three in this deployment's measurement on the official test
  split, at ~20 ms a frame. Its training split is unpublished, so the score is a measure of how well
  it works on pictures like GWHD's, not a domain-disjoint one; check a few of your own frames before
  trusting a total.
- **A strict domain-disjoint GWHD 2021 baseline: `yolo11x-head-detect` at `1024`.** It is the most
  accurate of the two checkpoints that learned only from the official training split (`75.06` mAP@50,
  `37.66` mAP@50-95), and it is the number to quote when comparing with published GWHD results.
- **Throughput, or a smaller card: `yolo26m-head-detect`.** At `640` it is the fastest of the three
  (~8 ms) for `72.72` mAP@50, and its `1024` answer is only slower, not better at `50`: it trades
  `0.9` points of mAP@50 for tighter boxes (`36.07` against `33.10` mAP@50-95) and a higher ADA.
- **Do not mix them in one series.** They are three checkpoints; a count that switches id is not
  comparable across rows, and `yolo11l`'s provenance makes that doubly true.

### Choosing between the segmenters

- **Default: `allviews`.** It has the higher mask AP on the common side-view test (`87.4` against
  `84.0`), and it is the only one of the two trained on frontal ears.
- **Measure symmetry: `sideviews`.** Its left/right asymmetry error is lower (`0.613` against
  `0.644`) and more ears agree to within one spikelet (`90.2 %` against `87.1 %`). That is the one
  question where the profile-only training set pays.
- **Do not compare the two on their own test splits alone.** `allviews` reports on 540 images of both
  views; `sideviews` reports on 225 `side_view` images. The common 225-image set is the row that puts
  them on the same pictures, and it is the one to quote.

### The class vocabulary

A detector answers one string, `wheat_head`. A segmenter answers the dataset's `category` strings.
One object is one spikelet, or the peduncle:

| `category` | what it names |
|---|---|
| `spikelet_-_side1` | a spikelet on one face of the ear |
| `spikelet_-_side2` | a spikelet on the other face |
| `spikelet_-_terminal` | the terminal spikelet at the tip |
| `spikelet_-_terminal_underdeveloped` | an underdeveloped terminal spikelet |
| `spikelet _-_underdeveloped_side1` | an underdeveloped spikelet on side 1 |
| `spikelet _-_underdeveloped_side2` | an underdeveloped spikelet on side 2 |
| `peduncle` | the stalk below the ear, not a spikelet |

**Spell these strings exactly.** The upstream vocabulary is not normalised: two classes carry a space
before the hyphen (`spikelet _-_underdeveloped_side1`, `spikelet _-_underdeveloped_side2`), while the
other five do not. A comparison written from the pattern of the other names silently matches nothing.

### Tuning the threshold

- **A dense or partly occluded canopy:** lower a detector toward `0.15`–`0.2` to keep the heads it is
  less sure about. Expect more false positives; on a frame with forty-odd heads the extra boxes are
  usually the smaller or blurrier ones.
- **A clean plot frame:** `0.25`, the declared default, is the place to start.
- **A crowded or partly occluded ear:** lower a segmenter toward `0.25`–`0.3` to keep the spikelets the
  model is less sure about.
- **A clean single ear:** `0.35`, the declared default, is the place to start; raise it toward the
  measured operating point (`0.42`–`0.47`) when the answer carries entries that are clearly not
  spikelets.
- **A detector on an ear, or a segmenter on a canopy:** no value fixes it. The threshold changes which
  objects survive; it does not add resolution to the wrong task.

### Your own photograph

An upload takes the same parameters and answers the same shape:
`client.predict_file("yolo11l-head-detect", "plot.jpg")` or
`client.predict_file("yolo11x-head-structure-seg-allviews", "ear.jpg")`. The pixel ceiling is the
image's: 50 MP for a detector, 12 MP for a segmenter. The client pre-resizes an upload to the
declared `imgsz`, 1024 by default.

## What comes back

One object per detection or instance, in the same shape a dataset's annotations arrive in. The two
tasks differ in exactly two fields:

- **`category`** is `wheat_head` from a detector, or one of the seven structure strings above from a
  segmenter.
- **`bbox`** is `[x, y, width, height]` in your image's pixels, for both.
- **`score`** is the object's confidence in `0`–`1`; `confidence_threshold` filters on it, for both.
- **`area`** is the box's `width × height` from a detector, and the decoded mask's pixel count from a
  segmenter.
- **`rle`** is present only from a segmenter: COCO's compressed counts at the image's
  `[height, width]`. The client decodes it to a row-major `mask` and keeps the raw `rle` beside it, so
  `area` stays checkable. A detector's object has no `rle` key at all — not an empty one.
- **`resolution_used`** is `1024`, the square the network ran at. A segmenter's masks are upsampled
  back to your image, so its `area` is in your pixels, not the network's; a detector's boxes are
  already in your pixels.

`objects` is empty when nothing passes the threshold — on a frame with no heads, or on an ear the
model resolves to no instance. The envelope and `computed_by` are the shared ones. A client that
decodes masks simply skips the objects that carry none.

## Performance

### Quality and ranking

The three detectors were measured on the same pictures: the official GWHD 2021 `test` split of this
deployment's pinned index — 1,381 images from 18 domains, 67,373 boxes, `max_det=300` — at each id's
two declared sides. Every row below is the same test set, the same annotation and the same scoring
code, so the columns compare models rather than evaluation scripts.

| # | id | `imgsz` | mAP@50 | mAP@50-95 | P@.25 | R@.25 | F1@.25 | ADA@.25 | wait |
|---|---|---|---|---|---|---|---|---|---|
| 1 | `yolo11l-head-detect` * | `1024` | **89.74** | **54.24** | **89.30** | **84.24** | **86.69** | **62.64** | 20 ms |
| 2 | `yolo11l-head-detect` * | `640` | 87.59 | 51.55 | 88.29 | 82.50 | 85.30 | 60.25 | 12 ms |
| 3 | `yolo11x-head-detect` | `1024` | 75.06 | 37.66 | 78.52 | 70.37 | 74.22 | 44.53 | 33 ms |
| 4 | `yolo11x-head-detect` | `640` | 73.51 | 34.90 | 81.15 | 68.45 | 74.26 | 43.29 | 15 ms |
| 5 | `yolo26m-head-detect` | `640` | 72.72 | 33.10 | 78.42 | 67.85 | 72.75 | 40.03 | **8 ms** |
| 6 | `yolo26m-head-detect` | `1024` | 71.84 | 36.07 | 72.67 | 68.60 | 70.58 | 40.88 | 14 ms |

Precision, recall, F1 and ADA are at the deployed default `0.25`; the wait is the network pass on one
1 MP frame, measured on the laboratory RTX 3090. ADA is GWHD's average domain accuracy — AP averaged
over IoU `0.50`–`0.75`, then over the 18 test domains — so one easy domain cannot carry it.

**Read the starred rows with the caveat they carry.** `yolo11l-head-detect` was trained natively at
`1024` px, where both other checkpoints were trained at `640`; 1024 is the dataset's own resolution,
so this is the side it was built for rather than an upsample. It wins on all 18 test domains, and
there is no evidence of image-level memorisation: none of the 1,381 test images has a mean best-IoU
above `0.95`, which is the signature of a model that had seen those exact files. But its training
split (`data/GlobalWheat2021.yaml`) is not published, and its in-training validation mAP@50 was
`97.71` — impossible on the official domain-disjoint validation split. It therefore almost certainly
saw more of GWHD 2021 than the official 3,657-image `train` split, including adjacent or overlapping
domains. The ranking above is the deployment's measurement of the three checkpoints on the official
test pictures; it is **not** a claim that `yolo11l` would keep its 14-point lead over `yolo11x` on a
genuinely held-out domain.

What to take from the table:

- **Best for practical canopy inference:** `yolo11l-head-detect` at `1024`. It has the highest recall
  and ADA across all 18 domains at ~20 ms, and that is the number a head count benefits from.
- **Best strict, domain-disjoint GWHD 2021 baseline:** `yolo11x-head-detect` at `1024`
  (`75.06` / `37.66`). Quote it — not the starred rows — when comparing with published GWHD results.
- **Best speed:** `yolo26m-head-detect` at `640` (`72.72` / `33.10`, ~8 ms). At `1024` it is slightly
  worse at `50` (`71.84`) but better at `50-95` (`36.07`) and ADA, so it is the one id whose higher
  side tightens boxes rather than lifting the head count; `yolo11l` and `yolo11x` improve across the
  board at `1024`.
- **Where all three struggle:** the aerial US plots. On `Terraref_1` and `Terraref_2` the ADA is
  `26.8`–`46.3` for `yolo11l` and `8.4`–`18.0` for `yolo11x` and `yolo26m`. All three score highest
  on the dense close-up plots (`NAU_2`, `NAU_3`, `CIMMYT_2`). A head count on an unfamiliar genotype
  or imaging setup is therefore the case to check against a few annotated frames before trusting the
  total.

The GWHS structure numbers are the two segmenters' own: `allviews` reports on its 540-image test
split of both views, `sideviews` on the 225-image side-view split, and the common row puts both on the
same pictures:

| property | `…-allviews` | `…-sideviews` |
|---|---|---|
| own test, mask AP50 / AP50-95 | 81.5 / 53.9 | — (the common set below) |
| common 225-image side-view test, mask AP50 / AP50-95 | 87.4 / 59.2 | 84.0 / 57.3 |
| F1 at the operating point | 93.2 (`0.465`) | 92.3 (`0.42`) |
| left/right asymmetry MAE | 0.644 | 0.613 |
| within-one agreement | 87.1 % | 90.2 % |

These are the checkpoints' own numbers, not a measurement of this container: the container adds
geometry and a socket, not accuracy. The detector table above is the exception — it was measured
through this deployment's own scoring, on both declared sides. 1280 bought under a point of F1 for
`yolo11x` at half again the wait and was worse for `yolo26m`, which is why the ladder stops at 1024.

### Speed

Measured on a laboratory RTX 3090 across four published rows per task, median of 15 timed calls per
image after warm-up. Detection used `gwhd` rows 0 / 1 / 2 / 4 (1024² each); segmentation used the four
`gwhs-temp` ears (1.5 / 3.3 / 3.8 / 6.8 MP).

| `imgsz` | `yolo11l-head-detect` | `yolo11x-head-detect` | `yolo26m-head-detect` | `…-allviews` | `…-sideviews` |
|---|---|---|---|---|---|
| `640` | 12 ms | 15 ms | 8 ms | 57 ms (22–79 ms) | 54 ms (26–78 ms) |
| `1024` | 20 ms | 33 ms | 14 ms | 68 ms (29–87 ms) | 53 ms (31–91 ms) |

A detector's wait is flat across its published rows: the picture is letterboxed to the square side, so
the network sees the same tensor whatever the upload's pixel count. A segmenter's wait also includes
upsampling every mask back to the image's own size, which is why its 6.8 MP ear takes about three
times its 1.5 MP ear and why `imgsz=640` buys less than the network pass alone would suggest. Upload
and network time sit on top of these figures.

A detector's request is cheap because it builds no mask array per object, which is why its caps are
300 objects and 50 MP; a segmenter's request is the mask tensor, `objects × pixels`, which is why its
caps are 100 and 12 MP.

## References

- **Paper** — the GWHD benchmark is David et al., *Global Wheat Head Dataset 2021*, Plant Phenomics
  (2021), [doi:10.34133/2021/9846158](https://doi.org/10.34133/2021/9846158);
  `yolo11l-head-detect` comes from Olivia Zumsteg's ETH Zurich study,
  [arXiv:2605.20940](https://arxiv.org/abs/2605.20940).
- **Code** — the GWHS training recipe is
  [firozehsolimani/GWHS-Complete-Analysis](https://github.com/firozehsolimani/GWHS-Complete-Analysis);
  the GWHD recipe and evaluation for the two DetectionBench checkpoints are
  [dronefreak/DetectionBench](https://github.com/dronefreak/DetectionBench); `yolo11l`'s training code
  is [OliviaZum/3DKD-wheat](https://github.com/OliviaZum/3DKD-wheat); all of them run on
  [Ultralytics YOLO11](https://github.com/ultralytics/ultralytics) and YOLO26.
- **Weights** — the GWHS fine-tunes built from that training repository, on Ultralytics' base
  `yolo11x-seg` weights; the two DetectionBench fine-tunes are
  [`dronefreak/gwhd-yolo11x`](https://huggingface.co/dronefreak/gwhd-yolo11x) and
  [`dronefreak/gwhd-yolo26m`](https://huggingface.co/dronefreak/gwhd-yolo26m); `yolo11l`'s checkpoint
  is `assets/model-weights/best_yolo11l_40ep.pt` at
  [commit `8c130d44`](https://github.com/OliviaZum/3DKD-wheat/blob/8c130d44/assets/model-weights/best_yolo11l_40ep.pt)
  (102.1 MB, 25.3 M parameters) — that repository has no Hugging Face mirror, so the pinned GitHub
  file is the public weights link.
- **License** — [AGPL-3.0](https://github.com/ultralytics/ultralytics/blob/main/LICENSE) for YOLO11,
  YOLO26 and their weights, and for the two DetectionBench fine-tunes. The fine-tuned GWHS checkpoints
  and `OliviaZum/3DKD-wheat` declare no separate licence.
