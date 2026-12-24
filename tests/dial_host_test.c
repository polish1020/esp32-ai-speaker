// Desktop LVGL 8 test. Queue three complete touches before refreshing the dial.
// Use a built-in font to avoid linking ESP-IDF's embedded font binary.
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "lvgl.h"
#include "dial.h"

static int x, y, presses, value = 35;
static unsigned pixels;
static bool pressed;
static lv_color_t panel[360][360], checkpoint[360][360];
static void read_touch(lv_indev_drv_t *drv, lv_indev_data_t *data) {
    (void)drv;
    data->point = (lv_point_t){x, y};
    data->state = pressed ? LV_INDEV_STATE_PR : LV_INDEV_STATE_REL;
}
static void flush(lv_disp_drv_t *drv, const lv_area_t *area, lv_color_t *buf) {
    int w = lv_area_get_width(area);
    for (int row = area->y1; row <= area->y2; ++row) {
        memcpy(&panel[row][area->x1], buf, w * sizeof(*buf));
        buf += w;
    }
    pixels += lv_area_get_size(area);
    lv_disp_flush_ready(drv);
}
static void action(dial_action_t op, int arg) {
#ifndef CHECK_OLD_ABSOLUTE
    if (op == DIAL_SWIPE) {
        dial_set_face(((int)dial_face() + DIAL_FACE_COUNT + arg) % DIAL_FACE_COUNT);
        return;
    }
#endif
    assert(op == DIAL_VOLUME);
    ++presses;
#ifdef CHECK_OLD_ABSOLUTE
    value = arg;
#else
    value = adjust_level(value, arg, 0);
#endif
}
static void advance(void) {
    lv_tick_inc(35);
    lv_timer_handler();
}
static void tap(int px, int py) {
    x = px; y = py;
    pressed = true;
    advance();
    pressed = false;
    advance();
}
#ifndef CHECK_OLD_ABSOLUTE
static bool visible(const char *text) {
    lv_obj_t *screen = lv_scr_act();
    for (uint32_t i = 0; i < lv_obj_get_child_cnt(screen); i++) {
        lv_obj_t *child = lv_obj_get_child(screen, i);
        if (lv_obj_check_type(child, &lv_label_class) && !lv_obj_has_flag(child, LV_OBJ_FLAG_HIDDEN) &&
            !strcmp(lv_label_get_text(child), text))
            return true;
    }
    return false;
}
#endif
int main(void) {
    lv_init();
    static lv_color_t buf[360 * 360];
    static lv_disp_draw_buf_t draw;
    static lv_disp_drv_t display;
    static lv_indev_drv_t pointer;
    lv_disp_draw_buf_init(&draw, buf, NULL, 360 * 360);
    lv_disp_drv_init(&display);
    display.hor_res = display.ver_res = 360;
    display.flush_cb = flush;
    display.draw_buf = &draw;
    assert(lv_disp_drv_register(&display));
    lv_indev_drv_init(&pointer);
    pointer.type = LV_INDEV_TYPE_POINTER;
    pointer.read_cb = read_touch;
    assert(lv_indev_drv_register(&pointer));
    dial_init(action);
    session_t state = {.phase=IDLE, .provider=AGENT};
    struct tm clock = {.tm_year=126};
#ifndef CHECK_OLD_ABSOLUTE
    dial_update(&state, &clock, false, value, 65);
    assert(visible("正在连接"));
    lv_tick_inc(15000);
    dial_update(&state, &clock, false, value, 65);
    assert(visible("网络未连接"));
    dial_update(&state, &clock, true, value, 65);
    assert(!visible("网络未连接"));
    dial_update(&state, &clock, false, value, 65);
    assert(visible("正在重连"));
    lv_tick_inc(14999);
    dial_update(&state, &clock, false, value, 65);
    assert(visible("正在重连"));
    lv_tick_inc(1);
    dial_update(&state, &clock, false, value, 65);
    assert(visible("网络未连接"));
#endif
    dial_update(&state, &clock, true, value, 65);
    advance();
    tap(180, 286);
    assert(dial_settings());
    dial_update(&state, &clock, true, value, 65);
    advance();
    tap(296,177); tap(296,177); tap(296,177);
    pixels = 0;
    dial_update(&state, &clock, true, value, 65);
    advance();
    printf("touches=%d level=%d dirty_pixels=%u\n", presses, value, pixels);
    assert(presses == 3);
#ifdef CHECK_OLD_ABSOLUTE
    assert(value == 40);
#else
    assert(value == 50 && pixels > 0 && pixels < 360 * 360);
#endif
#ifndef CHECK_OLD_ABSOLUTE
    tap(180, 305);
    assert(!dial_settings());
    for (int i = 0; i < DIAL_FACE_COUNT; ++i) {
        assert((int)dial_face() == i);
        dial_update(&state, &clock, true, value, 65);
        advance();
        assert(visible(i == FLIP ? "00" : "00:00"));
        pixels = 0;
        dial_update(&state, &clock, true, value, 65);
        advance();
        assert(!pixels);
        clock.tm_min = 15;
        dial_update(&state, &clock, true, value, 65);
        advance();
        assert(visible(i == FLIP ? "15" : "00:15"));
        assert(pixels && pixels < 360*360/2);
        memcpy(checkpoint, panel, sizeof panel);
        lv_obj_invalidate(lv_scr_act());
        advance();
        assert(!memcmp(checkpoint, panel, sizeof panel));
        clock.tm_min = 0;
        tap(255,286);
    }
    assert(dial_face() == BEAN);
    x = 85; y = 180; pressed = true; advance();
    x = 248; advance(); pressed = false; advance();
    assert(dial_face() == FLIP && !dial_settings());
    tap(104,286);
    assert(dial_face() == SUNSET);
    state.phase = LISTENING;
    dial_update(&state, &clock, true, value, 65);
    advance();
    for (int i = 0; i < 24; ++i) {
        state.phase = i % 3 == 0 ? SPEAKING : LISTENING;
        state.working = i % 3 == 2;
        pixels = 0;
        lv_tick_inc(200);
        dial_update(&state, &clock, true, value, 65);
        dial_meter(3300, 500);
        advance();
        if (!i)
            printf("active transition pixels=%u\n", pixels);
#ifndef CHECK_FULL_REFRESH
        assert(pixels && pixels < 360*360/2);
#endif
        // Compare the actual partial repaint with an independent full redraw.
        memcpy(checkpoint, panel, sizeof panel);
        lv_obj_invalidate(lv_scr_act());
        advance();
        assert(!memcmp(checkpoint, panel, sizeof panel));
    }
#endif
}
