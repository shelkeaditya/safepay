# Incident 004: Control plane stopped by killall on wrong host

Status: Resolved
Date: 2026-12-19
Severity: P3 (lab)

## Summary
While trying to restart the worker's runtime, a pasted block containing `sudo k3s-killall.sh` ran in the shell of k3s-server instead of the worker. That stopped the k3s control plane (k3s.service stopped at ~16:33 IST), and `kubectl` returned "connection refused" on 127.0.0.1:6443.

## Impact
- k3s control plane stopped at ~16:33 IST
- `kubectl` returned "connection refused" on 127.0.0.1:6443
- Second incident at ~16:53 IST for the same reason

## Timeline
- ~16:33 IST: `sudo k3s-killall.sh` ran in k3s-server shell instead of worker; k3s.service stopped
- ~16:53 IST: Same mistake repeated; k3s control plane stopped again
- ~16:34 IST and ~16:54 IST: `sudo systemctl start k3s` each time; nodes returned to Ready within about a minute

## Detection
Detected when `kubectl` returned "connection refused" on 127.0.0.1:6443 after running `sudo k3s-killall.sh` in the wrong shell.

## Root cause
Multi-line commands were pasted without confirming which host the shell belonged to, and the instructions did not make the target host unmistakable.

## Resolution
Each time: `sudo systemctl start k3s`; nodes returned to Ready within about a minute.

## What went well
- `sudo systemctl start k3s` recovered the control plane quickly each time
- Nodes returned to Ready within about a minute

## What went poorly
- Multi-line commands were pasted without confirming which host the shell belonged to
- Instructions did not make the target host unmistakable
- Same mistake happened twice

## Action items

| ID | Action | Owner | Status |
|---|---|---|---|
| A1 | Add a "which host" warning to docs and CLAUDE.md for destructive commands | me | Not started |
