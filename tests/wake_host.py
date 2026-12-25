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

wake = src[src.index("static bool wake_detected("):src.index("static bool keyword_frame(")]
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
    assert(!wake_detected(&f, 0) && !calls && priority == AFE_PRIORITY);
    f.vad_state = VAD_SPEECH;
    assert(wake_detected(&f, 0) && calls == 1 && priority == AFE_PRIORITY);
    assert(!wake_detected(&f, 0) && calls == 2 && wake_vad == 1 && priority == AFE_PRIORITY);
    in_speech = false;
    cache = 0; pcm = 1;
    assert(wake_detected(&f, 0) && calls == 4 && wake_vad == 2 && priority == AFE_PRIORITY);
    in_speech = false;
    cache = 2;
    assert(!wake_detected(&f, 0) && calls == 5 && live && priority == AFE_PRIORITY);
    in_speech = false;
    // Only the stream-scoped onset supplied by keyword_frame reaches here.
    cache = 1; pcm = 0;
    assert(wake_detected(&f, 1) && calls == 6 && priority == AFE_PRIORITY);
    recognizer = NULL;
    assert(!wake_detected(&f, 0) && calls == 6 && priority == AFE_PRIORITY);
}
"""
with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / "wake"
    subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-x", "c", "-", "-o", exe],
                   input=stubs + wake + cases, text=True, check=True)
    subprocess.run([exe], check=True)
print("PASS: priority restored on cache hit, normal detection, silence and concurrent wake")

idle = src[src.index("static bool keyword_frame("):src.index("static void process(")]
idle_stubs = r"""
#include <stdlib.h>
#include <stdint.h>
#include <stdbool.h>
#include <assert.h>
#include <string.h>
enum { PRE_ROLL=16*224, VAD_SPEECH=1 };
static int16_t pre_roll[PRE_ROLL];
static int saved_samples, hold_samples, calls, weak_samples;
static unsigned idle_peak, idle_floor, weak_windows;
static bool in_speech, recognizer=true;
static unsigned last_output_ms;
#define now_ms() 2000
typedef struct {
    int vad_state, vad_cache_size, data_size;
    int16_t *vad_cache, *data;
} afe_fetch_result_t;
static bool wake_detected(const afe_fetch_result_t *f, uint32_t epoch) {
    assert(f->vad_state==VAD_SPEECH);
    if (epoch) {
        assert(epoch==7 && f->vad_cache==pre_roll);
        assert(f->vad_cache_size==2*16*96 && f->vad_cache[0]==7 && f->vad_cache[1024]==9);
        return true;
    }
    if (weak_windows) {
        if (calls++ == 0)
            assert(f->vad_cache_size == 2*PRE_ROLL && f->vad_cache[PRE_ROLL-512]==32);
        return true;
    }
    if (!calls++) {
        assert(f->vad_cache_size==2*PRE_ROLL);
        assert(f->vad_cache[0]==3 && f->vad_cache[PRE_ROLL-512]==9);
    } else assert(!f->vad_cache_size);
    return true;
}
"""
idle_cases = r"""
int main(void) {
    int16_t pcm[512]={0};
    afe_fetch_result_t f={.data_size=sizeof pcm, .data=pcm};
    for (int i=1;i<=9;i++) {
        pcm[0]=i;
        assert(!keyword_frame(&f, 22, 0));
    }
    assert(keyword_frame(&f, 70, 0) && !saved_samples && !f.vad_state);
    for(int i=0;i<27;i++) assert(keyword_frame(&f, 10, 0));
    assert(!keyword_frame(&f, 10, 0));
    last_output_ms=1500;
    assert(!keyword_frame(&f, 128, 0));
    saved_samples=0;
    f.vad_state=VAD_SPEECH;
    assert(keyword_frame(&f, 30, 0));
    f.vad_state=0;
    last_output_ms=0;
    f.vad_cache=pcm; f.vad_cache_size=sizeof pcm;
    for (int i=1;i<=9;i++) {
        pcm[0]=i;
        assert(!keyword_frame(&f, 200, 7) && !hold_samples);
    }
    f.vad_state=VAD_SPEECH;
    assert(keyword_frame(&f, 120, 7) && !saved_samples);
    // No VAD. The same peak must not admit isolated transients or
    // playback. Check that the first quiet frame survives in pre-roll.
    f.vad_state=0;
    calls=0; saved_samples=0;
    for (int i=0;i<48;i++) {
        for (int j=0;j<512;j++) pcm[j]=2;
        pcm[0]=32;
        assert(!keyword_frame(&f,32,0));
    }
    for (int j=1;j<512;j++) pcm[j]=j%2 ? 9 : -9;
    last_output_ms=1500;
    for (int i=0;i<8;i++) assert(!keyword_frame(&f,32,0));
    last_output_ms=0;
    for (int i=0;i<8;i++) assert(!keyword_frame(&f,32,7));
    for (int j=0;j<512;j++) pcm[j]=2;
    for (int i=0;i<7;i++) assert(!keyword_frame(&f,2,0));
    pcm[0]=32;
    for (int j=1;j<512;j++) pcm[j]=j%2 ? 9 : -9;
    assert(!keyword_frame(&f,32,0));
    assert(keyword_frame(&f,32,0) && weak_windows==1 && calls==1);
    for (int i=0;i<100;i++) keyword_frame(&f,32,0);
    assert(!hold_samples && !keyword_frame(&f,32,0) && idle_floor>=8 && weak_windows==1);
    // A modest rise on that learned background should stay quiet.
    for (int j=1;j<512;j++) pcm[j]=j%2 ? 13 : -13;
    for (int i=0;i<10;i++) assert(!keyword_frame(&f,32,0));
    recognizer=false;
    assert(!keyword_frame(&f, 90, 0));
}
"""
with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / "idle"
    subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-x", "c", "-", "-o", exe],
                   input=idle_stubs + idle + idle_cases, text=True, check=True)
    subprocess.run([exe], check=True)
print("PASS: weak onset, bounded pre-roll, hold, loudspeaker tail and missing model")

# Run the actual chunk assembler and command dispatch, including stale results.
keyword = src[src.index("static bool keyword_audio("):src.index("static bool wake_detected(")]
labels = src[src.index("enum { XIAODOU"):src.index("bool voice_xiaodou_wake(")]
mn_stub = r"""
#include <assert.h>
#include <stdlib.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
typedef enum {ESP_MN_STATE_DETECTED, ESP_MN_STATE_TIMEOUT} esp_mn_state_t;
typedef struct { int num, command_id[1]; float prob[1]; } esp_mn_results_t;
static int16_t samples[512];
static int chunk = 512, used, wake_candidates, wake_audio_ms, wake_compute_ms;
static unsigned wake_phrase, wake_score, last_output_ms;
static unsigned live, expected_gain = 16;
static unsigned mn_limited, mn_rejected, mn_gate, mn_at_ms;
static int model, *recognizer = &model;
static esp_mn_results_t result;
static int64_t now_ms(void) { static int t; return t += 18; }
static esp_mn_state_t detect(int *r, int16_t *buf) {
    assert(r == recognizer);
    if (!expected_gain) {
        // No saturation even for the largest peak seen on the device.
        assert(buf[2] > 32000 && buf[2] < INT16_MAX && buf[1] == -buf[2]);
        assert(buf[3] == buf[2]/2);
    } else {
        assert(buf[0] == 3*(int)expected_gain && buf[511] == 4*(int)expected_gain);
        if (buf[1])
            assert(buf[1] == INT16_MIN && buf[2] == INT16_MAX);
    }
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
        assert(wake_phrase == (id <= 2 ? (unsigned)id : 0));
        assert(wake_score == (id <= 2 ? 750u : 0u));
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
    expected_gain = 0;
    unsigned rejected = mn_rejected;
    int peaks[] = {8070,9254,11526};
    for (int i=0;i<3;i++) {
        raw[2]=peaks[i]; raw[1]=-raw[2]; raw[3]=raw[2]/2;
        result = (esp_mn_results_t){1, {XIAODOU}, {0.111f}};
        assert(keyword_audio(raw, 512) && mn_gate==110 && wake_score==111);
        assert(mn_at_ms && mn_limited==(unsigned)(i+1) && raw[2]==peaks[i]);
    }
    result = (esp_mn_results_t){1, {XIAODOU}, {0.110f}};
    assert(keyword_audio(raw, 512));
    result = (esp_mn_results_t){1, {XIAODOU}, {0.109f}};
    assert(!keyword_audio(raw, 512) && mn_rejected==rejected+1);
    raw[1] = raw[2] = 0;
    raw[3] = 128;
    expected_gain = 32;
    result = (esp_mn_results_t){1, {XIAODOU}, {0.158f}};
    assert(keyword_audio(raw, 512));
    raw[3] = 32;
    expected_gain = 85;
    result = (esp_mn_results_t){1, {XIAODOU}, {0.109f}};
    assert(!keyword_audio(raw,512) && raw[3]==32);
    raw[3] = 10;
    expected_gain = 47;
    result = (esp_mn_results_t){1, {XIAODOU}, {0.109f}};
    assert(!keyword_audio(raw,512));
    raw[3] = 32;
    live = 1;
    expected_gain = 16;
    result = (esp_mn_results_t){1, {XIAODOU}, {0.279f}};
    assert(!keyword_audio(raw, 512) && mn_gate==280);
    result = (esp_mn_results_t){1, {XIAODOU}, {0.303f}};
    assert(keyword_audio(raw, 512));
    live = 0;
    last_output_ms = (uint32_t)now_ms();
    result = (esp_mn_results_t){1, {XIAODOU}, {0.303f}};
    assert(!keyword_audio(raw, 512) && mn_gate==350);
}
"""
with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / "keyword"
    subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-x", "c", "-", "-o", exe],
                   input=mn_stub + labels + keyword + mn_cases, text=True, check=True)
    subprocess.run([exe], check=True)
print("PASS: both wake IDs, unknown and empty results, chunk timing and scores")

# Exercise complete AFE frames through the production uplink queue boundary.
process = src[src.index("static void process("):src.index("void voice_init(")]
guard = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdlib.h>
#include <stdint.h>
enum { SAMPLES=320, VOICE_READY, WAKE, REWAKE, VAD_SPEECH, AGENT, ESP_FAIL, LOCAL };
typedef struct { uint32_t epoch; int16_t pcm[SAMPLES]; bool reference; } pcm_frame_t;
typedef struct { int kind, value; uint32_t epoch, stream; } speaker_event_t;
typedef struct { int ret_value, data_size, vad_state; int16_t *data; } afe_fetch_result_t;
static unsigned live=4, stream_id=9, playing_stream=9, last_output_ms, active_provider=AGENT;
static int saved_samples, hold_samples, weak_samples;
static unsigned afe_peak, processed_samples, wake_hits, guarded_samples, dropped_frames;
static unsigned guard_late_ms, guard_quiet_ms;
static unsigned queued_frames, backlog_max, ref_peak, hits;
static int t, model, *recognizer=&model;
static bool keyword_guard=true, in_speech;
static struct { int speech; } voice_trace;
#define control_updating() false
#define vTaskDelay(x) ((void)0)
#define ops_afe_tick() ((void)0)
#define now_ms() (1000+t*20+(t>=12 ? 160 : 0))
#define uxQueueMessagesWaiting(q) 1
#define xQueueReceive(q, f, w) abort()
#define xQueueSend(q, f, w) enqueue(f)
static afe_fetch_result_t *fetch_frame(void) {
    static int16_t pcm[SAMPLES];
    static afe_fetch_result_t f={.data_size=SAMPLES*2, .vad_state=VAD_SPEECH, .data=pcm};
    t++;
    f.vad_state = t==11 ? 0 : VAD_SPEECH;
    if (t==31) { playing_stream=0; last_output_ms=now_ms(); }
    if (t==44) { playing_stream=9; keyword_guard=false; }
    if (t==45) { keyword_guard=true; active_provider=LOCAL; }
    if (t==61) {
        assert(hits==1 && guarded_samples==58*SAMPLES && queued_frames==34);
        assert(guard_quiet_ms==20 && guard_late_ms==20);
        exit(0);
    }
    for(int i=0;i<SAMPLES;i++) f.data[i]=t;
    return &f;
}
static bool enqueue(pcm_frame_t *p) {
    assert(p->epoch==live);
    for(int i=0;i<SAMPLES;i++) assert(p->pcm[i]==((t==43||t==44)?t:0));
    return true;
}
static bool post(speaker_event_t e) {
    if (e.kind==VOICE_READY) return true;
    assert(e.kind==REWAKE && e.stream==9 && e.epoch==4 && t==17);
    ++hits;
    return true;
}
static bool keyword_frame(afe_fetch_result_t *f, unsigned peak, uint32_t epoch) {
    assert(peak == (unsigned)t);
    assert(epoch==4 && (t<=30||t>=45));
    return f->data[0]==17;
}
"""
with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / "guard"
    subprocess.run(["cc", "-std=c11", "-x", "c", "-", "-o", exe],
                   input=guard + process.replace("afe->fetch(engine)", "fetch_frame()")
                   + "int main(void) { process(NULL); }", text=True, check=True)
    subprocess.run([exe], check=True)
print("PASS: guarded DSH and local playback, tail, name event and free interruption")
