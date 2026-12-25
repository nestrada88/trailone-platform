
from __future__ import annotations

from typing import Annotated, Any, Literal, Optional
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from app.services.gpx_processing import MAX_ELEVATION_M, MIN_ELEVATION_M


DistanceMethod = Literal['auto', 'geodesic', 'haversine']


def _refuse_digit_separators(value: Any) -> Any:
    if isinstance(value, str) and '_' in value:
        raise ValueError("a number cannot contain '_'")
    return value


# Text sent for a number, as every form field is: pydantic reads '1_0' as 10.
_PLAIN = BeforeValidator(_refuse_digit_separators)
PlainFloat = Annotated[float, _PLAIN]


class PointPayload(BaseModel):
    # A misspelled optional field ('elev') would otherwise change the result unnoticed.
    model_config = ConfigDict(extra='forbid')

    latitude: PlainFloat = Field(..., ge=-90, le=90)
    longitude: PlainFloat = Field(..., ge=-180, le=180)
    # The same range as the track points of a file.
    elevation: Optional[Annotated[float, Field(ge=MIN_ELEVATION_M, le=MAX_ELEVATION_M), _PLAIN]] = None


class DistanceRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    point1: PointPayload
    point2: PointPayload
    distance_method: DistanceMethod = Field(default='auto')
    dataset_size: Optional[Annotated[int, Field(ge=2), _PLAIN]] = None


class ElevationStatistics(BaseModel):
    total_ascent: float
    total_descent: float
    max_elevation: float
    min_elevation: float
    elevation_range: float


class TrackMeasure(BaseModel):
    total_distance_m: float  # 3D, summed within segments (as the markers are placed)
    gap_distance_m: float  # 3D distance across segment gaps; excluded from the total


class DistanceSummary(BaseModel):
    auto_method: Literal['geodesic', 'haversine']  # what 'auto' resolves to for this track
    gap_count: int
    haversine: TrackMeasure
    geodesic: TrackMeasure | None = None  # None above 50,000 points (computed at generation)


class SourcePoint(BaseModel):
    latitude: float
    longitude: float
    elevation: float | None = None


class SourceBounds(BaseModel):
    min_latitude: float
    min_longitude: float
    max_latitude: float
    max_longitude: float


class SourceTimes(BaseModel):
    points_with_time: int
    first: str  # ISO 8601 UTC ('Z'); a time without offset is read as UTC
    last: str
    backward_steps: int  # timed points earlier than the timed point before them


class AnalyzeResponse(BaseModel):
    tracks: int
    segments: int
    total_points: int
    elevation_statistics: ElevationStatistics | None = None  # None: no elevation data
    points_with_elevation: int
    source_waypoints: int
    start_point: SourcePoint
    end_point: SourcePoint
    bounds: SourceBounds
    time: SourceTimes | None = None  # None: no point has a time
    distance: DistanceSummary
    limits: GenerationLimits


class GenerationLimits(BaseModel):
    """Server settings the Configure estimate needs (TRAILONE_* overrides included)."""
    max_generated_waypoints: int
    reverse_geocode_max_waypoints: int
    reverse_geocode_time_budget_s: float
    reverse_geocode_min_interval_s: float


class DistanceResponse(BaseModel):
    distance_m: float
    distance_km: float
    distance_method_used: DistanceMethod | Literal['geodesic', 'haversine']
