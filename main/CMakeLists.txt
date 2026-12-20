file(GLOB_RECURSE board_src "vendor/*.c")
idf_component_register(SRCS "main.c" "session.c" "control.c" "voice.c" "duplex.c" "device_tools.c" ${board_src}
    INCLUDE_DIRS "." "vendor/LCD_Driver" "vendor/LCD_Driver/esp_lcd_st77916"
    "vendor/Touch_Driver" "vendor/Touch_Driver/esp_lcd_touch" "vendor/EXIO" "vendor/LVGL_Driver"
    EMBED_TXTFILES "../.local/device.crt" "../.local/device.key" "../.local/token")
