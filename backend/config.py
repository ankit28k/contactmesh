"""Environment configuration and safety limits for ContractMesh."""

from dataclasses import dataclass
import os
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    app_name: str = "ContractMesh"
    app_version: str = "2.0.0"
    db_path: str = os.getenv(
        "CONTRACTMESH_DB_PATH",
        str(Path(__file__).resolve().parent.parent / "data" / "contractmesh.db"),
    )
    log_level: str = os.getenv("CONTRACTMESH_LOG_LEVEL", "INFO")
    max_changes_per_plan: int = int(os.getenv("CONTRACTMESH_MAX_CHANGES", "25"))
    max_graph_nodes: int = int(os.getenv("CONTRACTMESH_MAX_NODES", "200"))
    max_code_bytes: int = int(os.getenv("CONTRACTMESH_MAX_CODE_BYTES", "100000"))
    request_timeout_seconds: float = float(os.getenv("CONTRACTMESH_TIMEOUT_SEC", "15.0"))
    cors_origins: str = os.getenv(
        "CONTRACTMESH_CORS_ORIGINS", "http://localhost:8000,http://127.0.0.1:8000"
    )


def get_settings() -> Settings:
    return Settings()
