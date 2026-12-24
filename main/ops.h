#pragma once
#include "speaker.h"
#include "nvs.h"

void ops_init(void);
bool ops_selection_live(provider_t target);
const char *ops_voice_visit(char *url, size_t size);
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
