// One-shot BOX migration. No voice, UI, USB provisioning, or remote commands.
#include "cJSON.h"
#include "driver/sdmmc_host.h"
#include "esp_netif_sntp.h"
#include "esp_ota_ops.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "esp_tls.h"
#include "esp_vfs_fat.h"
#include "esp_wifi.h"
#include "lwip/inet.h"
#include "lwip/sockets.h"
#include "mbedtls/md.h"
#include "mbedtls/pk.h"
#include "mbedtls/sha256.h"
#include "nvs_flash.h"
#include "ota_cache.h"
#include "sdmmc_cmd.h"
#include "update_policy.h"
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>
#include <time.h>

#define OLD "9e29ba2109896ec90c4ced99bc24970d277cfdabf4321f563a7a362bb7725663"
#define NEW "f2475921e0b66718515d4a05720b4d9dad4bd1092b11adaf724877af034e9a39"
#define PREVIOUS "/sdcard/XD22.BAK"
#define STAGED "/sdcard/XD25.PRT"
enum { OLD_SIZE = 3982976, NEW_SIZE = 4000432 };
static char pub[183], auth[72], attempt[65], report[320], response[768];
static uint8_t buf[4096];
static atomic_bool connected;
static int64_t seconds(void) { return esp_timer_get_time() / 1000000; }
static void pause_ms(unsigned ms) { vTaskDelay(pdMS_TO_TICKS(ms)); }
static const esp_partition_t *other;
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
    if (len < 8 || len > sizeof signature || !unhex(pub, der, sizeof der) || !unhex(sig, signature, len))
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
#define VISIT_PORT 38443
typedef struct {
    char ip[16], cert[896];
    uint32_t until;
} visit_t;
static visit_t visit;

static bool parse_visit(cJSON *root, visit_t *v) {
    const char *ip = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "visit"));
    const char *pem = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "cert"));
    const char *sig = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "sig"));
    cJSON *until = cJSON_GetObjectItemCaseSensitive(root, "until");
    struct in_addr addr;
    if (!ip || strlen(ip) >= sizeof v->ip || inet_pton(AF_INET, ip, &addr) != 1 || !pem ||
        strlen(pem) >= sizeof v->cert || !cJSON_IsNumber(until) || until->valuedouble <= 0 ||
        until->valuedouble != until->valueint || !pub[0])
        return false;
    char msg[1024];
    snprintf(msg, sizeof msg, "%s %s %d %d\n%s", "box-visit-v1", ip, VISIT_PORT, until->valueint, pem);
    if (!verify(msg, sig))
        return false;
    strcpy(v->ip, ip);
    strcpy(v->cert, pem);
    v->until = until->valueint;
    return true;
}

static void load_visit(nvs_handle_t h) {
    const char *key = "visit";
    size_t len = 0;
    if (nvs_get_str(h, key, NULL, &len) != ESP_OK || !len || len > 2304)
        return;
    char *data = malloc(len);
    if (data && nvs_get_str(h, key, data, &len) == ESP_OK) {
        cJSON *root = cJSON_ParseWithOpts(data, NULL, true);
        if (!parse_visit(root, &visit))
            visit.until = 0;
        cJSON_Delete(root);
    }
    free(data);
}

