#pragma once
#include <stdbool.h>
#include <stdint.h>

// Require sustained weak coverage. A single missed beacon must not tear
// down a good voice connection. All state is RAM-only.
typedef struct {
    unsigned weak;
    int64_t sample_at, scan_at;
} mesh_policy_t;

static inline bool mesh_sample(mesh_policy_t *p, int64_t now, int rssi, bool idle) {
    if (!idle || rssi < -100 || rssi > -75) {
        p->weak = 0;
        return false;
    }
    if (now < p->scan_at || now < p->sample_at)
        return false;
    if (now - p->sample_at > 45000)
        p->weak = 0;
    p->sample_at = now + 5000;
    if (++p->weak < 5)
        return false;
    p->weak = 0;
    p->scan_at = now + 120000;
    return true;
}

static inline bool mesh_improvement(int current, int candidate) {
    return current <= -75 && current >= -100 && candidate >= -67 &&
           candidate < 0 && candidate - current >= 12;
}
