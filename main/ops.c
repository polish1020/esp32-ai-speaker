// Outbound-only management. No serial logs, transcripts, arbitrary URLs or commands.
#include "ops.h"
#include "device_tools.h"
#include "bsp_board.h"
#include "ota_cache.h"
#include <unistd.h>
#include "local.h"
#include "dial.h"
#include "update_policy.h"
#include "esp_app_desc.h"
#include "esp_crt_bundle.h"
#include "esp_http_client.h"
#include "esp_ota_ops.h"
#include "esp_random.h"
#include "esp_log.h"
#include "esp_system.h"
#include "esp_tls.h"
#include "lwip/inet.h"
#include "mbedtls/md.h"
#include "mbedtls/pk.h"
#include "mbedtls/sha256.h"
#include "cJSON.h"
#include <string.h>
#include <time.h>
#include <stdio.h>

#include "freertos/idf_additions.h"
#include "esp_wifi.h"
#include "esp_heap_caps.h"
extern atomic_uint touch_errors, touch_polls, touch_reports, full_flush_ms;
atomic_uint ui_max_ms;

// Interval utilization, not a lifetime average. ESP timer and idle counters
// wrap modulo 2^32. Discard the first sample and long gaps.
void cpu_sample(cpu_sample_t *previous, unsigned busy[2]) {
    busy[0] = busy[1] = 101;
#if CONFIG_FREERTOS_RUN_TIME_STATS_USING_ESP_TIMER && !CONFIG_FREERTOS_SMP && !CONFIG_FREERTOS_UNICORE
    int64_t stamp = previous->stamp;
    int64_t now = esp_timer_get_time();
    for (int core = 0; core < 2; ++core) {
        uint32_t idle = ulTaskGetIdleRunTimeCounterForCore(core);
        if (stamp && now-stamp >= 250000 && now-stamp < 120000000) {
            uint64_t percent = ((uint64_t)(idle-previous->idle[core])*100 + (now-stamp)/2)/(now-stamp);
            busy[core] = percent < 100 ? 100 - percent : 0;
        }
        previous->idle[core] = idle;
    }
    previous->stamp = now;
#endif
}
voice_trace_t voice_trace;
#define BATCH 10
typedef struct {
    uint32_t ms;
    const char *name;
} event_t;
typedef struct {
    phase_t phase;
    provider_t provider;
    bool healthy, pending, settings;
    uint32_t epoch;
} state_t;
static QueueHandle_t logs, states;
static atomic_uint last_frame, lost;
static char host[120], auth[72] = "Bearer ", pub[183], attempt[65], boot[17];
static char report[2048], response[768];
static event_t batch[BATCH];
static unsigned count;

void ops_afe_tick(void) { last_frame = (uint32_t)now_ms(); }
bool ops_healthy(void) {
    unsigned stamp = last_frame;
    return stamp && (uint32_t)now_ms() - stamp < 3000;
}

void ops_log(const char *name) {
    event_t e = {(uint32_t)now_ms(), name};
    if (logs && !xQueueSend(logs, &e, 0))
        lost++;
}

void ops_snapshot(const session_t *s, bool pending, bool healthy) {
    if (!states)
        return;
    static int previous = -1;
    if (previous != (int)s->phase) {
        ops_log(s->phase == IDLE ? "idle" : s->phase == LISTENING ? "listening" : "speaking");
        previous = s->phase;
    }
    state_t snap = {s->phase, s->provider, healthy, pending, dial_settings(), s->epoch};
    xQueueOverwrite(states, &snap);
}

static bool unhex(const char *in, uint8_t *out, size_t len) {
    if (!in || strlen(in) != 2 * len || strspn(in, "abcdef0123456789") != 2 * len)
        return false;
    for (size_t i = 0; i < len; i++) {
        unsigned x;
        if (sscanf(in + 2 * i, "%2x", &x) != 1)
            return false;
        out[i] = x;
    }
    return true;
}

static bool verify(const char *msg, const char *sig) {
    uint8_t der[91], hash[32], signature[72];
    size_t len = sig ? strlen(sig) / 2 : 0;
    if (len < 8 || len > sizeof signature || !unhex(pub, der, sizeof der) ||
        !unhex(sig, signature, len))
        return false;
    mbedtls_pk_context pk;
    mbedtls_pk_init(&pk);
    bool ok = mbedtls_pk_parse_public_key(&pk, der, sizeof der) == 0 &&
              mbedtls_pk_can_do(&pk, MBEDTLS_PK_ECDSA) &&
              mbedtls_sha256((const unsigned char *)msg, strlen(msg), hash, 0) == 0 &&
              mbedtls_pk_verify(&pk, MBEDTLS_MD_SHA256, hash, sizeof hash, signature, len) == 0;
    mbedtls_pk_free(&pk);
    return ok;
}

