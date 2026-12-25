#pragma once
#include "session.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include <stdatomic.h>
#include "esp_timer.h"

// On CPU1, idle MultiNet must share time with the UI even when catching
// up on cached audio. Active speech processing keeps its higher priority.
enum { UI_PRIORITY = 4, AFE_PRIORITY = 5 };

typedef enum {
    WAKE,
    STOP,
    TONE,
    BACKLIGHT,
    VOLUME,
    SELECT,
    REMOTE_SELECT,
    REMOTE_REBOOT,
    SET_VOICE,
    ONLINE,
    OFFLINE,
    HEARD,
    CAPTION,
    WORKING,
    SPEECH,
    PLAY_END,
    FAREWELL_END,
    FAILURE,
    LOCAL_READ,
    LOCAL_SET_VOLUME,
    LOCAL_SET_LIGHT,
    VOLUME_STEP, LIGHT_STEP, SET_FACE, STEP_FACE,
    VOICE_READY, SET_GUARD, REWAKE
} event_kind_t;
typedef struct {
    event_kind_t kind;
    int value;
    uint32_t epoch, stream, expires;
    char text[128];
} speaker_event_t;
extern QueueHandle_t events;
extern atomic_int mic_peak, ref_peak;
static inline int64_t now_ms(void) { return esp_timer_get_time() / 1000; }
static inline bool post(speaker_event_t event) { return xQueueSend(events, &event, 0) == pdTRUE; }
bool sd_mounted(void);
void control_init(void);
void control_poll(void);
void publish_status(const session_t *s, int vol, int light, bool sd, const char *ip, bool ready);
void voice_init(void);
void voice_standby(bool enable);
extern atomic_uint wake_vad, wake_candidates, wake_hits;
extern atomic_uint wake_audio_ms, wake_compute_ms;
extern atomic_uint wake_phrase, wake_score;
extern atomic_uint idle_peak, idle_floor, weak_windows;
extern atomic_uint mn_limited, mn_rejected, mn_gate, mn_at_ms;
extern atomic_bool keyword_guard;
extern atomic_uint guarded_samples, keyword_breaks;
extern atomic_uint guard_late_ms, guard_quiet_ms;
bool voice_xiaodou_wake(void);
bool voice_start(uint32_t epoch, provider_t provider, bool keyword);
bool cloud_configured(provider_t provider);
bool agent_visit_probe(void);
extern atomic_int channel_peak[4], agent_voice;
extern atomic_uint clip_frames, ref_overflows, afe_peak, agent_wait_ms;
extern atomic_uint captured_samples, processed_samples, queued_frames, sent_frames;
extern atomic_uint read_errors, send_max_ms, send_errors;
#define VOICE_COUNT 9
extern atomic_uint dropped_frames, interruptions, backlog_max;
void voice_stop(void);
bool voice_stream_current(uint32_t stream);
void test_tone(void);
