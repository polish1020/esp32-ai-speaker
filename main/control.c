#include "speaker.h"
#include "device_tools.h"
#include "esp_app_desc.h"
#include "esp_ota_ops.h"
#include "esp_https_server.h"
#include "esp_log.h"
#include "esp_wifi.h"
#include "esp_netif_sntp.h"
#include "nvs.h"
#include "driver/usb_serial_jtag.h"
#include "driver/usb_serial_jtag_vfs.h"
#include "mbedtls/sha256.h"
#include "mbedtls/constant_time.h"
#include "cJSON.h"
#include <string.h>
#include <stdlib.h>

extern const char token[] asm("_binary_token_start");
extern const uint8_t cert[] asm("_binary_device_crt_start");
extern const uint8_t key[] asm("_binary_device_key_start");
static QueueHandle_t status_q;
typedef struct {
    char body[768];
} snapshot_t;
static atomic_bool pending, audio_ready;
static int64_t rollback_at;
static atomic_int reboot_at;
static esp_timer_handle_t retry;
static bool configured;

static void connect_later(void *arg) { esp_wifi_connect(); }

static void network_event(void *arg, esp_event_base_t base, int32_t id, void *data) {
    if (base == IP_EVENT) {
        device_tools_network(true);
        esp_netif_sntp_start();
        ip_event_got_ip_t *ev = data;
        speaker_event_t event = {.kind = ONLINE};
        snprintf(event.text, sizeof event.text, IPSTR, IP2STR(&ev->ip_info.ip));
        ESP_LOGI("network", "IP %s", event.text);
        post(event);
    } else if (id == WIFI_EVENT_STA_START && configured) {
        esp_wifi_connect();
    } else if (id == WIFI_EVENT_STA_DISCONNECTED) {
        device_tools_network(false);
        post((speaker_event_t){.kind = OFFLINE});
        if (configured)
            esp_timer_start_once(retry, 5000000);
    }
}

// USB-only provisioning. Never echo input or put credentials in logs.
static bool provision(const char *line) {
    cJSON *root = cJSON_ParseWithOpts(line, NULL, true);
    const char *ssid = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "ssid"));
    const char *pw = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "password"));
    const char *api = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "key"));
    bool ok = false;
    bool voice = cJSON_HasObjectItem(root, "voicehost");
    const char *host_name = voice ? "voicehost" : "toolhost";
    const char *key_name = voice ? "voicekey" : "toolkey";
    const char *host = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, host_name));
    const char *key = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, key_name));
    if (host && key) {
        bool clear = !host[0] && !key[0];
        bool valid = host[0] && strlen(host) < 120 &&
                     strspn(host, "abcdefghijklmnopqrstuvwxyz0123456789-.") == strlen(host) &&
                     strlen(key) == 64 && strspn(key, "0123456789abcdef") == 64;
        nvs_handle_t h;
        if ((clear || valid) && nvs_open("network", NVS_READWRITE, &h) == ESP_OK) {
            ok = nvs_set_str(h, host_name, host) == ESP_OK && nvs_set_str(h, key_name, key) == ESP_OK &&
                 nvs_commit(h) == ESP_OK;
            nvs_close(h);
        }
    } else if (ssid && pw && api && strlen(ssid) && strlen(ssid) <= 32 && strlen(pw) >= 8 &&
               strlen(pw) <= 63 && strlen(api) < 192 && !strpbrk(api, "\r\n")) {
        nvs_handle_t h;
        if (nvs_open("network", NVS_READWRITE, &h) == ESP_OK) {
            ok = nvs_set_str(h, "ssid", ssid) == ESP_OK && nvs_set_str(h, "pw", pw) == ESP_OK &&
                 nvs_set_str(h, "key", api) == ESP_OK && nvs_commit(h) == ESP_OK;
            nvs_close(h);
        }
    }
    cJSON_Delete(root);
    return ok;
}

