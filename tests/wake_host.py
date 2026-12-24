"""Check the production wake branch with stand-ins for MultiNet and the scheduler."""
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
src = (root / "main/voice.c").read_text()
wake = src[src.index("static bool wake_detected("):src.index("static void process(")]
stubs = r"""
#include <assert.h>
#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
enum { AFE_PRIORITY=5, UI_PRIORITY=4, VAD_SPEECH=1 };
typedef struct {
    int vad_state, vad_cache_size, data_size;
    int16_t *vad_cache, *data;
} afe_fetch_result_t;
static bool in_speech, live;
static int used, wake_vad, calls, priority = AFE_PRIORITY;
static int marker, *recognizer = &marker;
static void clean(int *r) { assert(r == recognizer && priority == UI_PRIORITY); }
static struct { void (*clean)(int *); } iface = {clean}, *mn = &iface;
static void vTaskPrioritySet(void *task, int p) {
    assert(!task && p != priority);
    priority = p;
}
static bool keyword_audio(const int16_t *data, int n) {
    assert(priority == UI_PRIORITY && n == 1);
    ++calls;
    if (*data == 2) live = true; // touch started a session during cache inference
    return *data == 1;
}
"""
cases = r"""
int main(void) {
    int16_t cache = 1, pcm = 0;
    afe_fetch_result_t f = {0, 2, 2, &cache, &pcm};
    assert(!wake_detected(&f) && !calls && priority == AFE_PRIORITY);
    f.vad_state = VAD_SPEECH;
    assert(wake_detected(&f) && calls == 1 && priority == AFE_PRIORITY);
    assert(!wake_detected(&f) && calls == 2 && wake_vad == 1 && priority == AFE_PRIORITY);
    in_speech = false;
    cache = 0; pcm = 1;
    assert(wake_detected(&f) && calls == 4 && wake_vad == 2 && priority == AFE_PRIORITY);
    in_speech = false;
    cache = 2;
    assert(!wake_detected(&f) && calls == 5 && live && priority == AFE_PRIORITY);
    recognizer = NULL;
    assert(!wake_detected(&f) && calls == 5 && priority == AFE_PRIORITY);
}
"""
with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / "wake"
    subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-x", "c", "-", "-o", exe],
                   input=stubs + wake + cases, text=True, check=True)
    subprocess.run([exe], check=True)
print("PASS: priority restored on cache hit, normal detection, silence and concurrent wake")
