# The prompt ceiling, counted while it is typed

`play` refused a 137-character prompt only after Run: `sprout2-instance` declares `max_length: 120`,
the gateway answered `400 prompt must be at most 120 characters`, and the page repeated that sentence
beside the button. The reader had no way to know the ceiling before spending the call.

The reason it was reachable at all: the value was not typed. `sprout2-semantic` declares 300 and its
`gwhs symptoms` chip writes a longer phrase, and the page's phrase memory carries a text parameter's
value across models, so switching to `v2-instance` seeds a field that has already lost.

What changed, all in `gateway/src/biohack_gateway/assets/`:

- `limitHint(parameter, input)` appends `137/120` beside a text control whose declaration carries
  `max_length`, updated on every `input` (a chip's write dispatches one too) and once at build, so a
  carried phrase is red the moment the model changes. Over the ceiling it takes the muted-to-red
  colour and sets `aria-invalid` on the field; the count is of the trimmed text, which is what
  `readValue` sends.
- The textarea no longer sets `maxlength`. It was the only thing that made typing stop silently at
  120 and a paste lose its tail, and it never applied to a value written by a chip or by the phrase
  memory anyway, so the field already held more than the browser allowed.
- Nothing blocks Run. The gateway's sentence stays the refusal, as it does for a geometry list.

`play.py` inlines the three asset files at import, so a running host needs a restart to serve this.