// Only a profile signed by the paired OTA key may select this transport.
// A USB profile does not replace any of the original three pairings.
#define LINK_PORT 38445
#define LINK_VOICE_PORT 38446
#define VISIT_PORT 38443
#define VOICE_VISIT_PORT 38444
typedef struct {
    char ip[16], cert[896];
    uint32_t until;
    uint16_t port;
} visit_t;
static visit_t visit, voice_visit;

static bool parse_visit(cJSON *root, visit_t *v, bool voice, bool link) {
    const char *ip = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "visit"));
    const char *pem = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "cert"));
    const char *sig = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "sig"));
    cJSON *until = cJSON_GetObjectItemCaseSensitive(root, "until");
    struct in_addr addr;
    if (!ip || strlen(ip) >= sizeof v->ip || inet_pton(AF_INET, ip, &addr) != 1 ||
        !pem || strlen(pem) >= sizeof v->cert || !cJSON_IsNumber(until) ||
        until->valuedouble <= 0 || until->valuedouble != until->valueint || !pub[0])
        return false;
    char msg[1024];
    const char *role = link ? (voice ? "box-link-voice-v1" : "box-link-ops-v1")
                            : (voice ? "box-voice-visit-v1" : "box-visit-v1");
    int port = link ? (voice ? LINK_VOICE_PORT : LINK_PORT) : (voice ? VOICE_VISIT_PORT : VISIT_PORT);
    int n = snprintf(msg, sizeof msg, "%s %s %d %d\n%s", role, ip, port, until->valueint, pem);
    if (n <= 0 || n >= sizeof msg || !verify(msg, sig))
        return false;
    v->port = port;
    strcpy(v->ip, ip);
    strcpy(v->cert, pem);
    v->until = until->valueint;
    return true;
}

bool ops_save_visit(const char *json) {
    // USB accepts only an already signed, short-lived destination.
    cJSON *root = cJSON_ParseWithOpts(json, NULL, true);
    visit_t *v = calloc(1, sizeof(*v));
    time_t now = time(NULL);
    bool voice = cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(root, "voice_visit"));
    bool valid = v && parse_visit(root, v, voice, false) && now >= 1704067200 &&
                 v->until > now && v->until - now <= 48 * 3600;
    free(v);
    cJSON_Delete(root);
    nvs_handle_t h;
    if (!valid || nvs_open("ops", NVS_READWRITE, &h) != ESP_OK)
        return false;
    bool ok = nvs_set_str(h, voice ? "voice_visit" : "visit", json) == ESP_OK && nvs_commit(h) == ESP_OK;
    nvs_close(h);
    return ok;
}

static void load_visit(nvs_handle_t h, bool voice) {
    const char *key = voice ? "voice_visit" : "visit";
    size_t len = 0;
    if (nvs_get_str(h, key, NULL, &len) != ESP_OK || !len || len > 2304)
        return;
    char *data = malloc(len);
    if (data && nvs_get_str(h, key, data, &len) == ESP_OK) {
        cJSON *root = cJSON_ParseWithOpts(data, NULL, true);
        if (!parse_visit(root, voice ? &voice_visit : &visit, voice, false))
            ESP_LOGW("ops", "Rejected temporary management profile");
        cJSON_Delete(root);
    }
    free(data);
}

// A single NVS blob keeps both signed routes atomic. Legacy USB profiles
// remain untouched for rollback. No device secret is present in the seed.
static bool accept_link(nvs_handle_t h, const char *json, bool persist) {
    if (!json || strlen(json) >= 2304)
        return false;
    cJSON *pair = cJSON_ParseWithOpts(json, NULL, true);
    visit_t *v = calloc(2, sizeof(*v));
    bool ok = pair && v && parse_visit(cJSON_GetObjectItemCaseSensitive(pair, "ops"), v, false, true) &&
              parse_visit(cJSON_GetObjectItemCaseSensitive(pair, "voice"), v+1, true, true) &&
              v[0].until == v[1].until && v[0].until > visit.until &&
              !strcmp(v[0].ip, v[1].ip) && strcmp(v[0].cert, v[1].cert) &&
              !strcmp(v[0].ip, visit.ip) && !strcmp(v[1].ip, voice_visit.ip);
    if (ok && persist)
        ok = nvs_set_blob(h, "link", json, strlen(json)+1) == ESP_OK && nvs_commit(h) == ESP_OK;
    if (ok) {
        visit = v[0];
        voice_visit = v[1];
    }
    free(v);
    cJSON_Delete(pair);
    return ok;
}

