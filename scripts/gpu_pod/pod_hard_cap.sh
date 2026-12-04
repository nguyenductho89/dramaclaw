#!/bin/bash
# Destroys this Vast instance after MAX_MIN minutes whatever happens (the controlling machine may be gone).
MAX_MIN=${MAX_MIN:-250}
set -a; eval "$(tr '\0' '\n' < /proc/1/environ | grep -E '^(CONTAINER_ID|CONTAINER_API_KEY)=' | sed -E "s/^([A-Z_]+)=(.*)$/\1='\2'/")"; set +a
echo "$(date -u +%FT%TZ) hard cap ${MAX_MIN}m start" >> /opt/bench/hardcap.log
sleep $(( MAX_MIN * 60 ))
echo "$(date -u +%FT%TZ) hard cap reached: destroying $CONTAINER_ID" >> /opt/bench/hardcap.log
echo y | /opt/instance-tools/bin/vastai destroy instance "$CONTAINER_ID" --api-key "$CONTAINER_API_KEY" >> /opt/bench/hardcap.log 2>&1