static bool direct(void) {
    time_t now = time(NULL);
    return visit.until && now >= 1704067200 && now < visit.until;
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
                         .cacert_bytes = strlen(visit.cert) + 1,
                         .timeout_ms = digest ? 20000 : 15000};
    esp_tls_t *tls = esp_tls_init();
    if (!tls)
        return NULL;
    uint8_t nonce[32], header[37];
    const char *body = digest ? digest : report;
    // A resumed request appends its byte position to the 64-byte digest.
    // Keep ordinary image and telemetry requests wire-compatible.
    uint32_t start = htonl(offset);
    uint32_t size = htonl(strlen(body) + (offset ? sizeof start : 0));
    header[32] = digest ? 'I' : 'B';
    memcpy(header + 33, &size, sizeof size);
    if (esp_tls_conn_new_sync(visit.ip, strlen(visit.ip), VISIT_PORT, &cfg, tls) != 1 ||
        !transfer(tls, nonce, sizeof nonce, false) ||
        mbedtls_md_hmac(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), (const unsigned char *)auth + 7, 64,
                        nonce, sizeof nonce, header) ||
        !transfer(tls, header, sizeof header, true) || !transfer(tls, (void *)body, strlen(body), true) ||
        (offset && !transfer(tls, &start, sizeof start, true)) ||
        !transfer(tls, &size, sizeof size, false) || !ntohl(size) || ntohl(size) > 5 * 1024 * 1024) {
        esp_tls_conn_destroy(tls);
        return NULL;
    }
    *len = ntohl(size);
    return tls;
}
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
static esp_err_t sd_error;
static bool mount_sd_at(int khz) {
    sdmmc_host_t host = SDMMC_HOST_DEFAULT();
    sdmmc_slot_config_t slot = SDMMC_SLOT_CONFIG_DEFAULT();
    host.max_freq_khz = khz;
    slot.width = 1;
    slot.d1 = slot.d2 = slot.d3 = GPIO_NUM_NC;
    slot.clk = 14;
    slot.cmd = 17;
    slot.d0 = 16;
    slot.flags |= SDMMC_SLOT_FLAG_INTERNAL_PULLUP;
    esp_vfs_fat_sdmmc_mount_config_t config = {.max_files = 4, .format_if_mount_failed = false};
    sdmmc_card_t *card = NULL;
    esp_err_t err = esp_vfs_fat_sdmmc_mount("/sdcard", &host, &slot, &config, &card);
    sd_error = err;
    return err == ESP_OK;
}

static bool mount_sd(void) {
    // A software reset does not necessarily reset the card.
    pause_ms(400);
    if (mount_sd_at(10000))
        return true;
    pause_ms(900);
    return mount_sd_at(5000);
}

static void event(void *arg, esp_event_base_t base, int32_t id, void *data) {
    if (base == IP_EVENT) {
        connected = true;
        esp_netif_sntp_start();
    } else if (id == WIFI_EVENT_STA_START || id == WIFI_EVENT_STA_DISCONNECTED) {
        connected = false;
        esp_wifi_connect();
    }
}

static bool network(void) {
    nvs_handle_t h;
    wifi_config_t cfg = {0};
    char ssid[33];
    size_t s = sizeof ssid, p = sizeof cfg.sta.password, a = 65, k = sizeof pub;
    if (nvs_open("network", NVS_READONLY, &h) != ESP_OK)
        return false;
    bool ok = nvs_get_str(h, "ssid", ssid, &s) == ESP_OK && s > 1 &&
              nvs_get_str(h, "pw", (char *)cfg.sta.password, &p) == ESP_OK &&
              nvs_get_str(h, "opskey", auth + 7, &a) == ESP_OK && a == 65 &&
              nvs_get_str(h, "opspub", pub, &k) == ESP_OK && k == 183;
    nvs_close(h);
    if (!ok || nvs_open("ops", NVS_READONLY, &h) != ESP_OK)
        return false;
    load_visit(h);
    size_t n = sizeof attempt;
    ok = visit.until && nvs_get_str(h, "sha", attempt, &n) == ESP_OK && n == 65;
    nvs_close(h);
    if (!ok)
        return false;
    memcpy(cfg.sta.ssid, ssid, s - 1);
    cfg.sta.threshold.authmode = WIFI_AUTH_WPA2_PSK;
    wifi_init_config_t wifi = WIFI_INIT_CONFIG_DEFAULT();
    esp_sntp_config_t ntp = ESP_NETIF_SNTP_DEFAULT_CONFIG("ntp.aliyun.com");
    ntp.start = false;
    if (esp_netif_init() || esp_event_loop_create_default() || !esp_netif_create_default_wifi_sta() ||
        esp_wifi_init(&wifi) || esp_wifi_set_storage(WIFI_STORAGE_RAM) ||
        esp_wifi_set_mode(WIFI_MODE_STA) || esp_wifi_set_config(WIFI_IF_STA, &cfg) ||
        esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, event, NULL) ||
        esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, event, NULL) ||
        esp_netif_sntp_init(&ntp) || esp_wifi_start())
        return false;
    esp_wifi_set_ps(WIFI_PS_NONE);
    while (seconds() < 120 && (!connected || !direct()))
        pause_ms(250);
    return connected && direct();
}

