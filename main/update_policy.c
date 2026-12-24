#include "update_policy.h"
#include <stdio.h>
#include <string.h>
#include <inttypes.h>

bool update_allowed(const update_budget_t *budget, const char *digest, int64_t ms) {
    return strcmp(budget->digest, digest) ||
           (budget->starts < 3 && ms >= budget->retry_after);
}

void update_failed(update_budget_t *budget, const char *digest, int64_t ms) {
    if (strcmp(budget->digest, digest)) {
        memcpy(budget->digest, digest, sizeof budget->digest);
        budget->starts = 0;
    }
    budget->retry_after = ms + (++budget->starts == 1 ? 60000 : 300000);
}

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

bool reboot_message(char *out, size_t cap, const char *boot, uint32_t epoch,
                    int64_t expires, int64_t now) {
    if (!boot || strlen(boot) != 16 || strspn(boot, "0123456789abcdef") != 16 ||
        now < 1704067200 || expires <= now || expires > now + 62)
        return false;
    int n = snprintf(out, cap, "box-reboot-v1 %s %" PRIu32 " %" PRId64, boot, epoch, expires);
    return n > 0 && (size_t)n < cap;
}

bool selection_message(char *out, size_t cap, const char *boot, uint32_t epoch,
                       const char *target, int64_t expires, int64_t now) {
    if (!target || (strcmp(target, "agent") && strcmp(target, "local")) ||
        expires <= now || expires > now + 62)
        return false;
    int n = snprintf(out, cap, "box-select-v1 %s %" PRIu32 " %s %" PRId64, boot, epoch, target, expires);
    return n > 0 && (size_t)n < cap;
}

bool update_confirmable(bool pending, bool healthy, int uptime, const char *boot, const char *ack) {
    return pending && healthy && uptime >= 20 && ack && strlen(boot) == 16 && !strcmp(boot, ack);
}
