#include "ops.h"
#include "esp_log.h"
#include "voice.h"
#include "esp_board_init.h"
#include "esp_afe_sr_models.h"
#include "esp_wn_models.h"
#include "model_path.h"
#include "esp_heap_caps.h"
#include "mbedtls/base64.h"
#include "driver/gpio.h"
#include <stdlib.h>
#include <string.h>
#include <time.h>

atomic_int mic_peak, ref_peak;
atomic_uint live, dropped_frames, interruptions, backlog_max;
atomic_int active_provider, channel_peak[4];
QueueHandle_t upstream;
static const esp_afe_sr_iface_t *afe;
static esp_afe_sr_data_t *engine;
static QueueHandle_t output;
static atomic_uint stream_id;
typedef enum { PCM24, CHIME, END, FAREWELL } audio_kind_t;
typedef struct {
    audio_kind_t type;
    uint32_t id, epoch;
    size_t count;
    int16_t *pcm;
} packet_t;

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

bool voice_start(uint32_t epoch, provider_t provider) {
    if (!cloud_configured(provider) || time(NULL) < 1704067200)
        return false;
    xQueueReset(upstream);
    active_provider = provider;
    live = epoch;
    return true;
}

void test_tone(void) {
    packet_t tone = {.id = stream_id, .type = CHIME};
    xQueueSend(output, &tone, 0);
}

bool play_delta(uint32_t epoch, const char *base64) {
    packet_t block = {.id = stream_id, .epoch = epoch, .type = PCM24};
    if (!base64 || live != epoch)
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
    return true;
}

bool voice_stream_current(uint32_t stream) { return stream == stream_id; }

bool finish_audio(uint32_t epoch, bool farewell) {
    packet_t end = {.id = stream_id, .epoch = epoch, .type = farewell ? FAREWELL : END};
    return xQueueSend(output, &end, pdMS_TO_TICKS(200)) == pdTRUE;
}

// The board DAC consumes interleaved stereo. One write lasts at most 20 ms.
static void play(const int16_t *mono, int count) {
    int16_t stereo[SAMPLES * 2];
    for (int i = 0; i < count; i++)
        stereo[2 * i] = stereo[2 * i + 1] = mono[i];
    gpio_set_level(GPIO_NUM_15, 1);
    esp_audio_play(stereo, count * 4, portMAX_DELAY);
}

static void playback(void *arg) {
    int16_t out[SAMPLES], carry[3];
    static const int16_t tone[] = {0, 1567,  2896,  3784,  4096,  3784,  2896,  1567,
                                   0, -1567, -2896, -3784, -4096, -3784, -2896, -1567};
    uint32_t last = 0;
    int left = 0;
    for (;;) {
        packet_t b;
        if (!xQueueReceive(output, &b, pdMS_TO_TICKS(80))) {
            gpio_set_level(GPIO_NUM_15, 0);
            continue;
        }
        if (b.id != last) {
            last = b.id;
            left = 0;
        }
        if (b.id == stream_id && b.type == CHIME) {
            for (int i = 0; i < SAMPLES; i++)
                out[i] = tone[i % 16];
            for (int i = 0; i < 10 && b.id == stream_id; i++)
                play(out, SAMPLES);
        } else if (b.epoch == live && b.id == stream_id && (b.type == END || b.type == FAREWELL)) {
            left = 0;
            // Allow the last DAC samples and an in-flight ASR start to arrive.
            // cut_audio changes stream_id immediately, even before the UI task runs.
            if (b.type == FAREWELL) {
                int64_t until = now_ms() + 350;
                while (b.id == stream_id && now_ms() < until)
                    vTaskDelay(pdMS_TO_TICKS(10));
            }
            if (b.id == stream_id && b.epoch == live)
                post((speaker_event_t){.kind = b.type == FAREWELL ? FAREWELL_END : PLAY_END,
                                       .epoch = b.epoch, .stream = b.id});
        } else if (b.epoch == live && b.id == stream_id && b.type == PCM24) {
            post((speaker_event_t){.kind = SPEECH, .epoch = b.epoch});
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
                    play(out, count);
                    count = 0;
                }
            }
            if (count && b.id == stream_id)
                play(out, count);
        }
        free(b.pcm);
    }
}

