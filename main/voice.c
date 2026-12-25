#include "ops.h"
#include "esp_log.h"
#include "voice.h"
#include "local.h"
#include "esp_board_init.h"
#include "esp_afe_sr_models.h"
#include "esp_wn_models.h"
#include "esp_mn_models.h"
#include "esp_mn_speech_commands.h"
#include "model_path.h"
#include "esp_heap_caps.h"
#include "mbedtls/base64.h"
#include "driver/gpio.h"
#include <stdlib.h>
#include <string.h>
#include <time.h>

atomic_int mic_peak, ref_peak;
atomic_uint keyword_epoch;
atomic_uint live, dropped_frames, interruptions, backlog_max;
atomic_int active_provider, channel_peak[4];
QueueHandle_t upstream;
static const esp_afe_sr_iface_t *afe;
static esp_afe_sr_data_t *engine;
static QueueHandle_t output;
// Zero denotes an unscoped event and an unprimed TTS queue.
static atomic_uint stream_id = 1;
atomic_uint brief_reply_stream;
atomic_uint tts_tail_waits, dac_interval_ms, dac_errors;
atomic_uint clip_frames, ref_overflows, afe_peak, agent_wait_ms;
atomic_uint captured_samples, processed_samples, queued_frames, read_errors;
static atomic_uint last_output_ms;
atomic_bool keyword_guard = true;
atomic_uint guarded_samples, keyword_breaks;
atomic_uint guard_late_ms, guard_quiet_ms;
static atomic_uint playing_stream;
static atomic_uint agent_ready;
typedef enum { PCM24, CHIME, END, FAREWELL } audio_kind_t;
typedef struct {
    audio_kind_t type;
    uint32_t id, epoch;
    size_t count;
    int16_t *pcm;
} packet_t;

static bool queue_local(packet_t *item) {
    int64_t deadline = now_ms() + 15000;
    while (live == item->epoch && stream_id == item->id && now_ms() < deadline) {
        if (xQueueSend(output, item, pdMS_TO_TICKS(100)))
            return true;
    }
    return false;
}

bool queue_pcm(uint32_t epoch, uint32_t stream, const void *data, size_t bytes) {
    packet_t b = {.id = stream, .epoch = epoch, .type = PCM24, .count = bytes / 2};
    b.pcm = heap_caps_malloc(bytes, MALLOC_CAP_SPIRAM);
    if (!b.pcm)
        return false;
    memcpy(b.pcm, data, bytes);
    if (queue_local(&b))
        return true;
    free(b.pcm);
    return false;
}

void cut_audio(void) {
    ++stream_id;
    packet_t old;
    while (xQueueReceive(output, &old, 0))
        free(old.pcm);
}

void voice_stop(void) {
    live = 0;
    cut_audio();
}

bool voice_start(uint32_t epoch, provider_t provider, bool keyword) {
    if (!cloud_configured(provider) || time(NULL) < 1704067200)
        return false;
    xQueueReset(upstream);
    keyword_epoch = keyword ? epoch : 0;
    active_provider = provider;
    live = epoch;
    duplex_notify();
    return true;
}

void test_tone(void) {
    packet_t tone = {.id = stream_id, .type = CHIME};
    xQueueSend(output, &tone, 0);
}

uint32_t voice_stream(void) { return stream_id; }

bool play_delta(uint32_t epoch, const char *base64) {
    // Only the current WebSocket worker produces DSH audio. Count decoded
    // samples, not WebSocket frames (the last packet can be much shorter).
    static uint32_t priming;
    static unsigned samples;
    uint32_t stream = stream_id;
    packet_t block = {.id = stream, .epoch = epoch, .type = PCM24};
    if (!base64 || live != epoch || stream != stream_id)
        return false;
    size_t n = strlen(base64), bytes = 0;
    block.pcm = heap_caps_malloc(n, MALLOC_CAP_SPIRAM);
    if (!block.pcm)
        return false;
    if (mbedtls_base64_decode((uint8_t *)block.pcm, n, &bytes, (const uint8_t *)base64, n) || !bytes ||
        bytes % 2) {
        free(block.pcm);
        return false;
    }
    block.count = bytes / 2;
    if (!xQueueSend(output, &block, pdMS_TO_TICKS(100))) {
        free(block.pcm);
        return false;
    }
    if (active_provider == AGENT && agent_ready != stream) {
        if (priming != stream) {
            priming = stream;
            samples = 0;
        }
        samples += block.count;
        tts_preload_ms = samples / 24;
        if (samples >= 400 * 24)
            agent_ready = stream;
    }
    return true;
}

