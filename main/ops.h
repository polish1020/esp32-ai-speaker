#pragma once
#include "speaker.h"
#include "nvs.h"
#include <time.h>

// Milliseconds since boot. Numeric-only diagnostics on the paired IP transport.
typedef struct {
    atomic_uint joined, start, final, text, pcm, farewell, exits, speech;
} voice_trace_t;
extern voice_trace_t voice_trace;
extern atomic_uint ui_max_ms;
typedef struct {
    uint32_t idle[2];
    int64_t stamp;
} cpu_sample_t;
void cpu_sample(cpu_sample_t *previous, unsigned busy[2]);
void ops_init(void);
void ops_network(bool online);
bool ops_selection_live(provider_t target);
const char *ops_voice_visit(char *url, size_t size);
const char *ops_tool_visit(const char *ip, char *url, size_t size, time_t *until);
bool ops_save_visit(const char *json);
void ops_log(const char *name);
void ops_snapshot(const session_t *s, bool pending, bool healthy);
void ops_afe_tick(void);
bool ops_healthy(void);
bool control_confirm(void);
bool control_pending(void);
bool control_lock_update(void);
void control_release_update(bool reboot);
bool control_updating(void);
bool control_voice(bool active);
bool ops_idle(void);
void mesh_poll(void);
unsigned mesh_scans(void);
unsigned mesh_moves(void);
