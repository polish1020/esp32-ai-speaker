#include "device_tools.h"
#include "ops.h"
#include "freertos/event_groups.h"
#include "cJSON.h"
#include "esp_crt_bundle.h"
#include "esp_random.h"
#include "esp_websocket_client.h"
#include "nvs.h"
#include <stdio.h>
#include <string.h>
#include <time.h>

typedef struct {
    uint32_t generation;
    char body[256];
} reply_t;

static QueueHandle_t incoming, outgoing;
static atomic_uint generation;
static atomic_bool running, connected;
static char paired_ip[16];
static time_t valid_until;

bool device_tools_online(void) { return connected && running; }
static char uri[160], headers[96], nonce[33], frame[512];
static size_t used;
static int last_id;
static reply_t last_reply;

static bool integer(cJSON *n, int min, int max) {
    return cJSON_IsNumber(n) && n->valuedouble == n->valueint && n->valueint >= min &&
           n->valueint <= max;
}

static cJSON *field(cJSON *o, const char *key) { return cJSON_GetObjectItemCaseSensitive(o, key); }

static bool named(cJSON *o, const char *key, const char *value) {
    const char *str = cJSON_GetStringValue(field(o, key));
    return str && !strcmp(str, value);
}

static bool parse_call(cJSON *obj, device_call_t *out) {
    cJSON *id = field(obj, "id"), *expires = field(obj, "expires"), *args = field(obj, "arguments");
    if (!cJSON_IsObject(obj) || cJSON_GetArraySize(obj) != 6 || !named(obj, "type", "call") ||
        !named(obj, "session", nonce) || !integer(id, 1, INT32_MAX) ||
        !integer(expires, 1, INT32_MAX) || !cJSON_IsObject(args))
        return false;
    *out = (device_call_t){.generation = generation, .id = id->valueint, .expires = expires->valueint};
    if (named(obj, "name", "get_status") || named(obj, "name", "stop")) {
        out->op = named(obj, "name", "stop") ? TOOL_STOP : TOOL_STATUS;
        return cJSON_GetArraySize(args) == 0;
    }
    if (named(obj, "name", "set_volume"))
        out->op = TOOL_VOLUME;
    else if (named(obj, "name", "set_brightness"))
        out->op = TOOL_BRIGHTNESS;
    else
        return false;
    cJSON *v = field(args, "value");
    if (cJSON_GetArraySize(args) != 1 || !integer(v, out->op == TOOL_VOLUME ? 0 : 5, 100))
        return false;
    out->value = v->valueint;
    return true;
}

static void on_frame(void *ctx, esp_event_base_t base, int32_t event, void *payload) {
    if (event == WEBSOCKET_EVENT_ERROR || event == WEBSOCKET_EVENT_DISCONNECTED ||
        event == WEBSOCKET_EVENT_CLOSED) {
        running = false;
        return;
    }
    if (event != WEBSOCKET_EVENT_DATA || !running)
        return;
    esp_websocket_event_data_t *d = payload;
    if (d->op_code != 1 && d->op_code != 0)
        return;
    if (d->op_code == 1 && !d->payload_offset)
        used = 0;
    if (d->data_len < 0 || used + d->data_len >= sizeof frame) {
        running = false;
        return;
    }
    if (d->data_len)
        memcpy(frame + used, d->data_ptr, d->data_len);
    used += d->data_len;
    if (!d->fin || d->payload_offset + d->data_len != d->payload_len)
        return;
    frame[used] = 0;
    // The bridge emits plain ASCII identifiers. Reject escapes and embedded NULs.
    cJSON *obj =
        strlen(frame) == used && !strchr(frame, '\\') ? cJSON_ParseWithOpts(frame, NULL, true) : NULL;
    device_call_t call;
    if (!parse_call(obj, &call) || xQueueSend(incoming, &call, 0) != pdTRUE)
        running = false;
    cJSON_Delete(obj);
    used = 0;
}

void device_tools_reply(const device_call_t *req, const char *error, const session_t *s, int vol,
                        int light) {
    if (!running || req->generation != generation)
        return;
    reply_t r = {.generation = req->generation};
    // The network task owns the session nonce. Only include the suffix here.
    if (error)
        snprintf(r.body, sizeof r.body, "\"id\":%d,\"ok\":false,\"error\":\"%s\"}", req->id, error);
    else
        snprintf(r.body, sizeof r.body,
                 "\"id\":%d,\"ok\":true,\"result\":{\"volume\":%d,\"brightness\":%d,"
                 "\"state\":\"%s\",\"provider\":\"%s\"}}",
                 req->id, vol, light, phase_name(s->phase), provider_name(s->provider));
    if (req->id > last_id || last_reply.generation != req->generation) {
        last_id = req->id;
        last_reply = r;
    }
    if (!xQueueSend(outgoing, &r, 0))
        running = false;
}

bool device_tools_next(device_call_t *req) {
    if (!incoming || !xQueueReceive(incoming, req, 0) || !running || req->generation != generation ||
        (valid_until && time(NULL) >= valid_until))
        return false;
    if (req->generation == last_reply.generation && req->id <= last_id) {
        if (req->id == last_id)
            xQueueSend(outgoing, &last_reply, 0);
        else
            device_tools_reply(req, "stale", NULL, 0, 0);
        return false;
    }
    int64_t remaining = req->expires - (int64_t)time(NULL);
    if (remaining <= 0 || remaining > 10) {
        device_tools_reply(req, "expired", NULL, 0, 0);
        return false;
    }
    return true;
}

