"""Exercise the production Mesh decision, ESP scan cancellation and reconnect branches."""
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
src = (root / "main/control.c").read_text()
# Provisioning stores the SSID and restarts. Every station start applies
# this same configuration before esp_wifi_start triggers the first connect.
begin = src.index("wifi_config_t cfg =")
end = src.index("nvs_close(h);", begin)
assert src.index("esp_wifi_set_config(") < src.index("esp_wifi_start()")
startup = src[begin:end]
poll = src[src.index("static bool scan_allowed("):src.index("// USB-only provisioning.")]
stubs = r'''
#include "mesh.h"
#include <assert.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>
enum { ESP_OK, WIFI_SCAN_TYPE_ACTIVE };
enum { WIFI_IF_STA, WIFI_ALL_CHANNEL_SCAN, WIFI_AUTH_WPA2_PSK };
enum { WIFI_CONNECT_AP_BY_SIGNAL = 0 };
typedef struct {
    struct {
        unsigned char ssid[32], password[64];
        int scan_method, sort_method, bssid_set, channel;
        struct {int authmode;} threshold;
    } sta;
} wifi_config_t;
static wifi_config_t applied;
static bool configured;
static int nvs_get_str(int h, const char *name, char *out, size_t *size) {
    if (!h) return -1;
    const char *value = !strcmp(name,"ssid") ? "home" : "test-password";
    assert(*size >= strlen(value)+1);
    *size = strlen(value)+1;
    memcpy(out, value, *size);
    return ESP_OK;
}
static int esp_wifi_set_config(int iface, wifi_config_t *cfg) {
    assert(iface == WIFI_IF_STA);
    applied = *cfg;
    return ESP_OK;
}
#define ESP_ERROR_CHECK(call) assert((call) == ESP_OK)
static void start_station(int h) {
''' + startup + r'''
}
typedef struct { unsigned char ssid[33], bssid[6]; int authmode, rssi; } wifi_ap_record_t;
typedef struct {
    unsigned char *ssid;
    int scan_type;
    struct {struct {int min, max;} active;} scan_time;
} wifi_scan_config_t;
static atomic_bool scan_done, planned_reconnect;
static atomic_uint wifi_generation, scan_count, move_count;
static mesh_policy_t mesh;
static bool pending, voice_busy, updating, reboot_at, settings;
static int64_t clock_ms;
static int strength, scans, stops, clears, disconnects;
static wifi_ap_record_t ap, alternative;
enum { NORMAL, WAKE, UPDATING, LOST, TIMEOUT, ERROR, RECOVERED, LINK_FAIL };
static int mode;
static bool ops_idle(void) {return !settings;}
static int64_t now_ms(void) {return clock_ms;}
static int esp_wifi_sta_get_rssi(int *r) {*r=strength;return ESP_OK;}
static int esp_wifi_sta_get_ap_info(wifi_ap_record_t *r) {*r=ap;return ESP_OK;}
static int esp_wifi_scan_start(wifi_scan_config_t *cfg, bool block) {
    assert(!block && !strcmp((char *)cfg->ssid,"home")); scans++;
    return mode==ERROR;
}
static int esp_wifi_scan_get_ap_num(uint16_t *n) {*n=1;return ESP_OK;}
static int esp_wifi_scan_get_ap_record(wifi_ap_record_t *r) {*r=alternative;return ESP_OK;}
static void esp_wifi_scan_stop(void) {stops++;}
static void esp_wifi_clear_ap_list(void) {clears++;}
static int esp_wifi_disconnect(void) {
    assert(!voice_busy && !updating && !settings && !pending && planned_reconnect);
    disconnects++;
    return mode==LINK_FAIL;
}
#define pdMS_TO_TICKS(n) (n)
static void vTaskDelay(int ms) {
    clock_ms+=ms;
    if (mode==WAKE) voice_busy=true;
    else if (mode==UPDATING) updating=true;
    else if (mode==LOST) wifi_generation++;
    else if (mode!=TIMEOUT) scan_done=true;
    if (mode==RECOVERED) strength=-45;
}
static void reset(int scenario) {
    mode=scenario;
    mesh=(mesh_policy_t){0};
    strength=-80; clock_ms=scans=stops=clears=disconnects=0;
    scan_done=planned_reconnect=pending=voice_busy=updating=reboot_at=settings=false;
    wifi_generation=scan_count=move_count=0;
    ap=(wifi_ap_record_t){"home",{1},3,-80};
    alternative=(wifi_ap_record_t){"home",{2},3,-38};
}
'''
main = r'''
static void samples(int n) {while(n--){mesh_poll();clock_ms+=5000;}}
int main(void) {
    start_station(0); assert(!configured);
    start_station(1); assert(configured && !scans);
    assert(!strcmp((char *)applied.sta.ssid,"home"));
    assert(applied.sta.scan_method == WIFI_ALL_CHANNEL_SCAN);
    assert(applied.sta.sort_method == WIFI_CONNECT_AP_BY_SIGNAL);
    assert(!applied.sta.bssid_set && !applied.sta.channel);
    assert(applied.sta.threshold.authmode == WIFI_AUTH_WPA2_PSK);
    puts("Boot: rank all channels by signal without pinning channel or BSSID");
    reset(NORMAL); samples(4); assert(!scans);
    strength=-48; samples(1); strength=-80; samples(4); assert(!scans);
    samples(1); assert(scans==1 && clears==1 && disconnects==1 && mesh_moves()==1);
    planned_reconnect=false; samples(59); assert(scans==1);
    for(int i=0;i<5;i++) {
        reset(NORMAL);
        if (i==0) settings=true;
        if (i==1) pending=true;
        if (i==2) voice_busy=true;
        if (i==3) updating=true;
        if (i==4) reboot_at=true;
        samples(10); assert(!scans && !disconnects);
    }
    for(int i=0;i<5;i++) {
        reset(NORMAL);
        if(i==0) alternative.rssi=-69;
        if(i==1) alternative.authmode=0;
        if(i==2) alternative.ssid[0]='x';
        if(i==3) alternative.bssid[0]=1;
        if(i==4) alternative.rssi=0;
        samples(20);
        assert(scans==1 && clears==1 && !disconnects);
    }
    for(int i=WAKE;i<=LINK_FAIL;i++) {
        reset(i); samples(5);
        assert(scans==1 && !move_count && !planned_reconnect);
        assert(clears==(i!=ERROR) && disconnects==(i==LINK_FAIL));
        if(i<=TIMEOUT) assert(stops==1);
    }
    assert(mesh_improvement(-75,-63));
    assert(!mesh_improvement(-75,-64));
    assert(!mesh_improvement(-81,-68));
    assert(!mesh_improvement(-74,-35));
    reset(NORMAL); samples(4); clock_ms+=60000; samples(1); assert(!scans);
    puts("Mesh: signal gating, candidate identity, cooldown, preemption and failures passed");
}
'''
with tempfile.TemporaryDirectory() as d:
    binary = Path(d) / "mesh"
    subprocess.run(["cc", "-std=c11", "-Wall", "-Werror", "-I", str(root/"main"),
                    "-x", "c", "-", "-o", binary], input=stubs+poll+main, text=True, check=True)
    subprocess.run([binary], check=True, cwd=d)
