#include <inttypes.h>
#include <stdbool.h>
#include <stdint.h>
#include <math.h>
#include <stdlib.h>
#include "sensor_data.h"
#include "sdkconfig.h"

#include "driver/gpio.h"
#include "esp_log.h"
#include "esp_rom_sys.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#define HX711_DT GPIO_NUM_32
#define HX711_SCK GPIO_NUM_33
#define HX711_CAPACITY_G 1000.0 // Installed load cell: 1 kg.

static const char *TAG = "hx711";
static portMUX_TYPE clock_lock = portMUX_INITIALIZER_UNLOCKED;

static bool read_raw(int32_t *value)
{
    TickType_t start = xTaskGetTickCount();
    while (gpio_get_level(HX711_DT) != 0) {
        if (xTaskGetTickCount() - start >= pdMS_TO_TICKS(1000)) {
            return false;
        }
        vTaskDelay(pdMS_TO_TICKS(10));
    }

    uint32_t bits = 0;
    // Keep clock-high pulses short. A high pulse over 60 us powers down the HX711.
    portENTER_CRITICAL(&clock_lock);
    for (int bit = 0; bit < 24; bit++) {
        gpio_set_level(HX711_SCK, 1);
        esp_rom_delay_us(1);
        bits = (bits << 1) | gpio_get_level(HX711_DT);
        gpio_set_level(HX711_SCK, 0);
        esp_rom_delay_us(1);
    }
    // Pulse 25 selects channel A with gain 128 for the next conversion.
    gpio_set_level(HX711_SCK, 1);
    esp_rom_delay_us(1);
    gpio_set_level(HX711_SCK, 0);
    esp_rom_delay_us(1);
    portEXIT_CRITICAL(&clock_lock);

    *value = (int32_t)bits;
    if (bits & 0x800000) {
        *value -= 0x1000000;
    }
    return true;
}

void hx711_task(void *argument)
{
    gpio_config_t clock = {
        .pin_bit_mask = 1ULL << HX711_SCK,
        .mode = GPIO_MODE_OUTPUT,
        .pull_up_en = GPIO_PULLUP_DISABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_DISABLE,
    };
    ESP_ERROR_CHECK(gpio_config(&clock));
    ESP_ERROR_CHECK(gpio_set_level(HX711_SCK, 0));
    gpio_config_t data = {
        .pin_bit_mask = 1ULL << HX711_DT,
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_DISABLE,
    };
    ESP_ERROR_CHECK(gpio_config(&data));
    char *factor_end = NULL;
    const char *factor_text = CONFIG_CO2_HX711_COUNTS_PER_GRAM;
    double factor = strtod(factor_text, &factor_end);
    bool calibrated = false;
#ifdef CONFIG_CO2_HX711_CALIBRATED
    calibrated = factor_end != factor_text &&
        *factor_end == '\0' && isfinite(factor) && fabs(factor) > 0.000001;
    if (!calibrated) ESP_LOGE(TAG, "Calibration factor invalid; mass uploads disabled.");
#endif
    ESP_LOGI(TAG, "DT=32, SCK=33. Averaging 20 samples per calibration report.");
    if (!calibrated) ESP_LOGW(TAG, "Calibration mode: raw counts only; no mass uploaded.");
    int samples = 0;
    int64_t total = 0;
    int32_t minimum = 0, maximum = 0;

    while (true) {
        int32_t raw;
        if (!read_raw(&raw)) {
            samples = 0; total = 0;
            ESP_LOGW(TAG, "No ready signal. Check 3V3, GND, DT=G32 and SCK=G33.");
        } else if (raw == 8388607 || raw == -8388608) {
            samples = 0; total = 0;
            ESP_LOGW(TAG, "ADC saturated (%" PRId32 "). Check bridge wiring, mounting and load.", raw);
        } else {
            if (samples == 0) minimum = maximum = raw;
            if (raw < minimum) minimum = raw;
            if (raw > maximum) maximum = raw;
            total += raw;
            samples++;
            if (samples == 20) {
                double mean = (double)total / samples;
                ESP_LOGI(TAG, "Calibration raw mean: %.1f | min: %" PRId32
                         " | max: %" PRId32 " | span: %" PRId32 " counts (20 samples)",
                         mean, minimum, maximum, maximum - minimum);
                if (calibrated) {
                    double mass = (mean - CONFIG_CO2_HX711_ZERO_COUNTS) / factor;
                    if (isfinite(mass) && mass >= 0 && mass <= HX711_CAPACITY_G) {
                        hx711_sample_t sample = { .mass_g = (float)mass,
                            .received_at = xTaskGetTickCount() };
                        xQueueOverwrite(hx711_samples, &sample);
                        ESP_LOGI(TAG, "Estimated mass: %.1f g (temporary calibration; not validated)", mass);
                    } else {
                        // Do not hide negative readings by silently clamping them to zero.
                        xQueueReset(hx711_samples);
                        ESP_LOGW(TAG, "Mass outside 0-1000 g or invalid: %.3f g; not uploaded.", mass);
                    }
                }
                samples = 0; total = 0;
            }
        }
        vTaskDelay(pdMS_TO_TICKS(100));
    }
}
