# SPROUT

<!-- models: sprout-l-gwfss sprout2-semantic sprout2-instance -->

SPROUT is the laboratory's diffusion vision family for plant phenotyping, served across two
generations and three model ids:

- **`sprout-l-gwfss` (v1)** — a 361 M parameter diffusion model pretrained on 2.6 M unlabelled
  open-field photographs with a fixed [GWFSS](https://doi.org/10.1016/j.plaphe.2025.100084) head
  (`head`, `stem`, `leaf`). No `prompt` needed.
- **`sprout2-semantic` (v2)** — a 1.73 B parameter open-vocabulary semantic segmenter across crops
  and agricultural scenes, taking 1–9 comma-separated English categories in `prompt`.
- **`sprout2-instance` (v2)** — the matching 1.73 B parameter single-class instance segmenter,
  separating up to 31 individual objects per 512 × 512 frame for one target category in `prompt`.

## At a glance

| field | value |
|---|---|
| Task | wheat organ segmentation (`v1`), open-vocabulary semantic & instance segmentation (`v2`) |
| Input | a dataset image or upload (`v1`), plus `prompt` (`v2`) |
| Output | `objects` with `bbox`, `score`, `area` and a COCO RLE `mask` |
| Runs at | 512 px square (`v2` centre-pads non-square frames with neutral gray) |
| Typical wait | ~0.3 s (`v1`), ~0.4 s semantic / ~1.2 s instance (`v2` upload) |
| License | [Apache-2.0 / MIT](#references) |

![SPROUT v1 and v2 capability comparison across GWFSS and GWHS](../static/images/models/sprout-tasks.jpg)

`gwfss` image 4 (`row` 4) through `sprout-l-gwfss` (v1), `sprout2-semantic` (`"wheat head, wheat leaf, wheat stem"`),
and `sprout2-instance` (`"wheat head"`, 15 heads), beside `gwhs-temp` image 9 (`row` 9) through
`sprout2-semantic` (the five spikelet symptoms).

### The three ids

| property | `sprout-l-gwfss` (v1) | `sprout2-semantic` (v2) | `sprout2-instance` (v2) |
|---|---|---|---|
| generation | v1 (`v1-seg-L`) | v2 (`v2-semantic`) | v2 (`v2-instance`) |
| parameters | 361 M | 1.73 B + FLAN-T5-large | 1.73 B + FLAN-T5-large |
| `prompt` | none (fixed GWFSS head) | comma-separated English names (1–9 classes) | one English target category |
| one object in the answer is | one non-empty organ class (`head`, `stem`, `leaf`) | one non-empty requested class with extent `bbox` | one object instance (up to 31 per 512² frame) |
| non-square preprocessing | direct square resize | neutral gray `(128, 128, 128)` centre-pad | neutral gray `(128, 128, 128)` centre-pad |
| typical wait | ~0.29–0.32 s | ~0.43 s upload | ~1.22 s upload |

**[Try v1](https://api.global-wheat.com/play?model=sprout-l-gwfss)** ·
**[try v2 semantic](https://api.global-wheat.com/play?model=sprout2-semantic)** ·
**[try v2 instance](https://api.global-wheat.com/play?model=sprout2-instance)** — all three sit
under **SPROUT** in the picker.

## When to use it

**Good at**

- **Fast fixed-head `gwfss` / `gwhd` canopy organs (`sprout-l-gwfss`)**: when you want the
  published GWFSS organ vocabulary (`head`, `stem`, `leaf`) at ~0.3 s with no prompt tuning.
- **Open-vocabulary semantic segmentation (`sprout2-semantic`)**: `gwfss` organs, `gwhs` single-ear
  spikelet symptoms/health/peduncle, or custom crop/scene categories in 1–9 names.
- **Individual wheat heads & spikelets (`sprout2-instance`)**: separating touching `wheat head`
  targets on `gwfss`/`gwhd` or `wheat spikelet` targets on `gwhs` bench photographs into per-object
  masks (and disconnected visible pieces of one occluded target can share an instance entry).

**Not for**

- **`gwhs` bench photographs on v1 (`sprout-l-gwfss`).** v1 was trained on in-field canopies only
  and stretches portrait frames; use `sprout2-semantic` or `sprout2-instance` for `gwhs`.
- **More than 31 instances in a single 512² frame (`sprout2-instance`).** Dense `gwhd` frames with
  more than 31 heads must be tiled first (see [Using it](#using-it)).
- **Cross-tile tracking or tasks beyond segmentation.** Instance IDs apply within one image or tile
  only.

**Limits**

- **Fixed 512 × 512 square processing.** `sprout-l-gwfss` resizes directly without preserving aspect
  ratio and accepts no query parameters. Both `v2` ids centre-pad non-square images with neutral gray
  `(128, 128, 128)` before inference and crop the nearest-neighbour-upsampled masks back to your
  image's dimensions.
- **Semantic vocabulary rules (`sprout2-semantic`).** Specify 1–9 unique foreground names; never
  include `background` or `black`, and avoid `|`, `\`, or standalone `b`/`l` tokens.
- **Instance cap (`sprout2-instance`).** Accepts one target name (`prompt`, up to 120 characters)
  and returns at most 31 instances per frame.

## Call it

With the client from [Clients](../api/clients/index.md) set up, or the `API` and `KEY` variables from [Raw HTTP](../api/http/index.md#five-calls):

=== "Python"

    ```python
    v1_organs = client.predict("sprout-l-gwfss", "gwfss", 4)
    v2_organs = client.predict(
        "sprout2-semantic", "gwfss", 4,
        prompt="wheat head, wheat leaf, wheat stem",
    )
    v2_heads = client.predict(
        "sprout2-instance", "gwfss", 4,
        prompt="wheat head",
    )
    ```

=== "JavaScript"

    ```js
    const v1Organs = await client.predict("sprout-l-gwfss", "gwfss", 4);
    const v2Organs = await client.predict("sprout2-semantic", "gwfss", 4, {
      prompt: "wheat head, wheat leaf, wheat stem",
    });
    const v2Heads = await client.predict("sprout2-instance", "gwfss", 4, {
      prompt: "wheat head",
    });
    ```

=== "Java"

    ```java
    Map<String, Object> v1Organs = client.predict("sprout-l-gwfss", "gwfss", 4);
    Map<String, Object> v2Organs = client.predict(
        "sprout2-semantic", "gwfss", 4,
        Map.of("prompt", "wheat head, wheat leaf, wheat stem"));
    Map<String, Object> v2Heads = client.predict(
        "sprout2-instance", "gwfss", 4,
        Map.of("prompt", "wheat head"));
    ```

=== "HTTP"

    ```bash
    curl -s -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
      -d '{"dataset": "gwfss", "row": 4}' \
      "$API/models/sprout-l-gwfss/predict"

    curl -s -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
      -d '{"dataset": "gwfss", "row": 4}' \
      "$API/models/sprout2-semantic/predict?prompt=wheat%20head%2C%20wheat%20leaf%2C%20wheat%20stem"

    curl -s -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
      -d '{"dataset": "gwfss", "row": 4}' \
      "$API/models/sprout2-instance/predict?prompt=wheat%20head"
    ```

## Parameters

`sprout-l-gwfss` takes no parameters. Both `v2` ids require `prompt` in the query string; prompt
template formatting and palette-colour assignment are handled automatically by the service.

### `sprout-l-gwfss`

<!-- parameters:sprout-l-gwfss:start -->
This model declares **no parameters**: an image is the whole request, and a query string is refused rather than ignored.
<!-- parameters:sprout-l-gwfss:end -->

### `sprout2-semantic`

<!-- parameters:sprout2-semantic:start -->
| parameter | default | accepts | what it does |
|---|---|---|---|
| `prompt` | — | text, at most 300 characters | Comma-separated English category names (1 to 9), e.g. 'wheat head, wheat leaf, wheat stem'. |
<!-- parameters:sprout2-semantic:end -->

### `sprout2-instance`

<!-- parameters:sprout2-instance:start -->
| parameter | default | accepts | what it does |
|---|---|---|---|
| `prompt` | — | text, at most 120 characters | Single target category to separate into instances (up to 31 per frame), e.g. 'wheat head'. |
<!-- parameters:sprout2-instance:end -->

## Using it

### Wheat category sets (v2)

- **`gwfss` organs (`sprout2-semantic`):** `wheat head, wheat leaf, wheat stem` (or any 1–2 organ
  subset), or `wheat head` with `sprout2-instance` to separate touching heads.
- **`gwhs` single-ear instance (`sprout2-instance`):** `wheat spikelet` (most single-ear frames
  have ≤ 31 spikelets and run in one call).
- **`gwhs` single-ear symptoms & organs (`sprout2-semantic`):**
  - Five symptoms: `green wheat spikelet, bleached wheat spikelet, black spotted wheat spikelet, brown wheat spikelet, blackened wheat spikelet`
  - Health: `healthy wheat spikelet, stressed wheat spikelet`
  - Black spots: `black spotted wheat spikelet, other wheat spikelet`
  - Development: `underdeveloped wheat spikelet, normally developed wheat spikelet`
  - Peduncle: `wheat peduncle`

The service binds the five `gwhs` symptom classes to their canonical palette colours automatically
and assigns other 1–9 class lists across the nine supported foreground colours (`dark blue`,
`dark teal`, `azure blue`, `green`, `teal`, `spring green`, `cyan`, `dark purple`, `violet`).

### Tiling dense `gwhd` frames (`sprout2-instance`)

Dense `1024 × 1024` `gwhd` canopy images often hold more than 31 wheat heads. To separate all
heads without hitting the per-frame limit:

1. Crop the image into `512 × 512` tiles (for example a `2 × 2` grid or overlapping windows at
   stride 256 or 384) and upload each tile to `sprout2-instance` with `prompt="wheat head"`.
2. Map each returned object's `bbox` and decoded mask back to full-image coordinates.
3. Merge overlapping detections across tile borders with IoU-based NMS or border deduplication.

## What comes back

One object per non-empty foreground class (`sprout-l-gwfss`, `sprout2-semantic`) or per instance
(`sprout2-instance`). Background is omitted:

```json
{"model": "sprout-l-gwfss", "resolution_used": 512,
 "objects": [
   {"idx": 0, "category": "head", "bbox": [0, 0, 512, 512], "score": 0.902, "area": 86911.0,
    "rle": {"size": [512, 512], "counts": "…"}},
   {"idx": 1, "category": "stem", "bbox": [0, 0, 512, 512], "score": 0.790, "area": 16145.0,
    "rle": {"size": [512, 512], "counts": "…"}},
   {"idx": 2, "category": "leaf", "bbox": [0, 0, 512, 511], "score": 0.739, "area": 95280.0,
    "rle": {"size": [512, 512], "counts": "…"}}]}
```

- **`bbox`** is the whole class extent in `sprout-l-gwfss` and `sprout2-semantic` (counting organs
  from semantic masks needs a connected-component pass), and each individual object's tight box in
  `sprout2-instance`.
- **`score`** in `sprout-l-gwfss` is the mean class softmax probability; in `v2`, it is derived from
  mean RGB palette-match closeness (in `0`–`1`) and is not a calibrated probability.
- **`rle`** uses COCO compressed run-length geometry at your input image's original size, decoded by
  the shared clients.

## Performance

### Quality

- **v1 (`sprout-l-gwfss`):** on the ten published `gwfss` images (not a held-out set), **0.7275
  mIoU** (head `0.885`, leaf `0.832`, background `0.761`, stem `0.432`; pixel accuracy `0.8905`).
  The author's evaluation on her 99/110 validation/test splits is **78.80 % / 75.10 % mIoU**.
- **v2 (`sprout2-semantic`, 3 steps, gray centre-pad):** spot measurements on `gwfss` image 1
  (`97.7 %`–`98.9 %` valid pixels) and `gwhs` five-symptom bench photographs (image 3440 and its
  sample siblings) match dominant annotations on `green` (`99.9 %`, mIoU `0.914`), `bleached` (`91.5 %`, mIoU `0.867`) and `brown`
  (`98.6 %`, mIoU `0.746`), with `black spotted` at `69.0 %` in 3 steps.
- **v2 (`sprout2-instance`, 20 steps):** separates `15` `wheat head` instances on `gwfss` image 4
  and `19` `wheat spikelet` instances on `gwhs` image 133 (against 23 annotated spikelets).

### Speed

| id | upload / local infer | dataset URL call (with image fetch) |
|---|---|---|
| `sprout-l-gwfss` (v1) | 287 ms | 318 ms |
| `sprout2-semantic` (v2, 3 steps) | ~0.43 s | ~2.1–2.2 s |
| `sprout2-instance` (v2, 20 steps) | ~1.22 s | ~1.3–2.8 s |

## References

- **Paper** — Xiang et al., “SPROUT: A Scalable Diffusion Foundation Model for Agricultural Vision,”
  arXiv 2026. [arXiv:2603.27519](https://arxiv.org/abs/2603.27519) (v1; no separate SPROUT 2 paper
  has been published yet).
- **Code** — [UTokyo-FieldPhenomics-Lab/SPROUT](https://github.com/UTokyo-FieldPhenomics-Lab/SPROUT)
  (v1); SPROUT 2 (`pyramid_p32_sft`) inference wrapper maintained in the private model repository.
- **Weights** — pretrained and GWFSS-fine-tuned v1 checkpoints from the SPROUT repository; SPROUT 2
  `semantic_aug45k` and `instance_aug45k` checkpoints paired with
  [`google/flan-t5-large`](https://huggingface.co/google/flan-t5-large).
- **License** — [Apache-2.0](https://github.com/UTokyo-FieldPhenomics-Lab/SPROUT/blob/main/LICENSE)
  (v1 and FLAN-T5-large text encoder) and [MIT](https://opensource.org/license/mit) (SPROUT 2
  inference code).
