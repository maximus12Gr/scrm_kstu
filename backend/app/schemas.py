from datetime import datetime

from pydantic import AliasPath, BaseModel, ConfigDict, Field
from pydantic import model_validator


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class SignalBoundsRequest(BaseModel):
    min_green_s: float = Field(15, ge=1, le=300)
    max_green_s: float = Field(60, ge=1, le=300)

    @model_validator(mode="after")
    def validate_bounds(self):
        if self.min_green_s > self.max_green_s:
            raise ValueError("Минимальное время зелёного не может быть больше максимального.")
        return self


class StartRequest(BaseModel):
    scenario: str = Field("S1", examples=["S1"])
    seed: int = Field(42, ge=0, description="Одинаковый seed — одинаковый результат")
    mode: str = Field("fixed", examples=["fixed"])
    speed: int = Field(1, examples=[1, 5, 10])
    green_wave_corridor: list[str] | None = Field(None, min_length=2, max_length=9)


class SpeedRequest(BaseModel):
    speed: int = Field(..., examples=[1, 5, 10])


class NodeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    code: str
    type: str
    x: float
    y: float
    side: str | None = None


class RoadOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    code: str
    from_node: str
    to_node: str
    length_m: float
    speed_limit_kmh: float
    capacity_veh: int
    status: str
    kind: str


class NetworkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    version: int
    loaded_at: datetime
    turn_probabilities: dict
    signal_defaults: dict
    green_wave: dict | None = Field(default=None, validation_alias=AliasPath("raw", "green_wave"))
    pedestrian_defaults: dict | None = Field(
        default=None, validation_alias=AliasPath("raw", "pedestrian_defaults")
    )
    nodes: list[NodeOut]
    roads: list[RoadOut]


class ScenarioOut(BaseModel):
    code: str
    name: str
    duration_s: float
    description: str = ""
    demo: bool = False


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    network_id: int
    scenario: str
    mode: str
    seed: int
    status: str
    speed: int
    model_time_s: float
    duration_s: float
    started_by: str | None
    created_at: datetime
    finished_at: datetime | None
    summary: dict | None
    green_wave: dict | None = Field(default=None, validation_alias=AliasPath("summary", "green_wave"))


class RunStateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    model_time_s: float
    state: dict


class MetricPointOut(BaseModel):
    time_s: float
    queue_vehicles: float | None
    avg_wait_s: float | None
    avg_speed_kmh: float | None
    throughput_veh_h: float | None


class RunMetricsOut(BaseModel):
    run: RunOut
    points: list[MetricPointOut]


class ComparisonRequest(BaseModel):
    run_ids: list[int] = Field(min_length=3, max_length=3)

    @model_validator(mode="after")
    def distinct_runs(self):
        if len(set(self.run_ids)) != 3 or any(value <= 0 for value in self.run_ids):
            raise ValueError("Укажите три разных положительных ID запусков.")
        return self


class ComparisonValuesOut(BaseModel):
    queue_vehicles: float | None
    avg_wait_s: float | None
    avg_speed_kmh: float | None
    throughput_veh_h: float | None


class ComparisonRowOut(BaseModel):
    run: RunOut
    metrics: ComparisonValuesOut
    completed_trips: int | None
    coverage_s: dict[str, float]


class ComparisonOut(BaseModel):
    network_id: int
    scenario: str
    seed: int
    signature: str
    start_s: float
    end_s: float
    horizon: float
    rows: list[ComparisonRowOut]
    warnings: list[str]


class SeriesRequest(BaseModel):
    scenario: str = Field("S2", examples=["S2"])
    modes: list[str] = Field(default_factory=lambda: ["fixed", "adaptive", "coordinated"],
                             description="Режимы светофоров для сравнения")
    seed_start: int = Field(42, ge=0, le=1_000_000_000,
                            description="Первый seed; прогоны получают seed, seed+1, …")
    runs: int = Field(5, ge=1, le=10, description="Сколько раз прогнать каждый режим (разные потоки)")
    duration_s: int = Field(600, ge=60, le=3600, description="Модельное время одного прогона, с")