static void load_link(void) {
    nvs_handle_t h;
    if (nvs_open("ops", NVS_READWRITE, &h) != ESP_OK)
        return;
    size_t n = 0;
    if (nvs_get_blob(h, "link", NULL, &n) == ESP_OK && n > 1 && n <= 2304) {
        char *buf = malloc(n);
        if (buf && nvs_get_blob(h, "link", buf, &n) == ESP_OK && !buf[n-1])
            accept_link(h, buf, false);
        free(buf);
    }
#ifdef BOX_ENROLL
    extern const char seed[] asm("_binary_box_link_json_start");
    accept_link(h, seed, true);
#endif
    nvs_close(h);
}

// A management-only signature never authorizes forwarding a voice credential.
const char *ops_voice_visit(char *url, size_t size) {
    time_t now = time(NULL);
    if (now < 1704067200 || now >= voice_visit.until)
        return NULL;
    int n = snprintf(url, size, "wss://%s:%d/speaker/voice/v1", voice_visit.ip, voice_visit.port);
    return n > 0 && n < size ? voice_visit.cert : NULL;
}

// A literal IPv4 tool pairing via USB opts into the same signed TLS endpoint.
// Never forward the separate device key to a different profile or a public CA.
const char *ops_tool_visit(const char *ip, char *url, size_t size, time_t *until) {
    time_t now = time(NULL);
    if (now < 1704067200 || now >= voice_visit.until || strcmp(ip, voice_visit.ip))
        return NULL;
    int n = snprintf(url, size, "wss://%s:%d/speaker/v1", ip, voice_visit.port);
    if (n <= 0 || n >= size)
        return NULL;
    *until = voice_visit.until;
    return voice_visit.cert;
}

static bool direct(void) {
    time_t now = time(NULL);
    return visit.until && now >= 1704067200 && now < visit.until;
}

bool ops_selection_live(provider_t target) {
    return direct() && (target == LOCAL || time(NULL) < voice_visit.until);
}

static bool transfer(esp_tls_t *tls, void *buffer, int length, bool write) {
    uint8_t *p = buffer;
    while (length > 0) {
        int n = write ? esp_tls_conn_write(tls, p, length) : esp_tls_conn_read(tls, p, length);
        if (n <= 0)
            return false;
        p += n;
        length -= n;
    }
    return true;
}

static esp_tls_t *open_direct(const char *digest, uint32_t offset, int *len) {
    esp_tls_cfg_t cfg = {.cacert_buf = (const unsigned char *)visit.cert,
                         .cacert_bytes = strlen(visit.cert) + 1, .timeout_ms = digest ? 12000 : 7000};
    esp_tls_t *tls = esp_tls_init();
    if (!tls)
        return NULL;
    uint8_t nonce[32], header[37];
    const char *body = digest ? digest : report;
    // A resumed request appends its byte position to the 64-byte digest.
    // Keep ordinary image and telemetry requests wire-compatible.
    uint32_t start = htonl(offset);
    uint32_t size = htonl(strlen(body) + (offset ? sizeof start : 0));
    header[32] = digest ? 'I' : 'R';
    memcpy(header + 33, &size, sizeof size);
    if (esp_tls_conn_new_sync(visit.ip, strlen(visit.ip), visit.port, &cfg, tls) != 1 ||
        !transfer(tls, nonce, sizeof nonce, false) ||
        mbedtls_md_hmac(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256),
                        (const unsigned char *)auth + 7, 64, nonce, sizeof nonce, header) ||
        !transfer(tls, header, sizeof header, true) ||
        !transfer(tls, (void *)body, strlen(body), true) ||
        (offset && !transfer(tls, &start, sizeof start, true)) ||
        !transfer(tls, &size, sizeof size, false) || !ntohl(size) || ntohl(size) > 5 * 1024 * 1024) {
        esp_tls_conn_destroy(tls);
        return NULL;
    }
    *len = ntohl(size);
    return tls;
}

static esp_http_client_handle_t request(const char *digest, int *length) {
    char url[256];
    snprintf(url, sizeof url, "https://%s/speaker/ops/v1/%s%s", host, digest ? "image/" : "report",
             digest ? digest : "");
    esp_http_client_config_t cfg = {.url = url,
                                    .crt_bundle_attach = esp_crt_bundle_attach,
                                    .user_agent = "BOX-V2-OPS-1",
                                    .timeout_ms = 9000,
                                    .disable_auto_redirect = true,
                                    .method = digest ? HTTP_METHOD_GET : HTTP_METHOD_POST,
                                    .buffer_size = 4096};
    esp_http_client_handle_t c = esp_http_client_init(&cfg);
    if (!c)
        return NULL;
    int send = digest ? 0 : strlen(report);
    if (esp_http_client_set_header(c, "Authorization", auth) != ESP_OK ||
        esp_http_client_open(c, send) != ESP_OK ||
        (send && esp_http_client_write(c, report, send) != send))
        goto fail;
    int64_t n = esp_http_client_fetch_headers(c);
    if (n <= 0 || n > 5 * 1024 * 1024 || esp_http_client_get_status_code(c) != 200)
        goto fail;
    *length = n;
    return c;
fail:
    esp_http_client_cleanup(c);
    return NULL;
}