static void capture(void *arg) {
    int n = afe->get_feed_chunksize(engine);
    int channels = afe->get_feed_channel_num(engine);
    assert(channels == 4 && esp_get_feed_channel() == 4);
    int bytes = n * channels * sizeof(int16_t);
    int16_t *raw = heap_caps_malloc(bytes, MALLOC_CAP_SPIRAM);
    assert(raw);
    for (;;) {
        // Flash writes stall both cores. Do not run the dual-mic AFE on a backlog
        // while the updater owns the idle device.
        if (control_updating()) {
            vTaskDelay(pdMS_TO_TICKS(20));
            continue;
        }
        if (esp_get_feed_data(true, raw, bytes) != ESP_OK) {
            vTaskDelay(pdMS_TO_TICKS(30));
            continue;
        }
        int peaks[4] = {0};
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
        // BOX V2 RMNM: speaker leakage at the mics is about 20x the analog
        // reference at volume 32. Scale only R after sampling the raw meters.
        for (int i = 0; i < n; i++) {
            int v = raw[i * 4] * 16;
            raw[i * 4] = v > INT16_MAX ? INT16_MAX : v < INT16_MIN ? INT16_MIN : v;
        }
        afe->feed(engine, raw);
    }
}

static void process(void *arg) {
    pcm_frame_t frame = {0};
    int fill = 0;
    bool ready = false;
    for (;;) {
        if (control_updating()) {
            vTaskDelay(pdMS_TO_TICKS(20));
            continue;
        }
        afe_fetch_result_t *result = afe->fetch(engine);
        if (!result || result->ret_value == ESP_FAIL || !result->data)
            continue;
        ops_afe_tick();
        if (!ready)
            ready = post((speaker_event_t){.kind = VOICE_READY});
        uint32_t epoch = live;
        if (!epoch) {
            fill = 0;
            if (result->wakeup_state == WAKENET_CHANNEL_VERIFIED ||
                (result->wakeup_state == WAKENET_DETECTED && result->raw_data_channels == 1))
                post((speaker_event_t){.kind = WAKE});
            continue;
        }
        if (frame.epoch != epoch) {
            frame.epoch = epoch;
            fill = 0;
        }
        for (int i = 0; i < result->data_size / 2; i++) {
            frame.pcm[fill++] = result->data[i];
            if (fill == SAMPLES) {
                if (!xQueueSend(upstream, &frame, 0)) {
                    ++dropped_frames;
                    pcm_frame_t drop;
                    xQueueReceive(upstream, &drop, 0);
                    xQueueSend(upstream, &frame, 0);
                }
                unsigned depth = uxQueueMessagesWaiting(upstream);
                if (depth > backlog_max)
                    backlog_max = depth;
                fill = 0;
            }
        }
    }
}

void voice_init(void) {
    gpio_reset_pin(GPIO_NUM_15);
    gpio_set_direction(GPIO_NUM_15, GPIO_MODE_OUTPUT);
    gpio_set_level(GPIO_NUM_15, 0);
    // First 400 ms after activation plus connection setup (up to 4s).
    // Never replay idle microphone data or audio captured for another provider.
    static StaticQueue_t frames;
    uint8_t *storage = heap_caps_malloc(200 * sizeof(pcm_frame_t), MALLOC_CAP_SPIRAM);
    assert(storage);
    upstream = xQueueCreateStatic(200, sizeof(pcm_frame_t), storage, &frames);
    output = xQueueCreate(64, sizeof(packet_t));
    assert(upstream && output);
    BaseType_t task = xTaskCreate(playback, "play", 5120, NULL, 6, NULL);
    ESP_ERROR_CHECK(task == pdPASS ? ESP_OK : ESP_ERR_NO_MEM);
    duplex_init();
    srmodel_list_t *models = esp_srmodel_init("model");
    if (!models) {
        ESP_LOGE("voice", "No speech models");
        return;
    }
    afe_config_t *cfg = afe_config_init(esp_get_input_format(), models, AFE_TYPE_SR, AFE_MODE_LOW_COST);
    if (!cfg)
        return;
    cfg->aec_init = true;
    cfg->wakenet_init = true;
    afe = esp_afe_handle_from_config(cfg);
    engine = afe->create_from_config(cfg);
    afe_config_free(cfg);
    if (!engine) {
        ESP_LOGE("voice", "AFE failed");
        return;
    }
    ESP_ERROR_CHECK(xTaskCreatePinnedToCore(process, "afe", 6144, NULL, 5, NULL, 1) == pdPASS
                        ? ESP_OK
                        : ESP_ERR_NO_MEM);
    ESP_ERROR_CHECK(xTaskCreatePinnedToCore(capture, "input", 5120, NULL, 6, NULL, 0) == pdPASS
                        ? ESP_OK
                        : ESP_ERR_NO_MEM);
}
