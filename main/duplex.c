// Volcengine Seeduplex Realtime protocol. Each worker owns one WebSocket at a time.
#include "voice.h"
#include "uplink.h"
#include "freertos/semphr.h"
#include "local.h"
#include "ops.h"
#include "nvs.h"
#include "esp_crt_bundle.h"
#include "esp_websocket_client.h"
#include "esp_heap_caps.h"
#include "mbedtls/base64.h"
#include "cJSON.h"
#include <stdio.h>
#include <string.h>

#define ASR "conversation.item.input_audio_transcription."
#define MAX_MESSAGE (96 * 1024)
static const char open_session[] =
    "{\"type\":\"session.create\",\"session\":{\"model\":\"1.2.6.1\","
    "\"instructions\":\"请用中文自然、简短地回答。\","
    "\"audio\":{\"input\":{\"format\":{\"type\":\"pcm\",\"rate\":16000}},"
    "\"output\":{\"format\":{\"type\":\"pcm_s16le\",\"rate\":24000},"
    "\"voice\":\"zh_female_vv_jupiter_bigtts\"}}}}";
static char header[224], agent_header[128], agent_url[180];
static const char *failure_reason;
static atomic_bool joined, failed;
static SemaphoreHandle_t wake_worker;
void duplex_notify(void) { xSemaphoreGive(wake_worker); }
static char *wire;
static size_t used;
static char caption[128], current_id[128], skipped[128];
static bool speaking_over, direct_farewell;

bool cloud_configured(provider_t provider) {
    if (provider == LOCAL)
        return local_ready() && wire;
    return provider == AGENT ? agent_header[0] != 0 : header[0] != 0;
}

static void emit(uint32_t epoch, event_kind_t kind, const char *text) {
    speaker_event_t event = {.kind = kind, .epoch = epoch};
    if (text) {
        size_t n = strlen(text);
        if (n >= sizeof event.text) {
            n = sizeof event.text - 1;
            while (n && ((unsigned char)text[n] & 0xc0) == 0x80)
                --n;
        }
        memcpy(event.text, text, n);
        event.text[n] = 0;
    }
    post(event);
}

static void append_text(uint32_t epoch, const char *text) {
    if (!text)
        return;
    if (strlen(text) + strlen(caption) >= sizeof caption)
        caption[0] = 0;
    if (strlen(text) >= sizeof caption) {
        text += strlen(text) - (sizeof caption - 1);
        while (((unsigned char)*text & 0xc0) == 0x80)
            ++text;
    }
    strlcat(caption, text, sizeof caption);
    emit(epoch, CAPTION, caption);
}

static const char *field(cJSON *obj, const char *name) {
    return cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(obj, name));
}

static void receive_event(uint32_t epoch) {
    cJSON *obj = cJSON_Parse(wire);
    const char *type = field(obj, "type"), *delta = field(obj, "delta"),
               *id = field(obj, "response_id");
    if (!type || !strcmp(type, "error")) {
        const char *reason = field(obj, "code");
        if (reason && !strcmp(reason, "PLAN_DISABLED"))
            failure_reason = "语音服务未开通";
        else if (reason && !strcmp(reason, "HARNESS"))
            failure_reason = "云端小豆暂不可用";
        failed = true;
    } else if (!strcmp(type, "agent.working")) {
        emit(epoch, WORKING, NULL);
    } else if (!strcmp(type, "session.created")) {
        voice_trace.joined = (uint32_t)now_ms();
        voice_trace.start = voice_trace.final = voice_trace.text = voice_trace.pcm = 0;
        joined = true;
        emit(epoch, CAPTION, "我在听");
    } else if (!strcmp(type, ASR "started")) {
        voice_trace.start = (uint32_t)now_ms();
        voice_trace.final = voice_trace.text = voice_trace.pcm = 0;
        speaking_over = true;
        direct_farewell = false;
        ++interruptions;
        strlcpy(skipped, current_id, sizeof skipped);
        cut_audio();
        caption[0] = 0;
        emit(epoch, PLAY_END, NULL);
    } else if (!strcmp(type, ASR "delta")) {
        if (cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(obj, "replace")))
            caption[0] = 0;
        append_text(epoch, delta);
    } else if (!strcmp(type, ASR "completed") || !strcmp(type, ASR "failed")) {
        if (!strcmp(type, ASR "completed"))
            voice_trace.final = (uint32_t)now_ms();
        speaking_over = false;
        const char *text = field(obj, "transcript");
        if (!text)
            text = field(obj, "text");
        // Direct Doubao has no gateway to label the final reply.
        direct_farewell = active_provider == DOUBAO && !strcmp(type, ASR "completed") &&
                          text && is_farewell(text);
        if (text)
            emit(epoch, HEARD, text);
        caption[0] = 0;
    } else if (!speaking_over && !(id && skipped[0] && !strcmp(id, skipped))) {
        if (id)
            strlcpy(current_id, id, sizeof current_id);
        if (!strcmp(type, "response.output_text.delta")) {
            if (!voice_trace.text)
                voice_trace.text = (uint32_t)now_ms();
            append_text(epoch, delta);
        } else if (!strcmp(type, "response.output_audio.delta")) {
            if (delta && *delta && !play_delta(epoch, delta))
                failed = true;
        } else if (!strcmp(type, "response.output_audio.done")) {
            caption[0] = 0;
            if (!cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(obj, "progress"))) {
                bool farewell = active_provider == AGENT
                                    ? cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(obj, "end_session"))
                                    : direct_farewell;
                direct_farewell = false;
                if (farewell)
                    voice_trace.farewell = (uint32_t)now_ms();
                if (!finish_audio(epoch, farewell))
                    failed = true;
            }
        } else if (!strcmp(type, "session.closed"))
            failed = true;
    }
    cJSON_Delete(obj);
}

