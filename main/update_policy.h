#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

// Limit install attempts per signed image. Network stalls during SD staging do not count.
typedef struct {
    char digest[65];
    unsigned starts;
    int64_t retry_after;
} update_budget_t;
bool update_allowed(const update_budget_t *budget, const char *verified_digest, int64_t ms);
void update_failed(update_budget_t *budget, const char *verified_digest, int64_t ms);

bool reboot_message(char *out, size_t cap, const char *boot, uint32_t epoch,
                    int64_t expires, int64_t now);
bool selection_message(char *out, size_t cap, const char *boot, uint32_t epoch,
                       const char *target, int64_t expires, int64_t now);
bool update_newer(const char *candidate, const char *current);
bool update_manifest(char *out, size_t cap, const char *v, const char *current, int size,
                     const char *hash, const char *attempt, int64_t expires, int64_t now);
bool update_confirmable(bool pending, bool healthy, int uptime, const char *boot, const char *ack);
