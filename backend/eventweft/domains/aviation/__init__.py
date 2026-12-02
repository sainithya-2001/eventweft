"""Aviation adapter and calibration (Tasks 6 and 10)."""
from eventweft.domains.aviation.adapter import (
    AdapterError,
    AdapterOutput,
    AdapterParams,
    ChainBreak,
    DataQuality,
    Dependency,
    Entity,
    Fate,
    FlightAnnotation,
    PositionStatus,
    build,
    build_model,
    check_dependency_endpoints,
)

__all__ = [
    "AdapterError",
    "AdapterOutput",
    "AdapterParams",
    "ChainBreak",
    "DataQuality",
    "Dependency",
    "Entity",
    "Fate",
    "FlightAnnotation",
    "PositionStatus",
    "build",
    "build_model",
    "check_dependency_endpoints",
]