// An authenticated B request identifies the running bridge. It never pretends
// to be a healthy speaker. The target must be both pinned and freshly signed.
static bool authorized(int offset) {
    if (!connected || !direct())
        return false;
    snprintf(report, sizeof report, "BOX-V2-OPS-1 rescue %s %d", attempt, offset);
    int n = 0;
    esp_tls_t *tls = open_direct(NULL, 0, &n);
    if (!tls)
        return false;
    bool ok = n > 0 && n < sizeof response && transfer(tls, response, n, false);
    esp_tls_conn_destroy(tls);
    if (!ok)
        return false;
    if (offset < 0)
        return true;
    response[n] = 0;
    cJSON *obj = cJSON_ParseWithOpts(response, NULL, true);
    cJSON *exp = cJSON_GetObjectItemCaseSensitive(obj, "expires");
    const char *sig = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(obj, "sig"));
    char msg[160];
    ok = cJSON_IsNumber(exp) && exp->valuedouble == exp->valueint && direct() &&
         update_manifest(msg, sizeof msg, "0.4.25", "0.4.24", NEW_SIZE, NEW, attempt, exp->valueint,
                         time(NULL)) &&
         verify(msg, sig);
    cJSON_Delete(obj);
    return ok;
}

// No broker or IP settings are compiled into the image.
static void note(int code) {
    // Negative values are diagnostic-only, never authorization to install.
    for (int i = 0; i < 3 && direct(); i++) {
        if (authorized(-code))
            return;
        pause_ms(800);
    }
}

static bool fetch(void) {
    int pos = 0, stalls = 0;
    while (seconds() < 1800 && stalls < 10 && direct()) {
        int offset;
        FILE *f = ota_cache_open(STAGED, NEW, NEW_SIZE, &offset);
        if (!f) {
            note(4);
            return false;
        }
        if (offset == NEW_SIZE)
            return fclose(f) == 0;
        if (!authorized(offset)) {
            fclose(f);
            stalls++;
            pause_ms(3000);
            continue;
        }
        int left = 0;
        esp_tls_t *tls = open_direct(NEW, offset, &left);
        bool ok = true;
        pos = offset;
        if (tls && left == NEW_SIZE - offset) {
            int64_t until = seconds() + 120;
            while (left > 0 && seconds() < until && seconds() < 1800 && direct()) {
                int n = esp_tls_conn_read(tls, buf, left > sizeof buf ? sizeof buf : left);
                if (n <= 0)
                    break;
                if (fwrite(buf, 1, n, f) != n) {
                    ok = false;
                    break;
                }
                left -= n;
                pos += n;
            }
        }
        if (tls)
            esp_tls_conn_destroy(tls);
        if (fclose(f) || !ok)
            return false;
        stalls = pos > offset ? 0 : stalls + 1;
        if (stalls)
            pause_ms(3000);
    }
    return false;
}

// All SD contents are untrusted. Check the exact source and target twice:
// before changing OTA state, then again as each image is written to flash.
static bool image_io(FILE *file, int size, const char *hash, esp_ota_handle_t *out) {
    mbedtls_sha256_context ctx;
    mbedtls_sha256_init(&ctx);
    uint8_t expected[32], actual[32];
    bool ok = unhex(hash, expected, sizeof expected) && !mbedtls_sha256_starts(&ctx, 0);
    for (int pos = 0; ok && pos < size;) {
        int len = size - pos;
        if (len > sizeof buf)
            len = sizeof buf;
        ok =
            (file ? fread(buf, 1, len, file) == len : esp_partition_read(other, pos, buf, len) == ESP_OK) &&
            !mbedtls_sha256_update(&ctx, buf, len) && (!out || esp_ota_write(*out, buf, len) == ESP_OK);
        pos += len;
        if (!(pos % 65536))
            pause_ms(10);
    }
    ok = ok && !mbedtls_sha256_finish(&ctx, actual) && !memcmp(expected, actual, sizeof actual);
    mbedtls_sha256_free(&ctx);
    return ok;
}

static FILE *checked(const char *path, int size, const char *hash) {
    FILE *f = fopen(path, "rb");
    if (!f)
        return NULL;
    if (ota_cache_read_from_start(f) || !image_io(f, size, hash, NULL) || fgetc(f) != EOF || ferror(f) ||
        ota_cache_read_from_start(f)) {
        fclose(f);
        return NULL;
    }
    return f;
}

