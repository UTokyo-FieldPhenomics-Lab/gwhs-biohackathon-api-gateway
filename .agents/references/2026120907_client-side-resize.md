# The upload's side: `imgsz` or `side`

**2026-12-09.** `predict_file` pre-resizes an upload to the side the model will run at. All three
clients derived that side from `imgsz` or the published `resolution`, so a DINOv3 call with
`side=536` first shrank the photograph to 512 and the server then ran it at 528 (536 floored to a
multiple of 16). The answer was correct, but the upload carried fewer pixels than the frame.

## The decision

Keep `side`; teach the clients to read the declaration. A model's pre-resize target is the value of
a declared frame-size parameter (`imgsz` or `side`), capped at that parameter's ceiling, and the
published `resolution` when the caller names neither. `side` is DINOv3's longer side; `imgsz` is a
task model's square. Renaming one to the other would make one name mean two frame semantics.

Curl was never affected: it uploads the original bytes and the server applies `side` and the patch
floor. The bug was only in the three clients' bandwidth optimization.

## What changed

- Python `_target_side` / `_declared_ceiling`, JavaScript `#target_side` /
  `declaration_ceiling`, Java `targetSide` / `declaredCeiling`.
- Tests: a DINOv3 declaration with `side` 536 and 1000; the upload is >512 and ≤536, then capped at
  768; the query still carries the caller's value.
- Docs: the Python client page's “Your own image” section — a Pillow image or NumPy array must be
  encoded first; the `predict_file` docstring; the DINOv3 page says `side` is not `imgsz`.

## Verification

- Python: 47 passed, 2 skipped; JavaScript: 49 passed; Java checks passed; docs `--strict` clean.
- The DINOv3 server still reports `resolution_used: 528` for `side=536`, because the patch floor
  belongs to the model, not the client. The client now uploads at 536 so that floor does not also
  discard detail.
