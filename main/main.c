#include "ops.h"
#include "local.h"
#include "speaker.h"
#include "device_tools.h"
#include "esp_board_init.h"
#include "LVGL_Driver.h"
#include "esp_vfs_fat.h"
#include "driver/sdmmc_host.h"
#include "sdmmc_cmd.h"
#include "nvs_flash.h"
#include "nvs.h"
#include <time.h>

#include "dial.h"

QueueHandle_t events;
atomic_int agent_voice = 8;
static session_t session;
static bool remote_selection;
static provider_t saved_provider;
static nvs_handle_t prefs;
static bool sd, ready;
bool sd_mounted(void) { return sd; }
static char address[24] = "Offline";
static uint8_t volume = 32, brightness = 65;

static bool mount_sd(void) {
    sdmmc_host_t host = SDMMC_HOST_DEFAULT();
    sdmmc_slot_config_t slot = SDMMC_SLOT_CONFIG_DEFAULT();
    slot.width = 1;
    slot.clk = 14;
    slot.cmd = 17;
    slot.d0 = 16;
    slot.flags |= SDMMC_SLOT_FLAG_INTERNAL_PULLUP;
    esp_vfs_fat_sdmmc_mount_config_t config = {.max_files = 4, .format_if_mount_failed = false};
    sdmmc_card_t *card = NULL;
    esp_err_t err = esp_vfs_fat_sdmmc_mount("/sdcard", &host, &slot, &config, &card);
    ESP_LOGI("sd", "mount: %s", esp_err_to_name(err));
    return err == ESP_OK;
}

static const char *service_name(provider_t p) {
    return p == LOCAL ? "本地小豆" : p == AGENT ? "云端小豆" : "豆包";
}

static const char *setup_hint(provider_t p) {
    return p == LOCAL ? "请用 USB 配置本地小豆" :
           p == AGENT ? "云端小豆尚未配对" : "豆包尚未配置";
}

static provider_t next_provider(void) {
    for (int i = 1; i < 3; ++i) {
        provider_t next = (session.provider + i) % 3;
        if (cloud_configured(next))
            return next;
    }
    return session.provider == AGENT ? DOUBAO : AGENT;
}

static void touch_action(dial_action_t action, int value) {
    speaker_event_t e = {.value = value};
    switch (action) {
    case DIAL_TAP: e.kind = session.phase == IDLE ? WAKE : STOP; break;
    case DIAL_TONE: e.kind = TONE; break;
    case DIAL_PROVIDER: e.kind = SELECT; e.value = next_provider(); break;
    case DIAL_VOLUME: e.kind = VOLUME_STEP; break;
    case DIAL_LIGHT: e.kind = LIGHT_STEP; break;
    case DIAL_SWIPE: e.kind = STEP_FACE; break;
    }
    post(e);
}

static bool ui_dirty;
static void message(const char *text) {
    dial_message(text);
    ui_dirty = true;
}

static bool save(const char *name, uint8_t v) {
    if (nvs_set_u8(prefs, name, v) != ESP_OK || nvs_commit(prefs) != ESP_OK) {
        message("设置未保存");
        return false;
    }
    return true;
}

// Local control and authenticated cloud calls run on the same UI task.
static const char *set_level(event_kind_t kind, int value) {
    if (value < (kind == BACKLIGHT ? 5 : 0) || value > 100)
        return "invalid";
    if (kind == BACKLIGHT) {
        if (Set_Backlight(value) != ESP_OK)
            return "hardware";
        brightness = value;
        return save("light", brightness) ? NULL : "storage";
    }
    int actual = -1;
    if (esp_audio_set_play_vol(value) != ESP_OK || esp_audio_get_play_vol(&actual) != ESP_OK ||
        actual != value)
        return "hardware";
    volume = actual;
    return save("vol", volume) ? NULL : "storage";
}

static void change_level(bool sound, int step, bool notify) {
    int next = adjust_level(sound ? volume : brightness, step, sound ? 0 : 5);
    if (set_level(sound ? VOLUME : BACKLIGHT, next))
        message("设置失败");
    else if (notify)
        message(sound ? "音量已调整" : "亮度已调整");
}

static void stop(void) {
    device_tools_cancel();
    voice_stop();
    session_stop(&session);
}

