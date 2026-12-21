#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

bool update_newer(const char *candidate, const char *current);
bool update_manifest(char *out, size_t cap, const char *v, const char *current, int size,
                     const char *hash, const char *attempt, int64_t expires, int64_t now);
bool update_confirmable(bool pending, bool healthy, int uptime, const char *boot, const char *ack);