static void usb_setup(void *arg) {
    char line[768];
    size_t used = 0;
    for (;;) {
        uint8_t ch;
        if (usb_serial_jtag_read_bytes(&ch, 1, pdMS_TO_TICKS(100)) != 1)
            continue;
        if (ch == '\n') {
            if (used && used < sizeof line) {
                line[used] = 0;
                bool ok = provision(line);
                memset(line, 0, sizeof line);
                if (ok) {
                    ESP_LOGI("setup", "SETUP_OK");
                    vTaskDelay(pdMS_TO_TICKS(750));
                    esp_restart();
                }
                ESP_LOGW("setup", "SETUP_ERROR");
            }
            used = 0;
        } else if (used < sizeof line)
            line[used++] = ch;
    }
}

void publish_status(const session_t *s, int vol, int light, bool sd, const char *ip, bool ready) {
    snapshot_t snap;
    audio_ready = ready;
    snprintf(snap.body, sizeof snap.body,
             "{\"board\":\"1.85C-BOX-V2\",\"version\":\"%s\",\"slot\":\"%s\","
             "\"pending\":%s,\"ip\":\"%s\",\"volume\":%d,\"brightness\":%d,"
             "\"provider\":\"%s\",\"state\":\"%s\",\"mic_peak\":%d,\"ref_peak\":%d,"
             "\"channels\":[%d,%d,%d,%d],\"dropped\":%u,\"max_queue\":%u,\"asr_starts\":%u,"
             "\"agent_voice\":%d,\"agent_configured\":%s,\"working\":%s,\"afe\":%s,\"sd\":%s,\"heap\":%"
             "u,\"uptime\":%u}",
             esp_app_get_description()->version, esp_ota_get_running_partition()->label,
             pending ? "true" : "false", ip, vol, light, provider_name(s->provider),
             phase_name(s->phase), (int)mic_peak, (int)ref_peak, (int)channel_peak[0],
             (int)channel_peak[1], (int)channel_peak[2], (int)channel_peak[3], (unsigned)dropped_frames,
             (unsigned)backlog_max, (unsigned)interruptions, (int)agent_voice,
             cloud_configured(AGENT) ? "true" : "false", s->working ? "true" : "false",
             ready ? "true" : "false", sd ? "true" : "false", (unsigned)esp_get_free_heap_size(),
             (unsigned)(now_ms() / 1000));
    xQueueOverwrite(status_q, &snap);
}

static bool authorized(httpd_req_t *r) {
    char auth[72];
    if (httpd_req_get_hdr_value_str(r, "Authorization", auth, sizeof auth) != ESP_OK ||
        strlen(auth) != 71 || strncmp(auth, "Bearer ", 7) || mbedtls_ct_memcmp(auth + 7, token, 64)) {
        httpd_resp_send_err(r, HTTPD_403_FORBIDDEN, "Denied");
        return false;
    }
    return true;
}

static esp_err_t get_status(httpd_req_t *r) {
    if (!authorized(r))
        return ESP_FAIL;
    snapshot_t snap;
    if (!xQueuePeek(status_q, &snap, 0))
        return httpd_resp_send_err(r, HTTPD_500_INTERNAL_SERVER_ERROR, "Booting");
    httpd_resp_set_type(r, "application/json");
    return httpd_resp_sendstr(r, snap.body);
}

static esp_err_t reject(httpd_req_t *r, const char *reason) {
    httpd_resp_send_err(r, HTTPD_400_BAD_REQUEST, reason);
    return ESP_FAIL;
}

