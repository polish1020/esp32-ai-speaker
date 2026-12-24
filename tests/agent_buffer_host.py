"""Exercise the production DSH pre-roll with a virtual packet clock."""
from pathlib import Path
import subprocess
import tempfile

src = (Path(__file__).resolve().parents[1] / "main/voice.c").read_text()
producer = src[src.index("bool play_delta("):src.index("// The board DAC")]
start = src.index("if (active_provider == AGENT) {", src.index("static void playback("))
gate = src[start:src.index("while (active_provider == LOCAL", start)]
stubs = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
enum { PCM24, END, FAREWELL, LOCAL, AGENT, MALLOC_CAP_SPIRAM, output = 1 };
typedef struct {int type; uint32_t epoch, id; size_t count; int16_t *pcm;} packet_t;
static uint32_t live=1, stream_id=1, agent_ready, agent_wait_ms, tts_preload_ms;
static unsigned tick, mode, bytes;
static int active_provider=AGENT;
#define heap_caps_malloc(n, flags) malloc(n)
#define pdMS_TO_TICKS(t) (t)
#define pdTRUE 1
static bool queue_local(packet_t *b) { (void)b; abort(); }
static int mbedtls_base64_decode(void *out, size_t len, size_t *size, const void *src, size_t n) {
    (void)out; (void)len; (void)src; (void)n;
    *size = bytes;
    return 0;
}
static int xQueueSend(int q, packet_t *p, int wait) {
    (void)q; (void)wait;
    free(p->pcm);
    return pdTRUE;
}
static int64_t now_ms(void) { return tick; }
static unsigned uxQueueSpacesAvailable(int q) { (void)q; return mode == 3 ? 1 : 60; }
static bool finish_on_stream(uint32_t, uint32_t, bool);
"""
cases = r"""
static void vTaskDelay(int n) {
    tick += n;
    assert(tick <= 280);
    if (mode == 1 && tick == 15) assert(finish_audio(live, false));
    if (mode == 2 && tick == 10) ++stream_id;
    if (mode == 4 && tick % 40 == 0) assert(play_delta(live,"audio"));
}
static void check(unsigned scenario, unsigned expected) {
    mode = scenario;
    tick = 0;
    bytes = 80 * 48;
    packet_t b = {.id = ++stream_id, .epoch = live};
    assert(play_delta(live,"audio"));
    assert(tts_preload_ms == 80);
    GATE
    assert(agent_wait_ms == expected);
    if (mode == 2) assert(agent_ready != stream_id);
    if (mode == 4) assert(tts_preload_ms == 400);
}
int main(void) {
    check(0,280); // stalled sender
    check(1,15);  // short completed response
    check(2,10);  // interrupt
    check(3,0);   // nearly full queue
    check(4,160); // five 80 ms packets, independent of delivery speed
}
"""
with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / "buffer"
    subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-x", "c", "-", "-o", exe],
                   input=stubs + producer + cases.replace("GATE", gate), text=True, check=True)
    subprocess.run([exe], check=True)
print("PASS: DSH pre-roll timing, cancellation, full FIFO and short replies")