static void on_ws(void *ctx, esp_event_base_t base, int32_t code, void *payload) {
    uint32_t epoch = (uintptr_t)ctx;
    if (live != epoch)
        return;
    if (code == WEBSOCKET_EVENT_DISCONNECTED || code == WEBSOCKET_EVENT_ERROR)
        failed = true;
    if (code != WEBSOCKET_EVENT_DATA)
        return;
    esp_websocket_event_data_t *d = payload;
    if (d->op_code != 1 && d->op_code != 0)
        return;
    if (d->op_code == 1 && d->payload_offset == 0)
        used = 0;
    if (d->data_len < 0 || used + d->data_len >= MAX_MESSAGE) {
        failed = true;
        return;
    }
    if (d->data_len)
        memcpy(wire + used, d->data_ptr, d->data_len);
    used += d->data_len;
    if (d->fin && d->payload_offset + d->data_len == d->payload_len) {
        wire[used] = 0;
        receive_event(epoch);
        used = 0;
    }
}

static bool send_text(esp_websocket_client_handle_t ws, const char *text) {
    int n = strlen(text);
    return esp_websocket_client_send_text(ws, text, n, pdMS_TO_TICKS(800)) == n;
}

// The BOX gateway authenticates before HTTP 101. No session.create, mic or TTS.
bool agent_visit_probe(void) {
    char url[64];
    const char *cert = ops_voice_visit(url, sizeof url);
    if (!cert || !agent_header[0])
        return false;
    esp_websocket_client_config_t cfg = {
        .uri = url, .headers = agent_header, .cert_pem = cert,
        .disable_auto_reconnect = true, .task_stack = 10240,
        .buffer_size = 4096, .network_timeout_ms = 6000};
    esp_websocket_client_handle_t ws = esp_websocket_client_init(&cfg);
    if (!ws)
        return false;
    bool connected = false;
    if (esp_websocket_client_start(ws) == ESP_OK) {
        int64_t deadline = now_ms() + 7000;
        while (now_ms() < deadline && !live) {
            if (esp_websocket_client_is_connected(ws)) {
                connected = true;
                esp_websocket_client_close(ws, pdMS_TO_TICKS(800));
                break;
            }
            vTaskDelay(pdMS_TO_TICKS(25));
        }
    }
    esp_websocket_client_destroy(ws);
    return connected;
}

