#pragma once
#include <stdbool.h>
#include "sensor_data.h"
typedef struct {
    float co2, temperature, humidity, pm25;
    bool has_co2, has_temperature, has_humidity, has_pm25;
    TickType_t received_at;
} inlet_display_t;
extern QueueHandle_t inlet_display_samples;