bool voice_stream_current(uint32_t stream) { return stream == stream_id; }

bool finish_audio(uint32_t epoch, bool farewell) {
    return finish_on_stream(epoch, stream_id, farewell);
}

bool finish_on_stream(uint32_t epoch, uint32_t stream, bool farewell) {
    if (live != epoch || stream != stream_id)
        return false;
    packet_t end = {.id = stream, .epoch = epoch, .type = farewell ? FAREWELL : END};
    if (active_provider == AGENT)
        agent_ready = stream;
    return active_provider == LOCAL ? queue_local(&end) : xQueueSend(output, &end, pdMS_TO_TICKS(200)) == pdTRUE;
}

// The board DAC consumes interleaved stereo. One write lasts at most 20 ms.
static void play(const int16_t *mono, int count) {
    int16_t stereo[SAMPLES * 2];
    for (int i = 0; i < count; i++)
        stereo[2 * i] = stereo[2 * i + 1] = mono[i];
    gpio_set_level(GPIO_NUM_15, 1);
    if (esp_audio_play(stereo, count * 4, portMAX_DELAY) != ESP_OK)
        ++dac_errors;
}

static void write_pcm(const int16_t *pcm, int count, int64_t *previous) {
    int64_t now = now_ms();
    if (*previous && now - *previous > dac_interval_ms)
        dac_interval_ms = now - *previous;
    *previous = now;
    play(pcm, count);
}

static void playback(void *arg) {
    int16_t out[SAMPLES], carry[3];
    static const int16_t tone[] = {0, 1567,  2896,  3784,  4096,  3784,  2896,  1567,
                                   0, -1567, -2896, -3784, -4096, -3784, -2896, -1567};
    uint32_t last = 0;
    unsigned played = 0;
    bool streaming = false, starved = false;
    int64_t previous_write = 0;
    int left = 0;
    for (;;) {
        packet_t b;
        if (!xQueueReceive(output, &b, pdMS_TO_TICKS(80))) {
            if (streaming && last == stream_id) {
                // A slow session-end event alone does not interrupt PCM.
                starved = true;
            }
            gpio_set_level(GPIO_NUM_15, 0);
            continue;
        }
        if (b.id != last) {
            last = b.id;
            played = 0;
            previous_write = 0;
            streaming = starved = false;
            left = 0;
        }
        if (b.id == stream_id && b.type == CHIME) {
            for (int i = 0; i < SAMPLES; i++)
                out[i] = tone[i % 16];
            for (int i = 0; i < 10 && b.id == stream_id; i++)
                play(out, SAMPLES);
        } else if (b.epoch == live && b.id == stream_id && (b.type == END || b.type == FAREWELL)) {
            playing_stream = 0;
            left = 0;
            if (starved)
                ++tts_tail_waits;
            streaming = starved = false;
            // Allow the last DAC samples and an in-flight ASR start to arrive.
            // cut_audio changes stream_id immediately, even before the UI task runs.
            if (b.type == FAREWELL) {
                const int64_t drained = now_ms();
                const provider_t provider = active_provider;
                tail_action_t action;
                while ((action = farewell_tail(provider, now_ms() - drained, b.epoch == live,
                                               b.id == stream_id)) == TAIL_WAIT)
                    vTaskDelay(pdMS_TO_TICKS(10));
                if (action == TAIL_CANCEL)
                    continue;
            }
            if (b.id == stream_id && b.epoch == live)
                post((speaker_event_t){.kind = b.type == FAREWELL ? FAREWELL_END : PLAY_END,
                                       .epoch = b.epoch, .stream = b.id});
        } else if (b.epoch == live && b.id == stream_id && b.type == PCM24) {
            if (!streaming) {
                if (active_provider == AGENT) {
                    // The server paces audio just 160 ms ahead. Absorb early
                    // delivery jitter, but release short answers on done.
                    int64_t start = now_ms();
                    while (b.id == stream_id && b.epoch == live && agent_ready != b.id &&
                           uxQueueSpacesAvailable(output) > 1 && now_ms() - start < 280)
                        vTaskDelay(pdMS_TO_TICKS(5));
                    agent_wait_ms = now_ms() - start;
                    if (b.id == stream_id)
                        agent_ready = b.id;
                }
                while (active_provider == LOCAL && b.id == stream_id && b.epoch == live && tts_buffered_stream != b.id &&
                       uxQueueSpacesAvailable(output) > 1)
                    vTaskDelay(pdMS_TO_TICKS(5));
                if (b.id != stream_id) {
                    free(b.pcm);
                    continue;
                }
                if (active_provider != LOCAL) {
                    ++tts_sessions;
                    if (!voice_trace.pcm)
                        voice_trace.pcm = (uint32_t)now_ms();
                }
                previous_write = 0;
                dac_interval_ms = 0;
                streaming = true;
                playing_stream = b.id;
            } else if (starved) {
                ++tts_gaps;
                starved = false;
            }
            post((speaker_event_t){.kind = SPEECH, .epoch = b.epoch, .stream = b.id});
            // Weighted 3:2 conversion for speech. Preserve residual input across deltas.
            int count = 0;
            for (size_t i = 0; i < b.count && b.id == stream_id; i++) {
                carry[left++] = b.pcm[i];
                if (left < 3)
                    continue;
                out[count++] = (2 * carry[0] + carry[1]) / 3;
                out[count++] = (carry[1] + 2 * carry[2]) / 3;
                left = 0;
                if (count == SAMPLES) {
                    if (active_provider == LOCAL)
                        local_output_tick(b.epoch, b.id, played);
                    write_pcm(out, count, &previous_write);
                    played += count;
                    count = 0;
                }
            }
            if (count && b.id == stream_id) {
                write_pcm(out, count, &previous_write);
                played += count;
            }
        }
        free(b.pcm);
    }
}

