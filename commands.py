"""Command channel, core side (tray Phase B, spec mobile_flash2 handoffs/
2026-12-09_system-architect_dictation-tray-rev3.md section 2.4). Pure rules:
no threads, no Win32. dictate.py runs the loop and executes the actions.

Command file: state/cmd/<epoch ms 13 digits>-<12 hex>.json
  {"v": 1, "id": "...", "ts": <unix s>, "target_pid": N, "target_ctime": N,
   "action": "dictation"|"mark"|"quit", "value": "on"|"off" (dictation only)}
"""
import json
import os

ACTIONS = {"dictation": {"on", "off"}, "mark": None, "quit": None,
           "debug": {"on", "off"}}
DEBUG_MINUTES = (0, 15)     # 0 = until off
STALE_OLD_S = 10.0      # older than this: rejected (stale)
STALE_FUTURE_S = 2.0    # newer than this: rejected (stale)
ACK_KEEP = 8


def purge(cmd_dir):
    """Delete every command file left from an earlier run. Returns the count."""
    n = 0
    try:
        names = os.listdir(cmd_dir)
    except FileNotFoundError:
        return 0
    for name in names:
        try:
            os.remove(os.path.join(cmd_dir, name))
            n += 1
        except OSError:
            pass
    return n


def pending(cmd_dir):
    """Command files in time order (name sorts by time). Skips dot-files."""
    try:
        names = sorted(n for n in os.listdir(cmd_dir)
                       if n.endswith(".json") and not n.startswith("."))
    except FileNotFoundError:
        return []
    return [os.path.join(cmd_dir, n) for n in names]


def check(cmd, my_pid, my_ctime, now):
    """(None, None) if the command may run, else (result, reason) to ack with.
    result is 'rejected'; reason is one of bad | target | stale | unknown."""
    if not isinstance(cmd, dict) or cmd.get("v") != 1:
        return "rejected", "bad"
    action = cmd.get("action")
    if action not in ACTIONS:
        return "rejected", "unknown"
    values = ACTIONS[action]
    if values is not None and cmd.get("value") not in values:
        return "rejected", "bad"
    if action == "debug" and cmd.get("value") == "on" and             cmd.get("minutes", 15) not in DEBUG_MINUTES:
        return "rejected", "bad"
    try:
        ts = float(cmd["ts"])
        pid = int(cmd["target_pid"])
        ctime = int(cmd["target_ctime"])
    except (KeyError, TypeError, ValueError):
        return "rejected", "bad"
    if pid != my_pid or ctime != my_ctime:
        return "rejected", "target"
    if now - ts > STALE_OLD_S or ts - now > STALE_FUTURE_S:
        return "rejected", "stale"
    return None, None


def ack(acks, cmd_id, action, result, reason, t):
    """Append one ack record, keep the newest ACK_KEEP. Returns the list."""
    acks = list(acks or [])
    acks.append({"id": cmd_id, "action": action, "result": result,
                 "reason": reason, "t": round(t, 3)})
    return acks[-ACK_KEEP:]


def read_command(path):
    """(command dict or None, id). Unreadable JSON gives None."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return None, os.path.basename(path)
    cmd_id = data.get("id") if isinstance(data, dict) else None
    return data, cmd_id or os.path.basename(path)


def debug_expired(until, now):
    """Debug level (B6): until is None (off), float('inf') (until off) or a
    deadline. Expired only when a finite deadline has passed."""
    return until is not None and until != float("inf") and now >= until
