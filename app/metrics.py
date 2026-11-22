from prometheus_client import Counter, Gauge, Histogram


REQUESTS = Counter(
    "service_http_requests_total",
    "HTTP requests handled by the service.",
    ["service", "method", "route", "status"],
)
REQUEST_LATENCY = Histogram(
    "service_http_request_duration_seconds",
    "HTTP request duration in seconds.",
    ["service", "method", "route"],
)
SERVICE_HEALTH = Gauge(
    "service_health",
    "Whether the service is alive (1) or unavailable (0).",
    ["service"],
)
RATE_LIMITED_REQUESTS = Counter(
    "service_http_rate_limited_total",
    "HTTP requests rejected by the per-source rate limiter.",
    ["service", "source_ip"],
)
SECURITY_EVENTS = Counter(
    "service_security_events_total",
    "Number of security attack attempts detected.",
    ["service", "threat", "source_ip"],
)

INGESTED_READINGS = Counter(
    "temperature_readings_ingested_total",
    "Number of accepted temperature readings.",
    ["service"],
)
SENSOR_READINGS_SENT = Counter(
    "temperature_readings_sent_total",
    "Number of temperature readings sent by the sensor.",
    ["device_id"],
)
TEMPERATURE_AVERAGE_CELSIUS = Gauge(
    "temperature_average_celsius",
    "Average stored temperature in degrees Celsius.",
    ["service"],
)
SENSOR_REPUTATION_SCORE = Gauge(
    "sensor_reputation_score",
    "Reputation score of the sensor device (0-100).",
    ["device_id"],
)