// Preserve the attempted digest across rollback so a broken release never boot-loops.
static bool remember(const char *hash, const char *v) {
    nvs_handle_t h;
    if (nvs_open("ops", NVS_READWRITE, &h) != ESP_OK)
        return false;
    bool ok = nvs_set_str(h, "sha", hash) == ESP_OK && nvs_set_str(h, "version", v) == ESP_OK &&
              nvs_commit(h) == ESP_OK;
    nvs_close(h);
    if (ok)
        strlcpy(attempt, hash, sizeof attempt);
    return ok;
}

// Download the signed IP image in bounded passes while idle. A stalled
// socket may delay management, but never holds the voice lock. Revalidate
// the manifest at the next heartbeat before committing the completed file.
#define CACHE_PATH "/sdcard/XDOTA.PRT"
static unsigned cache_bytes;
static bool cache_disabled;
// Last SD pass, owned by the ops worker. Cleared after a successful report.
static struct {
    unsigned bytes, connect_ms, read_ms, write_ms;
} sd_pass;

bool ops_idle(void) {
    state_t current;
    return !control_updating() && xQueuePeek(states, &current, 0) &&
           current.phase == IDLE && !current.pending && !current.settings && current.healthy;
}

// True means this pass is done. False enters normal installation with either
// an open, complete file or the existing streaming fallback (no usable SD).
static bool stage_sd(FILE **source, const char *hash, int size) {
    if (!direct() || !sd_mounted() || cache_disabled)
        return false;
    int offset;
    FILE *f = ota_cache_open(CACHE_PATH, hash, size, &offset);
    if (!f) {
        cache_disabled = true;
        return false;
    }
    cache_bytes = offset;
    if (offset == size) {
        if (!ota_cache_read_from_start(f)) {
            *source = f;
            return false;
        }
        fclose(f);
        cache_disabled = true;
        return true;
    }
    static unsigned char block[4096];
    int remaining = 0;
    int64_t start = now_ms();
    esp_tls_t *link = open_direct(hash, offset, &remaining);
    int64_t connected = now_ms();
    sd_pass.connect_ms = (unsigned)(connected - start);
    // Reuse the connection longer, but still yield between reads for voice
    // and periodically close the file to checkpoint it and renew the offer.
    int64_t end = connected + 90000;
    unsigned read_ms = 0, write_ms = 0;
    bool io_error = false;
    if (link && remaining == size - offset) {
        while (remaining && now_ms() < end && ops_idle()) {
            int64_t before = now_ms();
            int n = esp_tls_conn_read(link, block, remaining > 4096 ? 4096 : remaining);
            int64_t after = now_ms();
            read_ms += (unsigned)(after - before);
            if (n <= 0)
                break;
            size_t written = fwrite(block, 1, n, f);
            write_ms += (unsigned)(now_ms() - after);
            if (written != (size_t)n) {
                io_error = true;
                break;
            }
            remaining -= n;
            cache_bytes += n;
        }
    }
    if (link)
        esp_tls_conn_destroy(link);
    int64_t closing = now_ms();
    int result = fclose(f);
    sd_pass.write_ms = write_ms + (unsigned)(now_ms() - closing);
    sd_pass.read_ms = read_ms;
    if (result || io_error) {
        cache_disabled = true;
        cache_bytes = 0;
        ops_log("download_failed");
    } else if (cache_bytes > (unsigned)offset) {
        sd_pass.bytes = cache_bytes - (unsigned)offset;
    } else if (ops_idle()) {
        // The SD staging pass has not erased or programmed any OTA sector.
        // Keep the partial file and try again on the next signed idle offer.
        // Only an actual install failure consumes the flash retry budget.
        ops_log("download_failed");
    }
    return true;
}