// On BOX V2, the speaker reaches mic 1 at about 11/8 of mic 2's level.
// Crossfade over 8 ms rather than switching abruptly at the reference edge.
static int16_t mix_mics(int a, int b, bool playing, int *blend) {
    if (playing && *blend < 128)
        ++*blend;
    else if (!playing && *blend)
        --*blend;
    int average = (a + b) / 2;
    int difference = 2 * (a - 11 * b / 8);
    int v = average + (difference - average) * *blend / 128;
    return v > INT16_MAX ? INT16_MAX : v < INT16_MIN ? INT16_MIN : v;
}

static void capture(void *arg) {
    int n = afe->get_feed_chunksize(engine);
    int channels = afe->get_feed_channel_num(engine);
    assert(channels == 4 && esp_get_feed_channel() == 4);
    int bytes = n * channels * sizeof(int16_t);
    int16_t *raw = heap_caps_malloc(bytes, MALLOC_CAP_SPIRAM);
    assert(raw);
    int blend = 0;
    for (;;) {
        // Flash writes stall both cores. Do not run the dual-mic AFE on a backlog
        // while the updater owns the idle device.
        if (control_updating()) {
            vTaskDelay(pdMS_TO_TICKS(20));
            continue;
        }
        if (esp_get_feed_data(true, raw, bytes) != ESP_OK) {
            ++read_errors;
            vTaskDelay(pdMS_TO_TICKS(30));
            continue;
        }
        int peaks[4] = {0};
        captured_samples += n;
        // BSP returns RMNM: playback reference, mic 1, unused, mic 2.
        for (int i = 0; i < n; i++) {
            for (int ch = 0; ch < 4; ++ch) {
                int v = abs(raw[i * 4 + ch]);
                if (v > peaks[ch])
                    peaks[ch] = v;
            }
        }
        for (int ch = 0; ch < 4; ch++)
            channel_peak[ch] = peaks[ch];
        mic_peak = peaks[1] > peaks[3] ? peaks[1] : peaks[3];
        ref_peak = peaks[0];
        if (peaks[0] > 50)
            last_output_ms = (uint32_t)now_ms();
        if (peaks[1] >= INT16_MAX || peaks[3] >= INT16_MAX)
            ++clip_frames;
        if (peaks[0] >= 4096)
            ++ref_overflows;
        // Keep the mix stable through pauses in keyword-only playback.
        // Free interruption retains the original short-reply policy.
        bool playing = live && ((keyword_guard && playing_stream == stream_id) ||
                       (active_provider == AGENT && brief_reply_stream == stream_id &&
                        (uint32_t)now_ms() - last_output_ms < 120));
        for (int i = 0; i < n; i++) {
            int v = raw[i * 4] * 8;
            raw[i * 4] = v > INT16_MAX ? INT16_MAX : v < INT16_MIN ? INT16_MIN : v;
            raw[i * 4 + 1] = mix_mics(raw[i * 4 + 1], raw[i * 4 + 3], playing, &blend);
        }
        afe->feed(engine, raw);
        // Under TLS load a full DMA queue can keep both reads and feed nonblocking.
        vTaskDelay(pdMS_TO_TICKS(3));
    }
}

