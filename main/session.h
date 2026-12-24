#pragma once
#include <stdbool.h>
#include <stdint.h>

typedef enum { DOUBAO, AGENT, LOCAL } provider_t;
typedef enum { IDLE, LISTENING, SPEAKING } phase_t;
typedef struct {
    phase_t phase;
    bool working;
    provider_t provider;
    uint32_t epoch;
    int64_t active_ms;
} session_t;

// Owned by the UI task. Old cloud packets must carry the epoch that created them.
void session_listen(session_t *s, int64_t now);
void session_stop(session_t *s);
void session_switch(session_t *s, provider_t to);
bool session_reply(session_t *s, uint32_t epoch, int64_t now);
bool session_expire(session_t *s, int64_t now);
const char *phase_name(phase_t phase);
const char *provider_name(provider_t provider);
int local_switch(const char *text);

typedef enum { NO_ACTION, LOUDER, QUIETER, BRIGHTER, DIMMER } device_action_t;
bool is_farewell(const char *text);
typedef enum { TAIL_WAIT, TAIL_CANCEL, TAIL_EXIT } tail_action_t;
tail_action_t farewell_tail(provider_t provider, int64_t elapsed_ms, bool same_epoch, bool same_stream);
device_action_t local_action(const char *text);
int adjust_level(int current, int step, int minimum);