static const char *install(const char *v, int size, const char *hash, FILE *source) {
    const esp_partition_t *p = esp_ota_get_next_update_partition(NULL);
    if (!p || p->size < size)
        return "rejected";
    int len = source ? size : 0;
    bool use_direct = !source && direct();
    esp_tls_t *tls = use_direct ? open_direct(hash, 0, &len) : NULL;
    esp_http_client_handle_t c = (source || use_direct) ? NULL : request(hash, &len);
    if (!source && !c && !tls)
        return "download_failed";
    esp_ota_handle_t handle;
    const char *err = "download_failed";
    if (len != size)
        goto done;
    if (esp_ota_begin(p, OTA_WITH_SEQUENTIAL_WRITES, &handle) != ESP_OK) {
        err = "flash_failed";
        goto done;
    }
    uint8_t expected[32], actual[32];
    static uint8_t buf[4096];
    mbedtls_sha256_context sha;
    mbedtls_sha256_init(&sha);
    int64_t end = now_ms() + 180000;
    bool ok = unhex(hash, expected, sizeof expected) && !mbedtls_sha256_starts(&sha, 0);
    unsigned reconnects = 0;
    while (ok && len > 0 && now_ms() < end) {
        int want = len > sizeof buf ? sizeof buf : len;
        int n = source ? (int)fread(buf, 1, want, source) :
                tls ? esp_tls_conn_read(tls, buf, want) : esp_http_client_read(c, (char *)buf, want);
        if (n <= 0) {
            // Keep both the OTA handle and hash state. Lose neither on a short
            // disconnect. Only resume this exact signed image, in this boot.
            if (tls) {
                esp_tls_conn_destroy(tls);
                tls = NULL;
                while (reconnects < 2 && now_ms() + 12000 < end) {
                    reconnects++;
                    int remaining = 0;
                    tls = open_direct(hash, size - len, &remaining);
                    if (!tls)
                        continue;
                    if (remaining == len)
                        break;
                    esp_tls_conn_destroy(tls);
                    tls = NULL;
                    break;
                }
                if (tls)
                    continue;
            }
            ok = false;
            break;
        }
        ok = !mbedtls_sha256_update(&sha, buf, n) && esp_ota_write(handle, buf, n) == ESP_OK;
        if (!ok)
            err = "flash_failed";
        len -= n;
    }
    if (ok && len == 0) {
        ok = !mbedtls_sha256_finish(&sha, actual) && !memcmp(actual, expected, sizeof expected);
        if (!ok)
            err = "verify_failed";
    }
    mbedtls_sha256_free(&sha);
    if (!ok || len) {
        esp_ota_abort(handle);
        goto done;
    }
    esp_app_desc_t desc;
    err = "verify_failed";
    if (esp_ota_end(handle) != ESP_OK || esp_ota_get_partition_description(p, &desc) != ESP_OK ||
        strncmp(desc.project_name, "ai_speaker", sizeof desc.project_name) ||
        strncmp(desc.version, v, sizeof desc.version))
        goto done;
    err = "flash_failed";
    if (remember(hash, v) && esp_ota_set_boot_partition(p) == ESP_OK)
        err = NULL;
done:
    if (tls)
        esp_tls_conn_destroy(tls);
    else
        esp_http_client_cleanup(c);
    return err;
}

static const char *field(cJSON *o, const char *name) {
    return cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(o, name));
}

