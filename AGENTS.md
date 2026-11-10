# Global Wheat BioHackathon API Gateway

Agent entry point for this repository: the constraints, the layout, and where to look. What the
project is and why it is built this way is [`README.md`](README.md); durable notes are under
`.agents/`.

## Goal

Let BioHackathon participants (Göttingen, 2026-12-07 to 12-11, hybrid) use a global wheat dataset
and segmentation models **without downloading data, deploying models, or owning a GPU**: fetching an
image and getting a model result are each a single HTTP call.

## Architecture

The API contract joins the image, metadata and compute surfaces:

- **Image plane** (live) — private S3 behind CloudFront. Image objects only, written once at publish
  by a PUT from the publishing host in the bucket's own region: no server to go down, and no mutable
  object, so a change is a new path rather than an invalidation.
- **Metadata plane** (live) — the publisher generates one index per dataset from a pinned upstream
  revision; the gateway loads it at startup and serves it from memory, so a republish arrives as a
  restart. This is the one deliberate exception to static-first.
- **Compute plane** (implemented and deployed; see the [deployment record](.agents/references/2026102105_gateway-resource-bound-fixes.md)) — the
  same gateway on one EC2 host authenticates and routes inference work to model backends. Its region is
  environment configuration: the host runs in `eu-central-1`. A backend is any service that
  implements the backend protocol over an authenticated, non-public link — a GPU container on a lab
  machine or a rented VPS, or a managed-API wrapper on the gateway host itself, which calls a hosted
  model with its own credential and budget. The provider is a deployment choice, not a fixed route.
  The implementations live in a **private** repository that this one links as the submodule at
  `models/`, so the code, the containers and the weights they load stay private while the contract
  stays public; [`rules/models.md`](.agents/rules/models.md) is what that link must and must not do.
- **Contract plane** — this repository: the OpenAPI surface, the data layout, examples, and the
  participant-facing site at <https://docs.global-wheat.com>.

Dataset image and mask bytes bypass the gateway: it returns public `data.*` URLs by index lookup,
never by concatenating client input into a key or path. Participant uploads are the exception:
the gateway temporarily receives and forwards them, without publishing or retaining them. The
architecture and three domains are in [`README.md`](README.md).

The dataset ids are `gwhd`, `gwfss` and — once the full annotation is released — `gwhs`, plus
`gwhs-temp` for development. Addresses are `(dataset, row)`, where the row is the absolute row number
of the pinned upstream revision; see [`docs/data-layout.md`](docs/data-layout.md).

## Directory Structure

```
.
├── AGENTS.md              agent entry point (this file)
├── .agents/
│   ├── rules/             short, binding constraints (project.md + design-philosophy.md + one per package)
│   ├── references/        detailed execution records and lessons learned
│   ├── plans/             agreed execution plans; a finished one is renamed with ✅ and left as an archive
│   └── skills/            agent-facing skills; each is a directory with a SKILL.md
├── zensical.toml          docs site config: docs/content → site/, published to GitHub Pages
├── docs/                  documentation subproject (Zensical)
│   ├── data-layout.md     internal contract: object layout, addressing, index fields — unpublished
│   ├── scripts/           make_figures.py (every figure), make_notebook.py (the .ipynb),
│   │                      record_notebook.py (the quickstart's recorded outputs),
│   │                      make_models.py (a model page's parameter table), sync_clients.py
│   └── content/           the site's pages and assets: the only thing Zensical builds
│       ├── api/           the contract, the clients, the framed reference, and the frame's script
│       ├── datasets/      what a row is, then one page per dataset, with their figures
│       ├── models/        the GPUs behind the API, then one page per model or family
│       └── examples/      the live demo, the notebook page the .ipynb is generated from,
│                          and the agent-skills page
├── clients/               the API as a function, one directory per language; routes.json is shared
│   ├── python/            global_wheat.py + its pyproject, lock, and the pytest checks
│   ├── js/                core + browser/Node entries, package.json and node --test checks
│   └── java/              GlobalWheat.java + tests/Checks.java (a local HTTP server, no dependency)
├── gateway/               FastAPI gateway: auth, datasets, model routing, cache and upload admission
│   └── src/biohack_gateway/  installed app package, framed pages, and token CLI
├── datasets/              upstream parquet cache + publisher CLI: parquet → image objects in S3 + metadata index
├── models/                submodule: private implementations of every served model — GPU
│                          containers and the managed-API wrapper on the gateway host
├── deploy/                host bring-up, the dataset bucket and its CDN, bootstrap scripts
├── scripts/               mechanical checks: the private-data scan that CI and the hook run
├── .githooks/             pre-commit wrapper for the same scan (enable with core.hooksPath)
└── .github/workflows/     docs.yml builds and publishes the site; privacy.yml runs the scan
```

## Tech Stack

- **Python** 3.12+, environments and dependencies managed by `uv` (one independent
  `pyproject.toml` + `uv.lock` per Python subproject; no root package).
- **Gateway**: FastAPI + uvicorn + Pydantic v2; an installed package (`src/biohack_gateway`),
  deployed with systemd, not Docker.
- **Datasets**: pyarrow + Pillow + boto3, exposed as the `biohack-datasets` CLI.
- **Docs**: Zensical (pinned) + markdown-exec, built from `docs/content/` and published to
  <https://docs.global-wheat.com> by `.github/workflows/docs.yml`.
