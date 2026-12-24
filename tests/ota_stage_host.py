"""Run the BOX SD staging code and real cache against repeated transport failures."""
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
src = (root / "main/ops.c").read_text()
stage = src[src.index("static bool stage_sd("):src.index("static const char *install(")]
stubs = r'''
#include "ota_cache.h"
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#define CACHE_PATH "XDOTA.PRT"
static bool cache_disabled, idle=true;
static unsigned cache_bytes, errors;
static int offset_expected, available;
typedef int esp_tls_t;
static int tls;
static bool direct(void) { return true; }
static bool sd_mounted(void) { return true; }
static bool ops_idle(void) { return idle; }
static int64_t now_ms(void) { return 0; }
static void ops_log(const char *name) {
    assert(!strcmp(name, "download_failed"));
    ++errors;
}
static esp_tls_t *open_direct(const char *hash, int start, int *len) {
    assert(start == offset_expected);
    *len = 9-start;
    return available < 0 ? NULL : &tls;
}
static int esp_tls_conn_read(esp_tls_t *s, unsigned char *buf, int len) {
    if (!available) return -1;
    int n = available < len ? available : len;
    memcpy(buf, "abcdefghi"+offset_expected, n);
    offset_expected += n;
    available -= n;
    return n;
}
static void esp_tls_conn_destroy(esp_tls_t *s) { assert(s == &tls); }
'''
main = r'''
int main(void) {
    FILE *input = NULL;
    char hash[65], bytes[9];
    memset(hash, 'a', 64);
    hash[64] = 0;
    available = 3;
    assert(stage_sd(&input, hash, 9) && cache_bytes == 3);
    for (int i=0; i<50; i++) {
        available = i%2 ? 0 : -1;
        assert(stage_sd(&input, hash, 9));
        assert(cache_bytes == 3 && !input && !cache_disabled);
    }
    idle = false;
    available = 6;
    assert(stage_sd(&input, hash, 9) && cache_bytes == 3 && errors == 50);
    idle = true;
    assert(stage_sd(&input, hash, 9) && cache_bytes == 9);
    assert(!stage_sd(&input, hash, 9) && input);
    assert(fread(bytes, 1, 9, input) == 9 && !memcmp(bytes, "abcdefghi", 9));
    assert(!fclose(input));
    puts("SD staging resumed after 50 stalls and a voice interruption");
}
'''
with tempfile.TemporaryDirectory() as d:
    binary = Path(d) / "stage"
    subprocess.run(["cc", "-std=gnu11", "-Wall", "-Werror", "-I", str(root/"main"),
                    str(root/"main/ota_cache.c"), "-x", "c", "-", "-o", binary],
                   input=stubs+stage+main, text=True, check=True)
    subprocess.run([binary], check=True, cwd=d)