static void process(cJSON *obj, state_t s) {
    if (!cJSON_IsObject(obj) || !obj->child)
        return;
    if (control_pending()) {
        if (update_confirmable(s.pending, s.healthy, now_ms() / 1000, boot, field(obj, "confirm")))
            control_confirm();
        return;
    }
    if (cJSON_HasObjectItem(obj, "reboot")) {
        const char *id = field(obj, "reboot");
        cJSON *expiry = cJSON_GetObjectItemCaseSensitive(obj, "expires");
        cJSON *epoch = cJSON_GetObjectItemCaseSensitive(obj, "epoch");
        char msg[96];
        if (!id || strcmp(id, boot) || s.pending || s.settings || s.phase != IDLE ||
            !cJSON_IsNumber(epoch) || epoch->valuedouble != s.epoch ||
            !cJSON_IsNumber(expiry) || expiry->valuedouble != expiry->valueint ||
            !reboot_message(msg, sizeof msg, boot, s.epoch, expiry->valueint, time(NULL)) ||
            !verify(msg, field(obj, "sig")))
            return;
        post((speaker_event_t){.kind = REMOTE_REBOOT, .epoch = s.epoch,
                               .expires = expiry->valueint});
        return;
    }
    const char *target = field(obj, "select");
    if (target) {
        // Bind the signature to our own boot and current conversation generation.
        // Switching or starting a conversation advances epoch and invalidates retries.
        cJSON *expiry = cJSON_GetObjectItemCaseSensitive(obj, "expires");
        char msg[96];
        if (s.pending || !s.healthy || s.settings || s.phase != IDLE || !direct() ||
            !cJSON_IsNumber(expiry) || expiry->valuedouble != expiry->valueint ||
            !selection_message(msg, sizeof msg, boot, s.epoch, target, expiry->valueint, time(NULL)) ||
            !verify(msg, field(obj, "sig")))
            return;
        provider_t next = !strcmp(target, "agent") ? AGENT : LOCAL;
        if (s.provider == next || !cloud_configured(next) || !ops_selection_live(next) ||
            (next == AGENT && !agent_visit_probe()))
            return;
        post((speaker_event_t){.kind = REMOTE_SELECT, .value = next, .epoch = s.epoch,
                               .expires = expiry->valueint});
        return;
    }
    cJSON *stop = cJSON_GetObjectItemCaseSensitive(obj, "stop");
    if (direct() && cJSON_IsNumber(stop)) {
        static int last;
        const char *target = field(obj, "boot");
        time_t now = time(NULL);
        cJSON *epoch = cJSON_GetObjectItemCaseSensitive(obj, "epoch");
        if (cJSON_IsNumber(epoch) && epoch->valuedouble == s.epoch && s.epoch &&
            target && !strcmp(target, boot) && stop->valueint > last && stop->valueint <= now + 2 &&
            stop->valueint + 20LL > now && s.phase != IDLE &&
            post((speaker_event_t){.kind = STOP, .epoch = s.epoch}))
            last = stop->valueint;
        return;
    }
    const char *v = field(obj, "version"), *hash = field(obj, "sha");
    cJSON *size = cJSON_GetObjectItemCaseSensitive(obj, "size");
    cJSON *expires = cJSON_GetObjectItemCaseSensitive(obj, "expires");
    char msg[160];
    if (!cJSON_IsNumber(size) || !cJSON_IsNumber(expires) || size->valuedouble != size->valueint ||
        expires->valuedouble < 1 || expires->valuedouble > 4294967295.0 ||
        !update_manifest(msg, sizeof msg, v, esp_app_get_description()->version, size->valueint, hash,
                         attempt, (int64_t)expires->valuedouble, time(NULL)) ||
        !verify(msg, field(obj, "sig"))) {
        ops_log("rejected");
        return;
    }
    static update_budget_t budget;
    if (!update_allowed(&budget, hash, now_ms()) || s.settings)
        return;
    if (s.phase != IDLE || !s.healthy || !ops_healthy() || !ops_idle()) {
        ops_log("busy");
        return;
    }
    FILE *source = NULL;
    if (stage_sd(&source, hash, size->valueint))
        return;
    if (!ops_idle() || !control_lock_update()) {
        if (source)
            fclose(source);
        ops_log("busy");
        return;
    }
    ops_log("download");
    const char *error = install(v, size->valueint, hash, source);
    if (source) {
        fclose(source);
        if (!error || !strcmp(error, "verify_failed") || !strcmp(error, "download_failed")) {
            unlink(CACHE_PATH);
            cache_bytes = 0;
            if (error)
                cache_disabled = true;
        }
    }
    if (error) {
        update_failed(&budget, hash, now_ms());
        ops_log(error);
    }
    control_release_update(!error);
}

// Stable only for this pairing. Never send raw AP addresses or SSIDs.
static uint32_t node_id(unsigned *channel) {
    wifi_ap_record_t ap;
    if (esp_wifi_sta_get_ap_info(&ap) != ESP_OK)
        return 0;
    *channel = ap.primary;
    uint8_t msg[14] = "mesh-ap:", digest[32];
    memcpy(msg + 8, ap.bssid, 6);
    if (mbedtls_md_hmac(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256),
                        (const unsigned char *)auth + 7, 64, msg, sizeof msg, digest))
        return 0;
    uint32_t value;
    memcpy(&value, digest, sizeof value);
    return value;
}