- **Clients**: Python (`numpy`, `requests`, `Pillow`), Java (the JDK), and JavaScript (a
  dependency-free core plus browser and Node entries; Node resizing uses `sharp`). These five
  files are downloaded from the site, never published to an index.
- **Quality gates**: `pytest` for tests, `mypy` (strict) for types, `ruff` for lint and
  format. Run each with `uv run` inside the subproject directory.

## Coding Style

- Every module, function, and class carries a **NumPy-style docstring** (Sphinx/Napoleon
  compatible). Include `Parameters`, `Returns`, `Raises`, and `Examples` only when they
  add information.
- Comment the *why*, not the *what*: record constraints, invariants, and non-obvious
  decisions. Do not narrate code that already reads plainly.
- Keep the main path visible with guard clauses; treat deep nesting as a design signal.
- Design each function around one coherent responsibility and reason to change.

## Commits

- **Check for a token or a private network address before every commit.** Test credential and
  address shapes rather than a list of known values: committed secrets remain in other clones.
  Both checks must come back empty; inspect excluded test fixtures separately for real credentials.

  ```sh
  # 1. any host address or private/CGNAT prefix in the staged change. The script prints
  #    `file:line`, classifies each hit and names its allowed exceptions. A shape rule alone
  #    cannot see a subnet: the check that skipped every token followed by `/` missed a real
  #    /24 for four days in 2026-11, so the prefix has its own pass.
  scripts/check-private-data.sh --staged

  # 2. a literal handed to a credential-shaped name (tests hold constants, so they are skipped)
  git diff --cached -U0 -- . ':!**/tests/**' | grep -E '^\+' \
    | grep -iE "(key|token|secret|password)[[:space:]]*[=:][[:space:]]*[\"'][A-Za-z0-9_/+-]{16,}"
  ```

  A real address belongs in the untracked `.agents/local/`, per
  [`rules/project.md`](.agents/rules/project.md) §Security; the ranges to *write* in a document are
  `192.0.2.0/24`, `198.51.100.0/24`, `203.0.113.0/24` and `2001:db8::/32`. Enable the same check in
  this clone once with `git config core.hooksPath .githooks`. Rotating a token is a minute, and
  rewriting a public history is not.

## Working Notes

`.agents/` holds durable project knowledge, split strictly by kind:

- **`rules/` — constraints, and nothing else.** `project.md` holds repo-wide invariants,
  `design-philosophy.md` holds the process for deciding what to build, and one short file per
  package (`gateway.md`, `datasets.md`, `clients.md`, `docs.md`, `deploy.md`, `models.md`) holds package-specific
  constraints. A rule states what must hold and why it was identified; it never contains
  history, log output, anecdotes, or "we tried X". If it cannot be stated in a few lines, it
  is a note, not a rule, and belongs in `references/`. `models.md` is the one file describing a
  directory that is not part of this repository's own tree: `models/` is a submodule, and the rules
  for operating it are still this repository's to keep. `backend-pool.md` is the one file that is not
  a package's: it holds the machines that serve a model, who may reach them, and one router per fault
  domain, and it is kept current in place because an agent acting on a stale row acts on a machine
  that has moved.
- **`references/` — detail, decisions, and lessons.** Every non-trivial session writes one
  file named `YYYYMMDDHH_<topic>.md` recording what was done, the commands run, the observed
  results, what broke, and what to do differently next time. This is the only place for
  narrative detail and failure records. Do not restate rules here; link to them.
- **`plans/` — agreed execution plans.** `YYYYMMDDHH_<topic>.md`, kept current while the work is
  open, and renamed `YYYYMMDDHH_✅<topic>.md` when it is finished so it stops being updated. It is
  an archive at that point; the record of what actually happened belongs in `references/`.
- **`skills/` — agent-facing skills.** Each skill is a directory with a `SKILL.md` carrying `name`
  and `description` frontmatter. It is public and may be fetched by a participant's agent; keep it
  to the instructions an agent needs, link the contract rather than copying it, and never put a
  credential or a private address in it.

## Where to Look

- Binding constraints for this repo: [`.agents/rules/project.md`](.agents/rules/project.md)
- Per-package constraints: [`.agents/rules/`](.agents/rules) — `clients.md` is what the three client
  files must and must not be (no response models, identical names, decoders only here)
- The implementations behind the model ids, and the link to their private repository:
  [`.agents/rules/models.md`](.agents/rules/models.md) — what `models/` is for, and the constraints
  that keep it inert for this repository's own build and tests.
- The machines that serve a model, and who may reach them:
  [`.agents/rules/backend-pool.md`](.agents/rules/backend-pool.md) — the pool itself, kept current,
  and the reason an address there means nothing outside the lab's tailnet. A machine is named there
  by the alias its answers carry, and the alias-to-address map is `.agents/local/pool.md`: untracked,
  and a clone without it resolves no machine.
- The participant-facing agent skill:
  [`.agents/skills/global-wheat-api/SKILL.md`](.agents/skills/global-wheat-api/SKILL.md)
- Execution records and lessons: [`.agents/references/`](.agents/references)
- Host reachability troubleshooting:
  [`references/2026101513_host-unreachable-from-the-utokyo-network.md`](.agents/references/2026101513_host-unreachable-from-the-utokyo-network.md)
  — capture on the host and inspect `ip route get <client-ip>` before changing network policy.
- Data layout contract: [`docs/data-layout.md`](docs/data-layout.md)
- Architecture discussion and decision log (SiYuan note, external): "黑客松API服务架构设计"
