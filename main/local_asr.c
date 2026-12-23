// Volcengine streaming ASR v3. Both directions use uncompressed payloads.
#include "local.h"
#include "voice.h"
#include "esp_crt_bundle.h"
#include "esp_random.h"
#include "esp_log.h"
#include "esp_websocket_client.h"
#include <stdio.h>
#include <string.h>

static const char initial[] =
    "{\"user\":{\"uid\":\"box\"},\"audio\":{\"format\":\"pcm\",\"codec\":\"raw\",\"rate\":16000,"
    "\"bits\":16,\"channel\":1},\"request\":{\"model_name\":\"bigmodel\",\"enable_itn\":true,"
    "\"enable_punc\":true,\"show_utterances\":true,\"result_type\":\"full\",\"end_window_size\":700}}";

typedef struct {
    uint32_t epoch;
    int through;
    // Index by transmitted 100 ms audio packet, not ASR callback arrival time.
    atomic_uint reference[64];
    bool partial, matching;
    atomic_bool failed, ready, greet;
    char *wire;
    size_t used, capacity;
} asr_t;

static bool has_reference(asr_t *s, int end_ms) {
    if (end_ms <= 0)
        return false;
    unsigned packet = 1u + (end_ms - 1u) / 100u;
    for (unsigned i = 0; i < 4 && i < packet; ++i) {
        unsigned k = packet - i;
        if (s->reference[k % 64] == k)
            return true;
    }
    return false;
}

static bool decode(asr_t *s) {
    uint8_t *b = (uint8_t *)s->wire;
    if (s->used < 8 || b[0] != 0x11 || b[1] >> 4 != 9 || b[2] != 0x10)
        return false;
    size_t i = 4 + (b[1] & 1 ? 4 : 0) + (b[1] & 4 ? 4 : 0);
    if (s->used < i + 4 || b[i] || b[i+1] > 1 ||
        (b[i+1] * 65536u + b[i+2] * 256u + b[i+3]) != s->used - i - 4)
        return false;
    s->wire[s->used] = 0;
    cJSON *root = cJSON_ParseWithOpts(s->wire + i + 4, NULL, true);
    cJSON *code = cJSON_GetObjectItemCaseSensitive(root, "code");
    bool ok = cJSON_IsObject(root) && (!code || (cJSON_IsNumber(code) &&
              (code->valuedouble == 0 || code->valuedouble == 20000000)));
    cJSON *result = cJSON_GetObjectItemCaseSensitive(root, "result");
    cJSON *list = cJSON_GetObjectItemCaseSensitive(result, "utterances");
    cJSON *u;
    if (ok && !s->ready) {
        ++local_asr;
        s->ready = true;
        local_caption(s->epoch, voice_stream(), "我在听");
    }
    cJSON_ArrayForEach(u, list) {
        const char *text = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(u, "text"));
        cJSON *end = cJSON_GetObjectItemCaseSensitive(u, "end_time");
        cJSON *definite = cJSON_GetObjectItemCaseSensitive(u, "definite");
        if (!ok || !text || !*text || !cJSON_IsNumber(end) || end->valueint <= s->through ||
            !cJSON_IsBool(definite))
            continue;
        s->greet = false;
        bool final = cJSON_IsTrue(definite);
        bool reference = has_reference(s, end->valueint);
        bool echo = !s->partial && local_echo(voice_stream(), text, final, s->matching, reference);
        if (final || (!s->partial && !echo))
            ESP_LOGI("voice", "asr end_ms=%d bytes=%u final=%d ref=%d held=%d echo=%d",
                     end->valueint, (unsigned)strlen(text), final, reference, s->matching, echo);
        if (echo) {
            s->matching = !final;
            if (final)
                s->through = end->valueint;
            continue;
        }
        s->matching = false;
        ok = local_transcript(s->epoch, text, final, !s->partial);
        s->partial = !final;
        if (final)
            s->through = end->valueint;
    }
    cJSON_Delete(root);
    return ok;
}

static void receive(void *context, esp_event_base_t base, int32_t code, void *payload) {
    asr_t *s = context;
    if (live != s->epoch || s->failed)
        return;
    if (code == WEBSOCKET_EVENT_ERROR || code == WEBSOCKET_EVENT_DISCONNECTED ||
        code == WEBSOCKET_EVENT_CLOSED)
        s->failed = true;
    if (code != WEBSOCKET_EVENT_DATA)
        return;
    esp_websocket_event_data_t *d = payload;
    if (d->op_code != 2 && d->op_code != 0)
        return;
    if (d->op_code == 2 && !d->payload_offset)
        s->used = 0;
    if (d->data_len < 0 || s->used + d->data_len >= s->capacity) {
        s->failed = true;
        return;
    }
    if (d->data_len)
        memcpy(s->wire + s->used, d->data_ptr, d->data_len);
    s->used += d->data_len;
    if (d->fin && d->payload_offset + d->data_len == d->payload_len) {
        s->failed = !decode(s);
        s->used = 0;
    }
}