static bool heartbeat(state_t s) {
    while (count < BATCH && xQueueReceive(logs, &batch[count], 0))
        count++;
    int pos =
        snprintf(report, sizeof report,
                 "{\"version\":\"%s\",\"slot\":\"%s\",\"boot\":\"%s\",\"pending\":%s,\"afe\":%s,"
                 "\"state\":\"%s\",\"provider\":\"%s\",\"attempt\":\"%s\",\"uptime\":%u,"
                 "\"heap\":%u,\"mic\":%d,\"ref\":%d,\"dropped\":%u,\"interrupts\":%u,"
                 "\"lost\":%u,\"reset\":%d,\"events\":[",
                 esp_app_get_description()->version, esp_ota_get_running_partition()->label, boot,
                 s.pending ? "true" : "false", s.healthy ? "true" : "false", phase_name(s.phase),
                 provider_name(s.provider), attempt, (unsigned)(now_ms() / 1000),
                 (unsigned)esp_get_free_heap_size(), (int)mic_peak, (int)ref_peak,
                 (unsigned)dropped_frames, (unsigned)interruptions, (unsigned)lost, esp_reset_reason());
    for (unsigned i = 0; i < count; i++) {
        if (pos < 0 || pos >= sizeof report)
            return false;
        pos += snprintf(report + pos, sizeof report - pos, "%s[%u,\"%s\"]", i ? "," : "",
                        (unsigned)batch[i].ms, batch[i].name);
    }
    if (pos < 0 || pos + 3 > sizeof report)
        return false;
    int n = 0;
    bool ok;
    if (direct()) {
        unsigned cpu[2];
        static cpu_sample_t previous_cpu;
        cpu_sample(&previous_cpu, cpu);
        int rssi = 0;
        if (esp_wifi_sta_get_rssi(&rssi) != ESP_OK || rssi > 0 || rssi < -127)
            rssi = 0;
        unsigned channel = 0;
        unsigned node = node_id(&channel);
        int extra = snprintf(report + pos, sizeof report - pos,
            "],\"diag\":{\"epoch\":%u,\"wake\":%u,\"echo_skipped\":%u,\"tts\":%u,"
            "\"gaps\":%u,\"dac_ms\":%u,\"dac_errors\":%u,\"touch_errors\":%u,"
            "\"asr\":%u,\"models\":%u,\"tools\":%u,\"spoken\":%u,"
            "\"vad\":%u,\"candidates\":%u,\"speech\":%u,\"joined_ms\":%u,\"start_ms\":%u,"
            "\"final_ms\":%u,\"text_ms\":%u,\"pcm_ms\":%u,\"farewell_ms\":%u,\"exits\":%u,"
            "\"cpu0\":%u,\"cpu1\":%u,\"ui_ms\":%u,\"flush_ms\":%u,\"polls\":%u,"
            "\"press\":%u,\"rssi_loss\":%u,\"backlog\":%u,\"internal\":%u,\"sd\":%u,\"cached\":%u,"
            "\"node\":%u,\"channel\":%u,\"scans\":%u,\"moves\":%u,"
            "\"ota_bytes\":%u,\"ota_connect_ms\":%u,\"ota_read_ms\":%u,\"ota_write_ms\":%u}}",
            (unsigned)s.epoch, (unsigned)wake_hits, (unsigned)echo_skipped, (unsigned)tts_sessions,
            (unsigned)tts_gaps, (unsigned)dac_interval_ms, (unsigned)dac_errors, (unsigned)touch_errors,
            (unsigned)local_asr, (unsigned)local_models, (unsigned)local_tools, (unsigned)local_spoken,
            (unsigned)wake_vad, (unsigned)wake_candidates, (unsigned)voice_trace.speech,
            (unsigned)voice_trace.joined, (unsigned)voice_trace.start, (unsigned)voice_trace.final,
            (unsigned)voice_trace.text, (unsigned)voice_trace.pcm, (unsigned)voice_trace.farewell,
            (unsigned)voice_trace.exits, cpu[0], cpu[1], (unsigned)atomic_exchange(&ui_max_ms, 0),
            (unsigned)full_flush_ms, (unsigned)touch_polls, (unsigned)touch_reports,
            (unsigned)-rssi, (unsigned)backlog_max,
            (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT),
            (unsigned)sd_mounted(), cache_bytes, node, channel, mesh_scans(), mesh_moves(),
            sd_pass.bytes, sd_pass.connect_ms, sd_pass.read_ms, sd_pass.write_ms);
        if (extra < 0 || extra >= sizeof report - pos)
            return false;
        if (visit.port == LINK_PORT) {
            // Standby is off during trials. Verify the voice upgrade without
            // creating a conversation or sending any microphone audio.
            static bool probe;
            static unsigned tries;
            if (s.pending && !probe && tries < 3 && now_ms() >= 12000 && s.healthy &&
                s.phase == IDLE && s.provider == AGENT && device_tools_online()) {
                tries++;
                probe = agent_visit_probe();
            }
            pos += extra - 2;
            int more = snprintf(report + pos, sizeof report - pos,
                ",\"guard\":%u,\"tool_online\":%u,\"voice_probe\":%u,\"rx_overruns\":%u"
                ",\"clip_frames\":%u,\"guard_late_ms\":%u,\"guard_quiet_ms\":%u,\"wake_audio_ms\":%u"
                ",\"wake_compute_ms\":%u,\"keyword_breaks\":%u,\"queued_frames\":%u,\"sent_frames\":%u"
                ",\"read_errors\":%u,\"send_errors\":%u,\"send_max_ms\":%u,\"guarded_samples\":%u"
                ",\"idle_peak\":%u,\"idle_floor\":%u,\"weak_windows\":%u"
                ",\"wake_phrase\":%u,\"wake_score\":%u"
                ",\"mn_limited\":%u,\"mn_rejected\":%u,\"mn_gate\":%u,\"mn_at_ms\":%u}}",
                (unsigned)keyword_guard, (unsigned)device_tools_online(), (unsigned)probe,
                (unsigned)bsp_rx_overruns(), (unsigned)clip_frames, (unsigned)guard_late_ms,
                (unsigned)guard_quiet_ms, (unsigned)wake_audio_ms, (unsigned)wake_compute_ms,
                (unsigned)keyword_breaks, (unsigned)queued_frames, (unsigned)sent_frames,
                (unsigned)read_errors, (unsigned)send_errors, (unsigned)send_max_ms,
                (unsigned)guarded_samples, (unsigned)atomic_exchange(&idle_peak, 0),
                (unsigned)idle_floor, (unsigned)weak_windows, (unsigned)wake_phrase, (unsigned)wake_score,
                (unsigned)mn_limited, (unsigned)mn_rejected, (unsigned)mn_gate, (unsigned)mn_at_ms);
            if (more < 0 || more >= sizeof report - pos)
                return false;
        }
        esp_tls_t *tls = open_direct(NULL, 0, &n);
        if (!tls)
            return false;
        ok = n < sizeof response && transfer(tls, response, n, false);
        esp_tls_conn_destroy(tls);
    } else {
        int extra = snprintf(report + pos, sizeof report - pos, "],\"epoch\":%u}", (unsigned)s.epoch);
        if (extra < 0 || extra >= sizeof report - pos)
            return false;
        esp_http_client_handle_t c = request(NULL, &n);
        if (!c)
            return false;
        ok = n < sizeof response && esp_http_client_read_response(c, response, n) == n;
        esp_http_client_cleanup(c);
    }
    if (!ok)
        return false;
    response[n] = 0;
    cJSON *obj = cJSON_ParseWithOpts(response, NULL, true);
    if (!obj)
        return false;
    count = 0;
    memset(&sd_pass, 0, sizeof sd_pass);
    process(obj, s);
    cJSON_Delete(obj);
    return true;
}

