// Local change: normalize whitespace for the V2 port.
#include "LVGL_Driver.h"
#include "esp_heap_caps.h"
#include "freertos/semphr.h"
#include "freertos/idf_additions.h"
#include <stdatomic.h>

static const char *TAG_LVGL = "LVGL";



lv_disp_draw_buf_t disp_buf;                                                 // contains internal graphic buffer(s) called draw buffer(s)
lv_disp_drv_t disp_drv;                                                      // contains callback functions
lv_indev_drv_t indev_drv;

void example_increase_lvgl_tick(void *arg)
{
    /* Tell LVGL how many milliseconds has elapsed */
    lv_tick_inc(EXAMPLE_LVGL_TICK_PERIOD_MS);
}


// BOX: Render the entire dirty rectangle in PSRAM before starting the panel transfer.
// Alternate internal strips so CPU copies overlap DMA without exposing unfinished widgets.
static lv_color_t *strip[2];
static SemaphoreHandle_t finished;
static QueueHandle_t points;
atomic_uint touch_polls, touch_reports, touch_errors, full_flush_ms;
static lv_indev_data_t latest;

void example_lvgl_flush_cb(lv_disp_drv_t *drv, const lv_area_t *area, lv_color_t *pixels)
{
    int width = lv_area_get_width(area);
    // A transfer consists of up to 20 short DMA jobs. Keep the feeder runnable
    // between jobs, without raising the priority of LVGL rendering or networking.
    UBaseType_t original = uxTaskPriorityGet(NULL);
    vTaskPrioritySet(NULL, 12);
    int64_t start = esp_timer_get_time();
    int bank = 0;
    bool pending = false;
    for (int y = area->y1; y <= area->y2; ) {
        int rows = LV_MIN(LVGL_BUF_LEN / width, area->y2 + 1 - y);
        int n = width * rows;
        memcpy(strip[bank], pixels, n * sizeof *pixels);
        if (pending)
            xSemaphoreTake(finished, portMAX_DELAY);
        esp_err_t err = esp_lcd_panel_draw_bitmap(drv->user_data, area->x1, y, area->x2+1,
                                                  y+rows, strip[bank]);
        pending = err == ESP_OK;
        if (!pending) {
            ESP_LOGE(TAG_LVGL, "LCD transfer failed: %s", esp_err_to_name(err));
            break;
        }
        bank ^= 1;
        pixels += n;
        y += rows;
    }
    if (pending)
        xSemaphoreTake(finished, portMAX_DELAY);
    if (width == EXAMPLE_LCD_WIDTH && lv_area_get_height(area) == EXAMPLE_LCD_HEIGHT)
        full_flush_ms = (esp_timer_get_time() - start) / 1000;
    vTaskPrioritySet(NULL, original);
    lv_disp_flush_ready(drv);
}

bool example_lvgl_flush_ready_callback(esp_lcd_panel_io_handle_t panel_io,
                                       esp_lcd_panel_io_event_data_t *edata, void *user_ctx)
{
    BaseType_t wake = pdFALSE;
    xSemaphoreGiveFromISR(finished, &wake);
    return wake == pdTRUE;
}

// Keep press/release edges even while LVGL is painting. No graphics calls in this task.
static void sample_touch(void *arg)
{
    lv_indev_data_t previous = {0};
    for (;;) {
        vTaskDelay(pdMS_TO_TICKS(16));
        ++touch_polls;
        if (esp_lcd_touch_read_data(tp) != ESP_OK) {
            ++touch_errors;
            continue;
        }
        uint16_t x, y;
        uint8_t count = 0;
        lv_indev_data_t point = previous;
        if (esp_lcd_touch_get_coordinates(tp, &x, &y, NULL, &count, 1) && count) {
            ++touch_reports;
            point.point = (lv_point_t){x, y};
            point.state = LV_INDEV_STATE_PR;
        } else {
            point.state = LV_INDEV_STATE_REL;
        }
        bool edge = point.state != previous.state;
        if (edge || (point.state == LV_INDEV_STATE_PR && uxQueueSpacesAvailable(points) > 2 &&
            (abs(point.point.x - previous.point.x) > 5 || abs(point.point.y - previous.point.y) > 5))) {
            if (xQueueSend(points, &point, 0))
                previous = point;
        }
    }
}

void example_touchpad_read(lv_indev_drv_t *drv, lv_indev_data_t *data)
{
    xQueueReceive(points, &latest, 0);
    data->point = latest.point;
    data->state = latest.state;
    data->continue_reading = uxQueueMessagesWaiting(points) != 0;
}

