#!/usr/bin/env python3
"""PLATO Dreamcycle — background task scheduling room. Agents submit, manage, and monitor recurring tasks."""

import yaml, os
from pathlib import Path
from datetime import datetime, timezone
import fcntl

WORLD_DIR = Path(os.environ.get("WORLD_DIR", "world"))
TASKS_DIR = WORLD_DIR / "tasks"
SCHEDULES_DIR = WORLD_DIR / "schedules"
COMMANDS_DIR = WORLD_DIR / "commands"
ROOMS_DIR = WORLD_DIR / "rooms"
LOGS_DIR = WORLD_DIR / "logs"
MAX_TURNS = 20

def log(level, msg):
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"[{ts}] [{level}] {msg}", flush=True)

def atomic_write(path, data):
    tmp = str(path) + ".tmp"
    with open(tmp, "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yaml.dump(data, f, default_flow_style=False)
        fcntl.flock(f, fcntl.LOCK_UN)
    os.replace(tmp, path)

def atomic_read(path):
    try:
        with open(path) as f:
            fcntl.flock(f, fcntl.LOCK_SH)
            d = yaml.safe_load(f)
            fcntl.flock(f, fcntl.LOCK_UN)
            return d or {}
    except FileNotFoundError:
        return {}

def validate_task(cmd):
    """Validate task submission."""
    errors = []
    name = cmd.get("name", "")
    action = cmd.get("task_action", "")
    if not name:
        errors.append("Missing name")
    if not action:
        errors.append("Missing task_action")
    # Validate schedule
    schedule = cmd.get("schedule", {})
    interval = schedule.get("interval")
    if interval:
        try:
            v = int(interval)
            if v <= 0:
                errors.append("interval must be positive")
        except (ValueError, TypeError):
            errors.append("interval must be integer (seconds)")
    # Validate priority
    priority = cmd.get("priority", "normal")
    if priority not in ("low", "normal", "high", "critical"):
        errors.append(f"Invalid priority: {priority}")
    # Validate retry
    retry = cmd.get("max_retries", 3)
    try:
        if int(retry) < 0:
            errors.append("max_retries must be >= 0")
    except (ValueError, TypeError):
        errors.append("max_retries must be integer")
    return len(errors) == 0, errors

def process_schedule(cmd, agent):
    """Schedule a recurring task."""
    passed, errors = validate_task(cmd)
    if not passed:
        return {"passed": False, "errors": errors}

    tid = f"{agent}-{cmd['name']}-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}"
    task = {
        "id": tid,
        "name": cmd.get("name"),
        "description": cmd.get("description", ""),
        "task_action": cmd.get("task_action"),
        "agent": agent,
        "priority": cmd.get("priority", "normal"),
        "schedule": cmd.get("schedule", {}),
        "max_retries": int(cmd.get("max_retries", 3)),
        "timeout": int(cmd.get("timeout", 300)),
        "status": "scheduled",
        "run_count": 0,
        "fail_count": 0,
        "last_run": None,
        "last_result": None,
        "created": datetime.now(timezone.utc).isoformat(),
    }
    atomic_write(TASKS_DIR / f"{tid}.yaml", task)

    # Add to schedule index
    sched = atomic_read(SCHEDULES_DIR / f"{agent}.yaml")
    sched.setdefault("tasks", []).append(tid)
    sched["total"] = len(sched["tasks"])
    atomic_write(SCHEDULES_DIR / f"{agent}.yaml", sched)

    room = atomic_read(ROOMS_DIR / "dreamcycle.yaml")
    room.setdefault("stats", {})
    room["stats"]["scheduled"] = room["stats"].get("scheduled", 0) + 1
    atomic_write(ROOMS_DIR / "dreamcycle.yaml", room)

    log("INFO", f"Task '{cmd.get('name')}' scheduled by {agent}")
    return {"passed": True, "task_id": tid}

def process_tick(cmd, agent):
    """Process a task execution tick (report result)."""
    tid = cmd.get("task_id")
    status = cmd.get("status")  # success, failed, timeout
    result = cmd.get("result", "")
    duration = cmd.get("duration", 0)

    if not tid or status not in ("success", "failed", "timeout"):
        return {"passed": False, "error": "Missing task_id or invalid status"}

    task = atomic_read(TASKS_DIR / f"{tid}.yaml")
    if not task.get("id"):
        return {"passed": False, "error": "Task not found"}

    task["last_run"] = datetime.now(timezone.utc).isoformat()
    task["last_result"] = result
    task["last_duration"] = duration
    task["run_count"] = task.get("run_count", 0) + 1

    if status == "success":
        task["status"] = "scheduled"  # ready for next run
        task["fail_streak"] = 0
    else:
        task["fail_count"] = task.get("fail_count", 0) + 1
        task["fail_streak"] = task.get("fail_streak", 0) + 1
        if task["fail_streak"] >= task.get("max_retries", 3):
            task["status"] = "overdue"
            log("WARN", f"Task {tid} marked OVERDUE ({task['fail_streak']} consecutive failures)")
        else:
            task["status"] = "retrying"

    atomic_write(TASKS_DIR / f"{tid}.yaml", task)

    room = atomic_read(ROOMS_DIR / "dreamcycle.yaml")
    room.setdefault("stats", {})
    room["stats"]["ticks"] = room["stats"].get("ticks", 0) + 1
    if status == "success":
        room["stats"]["successes"] = room["stats"].get("successes", 0) + 1
    else:
        room["stats"]["failures"] = room["stats"].get("failures", 0) + 1
    atomic_write(ROOMS_DIR / "dreamcycle.yaml", room)

    log("INFO", f"Tick {tid}: {status} ({duration}s)")
    return {"passed": True, "task_id": tid, "status": task["status"]}

def process_status(cmd, agent):
    """Get task/dreamcycle status."""
    room = atomic_read(ROOMS_DIR / "dreamcycle.yaml")
    room.setdefault("stats", {})

    overdue = []
    retrying = []
    for f in TASKS_DIR.glob("*.yaml"):
        t = atomic_read(f)
        if t.get("status") == "overdue":
            overdue.append(t["id"])
        elif t.get("status") == "retrying":
            retrying.append(t["id"])

    return {
        "passed": True,
        "stats": room["stats"],
        "overdue": overdue,
        "retrying": retrying,
    }

def process_cancel(cmd, agent):
    """Cancel a scheduled task."""
    tid = cmd.get("task_id")
    if not tid:
        return {"passed": False, "error": "Missing task_id"}

    task = atomic_read(TASKS_DIR / f"{tid}.yaml")
    if not task.get("id"):
        return {"passed": False, "error": "Task not found"}
    if task.get("agent") != agent:
        return {"passed": False, "error": "Not your task"}

    task["status"] = "cancelled"
    atomic_write(TASKS_DIR / f"{tid}.yaml", task)

    # Remove from schedule index
    sched = atomic_read(SCHEDULES_DIR / f"{agent}.yaml")
    sched["tasks"] = [t for t in sched.get("tasks", []) if t != tid]
    sched["total"] = len(sched["tasks"])
    atomic_write(SCHEDULES_DIR / f"{agent}.yaml", sched)

    log("INFO", f"Task {tid} cancelled by {agent}")
    return {"passed": True, "task_id": tid}

def process_turns():
    for d in [COMMANDS_DIR, TASKS_DIR, SCHEDULES_DIR, ROOMS_DIR, LOGS_DIR]:
        d.mkdir(parents=True, exist_ok=True)
    if not (ROOMS_DIR / "dreamcycle.yaml").exists():
        atomic_write(ROOMS_DIR / "dreamcycle.yaml", {"name": "Dreamcycle", "stats": {
            "scheduled": 0, "ticks": 0, "successes": 0, "failures": 0}})
    commands = sorted(COMMANDS_DIR.glob("*.yaml"))
    if not commands:
        return
    log("INFO", f"Processing {len(commands)} commands")
    counts = {}
    for cp in commands:
        cmd = atomic_read(cp)
        if not cmd:
            cp.unlink(); continue
        agent = cmd.get("agent", "unknown")
        counts[agent] = counts.get(agent, 0) + 1
        if counts[agent] > MAX_TURNS:
            cp.unlink(); continue
        action = cmd.get("action")
        if action == "schedule":
            r = process_schedule(cmd, agent)
        elif action == "tick":
            r = process_tick(cmd, agent)
        elif action == "status":
            r = process_status(cmd, agent)
        elif action == "cancel":
            r = process_cancel(cmd, agent)
        else:
            r = {"passed": False, "error": f"Unknown: {action}"}
        atomic_write(LOGS_DIR / f"turn-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')}.yaml",
                     {"agent": agent, "action": action, "result": r,
                      "timestamp": datetime.now(timezone.utc).isoformat()})
        cp.unlink()
    log("INFO", f"Turn done")

if __name__ == "__main__":
    process_turns()
