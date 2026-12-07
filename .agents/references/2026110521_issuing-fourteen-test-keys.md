# Issuing fourteen test keys on the gateway host

Run 2026-11-05 on `gwhs-host` as `admin`, from `/opt/gwhs-biohackathon-api-gateway/gateway`.
Purpose: hand one key per trial participant to the organiser, who mails them out.

## What was done

Fourteen team ids were added to the participant pool, in this order: `test-kaiyu`, `test-firozeh`,
`test-sarah`, `test-yunfei`, `test-morten`, `test-sahameh`, `test-zijian`, `test-ian`, `test-guowei`,
`test-haozhou`, `test-shuai`, `test-carlos`, `test-baktash`, `test-andi`, and — issued in the same
session, a moment later — `test-sabine` (Sabine), making fifteen.

The pool already held `dev` and `ops-layout`, so `tokens list` now prints seventeen ids. The two
pre-existing ids are not noise from this run.

Per id, serially:

```sh
(umask 077; uv run biohack-gateway tokens add --id "$id" > ~/test-keys/$id.token 2>/dev/null)
```

Serially because `tokens add` loads the whole pool, mutates it and replaces the file: two concurrent
adds would lose one entry. stdout of the verb is the token, so it survives the redirect; its two
`written:`/refresh notes go to stderr and are discarded.

Files and permissions: `~/test-keys/` is 0700, each `<id>.token` 0600, `~/test-keys/keys.csv`
(`id,token` with a header, fifteen data rows) 0600. `umask 077` before the redirect means a token
file is never briefly world-readable, which a later `chmod` would not prevent.

## Verification

- `tokens list` — seventeen ids, one per line, nothing else on stdout.
- Each `.token` file compares equal to its pool entry; every token is 43 characters, i.e. 32 bytes
  base64url with no padding.
- `GET /datasets` with `test-kaiyu` answered 200 on both `127.0.0.1:8000` and the public
  `api.global-wheat.com`; a wrong key and no key both answered 401 on both paths. The 200 needed no
  restart: the pool reloads on a file-stamp change, so a new id applies on the next request.
- `~/.config/biohack-gateway/tokens.json` was copied to the untracked `.agents/local/tokens.json`
  (mode 0600, ignored by `.gitignore`), and the two copies compared equal.

No token was printed, logged or committed; the two commit-check greps were not needed because
nothing tracked changed.