// A soft reset can retain the clock while the station still waits for DHCP.
// Skip offline polls without consuming the 15 s network failure backoff.
static atomic_bool network_ready;
void ops_network(bool online) { network_ready = online; }

static void task(void *arg) {
    state_t s;
    int64_t next = 0, earliest = 0;
    while (true) {
        vTaskDelay(pdMS_TO_TICKS(1000));
        mesh_poll();
        if (!network_ready || time(NULL) < 1704067200 || now_ms() < earliest ||
            (now_ms() < next && !uxQueueMessagesWaiting(logs)) || control_updating() ||
            !xQueuePeek(states, &s, 0) || (s.provider == LOCAL && s.phase != IDLE && !direct()))
            continue;
        bool ok = heartbeat(s);
        // Only a successfully closed, advancing SD pass skips the ordinary
        // idle delay. A failed heartbeat must not spin on previous progress.
        bool resume = ok && sd_pass.bytes && ops_idle();
        earliest = now_ms() + (resume ? 1000 : s.pending ? 5000 : ok ? 8000 : 15000);
        next = (resume || s.pending || !ok || (direct() && s.phase != IDLE))
                   ? earliest : now_ms() + 30000;
    }
}

void ops_init(void) {
    nvs_handle_t h;
    if (nvs_open("network", NVS_READONLY, &h) != ESP_OK)
        return;
    size_t hn = sizeof host, an = 65, pn = sizeof pub;
    bool paired = nvs_get_str(h, "opshost", host, &hn) == ESP_OK && host[0] &&
                  nvs_get_str(h, "opskey", auth + 7, &an) == ESP_OK && an == 65 &&
                  nvs_get_str(h, "opspub", pub, &pn) == ESP_OK && pn == 183;
    nvs_close(h);
    if (!paired)
        return;
    snprintf(boot, sizeof boot, "%08x%08x", (unsigned)esp_random(), (unsigned)esp_random());
    logs = xQueueCreate(48, sizeof(event_t));
    states = xQueueCreate(1, sizeof(state_t));
    if (!logs || !states)
        return;
    ops_log("boot");

    if (nvs_open("ops", NVS_READONLY, &h) == ESP_OK) {
        size_t n = sizeof attempt;
        load_visit(h, false);
        load_visit(h, true);
        char v[32] = {0};
        size_t vn = sizeof v;
        if (nvs_get_str(h, "sha", attempt, &n) == ESP_OK &&
            nvs_get_str(h, "version", v, &vn) == ESP_OK) {
            if (update_newer(v, esp_app_get_description()->version))
                ops_log("rollback");
            else if (control_pending() && !strcmp(v, esp_app_get_description()->version))
                ops_log("installed");
        }
        nvs_close(h);
    }
    load_link();
    if (control_pending())
        ops_log("trial");
    if (xTaskCreate(task, "ops", 12288, NULL, 2, NULL) != pdPASS)
        ESP_LOGE("ops", "Insufficient memory for management task");
}
