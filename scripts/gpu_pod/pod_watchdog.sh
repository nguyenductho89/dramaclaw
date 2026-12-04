#!/bin/bash
# Destroys this Vast instance when ComfyUI has had no work and produced no output for IDLE_MIN minutes
# (the controlling machine may be suspended; a rented pod keeps billing while nothing renders).
IDLE_MIN=${IDLE_MIN:-25}
GRACE_MIN=${GRACE_MIN:-45}   # setup and the first clip
set -a; eval "$(tr '\0' '\n' < /proc/1/environ | grep -E '^(CONTAINER_ID|CONTAINER_API_KEY)=' | sed -E "s/^([A-Z_]+)=(.*)$/\1='\2'/")"; set +a
LAST=$(( $(date +%s) + GRACE_MIN * 60 - IDLE_MIN * 60 ))
LOG=/opt/bench/watchdog.log
echo "$(date -u +%FT%TZ) watchdog start idle=${IDLE_MIN}m grace=${GRACE_MIN}m" >> "$LOG"
while sleep 60; do
  busy=$(curl -s -m 5 http://127.0.0.1:8188/queue | python3 -c 'import sys,json;d=json.load(sys.stdin);print(len(d.get("queue_running",[]))+len(d.get("queue_pending",[])))' 2>/dev/null || echo 0)
  [ "${busy:-0}" != "0" ] && LAST=$(date +%s)
  newest=$(find /opt/comfyui/output -type f -printf '%T@\n' 2>/dev/null | sort -n | tail -1 | cut -d. -f1)
  [ -n "$newest" ] && [ "$newest" -gt "$LAST" ] && LAST=$newest
  idle=$(( $(date +%s) - LAST ))
  if [ "$idle" -gt $(( IDLE_MIN * 60 )) ]; then
    echo "$(date -u +%FT%TZ) idle ${idle}s: destroying instance $CONTAINER_ID" >> "$LOG"
    echo y | /opt/instance-tools/bin/vastai destroy instance "$CONTAINER_ID" --api-key "$CONTAINER_API_KEY" >> "$LOG" 2>&1
    exit 0
  fi
done
