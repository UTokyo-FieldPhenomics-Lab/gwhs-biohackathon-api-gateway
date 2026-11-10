# Private network addresses in a public history

On 2026-11-10 a scan of the public repository found two campus `/24`s in
`.agents/references/202611060155_dgx-four-cards.md:42`, committed on 2026-11-06 (`06e09da`) and
served at `origin/main` (`9e931c0`, 409 commits) until the rewrite below. The check in `AGENTS.md`
had reported nothing throughout. This is what was found, why the check did not see it, what changed,
and how the history was rewritten. Commit ids are the pre-rewrite ones, the identity in the bundle,
unless a sentence names a post-rewrite commit.

## What was found

The command in `AGENTS.md` §Commits, run on `HEAD`, prints nothing — and run against the line that
carries the two prefixes it still prints nothing, because its lookahead `(?![\w/])` excludes every
token followed by `/`. No CIDR can match it by construction. The regex before 2026-10-21,
`\b([0-9]{1,3}\.){3}[0-9]{1,3}\b`, matches both prefixes' host part on that same line and would
have reported them.

`06e09da` (pre-rewrite) introduced the two prefixes on the day the DGX's four cards were recorded. The check had
been taught to skip CIDRs on 2026-10-21 (`10bd629`, *"the address check skips a CIDR and a version
string, so neither needs an exception"*): that commit replaced the regex that would have seen them.
Sixteen days later the blind spot was used, and the rewrite below changed both commits.

A whole-tree scan of `HEAD` found eight lines in five files naming a private or CGNAT prefix: the
two campus `/24`s, three AWS default-VPC `/20`s, Docker's `172.17.0.0/16` pair, and three lines
that name `100.64.0.0/10` as the CGNAT block itself. Under the new script the three finding lines
carry five findings; the other five lines are the named exceptions below.

The same pass found account names and home paths that the brief had recorded as clean:
`<the DGX account>`, `<machine>\<account>` and the Intel host's login, the 5090's account and its
Windows profile directory, the home PC's account and host name, and several `/home/<user>` paths.
They are placeholders now; the values are in `.agents/local/pool.md`.

## Why the check missed it

The check tested the shape of an address, not its meaning. In October it was deliberately taught
that a CIDR is "a subnet, not a machine", so its lookahead excluded every token followed by `/`; a
private prefix could not match whatever it named. The rule it enforced banned
"deployment-specific addresses" while the same paragraph allowed "illustrative address ranges", so
a LAN prefix read as illustration rather than as a coordinate. And the check was a command in
`AGENTS.md`, not a hook or a job: enforcement depended on remembering to run a detector that was
blind to this shape, and the pre-commit hook the 2026-10-21 plan promised was never landed. Four
mechanisms, each reasonable on its own; together they held a real campus segment in a public
reference for four days.

## What changed in HEAD

- `.agents/references/202611060155_dgx-four-cards.md` — the two campus prefixes become
  `<the workstation's LAN>` and `<the plant-factory LAN>`, matching the file's `<the 5090's LAN>`
  style. A reader still learns that the path crossed two room LANs, which is why the measurement
  was slow.
- `.agents/references/202611060345_aws-gpu-capacity.md` — the gateway VPC's three `/20`s become
  "the VPC's other two /20 subnets beside the gateway's own". The number added nothing a reader
  needed and named the subnet the gateway runs in.
- Thirteen references and the local-backend runbook — account names, host names and home paths
  become role placeholders (`<the DGX account>`, `<the 5090's account>`, `<machine>\<account>`,
  `/home/<user>`, `<the profile directory>`). `admin` and `ubuntu` stay: they are the Debian and
  Ubuntu image defaults, and the systemd unit's `EnvironmentFile` is a deployed path.
- `scripts/check-private-data.sh` — one scan, three sources: the working tree (CI), `--staged`
  (the index, for the hook), and `--rev <rev>` (a commit, for history checks). Host addresses keep
  the `AGENTS.md` regex and allowlist; prefixes are extracted separately and classified by
  containment. Output is `file:line: token (class)`; any finding exits `1`.
- `.githooks/pre-commit` — `exec`s the same script with `--staged`. Enable once per clone with
  `git config core.hooksPath .githooks`; it adds no rule of its own.
- `.github/workflows/privacy.yml` — the same script on every push and pull request, with no path
  filter.
- `.agents/rules/project.md` §Security — a private prefix is named as a coordinate in host *and*
  prefix form; RFC 1918 and `100.64.0.0/10` are banned in both; the document ranges are RFC 5737
  and `2001:db8::/32`; a whole block is allowed only through the script's named exceptions.
- `AGENTS.md` §Commits — the address command is replaced by `scripts/check-private-data.sh
  --staged`, with one sentence on why a shape rule cannot be trusted to see a subnet; the
  write-list gains `2001:db8::/32` and the hook's one-time enable line.

The exceptions the script names, and why:

- a whole special-purpose block written exactly (`10.0.0.0/8`, `172.16.0.0/12`,
  `192.168.0.0/16`, `100.64.0.0/10`) is a registry entry, not a deployment. Any prefix inside one
  is still a finding, so the two campus `/24`s remain red.
- `172.17.0.0/16` is the bridge Docker creates on every host; the runbook quotes it because the
  daemon's default is what it configures.

