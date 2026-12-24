// Desktop LVGL 8 test. Queue three complete touches before refreshing the dial.
// Use a built-in font to avoid linking ESP-IDF's embedded font binary.
#include <assert.h>
#include <stdio.h>
#include "lvgl.h"
#include "dial.h"

static int x, y, presses, value = 35;
static unsigned pixels;
static bool pressed;
static void read_touch(lv_indev_drv_t *drv, lv_indev_data_t *data) {
    (void)drv;
    data->point = (lv_point_t){x, y};
    data->state = pressed ? LV_INDEV_STATE_PR : LV_INDEV_STATE_REL;
}
static void flush(lv_disp_drv_t *drv, const lv_area_t *area, lv_color_t *buf) {
    (void)buf;
    pixels += lv_area_get_size(area);
    lv_disp_flush_ready(drv);
}
static void action(dial_action_t op, int arg) {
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
}
