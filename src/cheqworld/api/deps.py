from typing import Annotated

from fastapi import Depends, Request

from cheqworld.config import Settings
from cheqworld.config_files import AlertRules, SourceConfig, Taxonomy
from cheqworld.db import Database
from cheqworld.ingestion.pipeline import PipelineContext


def get_db(request: Request) -> Database:
    return request.app.state.db


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_rules(request: Request) -> AlertRules:
    return request.app.state.alert_rules


def get_registry(request: Request) -> dict[str, SourceConfig]:
    return request.app.state.source_registry


def get_taxonomy(request: Request) -> Taxonomy:
    return request.app.state.taxonomy


def get_ctx(request: Request) -> PipelineContext:
    s = request.app.state
    return PipelineContext(db=s.db, settings=s.settings, taxonomy=s.taxonomy)


DB = Annotated[Database, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
Rules = Annotated[AlertRules, Depends(get_rules)]
Registry = Annotated[dict[str, SourceConfig], Depends(get_registry)]
Ctx = Annotated[PipelineContext, Depends(get_ctx)]


def clean(doc: dict | None) -> dict | None:
    """Rename Mongo `_id` to `id` for API output."""
    if doc is None:
        return None
    if "_id" in doc:
        doc = {"id": doc["_id"], **{k: v for k, v in doc.items() if k != "_id"}}
    return doc
