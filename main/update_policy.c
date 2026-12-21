#include "update_policy.h"
#include <stdio.h>
#include <string.h>
#include <inttypes.h>

static int64_t number(const char *s) {
    if (!s)
        return -1;
    int64_t v = 0;
    for (int i = 0; i < 3; i++) {
        const char *start = s;
        unsigned part = 0;
        while (*s >= '0' && *s <= '9') {
            if (s - start >= 4)
                return -1;
            part = part * 10 + (*s++ - '0');
        }
        if (start == s || (s - start > 1 && *start == '0') || *s != (i < 2 ? '.' : 0))
            return -1;
        v = v * 10000 + part;
        s++;
    }
    return v;
}

bool update_newer(const char *candidate, const char *current) {
    int64_t old = number(current);
    return old >= 0 && number(candidate) > old;
}

bool update_manifest(char *out, size_t cap, const char *v, const char *current, int size,
                     const char *hash, const char *attempt, int64_t expires, int64_t now) {
    if (!update_newer(v, current) || size < 1024 || size > 5 * 1024 * 1024 || !hash ||
        strlen(hash) != 64 || strspn(hash, "0123456789abcdef") != 64 || !strcmp(hash, attempt) ||
        expires <= now || expires > now + 86500)
        return false;
    int n = snprintf(out, cap, "box-v2-16m-v1 %s %d %s %" PRId64, v, size, hash, expires);
    return n > 0 && (size_t)n < cap;
}

bool update_confirmable(bool pending, bool healthy, int uptime, const char *boot, const char *ack) {
    return pending && healthy && uptime >= 20 && ack && strlen(boot) == 16 && !strcmp(boot, ack);
}
