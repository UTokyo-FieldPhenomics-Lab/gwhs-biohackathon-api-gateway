# `gwhs` — Global Wheat Head Segmentation

Each image is a single wheat ear and carries **one object per spikelet**: a box, a COCO RLE mask, an
area and its attributes. The released set is 3,600 images in one `train` split, and its objects sit
behind a prefix the distribution serves only through the short-lived signed URLs the API returns.
`gwhs-temp` is the ten-image development sample with the same schema, and the figures on this page
were drawn from it. The released `gwhs` is CC-BY-4.0; the sample's card declares no licence, so it is
development only.

## At a glance

| field | value |
|---|---|
| Task | spikelet instance segmentation |
| One image carries | objects: box, RLE mask, area, attributes |
| Images | 3,600 |
| Splits | `train` |
| Image | varies; the sample's image 0 is 592×2509 |
| Annotation | objects with `bbox`, `rle`, `area`, `attributes`; image tags |
| Licence | [CC-BY-4.0](#references) |
| Status | published; image addresses are signed and expire |

![One instance image: the image, its boxes, and the decoded masks](../static/images/datasets/gwhs-row0-annotation.jpg)

The figure is image 0 of the development sample: a crop of a 592×2509 photograph of one ear, 24
objects, each with a box and the mask its geometry decodes to.

## When to use it

**Good at**

- One object per spikelet, with both a box and a mask.
- Counts and sizes per ear, including attributes such as `Green-Spikelet`.
- Close-up photographs of a single ear, where the spikelets are visible.

**Not for**

- **A canopy.** The images are single ears on a desk, not in-field plots; use [`gwfss`](gwfss.md) for
  organ pixels or [`gwhd`](gwhd.md) for head boxes.
- **A held-out benchmark.** The release is one `train` split, so a score measured on it is a training
  score. `gwhs-temp` is ten images for development and even less of a benchmark.

**Limits**

- One `train` split; the release publishes no validation or test split.
- An image address is a signed URL with a fifteen-minute lifetime. Fetch the address the API returned;
  a `403` means it has expired, so ask for the row again.
- The sample is ten images; do not use it for a published result.

## Get one image

With the client from [Clients](../api/clients/index.md) set up, or the `API` and `KEY` variables from
[Raw HTTP](../api/http/index.md#five-calls). The returned `image_url` is a signed address; the client
fetches it as it came back, so nothing in your code changes.

=== "Python"

    ```python
    row = client.image("gwhs", 0)
    ```

=== "JavaScript"

    ```js
    const row = await client.image("gwhs", 0);
    ```

=== "Java"

    ```java
    Map<String, Object> row = client.image("gwhs", 0);
    ```

=== "HTTP"

    ```bash
    curl -s -H "X-API-Key: $KEY" "$API/datasets/gwhs/images/0"
    ```

## What one image holds

An image's record carries the shared envelope — dataset, `row`, split, `width`, `height`, `image_url`,
`image_id` — plus `objects` and its tags. One object of `gwhs` image 0 (`row` 0):

```json
{ "idx": 0, "category": "spikelet _-_underdeveloped_side1", "bbox": [997.0, 1531.0, 52.0, 83.0],
  "area": 2096.0, "attributes": ["Green-Spikelet"],
  "rle": { "size": [1834, 1856], "counts": "bTkg15Ri17…" } }
```

Every object carries a box, a **run-length mask**, an area, and its attributes. Where `gwhd` returns
one box per head, this returns one box *and one mask per spikelet*, which is what makes counts and
sizes per spikelet possible.

### Reading the fields

- **`rle.size` is `[height, width]`**, and `rle.counts` is that object's COCO-compressed string,
  verbatim — the same format a hosted model answers with, so one decoder reads ground truth and
  prediction alike.
- **`area` is the decoded mask's pixel count.** The client keeps the raw `rle` beside the `mask`, so
  the mask's pixel count can be checked against the reported area.
- **`attributes`** are the upstream's labels for that spikelet; the image's `tags` are separate.
- **`category`** is the spikelet class, such as `spikelet_-_side1`.
- **`image_id` is the upstream file name**, such as `004_ear_000.png` on image 0 (`row` 0) of `gwhs`.
  It is not `row`, and `GET /datasets/gwhs` leaves it out of `filters`; look it up with
  `?image_id=<name>` on `GET /datasets/gwhs/images`.

### The container

What the client hands you differs only in the container:

=== "Python"

    ```python
    mask = row["objects"][0]["mask"]        # numpy.ndarray, (height, width), bool
    print(mask.sum())                       # 2096
    ```

=== "JavaScript"

    ```js
    const mask = row.objects[0].mask;       // {data: Uint8Array, width, height}, row-major
    console.log(mask.data.reduce((a, b) => a + b, 0));
    ```

=== "Java"

    ```java
    import java.util.List;
    import java.util.Map;

    List<?> objects = (List<?>) row.get("objects");
    GlobalWheat.Mask mask =
            (GlobalWheat.Mask) ((Map<?, ?>) objects.get(0)).get("mask");
    System.out.println(mask.count());       // a row-major boolean[]
    ```

COCO flattens masks column-major; every one of them is transposed once, by the decoder, so `mask[y][x]`
— or `data[y * width + x]` — is the pixel at `(x, y)`. Nothing in your code transposes anything.

## What you can do with it

Decode the mask and overlay it on the image:

![One object: in the image, decoded, and over the image](../static/images/datasets/rle-input-output.jpg)

The mask is the size of the image, so compositing it is ordinary array work — the same as a `gwfss`
mask. Counting objects is the length of `objects`; counting spikelets per ear is one object per
spikelet, already separated.

[The quickstart notebook](../examples/quickstart.md) calls the same image and draws the mask.

## References

- **Dataset** — [Global Wheat Head Segmentation](https://www.global-wheat.com/gwhs.html)
- **Sample** — [GlobalWheat/GWHS_v1.0_sample](https://huggingface.co/datasets/GlobalWheat/GWHS_v1.0_sample)
- **Licence** — [CC-BY-4.0](https://creativecommons.org/licenses/by/4.0/) for the released `gwhs`;
  the sample declares no licence.
