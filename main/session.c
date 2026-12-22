#include "session.h"
#include <string.h>

void session_listen(session_t *s, int64_t now) {
    s->working = false;
    ++s->epoch;
    s->phase = LISTENING;
    s->active_ms = now;
}

void session_stop(session_t *s) {
    s->working = false;
    ++s->epoch;
    s->phase = IDLE;
}

void session_switch(session_t *s, provider_t to) {
    if (s->provider != to) {
        session_stop(s);
        s->provider = to;
    }
}

bool session_reply(session_t *s, uint32_t epoch, int64_t now) {
    if (s->epoch != epoch || s->phase == IDLE)
        return false;
    s->phase = SPEAKING;
    s->active_ms = now;
    return true;
}

bool session_expire(session_t *s, int64_t now) {
    // Only silence counts toward idle expiry. Bound abandoned streams separately.
    if (s->phase == IDLE ||
        now - s->active_ms < ((s->working || s->phase == SPEAKING) ? 330000 : 45000))
        return false;
    session_stop(s);
    return true;
}

const char *phase_name(phase_t p) {
    return p == IDLE ? "Idle" : p == LISTENING ? "Listening" : "Speaking";
}

const char *provider_name(provider_t p) { return p == DOUBAO ? "doubao" : "agent"; }

static bool ending(const char *suffix) {
    return !*suffix || !strcmp(suffix, "。") || !strcmp(suffix, "！") || !strcmp(suffix, "？") ||
           !strcmp(suffix, "!") || !strcmp(suffix, "?");
}

int local_switch(const char *text) {
    const char *phrases[] = {"切换到豆包", "切换到我的助手", "切换到小豆"};
    for (int i = 0; i < 3; ++i) {
        size_t len = strlen(phrases[i]);
        if (strncmp(text, phrases[i], len) == 0 && ending(text + len))
            return i ? AGENT : DOUBAO;
    }
    return -1;
}

bool is_farewell(const char *text) {
    const char *phrases[] = {"再见", "小豆再见", "小豆，再见", "小豆,再见"};
    for (unsigned i = 0; i < sizeof phrases / sizeof phrases[0]; ++i) {
        size_t n = strlen(phrases[i]);
        if (!strncmp(text, phrases[i], n) && ending(text + n))
            return true;
    }
    return false;
}

device_action_t local_action(const char *text) {
    static const char *commands[] = {"音量调高", "音量调低", "屏幕调亮", "屏幕调暗"};
    for (unsigned i = 0; i < sizeof commands / sizeof commands[0]; ++i) {
        size_t n = strlen(commands[i]);
        if (!strncmp(text, commands[i], n) && ending(text + n))
            return (device_action_t)(i + 1);
    }
    return NO_ACTION;
}

int adjust_level(int current, int step, int minimum) {
    int v = current + step;
    return v < minimum ? minimum : v > 100 ? 100 : v;
}
