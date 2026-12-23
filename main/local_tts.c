// Agent Plan bidirectional TTS, using the existing worker stack and a single
// session per reply. Text packets do not end a sentence or restart prosody.
#include "local.h"
#include "voice.h"
#include "tts_frame.h"
#include "esp_crt_bundle.h"
#include "esp_transport_ssl.h"
#include "esp_transport_ws.h"
#include <stdio.h>
#include <string.h>

atomic_uint tts_buffered_stream, tts_preload_ms;

static const char params[] =
    "{\"speaker\":\"zh_female_tuanzi_uranus_bigtts\","
    "\"audio_params\":{\"format\":\"pcm\",\"sample_rate\":24000,\"enable_subtitle\":true},"
    "\"additions\":\"{\\\"context_texts\\\":[\\\"请像在家里和好朋友聊天一样，声音温暖，带一点笑意，语气活泼自然，有轻重和停顿。\\\"]}\"}";

typedef struct {
    esp_transport_handle_t ws;
    uint32_t epoch, stream;
    uint8_t *buf;
    size_t capacity;
    int64_t deadline;
} link_t;

static bool active(const link_t *l) {
    return l->epoch == live && voice_stream_current(l->stream) && now_ms() < l->deadline;
}

static bool send_event(link_t *l, unsigned event, const char *id, const char *text) {
    cJSON *root = NULL;
    char *json = NULL;
    if (event == 100 || event == 200) {
        root = cJSON_CreateObject();
        cJSON *req = cJSON_Parse(params);
        if (!cJSON_AddItemToObject(root, "req_params", req)) {
            cJSON_Delete(req);
            cJSON_Delete(root);
            return false;
        }
        if (cJSON_AddNumberToObject(root, "event", event) &&
            (!text || cJSON_AddStringToObject(req, "text", text)))
            json = cJSON_PrintUnformatted(root);
        cJSON_Delete(root);
        if (!json)
            return false;
    }
    size_t n = tts_encode(l->buf, l->capacity, event, id, json ? json : "{}");
    free(json);
    return n && active(l) && esp_transport_write(l->ws, (char *)l->buf, n, 4000) == (int)n;
}

static bool receive(link_t *l, const char *id, tts_frame_t *frame) {
    int64_t until = now_ms() + 10000;
    size_t used = 0;
    do {
        while (active(l) && now_ms() < until) {
            int ready = esp_transport_poll_read(l->ws, 150);
            if (ready < 0)
                return false;
            if (ready)
                break;
        }
        if (!active(l) || now_ms() >= until || used >= l->capacity)
            return false;
        int n = esp_transport_read(l->ws, (char *)l->buf + used, l->capacity - used, 3000);
        int len = esp_transport_ws_get_read_payload_len(l->ws);
        int opcode = esp_transport_ws_get_read_opcode(l->ws);
        if (n <= 0 || len < n || len > l->capacity - used ||
            opcode != (used ? WS_TRANSPORT_OPCODES_CONT : WS_TRANSPORT_OPCODES_BINARY))
            return false;
        size_t end = used + len;
        used += n;
        while (used < end && active(l)) {
            n = esp_transport_read(l->ws, (char *)l->buf + used, end - used, 3000);
            if (n <= 0)
                return false;
            used += n;
        }
        if (used != end)
            return false;
    } while (!esp_transport_ws_get_fin_flag(l->ws));
    l->buf[used] = 0;
    return tts_decode(l->buf, used, id, frame);
}

static bool synthesize(link_t *l, const char *text) {
    tts_frame_t frame;
    char id[37];
    speech_uuid(id);
    if (!send_event(l, 1, NULL, NULL) || !receive(l, NULL, &frame) || frame.event != 50 ||
        !send_event(l, 100, id, NULL) || !receive(l, id, &frame) || frame.event != 150)
        return false;
    for (const char *p = text; *p;) {
        char part[48 * 4 + 1];
        size_t n = 0;
        for (int i = 0; i < 48 && p[n]; ++i) {
            ++n;
            while (((unsigned char)p[n] & 0xc0) == 0x80)
                ++n;
        }
        if (n >= sizeof part)
            return false;
        memcpy(part, p, n);
        part[n] = 0;
        if (!send_event(l, 200, id, part))
            return false;
        p += n;
    }
    if (!send_event(l, 102, id, NULL))
        return false;
    local_begin_output(l->stream, text);
    unsigned samples = 0;
    bool primed = false;
    while (receive(l, id, &frame)) {
        switch (frame.event) {
        case 352:
            if (frame.size && !queue_pcm(l->epoch, l->stream, frame.data, frame.size))
                return false;
            // Packet lengths vary. Prime with two seconds of decoded speech,
            // or the entire reply for short answers. Never wait on a full FIFO.
            samples += frame.size / 2;
            if (!primed && samples >= 2 * 24000) {
                tts_preload_ms = samples / 24;
                tts_buffered_stream = l->stream;
                primed = true;
            }
            break;
        case 364:
            local_subtitle(l->stream, (char *)frame.data);
            break;
        case 350:
        case 351:
            break;
        case 152:
            if (!primed && samples) {
                tts_preload_ms = samples / 24;
                tts_buffered_stream = l->stream;
            }
            return samples != 0;
        default:
            return false;
        }
    }
    return false;
}

bool local_tts(uint32_t epoch, uint32_t stream, const char *text, char *scratch, size_t size) {
    esp_transport_handle_t tls = esp_transport_ssl_init();
    if (!tls)
        return false;
    esp_transport_ssl_crt_bundle_attach(tls, esp_crt_bundle_attach);
    link_t l = {.ws = esp_transport_ws_init(tls), .epoch = epoch, .stream = stream,
                .buf = (uint8_t *)scratch, .capacity = size - 1, .deadline = now_ms() + 180000};
    char headers[384], connection[37];
    speech_uuid(connection);
    snprintf(headers, sizeof headers, "X-Api-Key: %s\r\nX-Api-Resource-Id: seed-tts-2.0\r\n"
             "X-Api-Connect-Id: %s\r\n", local_key(), connection);
    esp_transport_ws_config_t cfg = {.ws_path = "/api/v3/plan/tts/bidirection", .headers = headers};
    bool ok = l.ws && esp_transport_ws_set_config(l.ws, &cfg) == ESP_OK && active(&l) &&
              esp_transport_connect(l.ws, "openspeech.bytedance.com", 443, 6000) == 0 &&
              synthesize(&l, text);
    if (l.ws) {
        esp_transport_close(l.ws);
        esp_transport_destroy(l.ws);
    }
    esp_transport_destroy(tls);
    return ok;
}
