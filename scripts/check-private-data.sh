#!/usr/bin/env bash
# Find host addresses and private prefixes in this repository before they become public.
#
# One set of rules, three sources:
#
#   scripts/check-private-data.sh              tracked files in the working tree (CI)
#   scripts/check-private-data.sh --staged     the index (pre-commit)
#   scripts/check-private-data.sh --rev <rev>  one commit or tree (history checks)
#
# A host address is `a.b.c.d` with no slash. A prefix is `a.b.c.d/nn`. They are checked
# separately: a prefix names a network, not a machine, and both are coordinates.
#
# The only prefixes a document may write are the RFC 5737 documentation ranges and RFC 3849
# `2001:db8::/32`. Two further exemptions are deliberate and named here, not inferred:
#
#   - a whole special-purpose block, written exactly (`10.0.0.0/8`, `172.16.0.0/12`,
#     `192.168.0.0/16`, `100.64.0.0/10`), names a registry entry rather than a deployment.
#     Any prefix inside one of them is still a finding.
#   - `172.17.0.0/16` is the bridge Docker creates on every host when the daemon starts.
#     The runbook quotes it because the daemon's default is what it configures.
#
# Output is `file:line: token (class)`, one finding per line, and a non-zero exit means the
# content must not be committed.
#
# Written after 2026-11-06, when two campus /24s sat in a public reference for four days
# because the check in AGENTS.md recognised host addresses only: its lookahead excluded
# anything followed by `/`, so a CIDR could not match at all. See
# `.agents/references/2026111012_private-network-addresses-in-public-history.md`.

set -euo pipefail

readonly USAGE='usage: check-private-data.sh [--staged | --rev <rev>]'

# Host-shaped IPv4: four octets with no slash after them. `OpenSSH.Server~~~~0.0.1.0` is a
# feature name and a version string is not an address, so the lookarounds skip both.
readonly HOST_RE='(?<![\w~.])\d{1,3}(?:\.\d{1,3}){3}(?![\w/])'
# A prefix, extracted separately so it can be classified instead of skipped.
readonly CIDR_RE='(?<![\w.])(\d{1,3}(?:\.\d{1,3}){3})/(\d{1,2})(?![\w/])'
# IPv6 unique-local (fc00::/7) and link-local (fe80::/10), with or without a prefix.
readonly V6_RE='(?<![\w:])([fF][cCdD][0-9a-fA-F]{2}|[fF][eE][89abAB][0-9a-fA-F]):[0-9a-fA-F:]*(/[0-9]{1,3})?'

rev=''
staged=0
case "${1:-}" in
    '') ;;
    --staged) staged=1 ;;
    --rev)
        [[ $# -eq 2 && -n ${2:-} ]] || { printf '%s\n' "$USAGE" >&2; exit 2; }
        rev=$2
        ;;
    -h|--help) printf '%s\n' "$USAGE"; exit 0 ;;
    *) printf '%s\n' "$USAGE" >&2; exit 2 ;;
esac

# The host allowlist is unchanged from AGENTS.md: loopback, the unspecified address, the IMDS
# endpoint, and the three IPv4 documentation ranges. The network address of a block this script
# allows as a class name is also listed: it names the block, not a machine, and this file's own
# classification table writes those five without a prefix.
host_allowed() {
    case "$1" in
        127.0.0.1|0.0.0.0|169.254.169.254) return 0 ;;
        10.0.0.0|172.16.0.0|192.168.0.0|100.64.0.0|172.17.0.0) return 0 ;;
        192.0.2.*|198.51.100.*|203.0.113.*) return 0 ;;
    esac
    return 1
}

# Print the class of a prefix that must not be committed, or nothing when it may be. The
# arithmetic is integral: every value is below 2^32, so awk's doubles are exact.
cidr_class() {
    awk -v t="$1" '
        function i4(s, a) { split(s, a, "."); return a[1]*16777216 + a[2]*65536 + a[3]*256 + a[4] }
        function same(net, len, base, blen) { return len == blen && i4(net) == i4(base) }
        function inside(net, len, base, blen) {
            if (len < blen) return 0
            return int(i4(net) / 2^(32-blen)) == int(i4(base) / 2^(32-blen))
        }
        BEGIN {
            split(t, p, "/"); net = p[1]; len = p[2] + 0
            if (len > 32) exit
            # A whole block, written exactly, is the registry entry and not a deployment.
            if (same(net, len, "10.0.0.0", 8) || same(net, len, "172.16.0.0", 12) ||
                same(net, len, "192.168.0.0", 16) || same(net, len, "100.64.0.0", 10)) exit
            # Documentation space, including a part of it.
            if (inside(net, len, "192.0.2.0", 24) || inside(net, len, "198.51.100.0", 24) ||
                inside(net, len, "203.0.113.0", 24)) exit
            # The Docker bridge, which is the same on every host.
            if (inside(net, len, "172.17.0.0", 16)) exit
            if (inside(net, len, "10.0.0.0", 8) || inside(net, len, "172.16.0.0", 12) ||
                inside(net, len, "192.168.0.0", 16)) { print "RFC 1918 CIDR"; exit }
            if (inside(net, len, "100.64.0.0", 10)) { print "CGNAT CIDR"; exit }
        }'
}

if [[ -n $rev ]]; then
    source=("$rev")
elif (( staged )); then
    source=(--cached)
else
    source=()
fi

red=0
while IFS= read -r hit; do
    # `git grep <rev>` prefixes every line with the revision; the report wants path:line.
    [[ -n $rev ]] && hit=${hit#"$rev":}
    path=${hit%%:*}
    rest=${hit#*:}
    line=${rest%%:*}
    text=${rest#*:}

    while IFS= read -r token; do
        host_allowed "$token" && continue
        printf '%s:%s: %s (host address)\n' "$path" "$line" "$token"
        red=1
    done < <(printf '%s\n' "$text" | grep -oP "$HOST_RE" || true)

    while IFS= read -r token; do
        class=$(cidr_class "$token")
        [[ -n $class ]] || continue
        printf '%s:%s: %s (%s)\n' "$path" "$line" "$token" "$class"
        red=1
    done < <(printf '%s\n' "$text" | grep -oP "$CIDR_RE" || true)

    while IFS= read -r token; do
        lower=${token,,}
        case "$lower" in
            # The two blocks themselves, named as ranges rather than as deployments.
            fc00::/7|fe80::/10) continue ;;
            fc*|fd*) class='ULA address' ;;
            *) class='link-local address' ;;
        esac
        printf '%s:%s: %s (%s)\n' "$path" "$line" "$token" "$class"
        red=1
    done < <(printf '%s\n' "$text" | grep -oP "$V6_RE" || true)
done < <(git grep -n -I -P \
    -e "$HOST_RE" -e "$CIDR_RE" -e "$V6_RE" "${source[@]}" -- . 2>/dev/null || true)

exit "$red"
