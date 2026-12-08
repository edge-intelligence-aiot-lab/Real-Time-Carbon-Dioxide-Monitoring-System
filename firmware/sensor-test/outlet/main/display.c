#include <stdio.h>
#include <stdbool.h>
#include "sensor_data.h"
#include "remote_data.h"
#include <stdint.h>
#include <string.h>
#include "driver/gpio.h"
#include "driver/spi_master.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#define LCD_DC GPIO_NUM_26
#define LCD_RESET GPIO_NUM_25
static spi_device_handle_t lcd;

static void transfer(const void *data, size_t bytes, int is_data)
{
    ESP_ERROR_CHECK(gpio_set_level(LCD_DC, is_data));
    spi_transaction_t transaction = {
        .length = bytes * 8,
        .tx_buffer = data,
    };
    ESP_ERROR_CHECK(spi_device_polling_transmit(lcd, &transaction));
}

static void command(uint8_t code, const uint8_t *data, size_t length)
{
    transfer(&code, 1, 0);
    if (length > 0) {
        transfer(data, length, 1);
    }
}

static void read_register(uint8_t address)
{
    uint8_t response[4] = {0};
    ESP_ERROR_CHECK(spi_device_acquire_bus(lcd, portMAX_DELAY));
    ESP_ERROR_CHECK(gpio_set_level(LCD_DC, 0));
    spi_transaction_t request = {
        .length = 8,
        .tx_buffer = &address,
        .flags = SPI_TRANS_CS_KEEP_ACTIVE,
    };
    ESP_ERROR_CHECK(spi_device_polling_transmit(lcd, &request));
    ESP_ERROR_CHECK(gpio_set_level(LCD_DC, 1));
    spi_transaction_t read = {
        .rxlength = sizeof(response) * 8,
        .rx_buffer = response,
    };
    ESP_ERROR_CHECK(spi_device_polling_transmit(lcd, &read));
    spi_device_release_bus(lcd);
    ESP_LOGI("lcd_id", "Register 0x%02X: %02X %02X %02X %02X (first byte may be dummy)",
             address, response[0], response[1], response[2], response[3]);
}

static void rectangle(int x, int y, int width, int height, uint16_t color)
{
    // Rotate all drawing 180 degrees for the fixed enclosure mounting.
    // Keep the verified controller orientation and 320x240 address window.
    x = 320 - x - width;
    y = 240 - y - height;
    uint8_t columns[] = {x >> 8, x & 255, (x + width - 1) >> 8, (x + width - 1) & 255};
    uint8_t rows[] = {y >> 8, y & 255, (y + height - 1) >> 8, (y + height - 1) & 255};
    command(0x2a, columns, sizeof(columns));
    command(0x2b, rows, sizeof(rows));
    command(0x2c, NULL, 0);
    uint8_t pixels[640];
    for (int i = 0; i < width; i++) {
        pixels[2 * i] = color >> 8;
        pixels[2 * i + 1] = color & 255;
    }
    for (int row = 0; row < height; row++) {
        transfer(pixels, width * 2, 1);
    }
}

static const char letters[] = "0123456789ACDEGHILMNOPRSTUW.-%/ V";
static const uint8_t glyphs[][5] = {
    {0x3e,0x51,0x49,0x45,0x3e},
    {0x0,0x42,0x7f,0x40,0x0},
    {0x42,0x61,0x51,0x49,0x46},
    {0x21,0x41,0x45,0x4b,0x31},
    {0x18,0x14,0x12,0x7f,0x10},
    {0x27,0x45,0x45,0x45,0x39},
    {0x3c,0x4a,0x49,0x49,0x30},
    {0x1,0x71,0x9,0x5,0x3},
    {0x36,0x49,0x49,0x49,0x36},
    {0x6,0x49,0x49,0x29,0x1e},
    {0x7e,0x11,0x11,0x11,0x7e},
    {0x3e,0x41,0x41,0x41,0x22},
    {0x7f,0x41,0x41,0x22,0x1c},
    {0x7f,0x49,0x49,0x49,0x41},
    {0x3e,0x41,0x49,0x49,0x7a},
    {0x7f,0x8,0x8,0x8,0x7f},
    {0x0,0x41,0x7f,0x41,0x0},
    {0x7f,0x40,0x40,0x40,0x40},
    {0x7f,0x2,0xc,0x2,0x7f},
    {0x7f,0x4,0x8,0x10,0x7f},
    {0x3e,0x41,0x41,0x41,0x3e},
    {0x7f,0x9,0x9,0x9,0x6},
    {0x7f,0x9,0x19,0x29,0x46},
    {0x46,0x49,0x49,0x49,0x31},
    {0x1,0x1,0x7f,0x1,0x1},
    {0x3f,0x40,0x40,0x40,0x3f},
    {0x3f,0x40,0x38,0x40,0x3f},
    {0x0,0x60,0x60,0x0,0x0},
    {0x8,0x8,0x8,0x8,0x8},
    {0x63,0x13,0x8,0x64,0x63},
    {0x20,0x10,0x8,0x4,0x2},
    {0x0,0x0,0x0,0x0,0x0},
    {0x1f,0x20,0x40,0x20,0x1f},
};