// Only the AFE consumer uses MultiNet. Idle samples never enter the upstream queue.
static const esp_mn_iface_t *mn;
static model_iface_data_t *recognizer;
static int16_t *samples;
enum { PRE_ROLL = 16 * 224 };
static int16_t *pre_roll;
static int saved_samples, hold_samples, weak_samples;
static int chunk, used;
static bool in_speech;
atomic_uint wake_vad, wake_candidates, wake_hits;
atomic_uint wake_audio_ms, wake_compute_ms;
atomic_uint wake_phrase, wake_score;
atomic_uint idle_peak, idle_floor, weak_windows;
atomic_uint mn_limited, mn_rejected, mn_gate, mn_at_ms;
enum { XIAODOU = 1, HELLO_XIAODOU = 2 };

bool voice_xiaodou_wake(void) { return recognizer != NULL; }

static bool init_keyword(char *name) {
    mn = esp_mn_handle_from_name(name);
    if (!mn || !(recognizer = mn->create(name, 6000)))
        return false;
    chunk = mn->get_samp_chunksize(recognizer);
    samples = heap_caps_malloc(chunk * sizeof(*samples), MALLOC_CAP_SPIRAM);
    pre_roll = heap_caps_malloc(PRE_ROLL * sizeof(*pre_roll), MALLOC_CAP_SPIRAM);
    if (!samples || !pre_roll || esp_mn_commands_alloc(mn, recognizer) != ESP_OK)
        return false;
    // MultiNet scores a phrase, not a substring. Both forms wake the same
    // session. A greeting alone must never open the microphone upstream.
    if (esp_mn_commands_add(XIAODOU, "xiao dou") != ESP_OK ||
        esp_mn_commands_add(HELLO_XIAODOU, "ni hao xiao dou") != ESP_OK ||
        esp_mn_commands_update())
        return false;
    // The four-syllable command scored 0.11–0.28 through the BOX microphones.
    // Collect both labels, then keep the stricter gate on the short command.
    mn->set_det_threshold(recognizer, 0.10f);
    return true;
}

