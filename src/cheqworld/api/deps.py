"""FastAPI dependencies. Routes open one transaction per request:

    async with engine.begin() as conn:   # commits on success, rolls back on any exception
        ...
"""

from typing import Annotated

from fastapi import Depends, Request

from cheqworld.config import Settings
from cheqworld.config_files import AlertRules, SourceConfig, Taxonomy
from cheqworld.db import Engine
from cheqworld.ingestion.pipeline import PipelineContext


def get_engine(request: Request) -> Engine:
    return request.app.state.engine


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
    return PipelineContext(engine=s.engine, settings=s.settings, taxonomy=s.taxonomy)


DB = Annotated[Engine, Depends(get_engine)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
Rules = Annotated[AlertRules, Depends(get_rules)]
Registry = Annotated[dict[str, SourceConfig], Depends(get_registry)]
Ctx = Annotated[PipelineContext, Depends(get_ctx)]
TaxonomyDep = Annotated[Taxonomy, Depends(get_taxonomy)]
