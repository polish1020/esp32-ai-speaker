#include "ops.h"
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

QueueHandle_t events;
atomic_int agent_voice = 8;
static session_t session;
static nvs_handle_t prefs;
static bool sd, ready;
static char address[24] = "Offline";
static uint8_t volume = 32, brightness = 65;
static lv_obj_t *face, *clock_label, *date_label, *detail, *meter, *service, *network;
static int64_t message_end;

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

static lv_obj_t *label(int y, uint32_t color, const lv_font_t *font) {
    lv_obj_t *l = lv_label_create(face);
    lv_obj_set_style_text_font(l, font, 0);
    lv_obj_set_style_text_color(l, lv_color_hex(color), 0);
    lv_obj_set_style_text_align(l, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_align(l, LV_ALIGN_CENTER, 0, y);
    lv_label_set_text(l, "");
    return l;
}

static void tap(lv_event_t *ev) {
    if (lv_event_get_target(ev) == service)
        post((speaker_event_t){.kind = SELECT, .value = session.provider == AGENT ? DOUBAO : AGENT});
    else if (lv_event_get_code(ev) == LV_EVENT_SHORT_CLICKED)
        post((speaker_event_t){.kind = session.phase == IDLE ? WAKE : STOP});
    else
        post((speaker_event_t){.kind = TONE});
}

static void draw_face(void) {
    face = lv_scr_act();
    lv_obj_set_style_bg_color(face, lv_color_hex(0x081521), 0);
    lv_obj_clear_flag(face, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_flag(face, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_event_cb(face, tap, LV_EVENT_SHORT_CLICKED, NULL);
    lv_obj_add_event_cb(face, tap, LV_EVENT_LONG_PRESSED, NULL);
    service = label(-123, 0x77e8cb, &lv_font_montserrat_18);
    lv_obj_add_flag(service, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_set_ext_click_area(service, 12);
    lv_obj_add_event_cb(service, tap, LV_EVENT_SHORT_CLICKED, NULL);
    clock_label = label(-66, 0xf4f8fa, &lv_font_montserrat_48);
    date_label = label(-23, 0x9daec0, &lv_font_montserrat_14);
    meter = lv_bar_create(face);
    lv_obj_set_size(meter, 176, 6);
    lv_obj_align(meter, LV_ALIGN_CENTER, 0, 5);
    lv_obj_set_style_bg_color(meter, lv_color_hex(0x77e8cb), LV_PART_INDICATOR);
    detail = label(53, 0xf4f8fa, &lv_font_simsun_16_cjk);
    lv_obj_set_size(detail, 264, 66);
    lv_label_set_long_mode(detail, LV_LABEL_LONG_DOT);
    network = label(116, 0x81b8f5, &lv_font_montserrat_14);
}

static void message(const char *text) {
    lv_label_set_text(detail, text);
    message_end = now_ms() + 4500;
}

static bool save(const char *name, uint8_t v) {
    if (nvs_set_u8(prefs, name, v) != ESP_OK || nvs_commit(prefs) != ESP_OK) {
        message("Settings not saved");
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

static void stop(void) {
    device_tools_cancel();
    voice_stop();
    session_stop(&session);
}

static void handle(speaker_event_t e) {
    if (e.epoch && e.epoch != session.epoch)
        return;
    switch (e.kind) {
    case WAKE:
        if (session.phase != IDLE) {
            stop();
            break;
        }
        if (!ready) {
            message("Mic not ready");
            break;
        }
        if (!cloud_configured(session.provider)) {
            message(session.provider == AGENT ? "Pair Agent over USB" : "Set Doubao key over USB");
            break;
        }
        if (!control_voice(true)) {
            message("Updating");
            break;
        }
        ops_log("wake");
        session_listen(&session, now_ms());
        if (!voice_start(session.epoch, session.provider)) {
            session_stop(&session);
            message("Check WiFi, time or API key");
        } else
            message("Connecting...");
        break;
    case VOICE_READY:
        ops_log("audio_ready");
        ready = true;
        break;
    case STOP:
        ops_log("stop");
        stop();
        message("Idle");
        break;
    case TONE:
        stop();
        test_tone();
        message("Speaker test");
        break;
    case BACKLIGHT:
    case VOLUME:
        if (set_level(e.kind, e.value))
            message("Setting failed");
        break;
    case SET_VOICE:
        if (e.value >= 0 && e.value < VOICE_COUNT && save("agentvoice", e.value)) {
            agent_voice = e.value;
            message("Voice saved for next session");
        } else
            message("Voice setting failed");
        break;
    case SELECT:
        if (session.provider != e.value) {
            bool resume = session.phase != IDLE;
            if (!cloud_configured(e.value)) {
                stop();
                message(e.value == AGENT ? "Pair Agent over USB" : "Set Doubao key over USB");
                break;
            }
            voice_stop();
            device_tools_cancel();
            session_switch(&session, e.value);
            save("service", e.value);
            message(e.value == AGENT ? "Agent" : "Doubao");
            if (resume)
                handle((speaker_event_t){.kind = WAKE});
        }
        break;
    case ONLINE:
        ops_log("online");
        strlcpy(address, e.text, sizeof address);
        break;
    case OFFLINE:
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
            switch (act) {
            case LOUDER:
            case QUIETER:
                handle((speaker_event_t){.kind = VOLUME,
                                         .value = adjust_level(volume, act == LOUDER ? 10 : -10, 0)});
                message("Volume adjusted");
                break;
            case BRIGHTER:
            case DIMMER:
                handle((speaker_event_t){.kind = BACKLIGHT,
                                         .value =
                                             adjust_level(brightness, act == BRIGHTER ? 10 : -10, 5)});
                message("Brightness adjusted");
                break;
            default:
                message(e.text);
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
        if (voice_stream_current(e.stream))
            handle((speaker_event_t){.kind = STOP});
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
        message("Idle");
        break;
    case TOOL_STATUS:
        break;
    }
    device_tools_reply(&req, error, &session, volume, brightness);
}

static void tick(void) {
    time_t t = time(NULL);
    struct tm local;
    localtime_r(&t, &local);
    char when[36] = "--:--", day[36] = "Waiting for NTP";
    if (local.tm_year >= 124) {
        strftime(when, sizeof when, "%H:%M", &local);
        strftime(day, sizeof day, "%a   %Y / %m / %d", &local);
    }
    lv_label_set_text(clock_label, when);
    lv_label_set_text(date_label, day);
    lv_label_set_text_fmt(service, "%s  /  %s", provider_name(session.provider),
                          phase_name(session.phase));
    lv_label_set_text_fmt(network, "%s   %s", address, sd ? "SD" : "");
    if (now_ms() > message_end)
        lv_label_set_text(detail, session.working ? "Working..."
                                  : ready         ? "Hi Le Xin / Tap to talk\nHold for speaker test"
                                                  : "Starting audio");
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
    session.provider = selected == AGENT ? AGENT : DOUBAO;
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
    draw_face();
    Set_Backlight(brightness);
    esp_audio_set_play_vol(volume);
    sd = mount_sd();
    device_tools_init();
    control_init();
    voice_init();
    int64_t next = 0;
    for (;;) {
        speaker_event_t event;
        for (int i = 0; i < 12 && xQueueReceive(events, &event, 0); i++)
            handle(event);
        if (session_expire(&session, now_ms())) {
            ops_log("timeout");
            device_tools_cancel();
            voice_stop();
        }
        poll_device_call();
        if (session.phase == IDLE)
            control_voice(false);
        control_poll();
        if (now_ms() >= next) {
            tick();
            next = now_ms() + 500;
        }
        lv_bar_set_value(meter, mic_peak * 100 / 32768, LV_ANIM_OFF);
        lv_timer_handler();
        vTaskDelay(pdMS_TO_TICKS(10));
    }
}