static void handle(speaker_event_t e) {
    if (e.epoch && e.epoch != session.epoch)
        return;
    if (e.stream && !voice_stream_current(e.stream))
        return;
    switch (e.kind) {
    case LOCAL_READ:
    case LOCAL_SET_VOLUME:
    case LOCAL_SET_LIGHT: {
        if (session.provider != LOCAL || session.phase == IDLE)
            break;
        const char *error = NULL;
        if (e.kind == LOCAL_SET_VOLUME)
            error = set_level(VOLUME, e.value);
        else if (e.kind == LOCAL_SET_LIGHT)
            error = set_level(BACKLIGHT, e.value);
        local_tool_reply(&e, error, volume, brightness);
        break;
    }
    case REWAKE:
        // Retire the old epoch (including its pending farewell) before
        // reconnecting silently. Never replay the name as a question.
        if (session.phase != IDLE) {
            ++keyword_breaks;
            stop();
            handle((speaker_event_t){.kind = WAKE});
        }
        break;
    case WAKE:
        if (session.phase != IDLE || dial_settings())
            break;
        if (!ready) {
            message("麦克风准备中");
            break;
        }
        if (!cloud_configured(session.provider)) {
            message(setup_hint(session.provider));
            break;
        }
        if (!control_voice(true)) {
            message("更新中");
            break;
        }
        ops_log("wake");
        session_listen(&session, now_ms());
        if (!voice_start(session.epoch, session.provider, e.value != 0)) {
            session_stop(&session);
            message("请检查网络、时间和密钥");
        } else
            message("正在连接…");
        break;
    case VOICE_READY:
        ops_log("audio_ready");
        ready = true;
        break;
    case STOP:
        ops_log("stop");
        stop();
        message("");
        break;
    case TONE:
        stop();
        test_tone();
        message("");
        break;
    case VOLUME_STEP:
    case LIGHT_STEP:
        change_level(e.kind == VOLUME_STEP, e.value, false);
        break;
    case BACKLIGHT:
    case VOLUME:
        if (set_level(e.kind, e.value))
            message("设置失败");
        break;
    case SET_GUARD:
        if (session.phase == IDLE && e.value != keyword_guard && save("guard", e.value))
            keyword_guard = e.value;
        break;
    case STEP_FACE:
    case SET_FACE: {
        dial_face_t next = e.kind == STEP_FACE ?
            ((int)dial_face() + DIAL_FACE_COUNT + e.value) % DIAL_FACE_COUNT : e.value;
        if (session.phase == IDLE && next != dial_face() && save("face", next))
            dial_set_face(next);
        break;
    }
    case SET_VOICE:
        if (e.value >= 0 && e.value < VOICE_COUNT && save("agentvoice", e.value)) {
            agent_voice = e.value;
            message("音色将在下次对话生效");
        } else
            message("音色设置失败");
        break;
    case REMOTE_REBOOT: {
        // Recheck on the UI task in case a wake, settings or OTA raced the reply.
        time_t now = time(NULL);
        if (e.epoch != session.epoch || session.phase != IDLE || dial_settings() ||
            now >= e.expires || e.expires > now + 62 || !control_lock_update())
            break;
        message("正在重启");
        control_release_update(true);
        break;
    }
    case REMOTE_SELECT:
        // A wake or a local change can race the WSS check, even at epoch zero.
        if (e.epoch != session.epoch || session.phase != IDLE || dial_settings() ||
            !ready || !ops_healthy() || control_pending() || control_updating() ||
            time(NULL) >= e.expires || !ops_selection_live(e.value) || !cloud_configured(e.value))
            break;
        if (!remote_selection)
            saved_provider = session.provider;
        remote_selection = saved_provider != e.value;
        session_switch(&session, e.value);
        message(service_name(e.value));
        break;
    case SELECT:
        if (session.provider != e.value) {
            bool resume = session.phase != IDLE;
            if (!cloud_configured(e.value)) {
                stop();
                message(setup_hint(e.value));
                break;
            }
            remote_selection = false;
            voice_stop();
            device_tools_cancel();
            session_switch(&session, e.value);
            if (e.value != LOCAL || local_persistent())
                save("service", e.value);
            message(service_name(e.value));
            if (resume)
                handle((speaker_event_t){.kind = WAKE});
        }
        break;
    case ONLINE:
        ui_dirty = true;
        ops_log("online");
        strlcpy(address, e.text, sizeof address);
        break;
    case OFFLINE:
        ui_dirty = true;
        ops_log("offline");
        strlcpy(address, "Offline", sizeof address);
        stop();
        break;
    case HEARD: {
        int which = local_switch(e.text);
        if (which >= 0)
            handle((speaker_event_t){.kind = SELECT, .value = which});
        else {
            session.active_ms = now_ms();
            device_action_t act = local_action(e.text);
            if (act == NO_ACTION) {
                message(e.text);
            } else {
                change_level(act == LOUDER || act == QUIETER,
                             act == LOUDER || act == BRIGHTER ? 10 : -10, true);
            }
        }
        break;
    }
    case CAPTION:
        message(e.text);
        session.active_ms = now_ms();
        break;
    case WORKING:
        ops_log("working");
        session.working = true;
        session.active_ms = now_ms();
        break;
    case SPEECH:
        session_reply(&session, e.epoch, now_ms());
        break;
    case FAREWELL_END:
        if (voice_stream_current(e.stream)) {
            ++voice_trace.exits;
            handle((speaker_event_t){.kind = STOP});
        }
        break;
    case PLAY_END:
        session.working = false;
        session.phase = LISTENING;
        session.active_ms = now_ms();
        break;
    case FAILURE:
        ops_log("error");
        stop();
        message(e.text);
        break;
    }
}