static bool keyword_audio(const int16_t *pcm, int n) {
    while (n > 0) {
        int take = n < chunk - used ? n : chunk - used;
        memcpy(samples + used, pcm, take * sizeof(*pcm));
        used += take;
        pcm += take;
        n -= take;
        if (used < chunk)
            continue;
        used = 0;
        // Normalize quiet speech only in the private MultiNet buffer. Do
        // not apply far-field gain to playback residuals or upstream audio.
        bool quiet = !live && (uint32_t)now_ms() - last_output_ms >= 1000;
        int peak = 0;
        for (int i = 0; i < chunk; i++)
            if (abs(samples[i]) > peak)
                peak = abs(samples[i]);
        // Keep the old ceiling on the noise floor. Only weak idle speech
        // needs more headroom in the recognizer; the PCM above stays intact.
        int minimum = peak >= 22 ? 48 : 86;
        int gain = quiet && peak < 256 ? 4096 / (peak < minimum ? minimum : peak) : 16;
        // A clean ADC frame can still clip after the 16x recognition gain.
        // Limit only the private idle frame, preserving relative levels
        // within it and leaving speech uplink and playback detection alone.
        int gain_q8 = gain * 256;
        if (quiet && peak * gain > INT16_MAX) {
            gain_q8 = INT16_MAX * 256 / peak;
            ++mn_limited;
        }
        for (int i = 0; i < chunk; i++) {
            int v = samples[i] * gain_q8 / 256;
            samples[i] = v > INT16_MAX ? INT16_MAX : v < INT16_MIN ? INT16_MIN : v;
        }
        int64_t started = now_ms();
        esp_mn_state_t state = mn->detect(recognizer, samples);
        int64_t finished = now_ms();
        wake_compute_ms += (unsigned)(finished - started);
        wake_audio_ms += chunk / 16; // 16 kHz mono
        if (state == ESP_MN_STATE_DETECTED) {
            esp_mn_results_t *r = mn->get_results(recognizer);
            int id = r && r->num ? r->command_id[0] : 0;
            bool matched = false;
            if (id == XIAODOU || id == HELLO_XIAODOU) {
                wake_phrase = id;
                wake_score = (unsigned)(r->prob[0] * 1000);
                // A name during playback only resets the current turn. Keep
                // the stricter tail gate when it would start a new session.
                unsigned gate = id == HELLO_XIAODOU ? 100 : quiet ? 110 : live ? 280 : 350;
                mn_gate = gate;
                matched = r->prob[0] >= gate / 1000.0f;
                if (!matched)
                    ++mn_rejected;
            } else {
                wake_phrase = wake_score = mn_gate = 0;
            }
            mn_at_ms = (uint32_t)finished;
            ++wake_candidates;
            mn->clean(recognizer);
            if (matched)
                return true;
        } else if (state == ESP_MN_STATE_TIMEOUT)
            mn->clean(recognizer);
    }
    return false;
}

static bool wake_detected(const afe_fetch_result_t *frame, uint32_t epoch) {
    // App-only updates on older boards may still have just the WakeNet partition.
    if (!recognizer)
        return false;
    if (frame->vad_state != VAD_SPEECH) {
        in_speech = false;
        return false;
    }
    // MultiNet can keep this task runnable for hundreds of milliseconds.
    // FreeRTOS time slicing only helps the UI at equal priority. Restore
    // the audio priority before fetching the next frame or posting a wake.
    vTaskPrioritySet(NULL, UI_PRIORITY);
    bool detected = false;
    if (!in_speech) {
        ++wake_vad;
        in_speech = true;
        used = 0;
        mn->clean(recognizer);
        if (frame->vad_cache_size)
            detected = keyword_audio(frame->vad_cache, frame->vad_cache_size / 2);
    }
    if (!detected && live == epoch)
        detected = keyword_audio(frame->data, frame->data_size / 2);
    vTaskPrioritySet(NULL, AFE_PRIORITY);
    return detected;
}

// Retain only audio from this listening window. Never use the AFE's shared
// cache, which can include speech from before the playback stream started.
static bool keyword_frame(const afe_fetch_result_t *frame, unsigned peak, uint32_t epoch) {
    if (!recognizer)
        return false;
    int n = frame->data_size / 2;
    bool near_output = (uint32_t)now_ms() - last_output_ms < 1000;
    // The normal VAD and strong onset are still immediate. A quieter
    // onset must persist above the local background for 64 ms. Learn the
    // background from non-speech frames, including steady fans, so a
    // sustained sound cannot keep refreshing the weak path indefinitely.
    bool idle = !epoch && !near_output;
    if (idle && peak > idle_peak)
        idle_peak = peak;
    if (idle && peak < 56 && frame->vad_state != VAD_SPEECH && n > 0) {
        static int floor_q8 = 2 * 256;
        int sum = 0;
        for (int i = 0; i < n; ++i)
            sum += abs(frame->data[i]);
        int level = sum * 256 / n;
        bool rises = peak >= 22 && level >= 4 * 256 && level >= 2 * floor_q8;
        floor_q8 += (level - floor_q8) / (level > floor_q8 ? 32 : 8);
        idle_floor = (floor_q8 + 128) / 256;
        weak_samples = rises ? weak_samples + n : 0;
        if (weak_samples >= 16 * 64) {
            weak_samples = 16 * 64;
            if (!hold_samples && !in_speech)
                ++weak_windows;
            hold_samples = 16 * 896;
        }
    } else {
        weak_samples = 0;
        if (idle && peak >= 56)
            hold_samples = 16 * 896;
    }
    if (frame->vad_state != VAD_SPEECH && hold_samples <= 0) {
        in_speech = false;
        // During playback cover the 64 ms VAD onset plus one 32 ms frame.
        // Limit the inference burst to less than the 128 ms catch-up budget.
        int limit = epoch ? 16 * 96 : PRE_ROLL;
        int take = n < limit ? n : limit;
        int keep = saved_samples < limit - take ? saved_samples : limit - take;
        memmove(pre_roll, pre_roll + saved_samples - keep, keep * sizeof(*pre_roll));
        memcpy(pre_roll + keep, frame->data + n - take, take * sizeof(*pre_roll));
        saved_samples = keep + take;
        return false;
    }
    if (hold_samples > 0)
        hold_samples -= n;
    afe_fetch_result_t input = *frame;
    input.vad_state = VAD_SPEECH;
    input.vad_cache = pre_roll;
    input.vad_cache_size = saved_samples * sizeof(*pre_roll);
    saved_samples = 0;
    return wake_detected(&input, epoch);
}

