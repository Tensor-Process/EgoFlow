"""Explicit, working-directory-independent paths for a local project."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class LocalStorageConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    project_root: Path
    database_path: Path = Path(".egoflow/catalog.db")
    asset_directory: Path = Path(".egoflow/assets")
    busy_timeout_ms: int = Field(default=5000, strict=True, ge=0, le=2_147_483_647)
    initialization_timeout_seconds: float = Field(default=30, ge=0, le=300)

    @field_validator("project_root")
    @classmethod
    def absolute_root(cls, value: Path) -> Path:
        value = value.expanduser()
        if not value.is_absolute():
            raise ValueError("project_root must be an explicit absolute path")
        return value.resolve()

    def resolve_path(self, value: Path) -> Path:
        return (self.project_root / value.expanduser()).resolve()

    @property
    def database_file(self) -> Path:
        return self.resolve_path(self.database_path)

    @property
    def assets_directory(self) -> Path:
        return self.resolve_path(self.asset_directory)

    @model_validator(mode="after")
    def distinct_locations(self) -> "LocalStorageConfig":
        if self.database_path == Path(":memory:"):
            raise ValueError("metadata requires a real SQLite file")
        database, assets = self.database_file, self.assets_directory
        if database.is_relative_to(assets) or assets.is_relative_to(database):
            raise ValueError("database and asset directory must not overlap")
        return self
