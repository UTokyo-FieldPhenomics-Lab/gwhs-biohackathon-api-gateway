---
name: global-wheat-api
description: Use the Global Wheat BioHackathon API for wheat image data, segmentation, detection, classification, counting, feature extraction, and hosted image generation. Use when the user asks for a dataset row, a model prediction, a mask, a count, features, a view label, or a generated image from this API.
---

# Global Wheat BioHackathon API

Use the API at `https://api.global-wheat.com` for wheat and plant images. Every data call needs the
team key in `X-API-Key`; `/health`, `/docs`, `/play` and `/openapi.json` are the public exceptions.
Read the key from `GLOBAL_WHEAT_API_KEY` and never print it.

This is an orientation, not a frozen copy of the contract. Read `GET /models/<id>` and the OpenAPI
before a call you have not made before; the API is the authority.

## Discover first

- `GET /datasets` — ids, rows, splits, annotation shape.
- `GET /datasets/<id>` — fields, filters, classes, palette.
- `GET /models` — ids, families, parameters, `backends_up`.
- `GET /models/<id>` — one model's parameters and machines.
- `GET /openapi.json` — the full contract.

Do not hardcode row counts or model lists; the API changes. All four ids are served: `gwhs` is the
released annotation, and `gwhs-temp` is its ten-image development sample.

## Read next

| when you need | read |
|---|---|
| the exact request or response schema | `https://api.global-wheat.com/openapi.json` |
| a model's parameters, defaults and bounds | `GET /models/<id>` |
| a dataset's fields, filters and palette | `GET /datasets/<id>` |
| the HTTP policy, refusals and limits | `https://docs.global-wheat.com/api/http/` |
| a model's behavior and measurements | `https://docs.global-wheat.com/models/` |
| a client that decodes masks and grids | `https://docs.global-wheat.com/api/clients/` |

## Address data as (dataset, row)

A row is the absolute row of the pinned upstream revision. `GET /datasets/<id>/images?limit=…`
pages; `next_cursor` goes back as `cursor`. A row's `image_url` and `mask_url` are public `data.*`
addresses with no key. Dataset bytes never come from `api.*`; uploads and generated pictures do.

An upstream file name resolves to an address with `GET /datasets/<id>/images?image_id=<name>` —
exact match, returning every row that carries it (usually one), and not listed in the dataset's
`filters`. Use it to find the `(dataset, row)` a user names by file.

## Choose a model

| the user wants | use |
|---|---|
| text-, box- or point-prompted masks | `sam3.1-meta` |
| open-vocabulary instance masks | `wevisone-vl-4b` |
| semantic organ masks | `gwfss-segformer-b4`, `sprout-l-gwfss`, `sprout2-semantic` |
| instance masks (open-vocab) | `sam3.1-meta`, `wevisone-vl-4b`, `sprout2-instance` |
| single-ear spikelet instances (structure / symptom) | `gwhs-mask2former-structure`, `gwhs-mask2former-symptom`, `yolo11x-head-structure-seg-allviews`, `yolo11x-head-structure-seg-sideviews` |
| the view of one wheat-head crop (`side_view`, `frontal_view`, `intermediate_view`) | `gwhs-head-view-cls` |
| wheat-head boxes in a canopy (GWHD) | `yolo11l-head-detect`, `yolo11x-head-detect`, `yolo26m-head-detect` |
| a count from exemplar boxes | `tasselnetv4` |
| dense features or a CLS vector | `dinov3-vitl16`, `dinov3-vith16plus` |
| prose, a picture or an edit of one | `internvl-u` |
| a prompt-only picture | `nano-banana-3`, `nano-banana-2.1`, `nano-banana-2`, `nano-banana-pro` |