static esp_err_t command(httpd_req_t *r) {
    if (!authorized(r))
        return ESP_FAIL;
    char buf[65];
    if (r->content_len == 0 || r->content_len >= sizeof buf)
        return reject(r, "Bad command");
    size_t n = 0;
    while (n < r->content_len) {
        int got = httpd_req_recv(r, buf + n, r->content_len - n);
        if (got <= 0)
            return ESP_FAIL;
        n += got;
    }
    buf[n] = 0;
    if (strlen(buf) != n)
        return reject(r, "Bad command");
    speaker_event_t ev = {0};
    if (!strcmp(buf, "confirm")) {
        if (!pending || !audio_ready || esp_ota_mark_app_valid_cancel_rollback() != ESP_OK)
            return reject(r, "No healthy pending update");
        pending = false;
        return httpd_resp_sendstr(r, "confirmed");
    }
    if (!strcmp(buf, "tone"))
        ev.kind = TONE;
    else if (!strcmp(buf, "stop"))
        ev.kind = STOP;
    else if (!strcmp(buf, "doubao") || !strcmp(buf, "agent")) {
        ev.kind = SELECT;
        ev.value = !strcmp(buf, "agent") ? AGENT : DOUBAO;
    } else {
        char *eq = strchr(buf, '=');
        if (!eq || !eq[1] || strlen(eq + 1) > 3 || strspn(eq + 1, "0123456789") != strlen(eq + 1))
            return reject(r, "Bad setting");
        *eq = 0;
        ev.value = atoi(eq + 1);
        if (!strcmp(buf, "voice") && ev.value < VOICE_COUNT)
            ev.kind = SET_VOICE;
        else if (!strcmp(buf, "volume"))
            ev.kind = VOLUME;
        else if (!strcmp(buf, "brightness") && ev.value >= 5)
            ev.kind = BACKLIGHT;
        else
            return reject(r, "Unknown command or invalid brightness");
        if (ev.value > 100)
            return reject(r, "Out of range");
    }
    if (!post(ev))
        return reject(r, "Busy");
    return httpd_resp_sendstr(r, "queued");
}

static esp_err_t ota(httpd_req_t *r) {
    if (!authorized(r))
        return ESP_FAIL;
    const esp_partition_t *part = esp_ota_get_next_update_partition(NULL);
    char expected[65];
    if (pending || reboot_at || !part || r->content_len < 1024 || r->content_len > part->size ||
        httpd_req_get_hdr_value_str(r, "X-SHA256", expected, sizeof expected) != ESP_OK ||
        strlen(expected) != 64)
        return reject(r, "Check image size, SHA256 and slot");
    esp_ota_handle_t handle;
    if (esp_ota_begin(part, r->content_len, &handle) != ESP_OK)
        return reject(r, "Cannot open slot");
    mbedtls_sha256_context sha;
    mbedtls_sha256_init(&sha);
    bool ok = mbedtls_sha256_starts(&sha, 0) == 0;
    uint8_t buf[2048], digest[32];
    size_t remaining = r->content_len;
    while (ok && remaining) {
        int n = httpd_req_recv(r, (char *)buf, remaining > sizeof buf ? sizeof buf : remaining);
        if (n <= 0) {
            ok = false;
            break;
        }
        ok = mbedtls_sha256_update(&sha, buf, n) == 0 && esp_ota_write(handle, buf, n) == ESP_OK;
        remaining -= n;
    }
    ok = ok && mbedtls_sha256_finish(&sha, digest) == 0;
    mbedtls_sha256_free(&sha);
    if (ok) {
        char actual[65];
        for (int i = 0; i < 32; i++)
            snprintf(actual + 2 * i, 3, "%02x", digest[i]);
        ok = !strcmp(actual, expected);
    }
    if (!ok) {
        esp_ota_abort(handle);
        return reject(r, "Incomplete or corrupt image");
    }
    esp_app_desc_t desc;
    if (esp_ota_end(handle) != ESP_OK || esp_ota_get_partition_description(part, &desc) != ESP_OK ||
        strncmp(desc.project_name, esp_app_get_description()->project_name, sizeof desc.project_name) ||
        esp_ota_set_boot_partition(part) != ESP_OK)
        return reject(r, "Image rejected");
    reboot_at = 1;
    return httpd_resp_sendstr(r, "rebooting");
}