static bool backup(void) {
    int pos;
    FILE *f = ota_cache_open(PREVIOUS, OLD, OLD_SIZE, &pos);
    if (!f)
        return false;
    bool ok = true;
    while (pos < OLD_SIZE) {
        int n = OLD_SIZE - pos;
        if (n > sizeof buf)
            n = sizeof buf;
        if (esp_partition_read(other, pos, buf, n) || fwrite(buf, 1, n, f) != n) {
            ok = false;
            break;
        }
        pos += n;
        if (!(pos % 65536))
            pause_ms(10);
    }
    if (fclose(f) || !ok)
        return false;
    f = checked(PREVIOUS, OLD_SIZE, OLD);
    return f && !fclose(f);
}

static bool replace(FILE *f, int size, const char *hash, const char *v) {
    esp_ota_handle_t handle;
    if (esp_ota_begin(other, OTA_WITH_SEQUENTIAL_WRITES, &handle) != ESP_OK)
        return false;
    if (!image_io(f, size, hash, &handle)) {
        esp_ota_abort(handle);
        return false;
    }
    esp_app_desc_t desc;
    if (esp_ota_end(handle) || esp_ota_get_partition_description(other, &desc) ||
        strncmp(desc.project_name, "ai_speaker", sizeof desc.project_name) ||
        strncmp(desc.version, v, sizeof desc.version) || !image_io(NULL, size, hash, NULL))
        return false;
    return remember(hash, v) && esp_ota_set_boot_partition(other) == ESP_OK;
}

// Before committing this bridge the bootloader still knows a good ota_0.
// Withdrawing, no card, no Wi-Fi or any reset in that phase returns to it.
static void trial(void) {
    if (!network())
        return;
    note(1);
    if (!esp_ota_check_rollback_is_possible()) {
        note(2);
        return;
    }
    if (!image_io(NULL, OLD_SIZE, OLD, NULL)) {
        note(3);
        return;
    }
    if (!mount_sd()) {
        note(1000 + (sd_error & 0xffff));
        return;
    }
    note(5);
    if (!fetch()) {
        note(6);
        return;
    }
    if (!backup()) {
        note(7);
        return;
    }
    FILE *f = checked(STAGED, NEW_SIZE, NEW);
    if (!f) {
        note(8);
        return;
    }
    // Recheck the signed release after both sync/close and reread. Never
    // mark this app valid just because the Wi-Fi association succeeded.
    if (seconds() < 1860 && authorized(NEW_SIZE) && esp_ota_mark_app_valid_cancel_rollback() == ESP_OK) {
        replace(f, NEW_SIZE, NEW, "0.4.25");
    }
    fclose(f);
}

// After a power cut during flash or a failed 0.4.25 trial, the loader will
// re-enter the valid bridge. Restore the pinned original, never retry 0.4.25.
static void restore(void) {
    if (image_io(NULL, OLD_SIZE, OLD, NULL)) {
        if (esp_ota_check_rollback_is_possible())
            esp_ota_mark_app_invalid_rollback_and_reboot();
        if (remember(OLD, "0.4.22"))
            esp_ota_set_boot_partition(other);
        return;
    }
    if (!mount_sd())
        return;
    FILE *f = checked(PREVIOUS, OLD_SIZE, OLD);
    if (!f)
        return;
    replace(f, OLD_SIZE, OLD, "0.4.22");
    fclose(f);
}

void app_main(void) {
    const esp_partition_t *self = esp_ota_get_running_partition();
    esp_ota_img_states_t state;
    other = esp_ota_get_next_update_partition(NULL);
    if (self && other && self->subtype == ESP_PARTITION_SUBTYPE_APP_OTA_1 &&
        other->subtype == ESP_PARTITION_SUBTYPE_APP_OTA_0 && self->size == 5242880 &&
        other->size == 5242880 && esp_ota_get_state_partition(self, &state) == ESP_OK &&
        nvs_flash_init() == ESP_OK) {
        if (state == ESP_OTA_IMG_PENDING_VERIFY)
            trial();
        else if (state == ESP_OTA_IMG_VALID)
            restore();
    }
    // On an error in the valid recovery path allow time to reinsert the card.
    if (esp_ota_get_boot_partition() == self)
        pause_ms(10000);
    esp_restart();
}
