#pragma once
#include <stdint.h>

// BOX sends 20 ms PCM frames. The Agent gateway grants 100 credits and
// restores one per 18 ms. Use at most 67 for catch-up, leaving the rest
// for scheduling and network jitter. Each connection starts with no debt.
typedef struct {
    int64_t next;
    int debt;
} uplink_pacer_t;

static inline void uplink_sent(uplink_pacer_t *p, int64_t now, unsigned queued) {
    // Anchor to the actual write, not a deadline missed during a network stall.
    // A late send has already given the receiver time to refill. Never
    // replay missed deadlines as a burst, or add send time to each interval.
    if (now > p->next) {
        int64_t late = now - p->next;
        p->debt = late >= p->debt ? 0 : p->debt - (int)late;
    }
    int gap = queued <= 1 ? 20 : p->debt <= 1200 ? 12 : 18;
    p->debt += 18 - gap;
    if (p->debt < 0)
        p->debt = 0;
    p->next = now + gap;
}