## The history rewrite

At the owner's instruction the history was rewritten on 2026-11-10, after a bundle of every ref:
`.agents/local/history-before-rewrite-2026111012.bundle` (11 MB) and `refs-before-rewrite.txt` beside
it. `git filter-repo --replace-text` replaced, in every blob and in commit messages:

- the two campus `/24`s and the one machine address, with the placeholders and the alias HEAD now
  uses;
- the gateway VPC's three `/20`s, with role placeholders;
- the account names, host names and home paths HEAD had already replaced.

Nothing else changed. One commit became a no-op and was pruned: `2c3e247`, which had replaced the
machine address with its alias — the parent already carries the alias after the pass, so the change
is empty. Every other commit is rewritten, not removed; `git rev-list --count --all` is 412 where it
was 413. `admin` and `ubuntu` stay, as in HEAD: they name an image, not a person.

A scan of every reachable commit (`git log --all -p` through the script's patterns) finds no private
prefix, no machine address and no account name; the only prefixes left are the classes the script
allows (`100.64.0.0/10`, Docker's `172.17.0.0/16`) and the RFC 5737 ranges. The script is green on
`HEAD`, on `main`, and on the rewritten `06e09da` (`faa6c36`).

The pre-rewrite record is the table below; those SHAs exist only in the bundle, and the exact
strings are in `.agents/local/private-history.tsv` (untracked):

| Date | Pre-rewrite commit | File | Hit | Kind | Pre-rewrite state |
|---|---|---|---|---|---|
| 2026-10-15 | `46432bcfc` | `2026101523_reaching-the-api-host…` | `100.64.0.0/10` | CIDR | gone |
| 2026-10-16 | `914327ad1` | `deploy/backends.md` | `100.64.0.0/10` | CIDR | gone (renamed) |
| 2026-10-16 | `91ff6cfca` | `2026101522_interactive-key…` | `100.64.0.0/10` | CIDR | **yes** |
| 2026-10-16 | `9861a100d` | `2026101513_host-unreachable…` | `100.64.0.0/10` | CIDR | gone |
| 2026-10-21 | `0bccfe72d` | `AGENTS.md` | `100.64.0.0/10` | CIDR | gone |
| 2026-10-21 | `4e8b0ce03` | `deploy/gpu-backends.md` | `100.64.0.0/10` | CIDR | gone (renamed) |
| 2026-11-02 | `5947970b8` | `2026110215_dinov3-backbones.md` | `192.168.<room-a>.228` | host | gone (pruned) |
| 2026-11-02 | `de7bc1088` | `deploy/gpu-backends-local.md` | `100.64.0.0/10` | CIDR | **yes** |
| 2026-11-04 | `14c68142f` | `2026110418_dgx-station…` | `172.17.0.1/16` | CIDR | **yes** (Docker) |
| 2026-11-04 | `14c68142f` | `2026110418_dgx-station…` | `172.17.0.0/16` | CIDR | **yes** (Docker) |
| 2026-11-06 | `06e09dad4` | `202611060155_dgx-four-cards.md` | `192.168.<room-a>.0/24` | CIDR | **yes** |
| 2026-11-06 | `06e09dad4` | `202611060155_dgx-four-cards.md` | `192.168.<plant>.0/24` | CIDR | **yes** |
| 2026-11-06 | `aaf68a334` | `202611060345_aws-gpu-capacity.md` | `172.31.<gateway>.0/20` | CIDR | **yes** |
| 2026-11-06 | `aaf68a334` | `202611060345_aws-gpu-capacity.md` | `172.31.<az-b>.0/20` | CIDR | **yes** |
| 2026-11-06 | `aaf68a334` | `202611060345_aws-gpu-capacity.md` | `172.31.<az-c>.0/20` | CIDR | **yes** |

The first commit the rewrite changed is `e6201ea` (2026-10-09), the one that added the first
`AGENTS.md` with a `/home/<user>` path; every commit from it onward gained a new SHA — 411 of the
413, all but the initial commit. The two campus `/24`s sat in 18 public commits, and the one host
address in a single commit, `5947970b8`.

**The rewrite was pushed on 2026-11-10** as a force-push to `main`; `origin/main` now points at the
rewritten history, and the old `9e931c0` is no longer on the branch. Every other clone must be
re-cloned or reset — a fetch alone keeps the old objects and the old SHAs. GitHub keeps unreachable
objects readable for a while after a force-push, so the old history is not gone from the remote the
moment it lands; the repository has no forks, so a garbage-collection request to GitHub is the
remaining step.

## Verification

- `scripts/check-private-data.sh` on the rewritten tree: no output, exit `0`.
- A staged file holding a host address and a `/24` inside a private block: two findings, exit `1`;
  removed, exit `0`.
- `scripts/check-private-data.sh --rev HEAD` and `--rev main`: exit `0`.
- `--rev 06e09da` no longer resolves; the rewritten commit `faa6c36` is green. The pre-rewrite tree
  is in the bundle, where the same scan is red.

Before the rewrite, run against `06e09da`, the new check was **red** and the old command stayed
green on the same commit, which is exactly why the line survived. After it, the commit that carried
the leak has no reachable tree with it.