static void run_session(uint32_t epoch) {
    bool agent = active_provider == AGENT;
    if (live != epoch)
        return;
    failure_reason = agent ? "请检查小豆连接和配对" : "请检查豆包连接和密钥";
    char url[64];
    const char *pinned = agent ? ops_voice_visit(url, sizeof url) : NULL;
    const char *voice_url = pinned ? url : agent_url;
    esp_websocket_client_config_t cfg = {
        .uri = agent ? voice_url : "wss://openspeech.bytedance.com/api/v3/duplex/realtime/dialogue",
        .headers = agent ? agent_header : header,
        .cert_pem = pinned,
        .crt_bundle_attach = pinned ? NULL : esp_crt_bundle_attach,
        .disable_auto_reconnect = true,
        .buffer_size = 4096,
        .task_stack = 10240,
        .network_timeout_ms = 6000};
    esp_websocket_client_handle_t ws = esp_websocket_client_init(&cfg);
    if (!ws)
        return;
    joined = false;
    failed = false;
    used = 0;
    caption[0] = current_id[0] = skipped[0] = 0;
    speaking_over = direct_farewell = false;
    esp_websocket_register_events(ws, WEBSOCKET_EVENT_ANY, on_ws, (void *)(uintptr_t)epoch);
    if (esp_websocket_client_start(ws) != ESP_OK)
        goto done;
    char create[80];
    snprintf(create, sizeof create, "{\"type\":\"session.create\",\"voice\":%d,\"wake\":%s}", (int)agent_voice,
             keyword_epoch == epoch ? "true" : "false");
    int64_t deadline = now_ms() + 12000;
    bool sent = false;
    while (live == epoch && !failed && !joined && now_ms() < deadline) {
        if (!sent && esp_websocket_client_is_connected(ws)) {
            if (!send_text(ws, agent ? create : open_session))
                break;
            sent = true;
        }
        vTaskDelay(pdMS_TO_TICKS(10));
    }
    uplink_pacer_t pace = {0};
    while (live == epoch && !failed && joined) {
        pcm_frame_t frame;
        if (!xQueueReceive(upstream, &frame, pdMS_TO_TICKS(50)) || frame.epoch != epoch)
            continue;
        char msg[960], encoded[860];
        size_t len;
        if (mbedtls_base64_encode((uint8_t *)encoded, sizeof encoded, &len, (uint8_t *)frame.pcm,
                                  sizeof frame.pcm))
            break;
        encoded[len] = 0;
        snprintf(msg, sizeof msg, "{\"type\":\"input_audio_buffer.append\",\"audio\":\"%s\"}", encoded);
        int64_t wait = pace.next - now_ms();
        if (wait > 0)
            vTaskDelay(pdMS_TO_TICKS(wait));
        int64_t started = now_ms();
        if (live != epoch || !send_text(ws, msg))
            break;
        unsigned queued = uxQueueMessagesWaiting(upstream);
        if (agent)
            uplink_sent(&pace, started, queued);
        else {
            // Keep the direct Seeduplex pacing contract.
            int gap = queued > 3 ? 16 : 20;
            pace.next += gap;
            if (pace.next < now_ms())
                pace.next = now_ms() + gap;
        }
    }
    if (esp_websocket_client_is_connected(ws)) {
        send_text(ws, "{\"type\":\"session.close\"}");
        esp_websocket_client_close(ws, pdMS_TO_TICKS(500));
    }
done:
    esp_websocket_client_destroy(ws);
}

static void worker(void *arg) {
    for (;;) {
        uint32_t epoch = live;
        if (!epoch) {
            xSemaphoreTake(wake_worker, portMAX_DELAY);
            continue;
        }
        if (active_provider == LOCAL)
            failure_reason = local_session(epoch, wire, MAX_MESSAGE);
        else
            run_session(epoch);
        if (live == epoch) {
            emit(epoch, FAILURE, failure_reason);
            while (live == epoch)
                vTaskDelay(pdMS_TO_TICKS(50));
        }
    }
}

void duplex_init(void) {
    nvs_handle_t h;
    if (nvs_open("network", NVS_READONLY, &h) != ESP_OK)
        return;
    char api[192] = {0};
    size_t n = sizeof api;
    if (nvs_get_str(h, "key", api, &n) == ESP_OK && api[0])
        snprintf(header, sizeof header, "X-Api-Key: %s\r\n", api);
    char host[120], token[65];
    size_t hn = sizeof host, tn = sizeof token;
    if (nvs_get_str(h, "voicehost", host, &hn) == ESP_OK && host[0] &&
        nvs_get_str(h, "voicekey", token, &tn) == ESP_OK && strlen(token) == 64) {
        snprintf(agent_url, sizeof agent_url, "wss://%s/speaker/voice/v1", host);
        snprintf(agent_header, sizeof agent_header, "Authorization: Bearer %s\r\n", token);
    }
    local_init(h);
    nvs_close(h);
    wire = heap_caps_malloc(MAX_MESSAGE, MALLOC_CAP_SPIRAM);
    wake_worker = xSemaphoreCreateBinary();
    if (!wake_worker || !wire || xTaskCreate(worker, "duplex", 8192, NULL, 5, NULL) != pdPASS) {
        free(wire);
        wire = NULL;
        header[0] = agent_header[0] = 0;
    }
}
