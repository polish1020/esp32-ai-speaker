"""Exercise the real ops scheduler with a valid RTC before DHCP and on reconnect."""
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
ops = (root / "main/ops.c").read_text()
worker = ops[ops.index("static atomic_bool network_ready;"):ops.index("void ops_init(")]
source = r"""
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdatomic.h>
#include "session.h"

typedef struct { phase_t phase; provider_t provider; bool pending; } state_t;
static struct { unsigned bytes; } sd_pass;
static int tick, calls;
static int sent[18];
static bool ready;
#define pdMS_TO_TICKS(ms) (ms)
#define time(ptr) 1800000000
#define now_ms() (tick * 1000)
#define uxQueueMessagesWaiting(q) 1
#define control_updating() false
#define direct() true
#define ops_idle() true
#define mesh_poll() ((void)0)
#define xQueuePeek(q, ptr, delay) (*(ptr) = (state_t){IDLE, AGENT, false}, true)
#define vTaskDelay(ms) do {                         \
    if (++tick > 18) return;                        \
    ready = (tick >= 6 && tick < 12) || tick >= 17; \
    ops_network(ready);                             \
} while (0)

static bool heartbeat(state_t s) {
    printf("heartbeat at %d s, IP ready=%d\n", tick, ready);
    sent[calls++] = tick;
    return ready;
}
""" + worker + r"""
int main(void) {
    task(NULL);
    return calls == 2 && sent[0] == 6 && sent[1] == 17 ? 0 : 1;
}
"""
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / "scheduler.c"
    path.write_text(source)
    subprocess.run(["cc", "-std=c11", "-Wall", "-Werror", "-I", root / "main",
                    path, "-o", "scheduler"], cwd=tmp, check=True)
    subprocess.run(["./scheduler"], cwd=tmp, check=True)
