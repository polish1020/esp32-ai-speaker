idf_component_register(SRCS "rescue.c" "../../main/update_policy.c" "../../main/ota_cache.c"
    INCLUDE_DIRS "../../main"
    PRIV_REQUIRES app_update nvs_flash esp_wifi esp_netif esp_event esp_timer esp-tls
                  mbedtls json fatfs esp_driver_sdmmc sdmmc)
