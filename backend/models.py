"""Pydantic v2 request/response schemas and cross-field validators for ContractMesh."""

from typing import Literal
from pydantic import BaseModel, Field, model_validator

LayerType = Literal["database", "api", "frontend"]
NodeType = Literal["table", "endpoint", "component", "hook"]
AgentType = Literal["database_agent", "backend_agent", "frontend_agent", "planning_agent"]
RelationType = Literal["reads_table", "writes_table", "calls_endpoint", "renders_type", "foreign_key", "depends_on"]
PlanStatus = Literal["DRAFT", "ANALYZED", "APPROVED", "EXECUTING", "VERIFIED", "ROLLED_BACK", "REJECTED"]
ChangeOperation = Literal[
    "add_field",
    "remove_field",
    "rename_field",
    "change_type",
    "make_required",
    "make_optional",
]


class FieldSpec(BaseModel):
    type: str = Field(..., min_length=1, max_length=64)
    required: bool = True
    nullable: bool = False
    default: str | None = None
    primary_key: bool = False
    foreign_key: str | None = None


class ContractNodeCreate(BaseModel):
    node_key: str = Field(..., min_length=2, max_length=100, pattern=r"^[a-zA-Z0-9_.:/\s-]+$")
    layer: LayerType
    node_type: NodeType
    owner_agent: AgentType
    fields: dict[str, FieldSpec] = Field(default_factory=dict)
    source_file: str = Field(default="", max_length=200)
    historical_failure_rate: float = Field(default=0.05, ge=0.0, le=1.0)


class ContractEdgeCreate(BaseModel):
    source_node_key: str = Field(..., min_length=2, max_length=100)
    target_node_key: str = Field(..., min_length=2, max_length=100)
    relation_type: RelationType
    contract_fields: list[str] = Field(default_factory=list)


class AppCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    description: str = Field(..., min_length=4, max_length=500)
    stack_summary: str = Field(..., min_length=2, max_length=200)
    nodes: list[ContractNodeCreate] = Field(default_factory=list)
    edges: list[ContractEdgeCreate] = Field(default_factory=list)


class CodeIngestRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    description: str = Field(default="Parsed from multi-layer source bundle.", min_length=3, max_length=500)
    stack_summary: str = Field(default="SQLite/SQL + FastAPI/Pydantic + TypeScript", min_length=2, max_length=200)
    schema_sql: str = Field(..., min_length=10, max_length=60000)
    api_py: str = Field(..., min_length=10, max_length=60000)
    frontend_ts: str = Field(..., min_length=10, max_length=60000)


class ProposedChange(BaseModel):
    target_node_key: str = Field(..., min_length=2, max_length=100)
    operation: ChangeOperation
    field_name: str = Field(..., min_length=1, max_length=64, pattern=r"^[a-zA-Z_][a-zA-Z0-9_]*$")
    new_field_name: str | None = Field(default=None, min_length=1, max_length=64, pattern=r"^[a-zA-Z_][a-zA-Z0-9_]*$")
    new_type: str | None = Field(default=None, min_length=1, max_length=64)
    required: bool | None = None
    default_value: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def validate_operation_requirements(self) -> "ProposedChange":
        if self.operation == "rename_field" and not self.new_field_name:
            raise ValueError("rename_field requires new_field_name")
        if self.operation in {"add_field", "change_type"} and not self.new_type:
            raise ValueError(f"{self.operation} requires new_type")
        return self


class ChangePlanCreate(BaseModel):
    app_id: str = Field(..., min_length=2, max_length=100)
    title: str = Field(..., min_length=3, max_length=140)
    prompt_intent: str = Field(..., min_length=5, max_length=1000)
    proposing_agent: AgentType = "backend_agent"
    base_snapshot_version: int = Field(..., ge=1)
    proposed_changes: list[ProposedChange] = Field(..., min_length=1, max_length=25)


class PlanTransitionRequest(BaseModel):
    target_status: PlanStatus
    actor: str = Field(default="engineer", min_length=2, max_length=64)
    note: str = Field(default="", max_length=400)
    expected_snapshot_version: int | None = Field(default=None, ge=1)


class MLWhatIfRequest(BaseModel):
    blast_radius_count: int = Field(..., ge=0, le=100)
    breaking_changes: int = Field(..., ge=0, le=50)
    warning_changes: int = Field(default=0, ge=0, le=50)
    cross_layer_hops: int = Field(..., ge=0, le=3)
    touches_database: bool = False
    touches_api: bool = True
    touches_frontend: bool = False
    field_removals_or_renames: int = Field(default=0, ge=0, le=50)
    type_changes: int = Field(default=0, ge=0, le=50)
    nullable_to_required: int = Field(default=0, ge=0, le=20)
    type_narrowing_count: int = Field(default=0, ge=0, le=20)
    fk_fan_in: int = Field(default=0, ge=0, le=20)
    avg_node_failure_rate: float = Field(default=0.08, ge=0.0, le=1.0)
    max_fan_in: int = Field(default=2, ge=0, le=50)
