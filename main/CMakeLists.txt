file(GLOB_RECURSE board_src "vendor/*.c")
idf_component_register(SRCS "main.c" "dial.c" "caption_font.c" "session.c" "control.c" "voice.c" "duplex.c" "local.c" "echo.c" "local_asr.c" "local_tts.c" "tts_frame.c" "esp_claw/agent.c" "device_tools.c" "ops.c" "ota_cache.c" "update_policy.c" ${board_src}
    EMBED_FILES "fonts/caption.2bpp"
    INCLUDE_DIRS "." "vendor/LCD_Driver" "vendor/LCD_Driver/esp_lcd_st77916"
    "vendor/Touch_Driver" "vendor/Touch_Driver/esp_lcd_touch" "vendor/EXIO" "vendor/LVGL_Driver")

# One-time, private migration build. Ordinary upgrades use the signed NVS copy.
if(BOX_LINK_FILE)
    target_add_binary_data(${COMPONENT_LIB} "${BOX_LINK_FILE}" TEXT RENAME_TO box_link_json)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE BOX_ENROLL=1)
endif()
