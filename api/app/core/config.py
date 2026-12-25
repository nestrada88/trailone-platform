
from functools import lru_cache
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = Field(default='TrailOne GPX API')
    app_version: str = Field(default='1.0.0')
    debug: bool = Field(default=False)
    log_level: str = Field(default='INFO')
    max_upload_size_bytes: int = Field(default=20 * 1024 * 1024)
    # Whole request body, refused with 413 before it is read. Leaves 1 MiB for
    # multipart encoding; keep equal to client_max_body_size in frontend/nginx.conf.
    max_request_body_bytes: int = Field(default=21 * 1024 * 1024, gt=0)
    # Track points, waypoints and route points together.
    max_points: int = Field(default=200_000)
    # XML elements of every kind. A 20 MiB recording with heart rate, cadence and
    # temperature on every point has about 650,000.
    max_elements: int = Field(default=1_000_000, gt=0)
    # Waypoints one generate-waypoints request may create (markers + 5 fixed points).
    max_generated_waypoints: int = Field(default=5000, ge=5)
    # GPX files processed at once per process, from parsing to export (a 200,000-point
    # file needs about 700 MB at its peak); further requests wait up to
    # parse_wait_timeout_s, then get 503.
    max_concurrent_parses: int = Field(default=2, ge=1)
    parse_wait_timeout_s: float = Field(default=30, gt=0)

    # Opt-in reverse geocoding (Nominatim) of generated waypoints.
    reverse_geocode_url: str = Field(default='https://nominatim.openstreetmap.org/reverse')
    reverse_geocode_user_agent: str = Field(
        default='TrailOne-GPX-Platform/1.0 (+https://github.com/nestrada88/trailone-platform)'
    )
    reverse_geocode_accept_language: str = Field(default='')
    reverse_geocode_timeout_s: float = Field(default=10.0, gt=0, le=60)
    reverse_geocode_min_interval_s: float = Field(default=1.0, ge=0)
    reverse_geocode_max_attempts: int = Field(default=3, ge=1, le=5)
    reverse_geocode_cache_size: int = Field(default=2048, ge=0)
    reverse_geocode_max_waypoints: int = Field(default=200, ge=1)
    # Geocoding requests in progress at once per process; more are refused with 429.
    reverse_geocode_max_concurrent: int = Field(default=1, ge=1)
    # Must stay below the reverse proxy read timeout (frontend/nginx.conf: 300 s).
    reverse_geocode_time_budget_s: float = Field(default=240.0, gt=0)

    model_config = SettingsConfigDict(
        env_file='.env',
        env_prefix='TRAILONE_',
        case_sensitive=False,
        extra='ignore',
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
