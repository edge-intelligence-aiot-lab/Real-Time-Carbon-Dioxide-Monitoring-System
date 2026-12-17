-- Run on the Pi as the MariaDB administrator. Existing readings are preserved.
USE co2_monitoring;
CREATE TABLE IF NOT EXISTS saved_readings (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    request_id CHAR(36) NOT NULL UNIQUE,
    reading_id BIGINT UNSIGNED NOT NULL,
    label VARCHAR(120) NOT NULL,
    note VARCHAR(1000) NOT NULL,
    snapshot_json LONGTEXT NOT NULL,
    saved_at DATETIME NOT NULL
);
GRANT SELECT, INSERT ON co2_monitoring.saved_readings TO 'co2_dashboard'@'127.0.0.1';
