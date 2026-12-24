#include "uplink.h"
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>

// One frame arrives every 20 ms. The first 'queued' frames already exist
// when session.created arrives. Measure the first return within three frames.
static int drain(bool fast, int queued, bool pauses) {
    uplink_pacer_t p = {0};
    int64_t now = 0, previous = 0;
    int credits = 1800, caught = -1;
    for (int i = 0; i < 20000; ++i) {
        if (now < (i - queued + 1) * 20)
            now = (i - queued + 1) * 20;
        if (now < p.next)
            now = p.next;
        if (pauses && i % 350 == 280)
            now += 360;
        credits += (int)(now - previous);
        if (credits > 1800)
            credits = 1800;
        credits -= 18;
        if (!fast && credits < 0) return -1;
        if (fast)
            assert(credits >= 570);
        previous = now;
        int depth = queued + now / 20 - i - 1;
        assert(depth >= 0 && depth < 200);
        if (depth <= 3 && caught < 0)
            caught = now;
        if (fast)
            uplink_sent(&p, now, depth);
        else
            p.next = now + (depth > 3 ? 16 : 20);
        if (pauses)
            now += 3 + (i * 7 % 12);
    }
    return caught;
}

int main(void) {
    assert(drain(true, 1, false) == 0);
    const int cases[] = {15, 50, 85, 120, 155, 190, 200};
    for (unsigned j = 0; j < sizeof cases / sizeof *cases; j++) {
        int n = cases[j];
        int old = drain(false, n, false), current = drain(true, n, false);
        printf("%d initial frames: old %d ms, new %d ms\n", n, old, current);
        // For a nearly full queue the old pacing can exhaust all credits.
        // Prefer a slower recovery over disconnecting or losing audio.
        assert(current >= 0 && current <= 24000);
        if (n <= 120)
            assert(current < old);
        if (n >= 190)
            assert(old == -1);
        assert(drain(true, n, true) >= 0);
    }
}