static bool send_packet(esp_websocket_client_handle_t ws, uint8_t *pkt, unsigned seq, int n) {
    pkt[0] = 0x11;
    pkt[1] = seq == 1 ? 0x11 : 0x21;
    pkt[2] = seq == 1 ? 0x10 : 0;
    pkt[3] = 0;
    for (int i = 0; i < 4; ++i) {
        pkt[7-i] = seq >> (8*i);
        pkt[11-i] = (unsigned)n >> (8*i);
    }
    return esp_websocket_client_send_bin(ws, (char *)pkt, 12+n, pdMS_TO_TICKS(900)) == 12+n;
}

void speech_uuid(char id[37]) {
    snprintf(id, 37, "%08x-%04x-4%03x-8%03x-%04x%08x", (unsigned)esp_random(),
             (unsigned)esp_random() & 65535, (unsigned)esp_random() & 4095,
             (unsigned)esp_random() & 4095, (unsigned)esp_random() & 65535, (unsigned)esp_random());
}

const char *local_session(uint32_t epoch, char *wire, size_t capacity) {
    asr_t s = {.epoch = epoch, .wire = wire, .capacity = capacity, .through = -1};
    s.greet = keyword_epoch == epoch;
    char headers[512], id[37];
    speech_uuid(id);
    snprintf(headers, sizeof headers, "X-Api-Key: %s\r\nX-Api-Resource-Id: volc.seedasr.sauc.duration\r\n"
             "X-Api-Request-Id: %s\r\nX-Api-Connect-Id: %s\r\nX-Api-Sequence: -1\r\n", local_key(), id, id);
    esp_websocket_client_config_t cfg = {
        .uri = "wss://openspeech.bytedance.com/api/v3/plan/sauc/bigmodel_async",
        .headers = headers, .crt_bundle_attach = esp_crt_bundle_attach, .disable_auto_reconnect = true,
        .buffer_size = 4096, .task_stack = 10240, .network_timeout_ms = 6000};
    esp_websocket_client_handle_t ws = esp_websocket_client_init(&cfg);
    if (!ws)
        return "识别连接失败";
    uint8_t *pkt = malloc(12 + 5 * sizeof(((pcm_frame_t *)0)->pcm));
    int64_t deadline = now_ms() + 12000;
    unsigned seq = 1;
    if (!pkt || esp_websocket_register_events(ws, WEBSOCKET_EVENT_ANY, receive, &s) != ESP_OK ||
        esp_websocket_client_start(ws) != ESP_OK)
        goto done;
    while (live == epoch && !s.failed && !s.ready && now_ms() < deadline) {
        if (seq == 1 && esp_websocket_client_is_connected(ws)) {
            memcpy(pkt + 12, initial, sizeof initial - 1);
            if (!send_packet(ws, pkt, seq++, sizeof initial - 1))
                goto done;
        }
        vTaskDelay(pdMS_TO_TICKS(10));
    }
    int64_t greeting_at = now_ms() + 1200;
    uint32_t initial_stream = voice_stream();
    int frames = 0;
    bool reference = false;
    int64_t next = 0;
    while (live == epoch && s.ready && !s.failed) {
        // A standalone wake word is a model turn. Give an immediate question
        // priority. Any later ASR start cancels the greeting like any other reply.
        if (now_ms() >= greeting_at && atomic_exchange(&s.greet, false) &&
            voice_stream_current(initial_stream) && !local_greet(epoch, initial_stream))
            break;
        pcm_frame_t f;
        if (!xQueueReceive(upstream, &f, pdMS_TO_TICKS(50)) || f.epoch != epoch)
            continue;
        memcpy(pkt + 12 + frames * sizeof f.pcm, f.pcm, sizeof f.pcm);
        reference |= f.reference;
        if (++frames < 5)
            continue;
        int64_t wait = next - now_ms();
        if (wait > 0)
            vTaskDelay(pdMS_TO_TICKS(wait));
        unsigned packet = seq - 1;
        s.reference[packet % 64] = reference ? packet : 0;
        reference = false;
        if (live != epoch || !send_packet(ws, pkt, seq++, frames * sizeof f.pcm))
            break;
        next = now_ms() + (uxQueueMessagesWaiting(upstream) > 5 ? 75 : 95);
        frames = 0;
    }
done:
    if (esp_websocket_client_is_connected(ws))
        esp_websocket_client_close(ws, pdMS_TO_TICKS(300));
    esp_websocket_client_destroy(ws);
    free(pkt);
    return "语音识别连接失败";
}
