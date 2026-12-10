# The playground with no GPU behind it

**2026-12-10.** The rented card is stopped on a schedule, and the gateway stays up. What a participant
meets then is the cache: a published-row prediction is answered from `cache.sqlite` before any backend
is looked at, so the page keeps a real answer for every model whose chip names a row.

## What answers and what does not

| request | with the GPU stopped |
|---|---|
| a published row already asked for | answers, `cached: true`, the original `computed_by` kept |
| a published row never asked for | `503 unavailable` — the message now names the GPU, not a missing backend |
| an upload (`/predict/upload`) | `503`; uploads are not cached |
| a generation (`/generate`) | the hosted wrapper is on the gateway host, so it still answers; a GPU-served generation would not |

## Which models count as "the GPU"

The banner cannot ask the directory "is every model down": the four `nano-banana` ids are served by a
process on the gateway host and keep answering. Nor can it read the machine records for a GPU flag —
a stopped backend contributes no declaration, so `machines` empties out exactly when the page needs
it, and a gateway restart after the card is stopped would leave nothing to read.

The fact is configuration, so it is declared there: an entry may carry `"local": true`, meaning a
process on this host answers, and the default is a remote machine. The directory publishes it only
when set, so a host that declares nothing answers the body it always did. The banner is about the
models that are not `local`, and `backends_up` — counted from configured URLs by the probe — survives
the restart that a declaration does not.

## The three places it is said

- The model row: `GPU backend stopped · only cached examples answer`, instead of the older
  "no backend is answering, so nothing can be run", which named the symptom rather than the cause.
- The top of the page, once, when every model reports `backends_up: 0`: the GPU is stopped, a
  published-row example still answers from cache, an upload or a generation needs the GPU.
- The chip: an example that goes through the file control is dashed and its title says it needs the
  GPU, because an upload is the one kind of chip the cache cannot serve.

## Warming, and the proof

`warm-examples.py` calls the API once per chip and then once again, and requires `cached: true` on the
second. Fifteen requests, fifteen hits, on 2026-12-10:

```
ok   gwfss-segformer-b4  gwfss/4      ok   sprout2-instance  gwhs/133
ok   sprout-l-gwfss      gwfss/4      ok   internvl-u        gwfss/4  (text, image, text_image)
ok   dinov3-vitl16       gwfss/3      ok   tasselnetv4       gwhd/4
ok   dinov3-vith16plus   gwfss/3      ok   sam3.1-meta       gwfss/4 and gwhd/4
ok   sprout2-semantic    gwfss/4      ok   wevisone-vl-4b    gwhd/4
```

The first call of a pair costs what the model costs — 7.3 s for `wevisone` on `gwhd/4`, 5.3 s for
`internvl-u` in image mode — and the second is under 50 ms, which is the difference the warms buys.

**Four models had no chip at all** and were given one in the same change: `gwfss-segformer-b4` (the
landing model), `sprout-l-gwfss`, and both `dinov3` ids. The landing model is the call a first-time
reader presses, so a page whose landing chip cannot answer without a GPU is a page that opens broken.

## What is not covered

`yolo26-ultralytics` and `yolo26-seg-ultralytics` are COCO checkpoints: their chips upload the three
`dev/` photographs, and an upload is not cached. They are marked as needing the GPU rather than given
a wheat-row chip that would answer an empty list — and the plan is to stop serving them, since none of
their classes is a wheat class. `nano-banana` is unaffected for the reason in the table above.