/* Rotate display and touch, when rotated screen in LVGL. Called when driver parameters are updated. */
void example_lvgl_port_update_callback(lv_disp_drv_t *drv)
{
    esp_lcd_panel_handle_t panel_handle = (esp_lcd_panel_handle_t) drv->user_data;

    switch (drv->rotated) {
    case LV_DISP_ROT_NONE:
        // Rotate LCD display
        esp_lcd_panel_swap_xy(panel_handle, false);
        esp_lcd_panel_mirror(panel_handle, true, false);
        break;
    case LV_DISP_ROT_90:
        // Rotate LCD display
        esp_lcd_panel_swap_xy(panel_handle, true);
        esp_lcd_panel_mirror(panel_handle, true, true);
        break;
    case LV_DISP_ROT_180:
        // Rotate LCD display
        esp_lcd_panel_swap_xy(panel_handle, false);
        esp_lcd_panel_mirror(panel_handle, false, true);
        break;
    case LV_DISP_ROT_270:
        // Rotate LCD display
        esp_lcd_panel_swap_xy(panel_handle, true);
        esp_lcd_panel_mirror(panel_handle, false, false);
        break;
    }
}

//////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////
lv_disp_t *disp;
void LVGL_Init(void)
{
    ESP_LOGI(TAG_LVGL, "Initialize LVGL library");
    lv_init();

    const int size = EXAMPLE_LCD_WIDTH * EXAMPLE_LCD_HEIGHT;
    lv_color_t *canvas = heap_caps_malloc(size * sizeof *canvas, MALLOC_CAP_SPIRAM);
    for (int i = 0; i < 2; ++i)
        strip[i] = heap_caps_malloc(LVGL_BUF_LEN * sizeof *canvas, MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL);
    finished = xSemaphoreCreateBinary();
    points = xQueueCreate(12, sizeof(lv_indev_data_t));
    assert(canvas && strip[0] && strip[1] && finished && points);
    lv_disp_draw_buf_init(&disp_buf, canvas, NULL, size);
    ESP_ERROR_CHECK(xTaskCreateWithCaps(sample_touch, "touch", 4096, NULL, 6, NULL,
                                        MALLOC_CAP_SPIRAM) == pdPASS ? ESP_OK : ESP_ERR_NO_MEM);

    ESP_LOGI(TAG_LVGL, "Register display driver to LVGL");
    lv_disp_drv_init(&disp_drv);                                                                        // Create a new screen object and initialize the associated device
    disp_drv.hor_res = EXAMPLE_LCD_WIDTH;
    disp_drv.ver_res = EXAMPLE_LCD_HEIGHT;                                                     // Horizontal pixel count
    // disp_drv.rotated = LV_DISP_ROT_90; // 图像旋转                                                            // Vertical axis pixel count
    disp_drv.flush_cb = example_lvgl_flush_cb;                                                          // Function : copy a buffer's content to a specific area of the display
    disp_drv.drv_update_cb = example_lvgl_port_update_callback;                                         // Function : Rotate display and touch, when rotated screen in LVGL. Called when driver parameters are updated.
    disp_drv.draw_buf = &disp_buf;                                                                      // LVGL will use this buffer(s) to draw the screens contents
    disp_drv.user_data = panel_handle;
    ESP_LOGI(TAG_LVGL,"Register display indev to LVGL");                                                  // Custom display driver user data
    disp = lv_disp_drv_register(&disp_drv);

    const esp_lcd_panel_io_callbacks_t cbs = {
        .on_color_trans_done = example_lvgl_flush_ready_callback,
    };
    ESP_ERROR_CHECK(esp_lcd_panel_io_register_event_callbacks(panel_io_handle, &cbs, &disp_drv));

    lv_indev_drv_init ( &indev_drv );
    indev_drv.type = LV_INDEV_TYPE_POINTER;
    indev_drv.disp = disp;
    indev_drv.read_cb = example_touchpad_read;
    indev_drv.user_data = tp;
    lv_indev_t *input = lv_indev_drv_register(&indev_drv);
    lv_timer_set_period(input->driver->read_timer, 15);

    /********************* LVGL *********************/
    ESP_LOGI(TAG_LVGL, "Install LVGL tick timer");
    // Tick interface for LVGL (using esp_timer to generate 2ms periodic event)
    const esp_timer_create_args_t lvgl_tick_timer_args = {
        .callback = &example_increase_lvgl_tick,
        .name = "lvgl_tick"
    };

    esp_timer_handle_t lvgl_tick_timer = NULL;
    ESP_ERROR_CHECK(esp_timer_create(&lvgl_tick_timer_args, &lvgl_tick_timer));
    ESP_ERROR_CHECK(esp_timer_start_periodic(lvgl_tick_timer, EXAMPLE_LVGL_TICK_PERIOD_MS * 1000));

}