void device_tools_cancel(void) {
    device_call_t req;
    if (incoming && xQueueReceive(incoming, &req, 0))
        device_tools_reply(&req, "cancelled", NULL, 0, 0);
}

static bool send_frame(esp_websocket_client_handle_t ws, const char *msg) {
    int size = strlen(msg);
    return esp_websocket_client_send_text(ws, msg, size, pdMS_TO_TICKS(1000)) == size;
}

static bool connect_once(void) {
    const char *pin = NULL;
    if (paired_ip[0]) {
        pin = ops_tool_visit(paired_ip, uri, sizeof uri, &valid_until);
        if (!pin)
            return false;
    }
    esp_websocket_client_config_t cfg = {.uri = uri,
                                         .headers = headers,
                                         .cert_pem = pin,
                                         .crt_bundle_attach = pin ? NULL : esp_crt_bundle_attach,
                                         .disable_auto_reconnect = true,
                                         .buffer_size = 1024,
                                         .task_stack = 7168,
                                         .network_timeout_ms = 8000,
                                         .ping_interval_sec = 20};
    esp_websocket_client_handle_t ws = esp_websocket_client_init(&cfg);
    if (!ws)
        return false;
    ++generation;
    used = 0;
    snprintf(nonce, sizeof nonce, "%08lx%08lx%08lx%08lx", (unsigned long)esp_random(),
             (unsigned long)esp_random(), (unsigned long)esp_random(), (unsigned long)esp_random());
    running = true;
    bool started = false;
    int64_t start = now_ms();
    if (esp_websocket_register_events(ws, WEBSOCKET_EVENT_ANY, on_frame, NULL) == ESP_OK &&
        esp_websocket_client_start(ws) == ESP_OK) {
        started = true;
        while (running && now_ms() - start < 12000 && !esp_websocket_client_is_connected(ws))
            vTaskDelay(pdMS_TO_TICKS(100));
        char buf[352];
        snprintf(buf, sizeof buf,
                 "{\"type\":\"hello\",\"version\":1,\"session\":\"%s\","
                 "\"tools\":[\"get_status\",\"set_volume\",\"set_brightness\",\"stop\"]}",
                 nonce);
        if (running && esp_websocket_client_is_connected(ws) && send_frame(ws, buf)) {
            connected = true;
            while (running && esp_websocket_client_is_connected(ws) &&
                   (!valid_until || time(NULL) < valid_until)) {
                reply_t r;
                if (!xQueueReceive(outgoing, &r, pdMS_TO_TICKS(250)) || r.generation != generation)
                    continue;
                snprintf(buf, sizeof buf, "{\"session\":\"%s\",%s", nonce, r.body);
                if (!send_frame(ws, buf))
                    break;
            }
        }
    }
    connected = false;
    running = false;
    if (started)
        esp_websocket_client_stop(ws);
    esp_websocket_client_destroy(ws);
    return now_ms() - start > 30000;
}

static void worker(void *arg) {
    unsigned delay = 1;
    for (;;) {
        EventBits_t bits =
            xEventGroupWaitBits((EventGroupHandle_t)arg, BIT0, pdFALSE, pdTRUE, portMAX_DELAY);
        if (!(bits & BIT0) || time(NULL) < 1704067200) {
            vTaskDelay(pdMS_TO_TICKS(1000));
            continue;
        }
        delay = connect_once() ? 1 : delay < 32 ? delay * 2 : 60;
        vTaskDelay(pdMS_TO_TICKS(delay * 1000 + esp_random() % 1000));
    }
}

static EventGroupHandle_t wifi;
void device_tools_network(bool online) {
    if (!wifi)
        return;
    if (online)
        xEventGroupSetBits(wifi, BIT0);
    else {
        xEventGroupClearBits(wifi, BIT0);
        running = false;
    }
}

void device_tools_init(void) {
    nvs_handle_t h;
    if (nvs_open("network", NVS_READONLY, &h) != ESP_OK)
        return;
    char host[120], secret[65];
    size_t a = sizeof host, b = sizeof secret;
    bool ok = nvs_get_str(h, "toolhost", host, &a) == ESP_OK &&
              nvs_get_str(h, "toolkey", secret, &b) == ESP_OK;
    nvs_close(h);
    if (!ok || !host[0] || strspn(host, "abcdefghijklmnopqrstuvwxyz0123456789-.") != strlen(host) ||
        strlen(secret) != 64 || strspn(secret, "0123456789abcdef") != 64)
        return;
    if (strspn(host, "0123456789.") == strlen(host)) {
        if (strlcpy(paired_ip, host, sizeof paired_ip) >= sizeof paired_ip)
            return;
    } else
        snprintf(uri, sizeof uri, "wss://%s/speaker/v1", host);
    snprintf(headers, sizeof headers, "Authorization: Bearer %s\r\n", secret);
    wifi = xEventGroupCreate();
    incoming = xQueueCreate(1, sizeof(device_call_t));
    outgoing = xQueueCreate(2, sizeof(reply_t));
    if (wifi && incoming && outgoing)
        xTaskCreate(worker, "speaker_tools", 5120, wifi, 3, NULL);
}
