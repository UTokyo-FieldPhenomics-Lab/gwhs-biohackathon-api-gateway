#!/usr/bin/env bash
# One rehearsal of variant A: two L4 instances, each hosting its half of the plan, timed end to end.
#
# This is the plan's rented tier as it would run at the event, minus the ids ECR does not carry
# (sprout, both yolo26 ids, and the GWHSS fine-tunes that have no container yet). Card 1 takes the
# short-answer models; card 2 takes the backbones and — for a measurement the plan only estimated —
# `internvl-u`, the heaviest thing the pool serves.
#
# Both instances are destroyed at the end: at most VARIANT_A_MAX_MINUTES each, finished or not. The
# reports are kept under `~/.local/state/gwhs/variant-a-<timestamp>-card{1,2}.log`.
#
# Usage:
#
#     deploy/aws-variant-a-trial.sh
#
# Resource identifiers come from `~/.config/gwhs/gpu-probe.env`, as in the probe.

set -uo pipefail

ENV_FILE=${GWH_PROBE_ENV:-$HOME/.config/gwhs/gpu-probe.env}
if [[ -f $ENV_FILE ]]; then
  # shellcheck disable=SC1090
  source "$ENV_FILE"
fi

: "${TRIAL_AMI:?set TRIAL_AMI in $ENV_FILE}"
: "${SECURITY_GROUP:?set SECURITY_GROUP in $ENV_FILE}"
: "${REGISTRY:?set REGISTRY in $ENV_FILE}"
: "${SUBNETS:?set SUBNETS in $ENV_FILE}"
REGION=${REGION:-eu-central-1}
PROFILE=${PROFILE:-biohack-gpu-backend}
STATE_DIR=${STATE_DIR:-$HOME/.local/state/gwhs}
MAX_MINUTES=${VARIANT_A_MAX_MINUTES:-45}
ROOT_GB=${TRIAL_ROOT_GB:-250}
STAMP=$(date +%Y%m%dT%H%M%S)

HERE=$(cd "$(dirname "$0")" && pwd)

CARD1="sam3.1-meta:sam3.1-meta:12711:20261105 gwfss-segformer-b4:gwfss-segformer-b4:12712:20261105 tasselnetv4:tasselnetv4:12713:20261105"
CARD2="dinov3-vitl16:dinov3-vitl16:12714:20261105 dinov3-vith16plus:dinov3-vith16plus:12715:20261105 internvl-u:internvl-u:12716:20261103"

mkdir -p "$STATE_DIR"

render() {
  local images=$1 out=$2
  sed -e "s|@REGISTRY@|$REGISTRY|g" -e "s|@IMAGES@|$images|g" \
    "$HERE/aws-gpu-trial-userdata.sh" >"$out"
}

# Launches one instance in the first AZ that will take it, and prints its id.
launch_one() {
  local images=$1 name=$2 ud id subnet
  ud=$(mktemp)
  render "$images" "$ud"
  for pair in $SUBNETS; do
    subnet=${pair%%:*}
    id=$(aws ec2 run-instances --region "$REGION" \
      --image-id "$TRIAL_AMI" --instance-type g6.xlarge --subnet-id "$subnet" \
      --security-group-ids "$SECURITY_GROUP" --iam-instance-profile "Name=$PROFILE" \
      --count 1 --user-data "file://$ud" \
      --block-device-mappings "[{\"DeviceName\":\"/dev/sda1\",\"Ebs\":{\"VolumeSize\":$ROOT_GB,\"VolumeType\":\"gp3\",\"DeleteOnTermination\":true}}]" \
      --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=$name},{Key=purpose,Value=variant-a-rehearsal}]" \
      --query 'Instances[0].InstanceId' --output text 2>&1)
    if [[ $id == i-* ]]; then
      echo "  $name launched $id in ${pair##*:}" >&2
      echo "$id"
      rm -f "$ud"
      return 0
    fi
    echo "  $name ${pair##*:}: $(printf '%s' "$id" | tr '\n' ' ' | cut -c1-90)" >&2
  done
  rm -f "$ud"
  return 1
}

terminate() {
  aws ec2 terminate-instances --region "$REGION" --instance-ids "$1" \
    --query 'TerminatingInstances[0].CurrentState.Name' --output text 2>&1 | tail -1
}

echo "== launching"
id1=$(launch_one "$CARD1" variant-a-card1) || { echo "card 1 could not be launched"; exit 1; }
id2=$(launch_one "$CARD2" variant-a-card2) || { echo "card 2 could not be launched — releasing card 1"; terminate "$id1"; exit 1; }

report1="$STATE_DIR/variant-a-$STAMP-card1.log"
report2="$STATE_DIR/variant-a-$STAMP-card2.log"
deadline=$(( $(date +%s) + MAX_MINUTES * 60 ))

echo "== waiting for both reports (cap ${MAX_MINUTES} min)"
while [[ $(date +%s) -lt $deadline ]]; do
  aws ec2 get-console-output --region "$REGION" --instance-id "$id1" --latest --query Output --output text >"$report1" 2>/dev/null || true
  aws ec2 get-console-output --region "$REGION" --instance-id "$id2" --latest --query Output --output text >"$report2" 2>/dev/null || true
  if grep -q '=== gpu trial end ===' "$report1" && grep -q '=== gpu trial end ===' "$report2"; then
    break
  fi
  sleep 30
done

echo "== tearing down"
terminate "$id1"
terminate "$id2"

for n in 1 2; do
  report="$STATE_DIR/variant-a-$STAMP-card$n.log"
  echo "--- card $n ($report)"
  grep -aE '^--- |^call |^health |^pull |^NVIDIA|^[0-9]+ MiB|^/dev/root' "$report" 2>/dev/null | tail -30
done
