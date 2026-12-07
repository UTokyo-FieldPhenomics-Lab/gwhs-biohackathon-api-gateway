# `gwhs` is served through CloudFront signed URLs

2026-12-07. The full `gwhs` annotation is released to the event's participants, not to the internet,
so its `data.*` prefix is restricted and the gateway hands out signed addresses for it. Every other
dataset keeps a public URL. The AWS side was configured by the operator; this record covers what was
built in the gateway and what the host still needs.

## What the distribution does now

`data.global-wheat.com` has a second behavior, `gwhs/*`, with **Restrict viewer access: Yes** and a
single trusted key group holding one public key (`K3N0W3314Y522S`). `Default (*)` still answers
Restrict viewer access: No, so `gwhd/*`, `gwfss/*` and `dev/*` are unchanged. An unsigned request for
the restricted prefix is refused by the behavior before the object is asked for, which is why the
`403` appears even while the prefix is empty.

The key pair was generated **on the host**, so the private half never travelled:

```bash
# SSM session or send-command, as the service user
umask 077
openssl genrsa -out ~/.config/biohack-gateway/cf-gwhs.pem 2048
openssl rsa -pubout -in ~/.config/biohack-gateway/cf-gwhs.pem -out ~/.config/biohack-gateway/cf-gwhs.pub
```

Only the `.pub` file was copied out, by reading the command output. The host is reached through
Systems Manager now — the overlay is gone (`202612072130_cloud-backends-without-an-overlay.md`), and
`aws ssm send-command`/`start-session` is the whole access path.

## What the gateway does

A new module, `gateway/src/biohack_gateway/signing.py`, signs a **canned policy** — one exact URL and
one `DateLessThan` — with RSA-SHA1 and appends `Expires`, `Signature` and `Key-Pair-Id` in
CloudFront's own base64 alphabet (`+`→`-`, `=`→`_`, `/`→`~`; the RFC 4648 alphabet is refused as
malformed).

Three properties were chosen deliberately:

- **One entry point.** `datasets.image_addresses` builds every `data.*` address, for both surfaces
  and for the URL a backend is told to fetch, so it takes the signer. Nothing else constructs an
  object URL, which is what makes "a restricted dataset is never handed out unsigned" a property
  rather than a checklist.
- **`Expires` is rounded up to whole lifetimes.** The signed string is identical for a whole window
  (900 s by default, at least one lifetime away and at most two), so a 1,000-row page signs each row
  once and the browser, the edge cache and a re-request all see the same URL. Signing on every
  request would also have cost about 0.3 ms per row for no benefit.
- **A half-configured host refuses to start.** `BIOHACK_CF_SIGNED_DATASETS` without
  `BIOHACK_CF_KEY_PAIR_ID` or a readable RSA key raises `SignerError` while the app is built.
  Answering unsigned addresses is a `403` for every participant and the worst failure available.

Settings, all in `~/.config/biohack-gateway/env`:

```
BIOHACK_CF_SIGNED_DATASETS=gwhs
BIOHACK_CF_KEY_PAIR_ID=<the K... id>
BIOHACK_CF_PRIVATE_KEY_PATH=/home/admin/.config/biohack-gateway/cf-gwhs.pem
# optional: BIOHACK_CF_URL_LIFETIME_SECONDS=900
```

`cryptography` is the only new dependency. `boto3` is deliberately absent: signing is local, and the
gateway still has no S3 client.

## What did not need changing

The three clients, `/play`, and every model container. A signed address is still one `GET` with no
credential, so `fetch(url)`, `<img src>` and a container's `urllib` fetch all work untouched; the
container already forwards the path and query of a URL it is given. The publisher is unaffected
because `publish` verifies objects with its own IAM key straight to the bucket.

The result cache needed nothing either: its key is `(dataset, revision, row, model, query)` and never
the address, so a signature that expires mid-day invalidates nothing.

## Verification

`uv run pytest` — 370 passed, 82 skipped (the skips are the opt-in live checks). `mypy` strict
clean, `ruff check` clean. The new tests generate a key per test, verify the signature by rebuilding
the canned policy and checking it with the public half, and assert the window arithmetic at its
boundary.

End to end on the host, once `gwhs` is published: a signed `.../gwhs/images/00000000.<ext>` answers
`200`, the same URL without its query string answers `403`, and `.../gwhd/images/00000000.jpg` still
answers `200`.

## Still open

- `datasets/sources.yaml` has `gwhs.upstream: null`. Pinning the released revision, `fetch`,
  `publish --dataset gwhs --bucket …`, then a restart is the remaining cutover
  (`202611030745_full-gwhd-and-gwfss-published.md` for the shape of that run).
- The participant site and the agent skill still say `gwhs` is not served; that pass lands with the
  publish.
- A replacement host regenerates the key pair and swaps the public key in the key group. Keeping a
  copy of the private key off-host saves that CloudFront edit but is not required.
