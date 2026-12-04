# Pod-side guards for a rented Vast.ai instance

Both scripts run **on the pod** and destroy it with the instance's own container key (read from `/proc/1/environ`), so a
stalled or suspended controlling session cannot keep it billing. Copy them with `scp` and start each in its own tmux
session right after setup:

```
scp -F <ssh_cfg> scripts/gpu_pod/pod_hard_cap.sh scripts/gpu_pod/pod_watchdog.sh pod:/opt/bench/
ssh -F <ssh_cfg> pod "tmux new -d -s hardcap 'MAX_MIN=135 bash /opt/bench/pod_hard_cap.sh'; \
                      tmux new -d -s watchdog 'IDLE_MIN=25 GRACE_MIN=60 bash /opt/bench/pod_watchdog.sh'"
```

- `pod_hard_cap.sh`: destroys the pod after `MAX_MIN` minutes whatever happens. Set it from the spend cap:
  minutes = (cap in USD / price per hour) x 60, with the cap at most the Vast balance minus a margin.
- `pod_watchdog.sh`: destroys the pod when ComfyUI has had no queued work and produced no output for `IDLE_MIN`
  minutes (`GRACE_MIN` covers setup and the first clip).

Logs: `/opt/bench/hardcap.log`, `/opt/bench/watchdog.log`. After a normal cleanup destroy the pod yourself first.