static void serve(void) {
    httpd_ssl_config_t c = HTTPD_SSL_CONFIG_DEFAULT();
    c.httpd.stack_size = 12288;
    c.httpd.max_open_sockets = 3;
    c.httpd.lru_purge_enable = true;
    c.servercert = cert;
    c.servercert_len = strlen((const char *)cert) + 1;
    c.prvtkey_pem = key;
    c.prvtkey_len = strlen((const char *)key) + 1;
    httpd_handle_t server;
    ESP_ERROR_CHECK(httpd_ssl_start(&server, &c));
    const httpd_uri_t routes[] = {
        {.uri = "/api/status", .method = HTTP_GET, .handler = get_status},
        {.uri = "/api/control", .method = HTTP_POST, .handler = command},
        {.uri = "/api/ota", .method = HTTP_POST, .handler = ota},
    };
    for (size_t i = 0; i < sizeof routes / sizeof routes[0]; i++)
        ESP_ERROR_CHECK(httpd_register_uri_handler(server, &routes[i]));
}

void control_init(void) {
    status_q = xQueueCreate(1, sizeof(snapshot_t));
    assert(status_q);
    esp_ota_img_states_t state;
    pending = esp_ota_get_state_partition(esp_ota_get_running_partition(), &state) == ESP_OK &&
              state == ESP_OTA_IMG_PENDING_VERIFY;
    rollback_at = now_ms() + 180000;
    usb_serial_jtag_driver_config_t usb = USB_SERIAL_JTAG_DRIVER_CONFIG_DEFAULT();
    usb.rx_buffer_size = 2048;
    ESP_ERROR_CHECK(usb_serial_jtag_driver_install(&usb));
    usb_serial_jtag_vfs_use_driver();
    ESP_ERROR_CHECK(xTaskCreate(usb_setup, "setup", 5120, NULL, 4, NULL) == pdPASS ? ESP_OK
                                                                                   : ESP_ERR_NO_MEM);
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_netif_create_default_wifi_sta();
    wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&init));
    ESP_ERROR_CHECK(esp_wifi_set_storage(WIFI_STORAGE_RAM));
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    nvs_handle_t h;
    if (nvs_open("network", NVS_READONLY, &h) == ESP_OK) {
        wifi_config_t cfg = {0};
        char ssid[33];
        size_t sn = sizeof ssid, pn = sizeof cfg.sta.password;
        if (nvs_get_str(h, "ssid", ssid, &sn) == ESP_OK &&
            nvs_get_str(h, "pw", (char *)cfg.sta.password, &pn) == ESP_OK) {
            memcpy(cfg.sta.ssid, ssid, sn - 1);
            cfg.sta.threshold.authmode = WIFI_AUTH_WPA2_PSK;
            ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &cfg));
            configured = true;
        }
        nvs_close(h);
    }
    esp_timer_create_args_t timer = {.callback = connect_later, .name = "wifi-retry"};
    ESP_ERROR_CHECK(esp_timer_create(&timer, &retry));
    ESP_ERROR_CHECK(esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, network_event, NULL));
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, network_event, NULL));
    esp_sntp_config_t ntp = ESP_NETIF_SNTP_DEFAULT_CONFIG("ntp.aliyun.com");
    ntp.start = false;
    ESP_ERROR_CHECK(esp_netif_sntp_init(&ntp));
    ESP_ERROR_CHECK(esp_wifi_start());
    serve();
}

void control_poll(void) {
    static int64_t restart_ms;
    if (reboot_at && !restart_ms)
        restart_ms = now_ms() + 1500;
    if (restart_ms && now_ms() >= restart_ms)
        esp_restart();
    if (pending && now_ms() >= rollback_at) {
        ESP_LOGW("ota", "unconfirmed image, rolling back");
        esp_ota_mark_app_invalid_rollback_and_reboot();
        esp_restart();
    }
}
