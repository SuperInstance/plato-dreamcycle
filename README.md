# PLATO Dreamcycle — Background Task Scheduling Room

Schedule recurring tasks, report ticks, track overdue/retry states.

## Actions
- `schedule` — name, task_action, priority, schedule (interval/cron), max_retries, timeout
- `tick` — report task execution result (success/failed/timeout)
- `status` — get dreamcycle overview (stats, overdue, retrying)
- `cancel` — cancel a scheduled task

## Dream Cycle Protocol
Tasks have priority (low/normal/high/critical), retry limits, and timeout budgets.
Consecutive failures trigger retry → overdue. Overdue tasks flagged for intervention.

## Fleet Integration
- **flux-dream-cycle** (Rust): Production scheduler
- **fluxdreamcycle-go** (Go): Go port
- **flux-dream-cycle-c** (C11): ESP32/embedded port
- **cuda-dream-cycle**: GPU-aware variant with CUDA kernel scheduling