static void draw_text_scaled(int x, int y, const char *message, int scale)
{
    for (const char *p = message; *p && x + 5 * scale <= 320; p++, x += 6 * scale) {
        const char *match = strchr(letters, *p);
        if (!match) continue;
        const uint8_t *glyph = glyphs[match - letters];
        for (int column = 0; column < 5; column++) {
            for (int row = 0; row < 7; row++) {
                if (glyph[column] & (1 << row)) {
                    rectangle(x + column * scale, y + row * scale, scale, scale, 0xffff);
                }
            }
        }
    }
}

static void draw_text(int x, int y, const char *message)
{
    draw_text_scaled(x, y, message, 2);
}

static void update_cell(int x, int y, const char *message, char *previous)
{
    if (strcmp(message, previous) == 0) return;
    rectangle(x, y, 108, 18, 0x1084);
    draw_text(x, y, message);
    strcpy(previous, message);
}

void display_task(void *argument)
{
    gpio_config_t pins = {
        .pin_bit_mask = (1ULL << LCD_DC) | (1ULL << LCD_RESET),
        .mode = GPIO_MODE_OUTPUT,
    };
    ESP_ERROR_CHECK(gpio_config(&pins));
    spi_bus_config_t bus = {
        .mosi_io_num = 23,
        .miso_io_num = 19,
        .sclk_io_num = 18,
        .quadwp_io_num = -1,
        .quadhd_io_num = -1,
        .max_transfer_sz = 640,
    };
    ESP_ERROR_CHECK(spi_bus_initialize(SPI2_HOST, &bus, SPI_DMA_CH_AUTO));
    spi_device_interface_config_t device = {
        .clock_speed_hz = 1000000,
        .mode = 0,
        .spics_io_num = 27,
        .queue_size = 1,
        .flags = SPI_DEVICE_HALFDUPLEX,
    };
    ESP_ERROR_CHECK(spi_bus_add_device(SPI2_HOST, &device, &lcd));
    ESP_ERROR_CHECK(gpio_set_level(LCD_RESET, 0));
    vTaskDelay(pdMS_TO_TICKS(20));
    ESP_ERROR_CHECK(gpio_set_level(LCD_RESET, 1));
    vTaskDelay(pdMS_TO_TICKS(150));
    command(0x01, NULL, 0);
    vTaskDelay(pdMS_TO_TICKS(150));
    read_register(0xd3);
    read_register(0x04);
    const uint8_t power_b[] = {0x00,0xc1,0x30};
    command(0xcf, power_b, sizeof(power_b));
    const uint8_t power_sequence[] = {0x64,0x03,0x12,0x81};
    command(0xed, power_sequence, sizeof(power_sequence));
    const uint8_t timing[] = {0x85,0x00,0x78};
    command(0xe8, timing, sizeof(timing));
    const uint8_t power_a[] = {0x39,0x2c,0x00,0x34,0x02};
    command(0xcb, power_a, sizeof(power_a));
    const uint8_t pump = 0x20;
    command(0xf7, &pump, 1);
    const uint8_t power1 = 0x23, power2 = 0x10;
    command(0xc0, &power1, 1);
    command(0xc1, &power2, 1);
    const uint8_t vcom[] = {0x3e,0x28};
    command(0xc5, vcom, sizeof(vcom));
    const uint8_t vcom2 = 0x86;
    command(0xc7, &vcom2, 1);
    const uint8_t orientation = 0x88, format = 0x55;
    command(0x36, &orientation, 1);
    command(0x3a, &format, 1);
    const uint8_t frame_rate[] = {0x00,0x18};
    command(0xb1, frame_rate, sizeof(frame_rate));
    const uint8_t display[] = {0x08,0x82,0x27};
    command(0xb6, display, sizeof(display));
    command(0x11, NULL, 0);
    vTaskDelay(pdMS_TO_TICKS(150));
    command(0x29, NULL, 0);
    vTaskDelay(pdMS_TO_TICKS(20));

    rectangle(0, 0, 320, 240, 0x1084);
    draw_text(10, 10, "CO2 SENSOR READINGS");
    draw_text(92, 40, "INLET");
    draw_text(210, 40, "OUTLET");
    const char *labels[] = {"CO2 PPM", "TEMP C", "HUM %RH", "PM2.5 UG/M3"};
    for (int row = 0; row < 4; row++) draw_text_scaled(8, 78 + row * 32, labels[row], 1);
    char previous_mass[48] = "";
    char previous[2][4][24] = {0};
    char previous_status[48] = "";
    TickType_t started = xTaskGetTickCount();
    while (true) {
        scd41_sample_t scd;
        pms5003_sample_t pm;
        inlet_display_t inlet;
        TickType_t now = xTaskGetTickCount();
        bool scd_ready = xQueuePeek(scd41_samples, &scd, 0) == pdTRUE &&
            now - scd.received_at <= pdMS_TO_TICKS(15000);
        bool pm_ready = xQueuePeek(pms5003_samples, &pm, 0) == pdTRUE &&
            now - pm.received_at <= pdMS_TO_TICKS(10000);
        bool inlet_ready = xQueuePeek(inlet_display_samples, &inlet, 0) == pdTRUE &&
            now - inlet.received_at <= pdMS_TO_TICKS(15000);
        char rows[2][4][24];
        for (int side = 0; side < 2; side++)
            for (int row = 0; row < 4; row++) strcpy(rows[side][row], "--");
        if (inlet_ready) {
            if (inlet.has_co2) snprintf(rows[0][0], 24, "%.0f", inlet.co2);
            if (inlet.has_temperature) snprintf(rows[0][1], 24, "%.1f", inlet.temperature);
            if (inlet.has_humidity) snprintf(rows[0][2], 24, "%.1f", inlet.humidity);
            if (inlet.has_pm25) snprintf(rows[0][3], 24, "%.0f", inlet.pm25);
        }
        if (scd_ready) {
            snprintf(rows[1][0], 24, "%u", (unsigned)scd.co2_ppm);
            snprintf(rows[1][1], 24, "%.1f", scd.temperature_c);
            snprintf(rows[1][2], 24, "%.1f", scd.humidity_rh);
        }
        if (now - started < pdMS_TO_TICKS(30000)) strcpy(rows[1][3], "WARMING");
        else if (pm_ready) snprintf(rows[1][3], 24, "%u", (unsigned)pm.pm25_ug_m3);
        for (int side = 0; side < 2; side++)
            for (int row = 0; row < 4; row++)
                update_cell(side == 0 ? 92 : 210, 76 + row * 32, rows[side][row], previous[side][row]);
        char mass_label[48] = "EST MASS -- G";
        if (inlet_ready && inlet.has_mass) snprintf(mass_label, sizeof(mass_label), "EST MASS %.1f G", inlet.mass);
        if (strcmp(mass_label, previous_mass) != 0) {
            rectangle(8, 208, 304, 10, 0x1084);
            draw_text_scaled(10, 208, mass_label, 1);
            strcpy(previous_mass, mass_label);
        }
        const char *status = inlet_ready ? "INLET LIVE / OUTLET LOCAL" : "INLET WAITING / OUTLET LOCAL";
        if (strcmp(status, previous_status) != 0) {
            rectangle(8, 225, 304, 10, 0x1084);
            draw_text_scaled(10, 225, status, 1);
            strcpy(previous_status, status);
        }
        vTaskDelay(pdMS_TO_TICKS(1000));
    }
}
