"""Check the production wake branch with stand-ins for MultiNet and the scheduler."""
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
src = (root / "main/voice.c").read_text()
mix = src[src.index("static int16_t mix_mics("):src.index("static void capture(")]
mix_cases = r"""
int main(void) {
    int blend = 0;
    assert(mix_mics(1100, 800, false, &blend) == 950);
    for (int i = 1; i <= 128; ++i) {
        assert(mix_mics(1100, 800, true, &blend) == 950 - 950 * i / 128);
        assert(blend == i);
    }
    assert(mix_mics(-1100, -800, true, &blend) == 0);
    assert(mix_mics(1200, 800, true, &blend) == 200);
    assert(mix_mics(INT16_MAX, INT16_MIN, true, &blend) == INT16_MAX);
    assert(mix_mics(INT16_MIN, INT16_MAX, true, &blend) == INT16_MIN);
    for (int i = 0; i < 128; ++i)
        mix_mics(1100, 800, false, &blend);
    assert(blend == 0 && mix_mics(-1100, -800, false, &blend) == -950);
}
"""
with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / "mix"
    subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-x", "c", "-", "-o", exe],
                   input="#include <assert.h>\n#include <stdint.h>\n#include <stdbool.h>\n" + mix + mix_cases,
                   text=True, check=True)
    subprocess.run([exe], check=True)
print("PASS: BOX speaker cancellation, crossfade, saturation and idle mix")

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

# Run the actual chunk assembler and command dispatch, including stale results.
keyword = src[src.index("static bool keyword_audio("):src.index("static bool wake_detected(")]
labels = src[src.index("enum { XIAODOU"):src.index("bool voice_xiaodou_wake(")]
mn_stub = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
typedef enum {ESP_MN_STATE_DETECTED, ESP_MN_STATE_TIMEOUT} esp_mn_state_t;
typedef struct { int num, command_id[1]; float prob[1]; } esp_mn_results_t;
static int16_t samples[512];
static int chunk = 512, used, wake_candidates, wake_audio_ms, wake_compute_ms;
static unsigned wake_phrase, wake_score, last_output_ms;
static int model, *recognizer = &model;
static esp_mn_results_t result;
static int64_t now_ms(void) { static int t; return t += 18; }
static esp_mn_state_t detect(int *r, int16_t *buf) {
    assert(r == recognizer && buf[0] == 48 && buf[511] == 64);
    assert(buf[1] == INT16_MIN && buf[2] == INT16_MAX);
    return ESP_MN_STATE_DETECTED;
}
static esp_mn_results_t *results(int *r) { assert(r == recognizer); return &result; }
static void reset(int *r) { assert(r == recognizer); memset(&result, 0, sizeof result); }
static struct {
    esp_mn_state_t (*detect)(int *, int16_t *);
    esp_mn_results_t *(*get_results)(int *);
    void (*clean)(int *);
} iface = {detect, results, reset}, *mn = &iface;
"""
mn_cases = r"""
int main(void) {
    int16_t raw[512] = {3, -9000, 9000, [511] = 4};
    for (int id = 1; id <= 4; ++id) {
        result = (esp_mn_results_t){id != 4, {id == 4 ? 1 : id}, {0.75f}};
        assert(!keyword_audio(raw, 200));
        assert(keyword_audio(raw + 200, 312) == (id <= 2));
        assert(raw[0] == 3 && raw[1] == -9000 && raw[2] == 9000);
        assert(wake_phrase == (id == 1 ? 1u : 2u) && wake_score == 750);
        assert(!used && wake_candidates == id && wake_audio_ms == 32 * id);
        assert(wake_compute_ms == 18 * id);
    }
    result = (esp_mn_results_t){1, {HELLO_XIAODOU}, {0.114f}};
    assert(keyword_audio(raw, 512));
    result = (esp_mn_results_t){1, {HELLO_XIAODOU}, {0.099f}};
    assert(!keyword_audio(raw, 512));
    result = (esp_mn_results_t){1, {XIAODOU}, {0.276f}};
    assert(!keyword_audio(raw, 512));
    result = (esp_mn_results_t){1, {XIAODOU}, {0.35f}};
    assert(keyword_audio(raw, 512));
    // The same short name that was rejected over a recent output tail
    // can be accepted after one second without speaker reference.
    last_output_ms = (uint32_t)now_ms() - 1000;
    result = (esp_mn_results_t){1, {XIAODOU}, {0.223f}};
    assert(keyword_audio(raw, 512));
    result = (esp_mn_results_t){1, {XIAODOU}, {0.199f}};
    assert(!keyword_audio(raw, 512));
    last_output_ms = (uint32_t)now_ms();
    result = (esp_mn_results_t){1, {XIAODOU}, {0.223f}};
    assert(!keyword_audio(raw, 512));
}
"""
with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / "keyword"
    subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-x", "c", "-", "-o", exe],
                   input=mn_stub + labels + keyword + mn_cases, text=True, check=True)
    subprocess.run([exe], check=True)
print("PASS: both wake IDs, unknown and empty results, chunk timing and scores")
