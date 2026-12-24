
from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field


DistanceMethod = Literal['auto', 'geodesic', 'haversine']


class PointPayload(BaseModel):
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)
    elevation: Optional[float] = Field(default=None, allow_inf_nan=False)


class DistanceRequest(BaseModel):
    point1: PointPayload
    point2: PointPayload
    distance_method: DistanceMethod = Field(default='auto')
    dataset_size: Optional[int] = Field(default=None, ge=2)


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
    waypoints_generated: Optional[int] = None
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