static void process(void *arg) {
    pcm_frame_t frame = {0};
    int fill = 0;
    bool ready = false, active_speech = false;
    uint32_t guarded = 0;
    int silent_frames = 0;
    int64_t next_frame = 0;
    for (;;) {
        if (control_updating()) {
            vTaskDelay(pdMS_TO_TICKS(20));
            continue;
        }
        afe_fetch_result_t *result = afe->fetch(engine);
        if (!result || result->ret_value == ESP_FAIL || !result->data)
            continue;
        ops_afe_tick();
        processed_samples += result->data_size / 2;
        unsigned peak = 0;
        for (int i = 0; i < result->data_size / 2; i++) {
            unsigned v = abs(result->data[i]);
            if (v > peak)
                peak = v;
        }
        // Single AFE writer, periodically drained by the UI status sampler.
        if (peak > afe_peak)
            afe_peak = peak;
        if (!ready)
            ready = post((speaker_event_t){.kind = VOICE_READY});
        uint32_t epoch = live;
        if (!epoch) {
            if (guarded) {
                guarded = 0;
                in_speech = false;
                saved_samples = 0;
            }
            active_speech = false;
            fill = 0;
            silent_frames = 0;
            next_frame = 0;
            if (keyword_frame(result, peak, 0) && !live && post((speaker_event_t){.kind = WAKE, .value = 1}))
                ++wake_hits;
            continue;
        }
        weak_samples = hold_samples = 0;
        // Keep the ASR clock running with silence throughout actual playback,
        // including pauses between packets and the DAC/AFE tail. Only a local
        // name match can start a fresh turn. Tag it with both generation IDs.
        uint32_t stream = stream_id;
        bool playing = playing_stream == stream;
        bool mute = keyword_guard && recognizer &&
                    (playing || (uint32_t)now_ms() - last_output_ms < 240);
        if (!mute || guarded != stream || frame.epoch != epoch) {
            saved_samples = 0;
            in_speech = false;
            silent_frames = 0;
            next_frame = 0;
        }
        guarded = mute ? stream : 0;
        if (mute) {
            guarded_samples += result->data_size / 2;
            // Under sustained contention, catch up rather than recognizing
            // stale samples while the AFE drops the next live utterance.
            int64_t now = now_ms();
            if (!next_frame || now < next_frame)
                next_frame = now;
            bool late = now - next_frame > 128;
            next_frame += result->data_size / 32;
            if (late) {
                if (playing)
                    guard_late_ms += result->data_size / 32;
                // Omit this frame, retaining the syllables on either side.
                // Only a real speech boundary should clear the decoder.
                next_frame = now;
            } else if (playing) {
                if (result->vad_state != VAD_SPEECH)
                    guard_quiet_ms += result->data_size / 32;
                if (keyword_frame(result, peak, epoch))
                    post((speaker_event_t){.kind = REWAKE, .epoch = epoch, .stream = stream});
            }
        }
        bool speech = result->vad_state == VAD_SPEECH;
        if (speech && (!active_speech || frame.epoch != epoch))
            ++voice_trace.speech;
        active_speech = speech;
        if (frame.epoch != epoch) {
            frame.epoch = epoch;
            fill = 0;
        }
        for (int i = 0; i < result->data_size / 2; i++) {
            frame.pcm[fill++] = mute ? 0 : result->data[i];
            if (fill == SAMPLES) {
                fill = 0;
                // After the first 200 ms of silence, keep the DSH link alive
                // at 10 Hz. Restore every 20 ms frame on the first live sample.
                if (mute && active_provider == AGENT && ++silent_frames > 10 && silent_frames % 5)
                    continue;
                // BOX idle reference peaks below 10. Tag the frame before queueing.
                frame.reference = ref_peak > 50;
                if (!xQueueSend(upstream, &frame, 0)) {
                    ++dropped_frames;
                    pcm_frame_t drop;
                    xQueueReceive(upstream, &drop, 0);
                    xQueueSend(upstream, &frame, 0);
                }
                unsigned depth = uxQueueMessagesWaiting(upstream);
                ++queued_frames;
                if (depth > backlog_max)
                    backlog_max = depth;
            }
        }
    }
}