static void poll_device_call(void) {
    device_call_t req;
    if (!device_tools_next(&req))
        return;
    const char *error = NULL;
    switch (req.op) {
    case TOOL_VOLUME:
        error = set_level(VOLUME, req.value);
        break;
    case TOOL_BRIGHTNESS:
        error = set_level(BACKLIGHT, req.value);
        break;
    case TOOL_STOP:
        stop();
        message("");
        break;
    case TOOL_STATUS:
        break;
    }
    device_tools_reply(&req, error, &session, volume, brightness);
}

static void tick(void) {
    if (remote_selection && session.phase == IDLE && !ops_selection_live(session.provider)) {
        remote_selection = false;
        session_switch(&session, saved_provider);
        message(service_name(saved_provider));
    }
    time_t t = time(NULL);
    struct tm local;
    localtime_r(&t, &local);
    voice_standby(session.provider == AGENT && session.phase == IDLE && ready &&
                  t >= 1704067200 && strcmp(address, "Offline") && !control_pending() && !control_updating());
    dial_update(&session, &local, strcmp(address, "Offline") != 0, volume, brightness);
    publish_status(&session, volume, brightness, sd, address, ready);
}

void app_main(void) {
    ESP_ERROR_CHECK(nvs_flash_init());
    ESP_ERROR_CHECK(nvs_open("prefs", NVS_READWRITE, &prefs));
    uint8_t selected = 0, choice = 0;
    if (nvs_get_u8(prefs, "agentvoice", &choice) == ESP_OK && choice < VOICE_COUNT)
        agent_voice = choice;
    nvs_get_u8(prefs, "vol", &volume);
    nvs_get_u8(prefs, "light", &brightness);
    nvs_get_u8(prefs, "service", &selected);
    uint8_t guard;
    if (nvs_get_u8(prefs, "guard", &guard) == ESP_OK && guard <= 1)
        keyword_guard = guard;
    session.provider = selected <= LOCAL ? selected : DOUBAO;
    if (brightness < 5 || brightness > 100)
        brightness = 65;
    if (volume > 100)
        volume = 32;
    setenv("TZ", "CST-8", 1);
    tzset();
    events = xQueueCreate(24, sizeof(speaker_event_t));
    assert(events);
    ESP_ERROR_CHECK(esp_board_init(16000, 2, 16));
    ESP_ERROR_CHECK(EXIO_Init());
    LCD_Init();
    LVGL_Init();
    dial_init(touch_action);
    uint8_t face;
    if (nvs_get_u8(prefs, "face", &face) == ESP_OK && face < DIAL_FACE_COUNT)
        dial_set_face(face);
    Set_Backlight(brightness);
    esp_audio_set_play_vol(volume);
    sd = mount_sd();
    device_tools_init();
    control_init();
    voice_init();
    vTaskPrioritySet(NULL, UI_PRIORITY);
    int64_t next = 0, previous = 0;
    for (;;) {
        int64_t now = now_ms();
        if (previous && now - previous > ui_max_ms)
            ui_max_ms = now - previous;
        previous = now;
        session_t before = session;
        int last_vol = volume, last_light = brightness;
        speaker_event_t event;
        for (int i = 0; i < 12 && xQueueReceive(events, &event, 0); i++)
            handle(event);
        if (session_expire(&session, now_ms())) {
            message("");
            ops_log("timeout");
            device_tools_cancel();
            voice_stop();
        }
        poll_device_call();
        if (session.phase == IDLE)
            control_voice(false);
        control_poll();
        // React on the first loop after input. The periodic tick only maintains
        // clock/status and expiring captions. Coalesce multiple queued events.
        if (ui_dirty || dial_needs_update() ||
            before.phase != session.phase || before.working != session.working ||
            before.provider != session.provider || last_vol != volume || last_light != brightness ||
            now_ms() >= next) {
            ui_dirty = false;
            tick();
            next = now_ms() + 180;
        }
        dial_meter(mic_peak, ref_peak);
        lv_timer_handler();
        // Input callbacks can queue commands during LVGL dispatch. Wake on the
        // first event, including a keyword or a new caption. Do not spin on bursts.
        if (!dial_needs_update() && !uxQueueMessagesWaiting(events))
            xQueuePeek(events, &event, pdMS_TO_TICKS(5));
        else
            vTaskDelay(1);
    }
}
