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

tail_action_t farewell_tail(provider_t provider, int64_t elapsed_ms, bool same_epoch, bool same_stream) {
    if (!same_epoch || !same_stream)
        return TAIL_CANCEL;
    // BOX/DSH replays took 802-839 ms to report speech start. Allow some
    // network jitter after the last write, without extending other providers.
    const int guard_ms = provider == AGENT ? 1200 : 350;
    return elapsed_ms < guard_ms ? TAIL_WAIT : TAIL_EXIT;
}

const char *phase_name(phase_t p) {
    return p == IDLE ? "Idle" : p == LISTENING ? "Listening" : "Speaking";
}

const char *provider_name(provider_t p) { return p == DOUBAO ? "doubao" : p == LOCAL ? "local" : "agent"; }

static bool ending(const char *suffix) {
    return !*suffix || !strcmp(suffix, "。") || !strcmp(suffix, "！") || !strcmp(suffix, "？") ||
           !strcmp(suffix, "!") || !strcmp(suffix, "?");
}

int local_switch(const char *text) {
    const char *phrases[] = {"切换到豆包", "切换到我的助手", "切换到小豆", "切换到本地小豆", "切换到云端小豆"};
    for (int i = 0; i < 5; ++i) {
        size_t len = strlen(phrases[i]);
        if (strncmp(text, phrases[i], len) == 0 && ending(text + len))
            return i == 3 ? LOCAL : i ? AGENT : DOUBAO;
    }
    return -1;
}

bool is_farewell(const char *text) {
    if (!strncmp(text, "小豆", strlen("小豆"))) {
        text += strlen("小豆");
        while (*text) {
            if (*text == ',' || strchr(" \t\n\r", *text))
                ++text;
            else if (!strncmp(text, "，", 3) || !strncmp(text, "、", 3))
                text += 3;
            else
                break;
        }
    }
    return !strncmp(text, "再见", strlen("再见")) && ending(text + strlen("再见"));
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
