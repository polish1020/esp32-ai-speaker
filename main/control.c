#include "speaker.h"
#include "ops.h"
#include "mesh.h"
#include "local.h"
#include "dial.h"
extern atomic_uint touch_polls, touch_reports, touch_errors, full_flush_ms;
#include "device_tools.h"
#include "bsp_board.h"
#include "esp_app_desc.h"
#include "esp_heap_caps.h"
#include "esp_system.h"
#include "freertos/semphr.h"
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

// The LAN identity is provisioned over USB, never linked into a release.
typedef struct {
    char token[65], cert[896], key[384];
} identity_t;
static identity_t identity;
static atomic_bool updating, voice_busy;
static QueueHandle_t status_q;
typedef struct {
    char body[1536];
} snapshot_t;
static atomic_bool pending, audio_ready;
static int64_t rollback_at;
static atomic_int reboot_at;
static esp_timer_handle_t retry;
static bool configured;
static atomic_bool scan_done, planned_reconnect;
static atomic_uint wifi_generation, scan_count, move_count;
static atomic_uint disconnect_reason;
static mesh_policy_t mesh;

static void connect_later(void *arg) {
    if (esp_wifi_connect() != ESP_OK)
        esp_timer_start_once(retry, 5000000);
}

static void network_event(void *arg, esp_event_base_t base, int32_t id, void *data) {
    if (base == IP_EVENT) {
        planned_reconnect = false;
        ops_network(true);
        device_tools_network(true);
        esp_netif_sntp_start();
        ip_event_got_ip_t *ev = data;
        speaker_event_t event = {.kind = ONLINE};
        snprintf(event.text, sizeof event.text, IPSTR, IP2STR(&ev->ip_info.ip));
        ESP_LOGI("network", "IP %s", event.text);
        post(event);
    } else if (id == WIFI_EVENT_SCAN_DONE) {
        scan_done = true;
    } else if (id == WIFI_EVENT_STA_START && configured) {
        esp_wifi_connect();
    } else if (id == WIFI_EVENT_STA_DISCONNECTED) {
        disconnect_reason = ((wifi_event_sta_disconnected_t *)data)->reason;
        ++wifi_generation;
        ops_network(false);
        device_tools_network(false);
        post((speaker_event_t){.kind = OFFLINE});
        if (configured)
            esp_timer_start_once(retry, atomic_exchange(&planned_reconnect, false) ? 250000 : 5000000);
    }
}

// Called only on the ops worker, never inside a telemetry or OTA transfer.
// A wake or local update preempts a background scan. No BSSID is pinned:
// reconnect uses the normal all-channel, WPA2-or-better association path.
static bool scan_allowed(void) {
    return !pending && !voice_busy && !updating && !reboot_at && !planned_reconnect && ops_idle();
}

void mesh_poll(void) {
    int64_t now = now_ms();
    int rssi = 0;
    bool idle = scan_allowed();
    if (idle && (now < mesh.scan_at || now < mesh.sample_at))
        return;
    if (idle && esp_wifi_sta_get_rssi(&rssi) != ESP_OK)
        rssi = 0;
    if (!mesh_sample(&mesh, now, rssi, idle))
        return;
    wifi_ap_record_t current, candidate;
    unsigned generation = wifi_generation;
    if (esp_wifi_sta_get_ap_info(&current) != ESP_OK || !current.ssid[0])
        return;
    wifi_scan_config_t cfg = {
        .ssid = current.ssid, .scan_type = WIFI_SCAN_TYPE_ACTIVE,
        .scan_time.active = {.min = 25, .max = 65},
    };
    scan_done = false;
    if (!scan_allowed() || esp_wifi_scan_start(&cfg, false) != ESP_OK)
        return;
    ++scan_count;
    while (!scan_done && scan_allowed() && generation == wifi_generation && now_ms() - now < 4000)
        vTaskDelay(pdMS_TO_TICKS(25));
    if (!scan_done) {
        esp_wifi_scan_stop();
        esp_wifi_clear_ap_list();
        return;
    }
    int best = -127;
    uint16_t count = 0;
    if (esp_wifi_scan_get_ap_num(&count) == ESP_OK) {
        for (uint16_t i = 0; i < count; ++i) {
            if (esp_wifi_scan_get_ap_record(&candidate) != ESP_OK)
                break;
            if (candidate.authmode == current.authmode &&
                !strncmp((const char *)candidate.ssid, (const char *)current.ssid, 32) &&
                memcmp(candidate.bssid, current.bssid, sizeof current.bssid) &&
                candidate.rssi > best && candidate.rssi < 0)
                best = candidate.rssi;
        }
    }
    esp_wifi_clear_ap_list();
    if (!scan_allowed() || generation != wifi_generation ||
        esp_wifi_sta_get_rssi(&rssi) != ESP_OK || !mesh_improvement(rssi, best))
        return;
    planned_reconnect = true;
    if (voice_busy || updating || pending || !ops_idle() || generation != wifi_generation ||
        esp_wifi_disconnect() != ESP_OK) {
        planned_reconnect = false;
        return;
    }
    ++move_count;
    mesh.scan_at = now_ms() + 300000;
}

