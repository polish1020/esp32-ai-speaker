#pragma once
#include "session.h"
#include <time.h>

typedef enum { BEAN, ANALOG, SUNSET, FLIP, DIAL_FACE_COUNT } dial_face_t;
typedef enum { DIAL_TAP, DIAL_TONE, DIAL_PROVIDER, DIAL_VOLUME, DIAL_LIGHT, DIAL_SWIPE } dial_action_t;
void dial_set_face(dial_face_t face);
dial_face_t dial_face(void);
typedef void (*dial_action_cb)(dial_action_t action, int value);
void dial_init(dial_action_cb action);
void dial_message(const char *text);
void dial_update(const session_t *session, const struct tm *local, bool online, int volume, int light);
void dial_meter(int mic, int reference);
bool dial_settings(void);
bool dial_needs_update(void);
unsigned dial_taps(void);
