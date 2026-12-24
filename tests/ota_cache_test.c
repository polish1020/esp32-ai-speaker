// cc -Imain tests/ota_cache_test.c main/ota_cache.c -o build/ota_cache_test
#include "ota_cache.h"
#include <assert.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

int main(void) {
    char dir[] = "ota-test-XXXXXX", path[80];
    assert(mkdtemp(dir));
    snprintf(path, sizeof path, "%s/XDOTA.PRT", dir);
    char hash[65];
    memset(hash, 'a', 64);
    hash[64] = 0;
    int pos;
    FILE *f = fopen(path, "wb");
    assert(f && fwrite("unrelated", 1, 9, f) == 9 && !fclose(f));
    assert(!ota_cache_open(path, hash, 9999, &pos));
    char bytes[10] = {0};
    f = fopen(path, "rb");
    assert(f && fread(bytes, 1, 9, f) == 9 && !strcmp(bytes, "unrelated"));
    assert(!fclose(f) && !unlink(path));
    for (int i = 0; i < 3; i++) {
        f = ota_cache_open(path, hash, 9, &pos);
        assert(f && pos == i * 3 && fwrite("abc", 1, 3, f) == 3 && !fclose(f));
    }
    f = ota_cache_open(path, hash, 9, &pos);
    assert(f && pos == 9 && !ota_cache_read_from_start(f));
    assert(fread(bytes, 1, 9, f) == 9 && !strcmp(bytes, "abcabcabc") && !fclose(f));
    hash[0] = 'b';
    f = ota_cache_open(path, hash, 9, &pos);
    assert(f && !pos && !fclose(f));
    assert(!ota_cache_open(path, "bad", 9, &pos));
    assert(!unlink(path) && !rmdir(dir));
    puts("OTA cache: unrelated file preserved, resumed, changed digest reset");
}