unsigned mesh_scans(void) { return scan_count; }
unsigned mesh_moves(void) { return move_count; }

// USB-only provisioning. Never echo input or put credentials in logs.
static bool provision(cJSON *root) {
    const char *ssid = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "ssid"));
    const char *pw = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "password"));
    const char *api = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "key"));
    bool ok = false;
    bool ops = cJSON_HasObjectItem(root, "opshost");
    const char *pub = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "opspub"));
    bool voice = cJSON_HasObjectItem(root, "voicehost");
    const char *host_name = ops ? "opshost" : voice ? "voicehost" : "toolhost";
    const char *key_name = ops ? "opskey" : voice ? "voicekey" : "toolkey";
    const char *host = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, host_name));
    const char *key = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, key_name));
    const char *crt = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "cert"));
    const char *pem = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "private"));
    const char *token = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "token"));
    if (host && key) {
        bool clear = !host[0] && !key[0];
        bool valid = host[0] && strlen(host) < 120 &&
                     strspn(host, "abcdefghijklmnopqrstuvwxyz0123456789-.") == strlen(host) &&
                     strlen(key) == 64 && strspn(key, "0123456789abcdef") == 64;
        nvs_handle_t h;
        if (ops && !clear)
            valid = valid && pub && strlen(pub) == 182 && strspn(pub, "0123456789abcdef") == 182;
        if ((clear || valid) && nvs_open("network", NVS_READWRITE, &h) == ESP_OK) {
            ok = (!ops || nvs_set_str(h, "opspub", clear ? "" : pub) == ESP_OK) &&
                 nvs_set_str(h, host_name, host) == ESP_OK && nvs_set_str(h, key_name, key) == ESP_OK &&
                 nvs_commit(h) == ESP_OK;
            nvs_close(h);
        }
    } else if (crt && pem && token && strlen(token) == 64 && strspn(token, "0123456789abcdef") == 64 &&
               strlen(crt) < sizeof identity.cert && strlen(pem) < sizeof identity.key &&
               strstr(crt, "BEGIN CERTIFICATE") && strstr(pem, "PRIVATE KEY") && ssid && pw && api &&
               strlen(ssid) && strlen(ssid) <= 32 && strlen(pw) >= 8 && strlen(pw) <= 63 &&
               strlen(api) < 192 && !strpbrk(api, "\r\n")) {
        nvs_handle_t h;
        if (nvs_open("network", NVS_READWRITE, &h) == ESP_OK) {
            identity_t next = {0};
            strcpy(next.cert, crt);
            strcpy(next.key, pem);
            strcpy(next.token, token);
            ok = nvs_set_blob(h, "lan", &next, sizeof next) == ESP_OK &&
                 nvs_set_str(h, "ssid", ssid) == ESP_OK && nvs_set_str(h, "pw", pw) == ESP_OK &&
                 nvs_set_str(h, "key", api) == ESP_OK && nvs_commit(h) == ESP_OK;
            nvs_close(h);
        }
    }
    return ok;
}