This table is current, not exhaustive: `GET /models` is the live list. The two YOLO11x segmenter ids
answer the structure vocabulary only: use `-allviews` by default, `-sideviews` for left/right
symmetry on a profile (`side_view`) ear, and `gwhs-mask2former-symptom` for colour. The three GWHD
detector ids answer one class, `wheat_head`, and one box per head: `yolo11l-head-detect` has the
highest recall and average domain accuracy for practical canopy inference, but its training split is
unpublished, so `yolo11x-head-detect` is the strict GWHD 2021 baseline to quote (75.06 mAP@50 at
1024) and `yolo26m-head-detect` trades a little accuracy for speed (~8 ms at 640, 22 M parameters).
A detector answer carries no `rle`; `len(objects)` is the head count.

## Run a model

`POST /models/<id>/predict` with JSON `{"dataset": "...", "row": 0}` and the model's parameters in
the query. `POST /models/<id>/predict/upload` takes a multipart `file` for your own image.
`POST /models/<id>/generate` takes only a query (`prompt`, …) and is only for the Nano Banana ids;
it spends image credits, so ask the user before calling it.

Parameters are the model's own; `GET /models/<id>` lists names, defaults and bounds. A geometry
parameter is one JSON array in one parameter: `boxes=[[x,y,w,h,label], …]` or
`points=[[x,y,label], …]`. An unknown name or a repeated one is a `400`.

### A minimal call

```bash
export API=https://api.global-wheat.com

curl -s -H "X-API-Key: $GLOBAL_WHEAT_API_KEY" "$API/datasets"

curl -s -H "X-API-Key: $GLOBAL_WHEAT_API_KEY" -H "Content-Type: application/json" \
  -d '{"dataset": "gwhs-temp", "row": 0}' \
  "$API/models/sam3.1-meta/predict?prompt=wheat%20head"
```

## Read the answer

`objects` is present; it may be empty. An object has `category`, `score`, `bbox` `[x,y,w,h]` in the
image's pixels, `area`, and `rle` (COCO compressed) where a mask exists. A detector's object has no
`rle` and its `area` is the box's `w × h`; a segmenter's `area` is the mask's pixel count. A counting
model adds
`count` and `density` (`size` `[rows,columns]`, `values` row-major); a backbone adds `embedding` and
`features`; a prose/picture model adds `answer` and/or `image`; a classifier adds `label`,
`confidence` and `scores`, with `objects` empty. A Nano Banana edit at
`aspect_ratio=auto` adds `frame` — the picture you sent, as fractions of `image.data` — and the
clients crop to it. `resolution_used`, `computed_by` and `warnings` describe the run.

Use the client files from `https://docs.global-wheat.com/api/clients/` to decode RLE masks, density
grids, feature grids and pictures; do not hand-roll the COCO decoder. Python: `global_wheat.py`;
JavaScript: `global-wheat.js` plus `.web.js`/`.node.js`; Java: `GlobalWheat.java`.

## Do not

- Print or transmit the key anywhere except `api.global-wheat.com`.
- Call `generate` without the user's consent; it spends credits.
- Invent a row, a dataset or a parameter; use `GET /datasets` and `GET /models/<id>`.
- Build a `data.*` URL from client input; use the `image_url`/`mask_url` the API returned. A
  `gwhs` address is a short-lived signed URL: fetch it as it came back, and ask for the row again
  when the distribution answers `403`.

## Limits and failures

- Three inferences per key; metadata reads take none.
- `429` names its reason: an inference lane, upload capacity, a team allowance or the shared budget.
  Wait for `Retry-After` when it is capacity; a message naming credits or the budget does not clear by
  retrying.
- `502`/`503`/`504`: one retry is reasonable; `400`: fix the request, do not retry. A retried
  `generate` is a new picture and a new charge.
- Uploads: 15 MB, 50 megapixels; some models cap lower (YOLO11x GWHS 12 MP, WeVisOne 4 MP). The three
  GWHD detectors admit the full 50 MP; the YOLO segmenters 12 MP.

See `https://docs.global-wheat.com/api/http/` for the full policy and
`https://api.global-wheat.com/openapi.json` for the schema.