void voice_init(void) {
    gpio_reset_pin(GPIO_NUM_15);
    gpio_set_direction(GPIO_NUM_15, GPIO_MODE_OUTPUT);
    gpio_set_level(GPIO_NUM_15, 0);
    // Cover the 12 s session.create deadline even on a cold TLS connection.
    enum { UPSTREAM_FRAMES = 12000 / 20 };
    // Never replay idle microphone data or audio captured for another provider.
    static StaticQueue_t frames;
    uint8_t *storage = heap_caps_malloc(UPSTREAM_FRAMES * sizeof(pcm_frame_t), MALLOC_CAP_SPIRAM);
    assert(storage);
    upstream = xQueueCreateStatic(UPSTREAM_FRAMES, sizeof(pcm_frame_t), storage, &frames);
    output = xQueueCreate(64, sizeof(packet_t));
    assert(upstream && output);
    BaseType_t task = xTaskCreate(playback, "play", 5120, NULL, 13, NULL);
    ESP_ERROR_CHECK(task == pdPASS ? ESP_OK : ESP_ERR_NO_MEM);
    duplex_init();
    srmodel_list_t *models = esp_srmodel_init("model");
    if (!models) {
        ESP_LOGE("voice", "No speech models");
        return;
    }
    // Capture still provides all four slots. Feed uses reference and the mix.
    afe_config_t *cfg = afe_config_init("RMNN", models, AFE_TYPE_SR, AFE_MODE_LOW_COST);
    if (!cfg)
        return;
    cfg->aec_init = true;
    cfg->aec_mode = AEC_MODE_SR_HIGH_PERF;
    char *name = esp_srmodel_filter(models, "mn5q8_cn", NULL);
    cfg->wakenet_init = false;
    if (name) {
        cfg->vad_init = true;
        cfg->vad_mode = VAD_MODE_0;
        cfg->vad_min_speech_ms = 64;
        cfg->vad_min_noise_ms = 960;
        cfg->vad_delay_ms = 256;
    }
    afe = esp_afe_handle_from_config(cfg);
    engine = afe->create_from_config(cfg);
    afe_config_free(cfg);
    if (!engine) {
        ESP_LOGE("voice", "AFE failed");
        return;
    }
    if (name && !init_keyword(name)) {
        ESP_LOGE("voice", "Failed to initialize offline wake word");
        return;
    }
    ESP_LOGI("voice", "Offline wake model: %s", name ? name : "touch only");
    ESP_ERROR_CHECK(xTaskCreatePinnedToCore(process, "afe", name ? 10240 : 6144, NULL, AFE_PRIORITY, NULL, 1) == pdPASS
                        ? ESP_OK
                        : ESP_ERR_NO_MEM);
    ESP_ERROR_CHECK(xTaskCreatePinnedToCore(capture, "input", 5120, NULL, 6, NULL, 0) == pdPASS
                        ? ESP_OK
                        : ESP_ERR_NO_MEM);
}