static void usb_setup(void *arg) {
    char line[2304];
    size_t used = 0;
    for (;;) {
        uint8_t ch;
        if (usb_serial_jtag_read_bytes(&ch, 1, pdMS_TO_TICKS(100)) != 1)
            continue;
        if (ch == '\n') {
            // Before Wi-Fi setup the LAN status page is unavailable. Sample on demand
            // so a short test tone isn't missed by the 500 ms status refresh.
            if (!configured && used == 6 && !memcmp(line, "audio?", 6)) {
                ESP_LOGI("audio", "afe=%d RMNM=%d,%d,%d,%d", (int)ops_healthy(),
                         (int)channel_peak[0], (int)channel_peak[1], (int)channel_peak[2],
                         (int)channel_peak[3]);
                used = 0;
                continue;
            }
            if (used && used < sizeof line && !updating) {
                line[used] = 0;
                cJSON *obj = cJSON_ParseWithOpts(line, NULL, true);
                bool local = cJSON_HasObjectItem(obj, "local_model");
                bool temporary = local && cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(obj, "volatile"));
                bool ok;
                if (cJSON_HasObjectItem(obj, "visit"))
                    ok = !pending && !voice_busy && ops_save_visit(line);
                else
                    ok = (temporary || !pending) && (local ? !voice_busy && local_provision(obj)
                                                           : provision(obj));
                cJSON_Delete(obj);
                memset(line, 0, sizeof line);
                if (ok && temporary) {
                    ESP_LOGI("setup", "LOCAL_READY");
                    used = 0;
                    continue;
                }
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

// Only numeric counters. Never store network identifiers, PCM or message bodies.
enum { SAMPLE_LIMIT = 60 };
typedef struct {
    uint32_t ms, drops, queue, disconnects, reason, moves, internal, psram, stack;
    uint32_t joined, final, pcm;
    unsigned cpu[2], internal_free, overruns, gaps, wake_ms, face;
    unsigned audio_ms, late_ms, quiet_ms, candidates, processed_peak, clips, breaks;
    int peaks[4], rssi;
    phase_t phase;
    bool online, tools;
} sample_t;
typedef struct {
    unsigned next, count;
    bool paused;
    int peaks[4];
    unsigned processed_peak;
    sample_t rows[SAMPLE_LIMIT];
    cpu_sample_t previous_cpu;
} history_t;
static history_t *history;
static SemaphoreHandle_t history_lock;

static void sample(phase_t phase, bool online) {
    if (!xSemaphoreTake(history_lock, 0))
        return;
    if (!history->paused) {
        for (int i = 0; i < 4; i++) {
            int peak = channel_peak[i];
            if (peak > history->peaks[i])
                history->peaks[i] = peak;
        }
        unsigned peak = afe_peak;
        if (peak > history->processed_peak)
            history->processed_peak = peak;
        uint32_t ms = now_ms();
        bool tools = device_tools_online();
        sample_t *last = &history->rows[(history->next + SAMPLE_LIMIT - 1) % SAMPLE_LIMIT];
        if (!history->count || ms - last->ms >= 2000 || last->online != online ||
            last->phase != phase || last->tools != tools || last->disconnects != wifi_generation ||
            last->face != dial_face()) {
            sample_t *row = &history->rows[history->next];
            *row = (sample_t){
                .ms = ms, .phase = phase, .online = online, .tools = tools,
                .disconnects = wifi_generation, .reason = disconnect_reason, .moves = move_count,
                .drops = dropped_frames, .queue = backlog_max,
                .internal = heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT),
                .psram = heap_caps_get_minimum_free_size(MALLOC_CAP_SPIRAM),
                .stack = uxTaskGetStackHighWaterMark(NULL),
                .joined = voice_trace.joined, .final = voice_trace.final, .pcm = voice_trace.pcm,
                .internal_free = heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT),
                .overruns = bsp_rx_overruns(), .gaps = tts_gaps, .wake_ms = wake_compute_ms, .face = dial_face(),
                .audio_ms = wake_audio_ms, .late_ms = guard_late_ms, .quiet_ms = guard_quiet_ms,
                .candidates = wake_candidates, .processed_peak = history->processed_peak,
                .clips = clip_frames, .breaks = keyword_breaks,
            };
            history->processed_peak = 0;
            cpu_sample(&history->previous_cpu, row->cpu);
            if (online && esp_wifi_sta_get_rssi(&row->rssi) != ESP_OK)
                row->rssi = 0;
            memcpy(row->peaks, history->peaks, sizeof row->peaks);
            memset(history->peaks, 0, sizeof history->peaks);
            history->next = (history->next + 1) % SAMPLE_LIMIT;
            if (history->count < SAMPLE_LIMIT)
                history->count++;
        }
    }
    xSemaphoreGive(history_lock);
}

void publish_status(const session_t *s, int vol, int light, bool sd, const char *ip, bool ready) {
    sample(s->phase, strcmp(ip, "Offline") != 0);
    snapshot_t snap;
    audio_ready = ready && ops_healthy();
    ops_snapshot(s, pending, audio_ready);
    snprintf(snap.body, sizeof snap.body,
             "{\"board\":\"1.85C-BOX-V2\",\"version\":\"%s\",\"slot\":\"%s\","
             "\"pending\":%s,\"ip\":\"%s\",\"volume\":%d,\"brightness\":%d,\"face\":%u,"
             "\"audio_timing\":[%u,%u,%u,%u],\"tts\":[%u,%u,%u],\"wake_counts\":[%u,%u,%u],\"echo_skipped\":%u,\"flush_ms\":%u,\"touch\":[%u,%u,%u,%u],\"settings\":%s,"
             "\"wake_audio_ms\":%u,\"wake_compute_ms\":%u,"
             "\"wake_phrase\":%u,\"wake_score\":%u,"
             "\"guard\":%u,\"guard_ms\":%u,\"keyword_breaks\":%u,"
             "\"mix\":[%u,%u,%u,%u,%u],"
             "\"flow\":[%u,%u,%u,%u,%u,%u,%u,%u,%u],"
             "\"local_counts\":[%u,%u,%u,%u],\"xiaodou_wake\":%s,"
             "\"provider\":\"%s\",\"state\":\"%s\",\"mic_peak\":%d,\"ref_peak\":%d,"
             "\"channels\":[%d,%d,%d,%d],\"dropped\":%u,\"max_queue\":%u,\"asr_starts\":%u,"
             "\"agent_voice\":%d,\"agent_configured\":%s,\"local_configured\":%s,\"working\":%s,\"afe\":%s,\"sd\":%s,\"heap\":%"
             "u,\"largest_internal\":%u,\"tools_online\":%s,\"uptime\":%u}",
             esp_app_get_description()->version, esp_ota_get_running_partition()->label,
             pending ? "true" : "false", ip, vol, light, (unsigned)dial_face(),
             (unsigned)tts_preload_ms, (unsigned)dac_interval_ms, (unsigned)tts_tail_waits, (unsigned)dac_errors,
             (unsigned)tts_sessions, (unsigned)tts_cues, (unsigned)tts_gaps,
             (unsigned)wake_vad, (unsigned)wake_candidates, (unsigned)wake_hits,
             (unsigned)echo_skipped, (unsigned)full_flush_ms, (unsigned)touch_polls, (unsigned)touch_reports, (unsigned)touch_errors, dial_taps(), dial_settings() ? "true" : "false",
             (unsigned)wake_audio_ms, (unsigned)wake_compute_ms,
             (unsigned)wake_phrase, (unsigned)wake_score,
             (unsigned)keyword_guard, (unsigned)guarded_samples/16, (unsigned)keyword_breaks,
             (unsigned)clip_frames, (unsigned)ref_overflows, (unsigned)atomic_exchange(&afe_peak, 0),
             (unsigned)voice_trace.speech, (unsigned)agent_wait_ms,
             (unsigned)now_ms(), (unsigned)captured_samples, (unsigned)processed_samples,
             (unsigned)queued_frames, (unsigned)sent_frames, (unsigned)read_errors,
             (unsigned)send_max_ms, (unsigned)send_errors, bsp_rx_overruns(),
             (unsigned)local_asr, (unsigned)local_models, (unsigned)local_tools, (unsigned)local_spoken,
             voice_xiaodou_wake() ? "true" : "false", provider_name(s->provider),
             phase_name(s->phase), (int)mic_peak, (int)ref_peak, (int)channel_peak[0],
             (int)channel_peak[1], (int)channel_peak[2], (int)channel_peak[3], (unsigned)dropped_frames,
             (unsigned)backlog_max, (unsigned)interruptions, (int)agent_voice,
             cloud_configured(AGENT) ? "true" : "false", cloud_configured(LOCAL) ? "true" : "false",
             s->working ? "true" : "false",
             audio_ready ? "true" : "false", sd ? "true" : "false", (unsigned)esp_get_free_heap_size(),
             (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT),
             device_tools_online() ? "true" : "false",
             (unsigned)(now_ms() / 1000));
    xQueueOverwrite(status_q, &snap);
}

static bool authorized(httpd_req_t *r) {
    char auth[72];
    if (httpd_req_get_hdr_value_str(r, "Authorization", auth, sizeof auth) != ESP_OK ||
        strlen(auth) != 71 || strncmp(auth, "Bearer ", 7) ||
        mbedtls_ct_memcmp(auth + 7, identity.token, 64)) {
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

static esp_err_t diagnostics(httpd_req_t *r) {
    if (!authorized(r))
        return ESP_FAIL;
    history_t *copy = heap_caps_malloc(sizeof *copy, MALLOC_CAP_SPIRAM);
    const size_t capacity = 24576;
    char *body = heap_caps_malloc(capacity, MALLOC_CAP_SPIRAM);
    if (!body || !copy) {
        free(copy);
        free(body);
        return httpd_resp_send_err(r, HTTPD_500_INTERNAL_SERVER_ERROR, "No memory");
    }
    xSemaphoreTake(history_lock, portMAX_DELAY);
    *copy = *history;
    xSemaphoreGive(history_lock);
    size_t used = snprintf(body, capacity,
        "{\"version\":\"%s\",\"reset\":%d,\"enabled\":%s,\"columns\":[\"ms\",\"online\",\"rssi\","
        "\"disconnects\",\"reason\",\"moves\",\"tools\",\"phase\",\"ref\",\"mic1\",\"unused\",\"mic2\","
        "\"drops\",\"queue_max\",\"internal_min\",\"psram_min\",\"ui_stack_min\","
        "\"joined_ms\",\"final_ms\",\"pcm_ms\",\"cpu0\",\"cpu1\",\"internal_free\","
        "\"rx_overruns\",\"tts_gaps\",\"wake_compute_ms\",\"face\",\"wake_audio_ms\","
        "\"guard_late_ms\",\"guard_quiet_ms\",\"candidates\",\"afe_peak\",\"mic_clips\",\"breaks\"],\"rows\":[",
        esp_app_get_description()->version, esp_reset_reason(), copy->paused ? "false" : "true");
    for (unsigned i = 0; i < copy->count && used < capacity; i++) {
        sample_t *p = &copy->rows[(copy->next + SAMPLE_LIMIT - copy->count + i) % SAMPLE_LIMIT];
        used += snprintf(body + used, capacity - used,
            "%s[%u,%d,%d,%u,%u,%u,%d,\"%s\",%d,%d,%d,%d,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,"
            "%u,%u,%u,%u,%u,%u,%u]",
            i ? "," : "", (unsigned)p->ms, p->online, p->rssi, (unsigned)p->disconnects,
            (unsigned)p->reason, (unsigned)p->moves, p->tools, phase_name(p->phase),
            p->peaks[0], p->peaks[1], p->peaks[2], p->peaks[3], (unsigned)p->drops,
            (unsigned)p->queue, (unsigned)p->internal, (unsigned)p->psram, (unsigned)p->stack,
            (unsigned)p->joined, (unsigned)p->final, (unsigned)p->pcm,
            p->cpu[0], p->cpu[1], p->internal_free, p->overruns, p->gaps, p->wake_ms, p->face,
            p->audio_ms, p->late_ms, p->quiet_ms, p->candidates, p->processed_peak, p->clips, p->breaks);
    }
    free(copy);
    if (used > capacity - 2) {
        free(body);
        return httpd_resp_send_err(r, HTTPD_500_INTERNAL_SERVER_ERROR, "History too large");
    }
    memcpy(body + used, "]}", 2);
    httpd_resp_set_type(r, "application/json");
    httpd_resp_set_hdr(r, "Cache-Control", "no-store");
    esp_err_t result = httpd_resp_send(r, body, used + 2);
    free(body);
    return result;
}

static esp_err_t reject(httpd_req_t *r, const char *reason) {
    httpd_resp_send_err(r, HTTPD_400_BAD_REQUEST, reason);
    return ESP_FAIL;
}

bool control_confirm(void) {
    if (!pending || !audio_ready || !ops_healthy() || now_ms() >= rollback_at ||
        esp_ota_mark_app_valid_cancel_rollback() != ESP_OK)
        return false;
    pending = false;
    ops_log("confirmed");
    return true;
}
bool control_pending(void) { return pending; }
bool control_updating(void) { return updating; }
bool control_voice(bool active) {
    voice_busy = active;
    if (active && (updating || planned_reconnect)) {
        voice_busy = false;
        return false;
    }
    return true;
}
bool control_lock_update(void) {
    if (atomic_exchange(&updating, true))
        return false;
    if (pending || reboot_at || voice_busy || planned_reconnect) {
        updating = false;
        return false;
    }
    return true;
}
void control_release_update(bool reboot) {
    if (reboot)
        reboot_at = 1;
    else
        updating = false;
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
    if (!strcmp(buf, "diagnostics=0") || !strcmp(buf, "diagnostics=1")) {
        xSemaphoreTake(history_lock, portMAX_DELAY);
        if (!strcmp(buf, "diagnostics=0"))
            memset(history, 0, sizeof *history);
        history->paused = !strcmp(buf, "diagnostics=0");
        xSemaphoreGive(history_lock);
        return httpd_resp_sendstr(r, "ok");
    }
    if (!strcmp(buf, "confirm")) {
        if (!control_confirm())
            return reject(r, "No healthy pending update");
        return httpd_resp_sendstr(r, "confirmed");
    }
    if (!strcmp(buf, "tone"))
        ev.kind = TONE;
    else if (!strcmp(buf, "stop"))
        ev.kind = STOP;
    else if (!strcmp(buf, "doubao") || !strcmp(buf, "agent") || !strcmp(buf, "local")) {
        ev.kind = SELECT;
        ev.value = !strcmp(buf, "agent") ? AGENT : !strcmp(buf, "local") ? LOCAL : DOUBAO;
    } else {
        char *eq = strchr(buf, '=');
        if (!eq || !eq[1] || strlen(eq + 1) > 3 || strspn(eq + 1, "0123456789") != strlen(eq + 1))
            return reject(r, "Bad setting");
        *eq = 0;
        ev.value = atoi(eq + 1);
        if (!strcmp(buf, "voice") && ev.value < VOICE_COUNT)
            ev.kind = SET_VOICE;
        else if (!strcmp(buf, "face") && ev.value < DIAL_FACE_COUNT && !voice_busy)
            ev.kind = SET_FACE;
        else if (!strcmp(buf, "guard") && ev.value <= 1 && !voice_busy)
            ev.kind = SET_GUARD;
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

static esp_err_t lan_write(httpd_req_t *r) {
    const esp_partition_t *part = esp_ota_get_next_update_partition(NULL);
    char expected[65];
    if (pending || reboot_at || !part || r->content_len < 1024 || r->content_len > part->size ||
        httpd_req_get_hdr_value_str(r, "X-SHA256", expected, sizeof expected) != ESP_OK ||
        strlen(expected) != 64)
        return reject(r, "Check image size, SHA256 and slot");
    esp_ota_handle_t handle;
    if (esp_ota_begin(part, OTA_WITH_SEQUENTIAL_WRITES, &handle) != ESP_OK)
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

static esp_err_t ota(httpd_req_t *r) {
    if (!authorized(r))
        return ESP_FAIL;
    if (!control_lock_update())
        return reject(r, "Device busy");
    esp_err_t result = lan_write(r);
    control_release_update(reboot_at != 0);
    return result;
}

static void serve(void) {
    httpd_ssl_config_t c = HTTPD_SSL_CONFIG_DEFAULT();
    c.httpd.stack_size = 12288;
    c.httpd.max_open_sockets = 3;
    c.httpd.lru_purge_enable = true;
    c.servercert = (const uint8_t *)identity.cert;
    c.servercert_len = strlen(identity.cert) + 1;
    c.prvtkey_pem = (const uint8_t *)identity.key;
    c.prvtkey_len = strlen(identity.key) + 1;
    httpd_handle_t server;
    ESP_ERROR_CHECK(httpd_ssl_start(&server, &c));
    const httpd_uri_t routes[] = {
        {.uri = "/api/status", .method = HTTP_GET, .handler = get_status},
        {.uri = "/api/diagnostics", .method = HTTP_GET, .handler = diagnostics},
        {.uri = "/api/control", .method = HTTP_POST, .handler = command},
        {.uri = "/api/ota", .method = HTTP_POST, .handler = ota},
    };
    for (size_t i = 0; i < sizeof routes / sizeof routes[0]; i++)
        ESP_ERROR_CHECK(httpd_register_uri_handler(server, &routes[i]));
}

void control_init(void) {
    history = heap_caps_calloc(1, sizeof *history, MALLOC_CAP_SPIRAM);
    history_lock = xSemaphoreCreateMutex();
    assert(history && history_lock);
    status_q = xQueueCreate(1, sizeof(snapshot_t));
    assert(status_q);
    esp_ota_img_states_t state;
    pending = esp_ota_get_state_partition(esp_ota_get_running_partition(), &state) == ESP_OK &&
              state == ESP_OTA_IMG_PENDING_VERIFY;
    rollback_at = now_ms() + 180000;
    usb_serial_jtag_driver_config_t usb = USB_SERIAL_JTAG_DRIVER_CONFIG_DEFAULT();
    usb.rx_buffer_size = 4096;
    ESP_ERROR_CHECK(usb_serial_jtag_driver_install(&usb));
    usb_serial_jtag_vfs_use_driver();
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_netif_create_default_wifi_sta();
    wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&init));
    ESP_ERROR_CHECK(esp_wifi_set_storage(WIFI_STORAGE_RAM));
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    nvs_handle_t h;
    if (nvs_open("network", NVS_READONLY, &h) == ESP_OK) {
        size_t len = sizeof identity;
        if (nvs_get_blob(h, "lan", &identity, &len) != ESP_OK || len != sizeof identity)
            memset(&identity, 0, sizeof identity);
        wifi_config_t cfg = {0};
        char ssid[33];
        size_t sn = sizeof ssid, pn = sizeof cfg.sta.password;
        if (nvs_get_str(h, "ssid", ssid, &sn) == ESP_OK &&
            nvs_get_str(h, "pw", (char *)cfg.sta.password, &pn) == ESP_OK) {
            memcpy(cfg.sta.ssid, ssid, sn - 1);
            // A fast scan can attach to the first distant mesh node. Rank
            // all matching APs on connect, never scan during live audio.
            cfg.sta.scan_method = WIFI_ALL_CHANNEL_SCAN;
            cfg.sta.sort_method = WIFI_CONNECT_AP_BY_SIGNAL;
            cfg.sta.threshold.authmode = WIFI_AUTH_WPA2_PSK;
            ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &cfg));
            configured = true;
        }
        nvs_close(h);
    }
    ESP_ERROR_CHECK(xTaskCreate(usb_setup, "setup", 9216, NULL, 4, NULL) == pdPASS ? ESP_OK
                                                                                   : ESP_ERR_NO_MEM);
    esp_timer_create_args_t timer = {.callback = connect_later, .name = "wifi-retry"};
    ESP_ERROR_CHECK(esp_timer_create(&timer, &retry));
    ESP_ERROR_CHECK(esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, network_event, NULL));
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, network_event, NULL));
    esp_sntp_config_t ntp = ESP_NETIF_SNTP_DEFAULT_CONFIG("ntp.aliyun.com");
    ntp.start = false;
    ESP_ERROR_CHECK(esp_netif_sntp_init(&ntp));
    ops_init();
    ESP_ERROR_CHECK(esp_wifi_start());
    // This desktop speaker favors low latency over modem sleep. Keep Wi-Fi
    // working with the driver default if the mode change is unavailable.
    if (esp_wifi_set_ps(WIFI_PS_NONE) != ESP_OK)
        ESP_LOGW("network", "Could not disable modem sleep");
    if (identity.token[0])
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
