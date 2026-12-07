# The prose answer above the picture, in the toolbar's second row

What changed on the `/play` page, why the answer moved, and the design that was rejected on the way.

## The problem

A prose answer (`internvl-u`, `wevisone-vl-4b`) was a `<details id="answer">` at the bottom of the
figure, under a 32rem `#pane`. Two facts made it nearly invisible:

- For a prose model the picture is the **input**; the sentence is the result. The layout gave the
  result the last slot on the page.
- The docs site sizes the frame to the height the page reports (`docs/content/static/scripts/
  frame.js` takes `docsHeight`, floor 600px), so with a 32rem pane the answer sat past the reader's
  first screen. Reading it meant scrolling the host page, not the panel.

## What was decided

`<details id="answer">` moved from after `#pane` to directly after `</figcaption>`, so it reads as
the caption's second row: same `--surface`, one hairline below it. Its `<summary>` is now
`text answer · N characters` — the label the caption used to carry — and the text inside scrolls at
`max-height: 8rem`. The disclosure still opens on every new answer, and a reader who closes it keeps
it closed.

Two consequences worth recording:

- **The caption no longer says the length.** `#check` is written by `say()` and a warning replaces
  its text (`warning ? warning.message : fact`). Putting the pressable label there would have made it
  disappear exactly when a warned answer is the thing to read, and would have mixed a click target
  into a line whose colour already means success, warning or failure. One fact, one place.
- **`last.result || last.text` became two branches.** A picture answer still reports its pixel size
  in the caption; a text answer now reports only a warning there, because the bar above carries the
  text and its length.

## What was rejected

A button on the caption's own `text answer · N characters` span (the sketch that prompted this). It
is a smaller change but it merges three roles into one span: a fact, a status colour, and a disclosure
control — and it fails the warning case above.

## How it was checked

- `uv run pytest -q` in `gateway/` — the whole suite, including the renamed
  `test_the_model_page_puts_a_prose_answer_above_the_picture`, which now also asserts the answer's
  index precedes `#pane` and that the length is written once.
- `ruff check` and `ruff format --check` on the test file.
- `node --check` on `play.js` (copied to `.mjs`, since the file is inlined into a module).
- A static harness in `/tmp/opencode/playdemo`: `play.html` with `__PLAY_CSS__` filled in, its three
  script tags dropped, `figure`/`details` unhidden, and a coloured `<canvas>` standing in for the
  photograph. Screenshots of the open and closed states at 1000px confirmed the bar sits under the
  toolbar with the picture starting below it. The harness is scratch, not committed.

## What to remember next time

The caption is a status line, not a control row. Anything a reader should press belongs to the element
it opens, and any fact two places could carry belongs to the one nearer the thing it describes — here,
the length of the answer belongs to the answer's own bar.
