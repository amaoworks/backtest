from typing import Any, Literal

from pydantic import BaseModel

from backtest.strategies.parameters import Period
from backtest.strategies.registry import SummaryPart, strategies
from backtest.strategies.schemas import StrategyId


class ParameterChoice(BaseModel):
    value: str
    label: str


class CatalogParameter(BaseModel):
    key: str
    label: str
    type: Literal["integer", "number", "enum"]
    default: int | float | str
    min: int | float | None = None
    max: int | float | None = None
    step: int | float | None = None
    choices: list[ParameterChoice] | None = None


class CatalogRule(BaseModel):
    expr: str
    message: str


class CatalogStrategy(BaseModel):
    id: StrategyId
    name: str
    periods: list[Period]
    description: str
    params: list[CatalogParameter]
    rules: list[CatalogRule]
    editor: str | None = None
    default_params: dict[str, object] | None = None
    params_schema: dict[str, object] | None = None
    summary: list[SummaryPart] | None = None
    preset_name: str | None = None


def _parameter(key: str, schema: dict[str, Any], default: Any) -> CatalogParameter:
    common = {"key": key, "label": schema["title"], "default": default}
    if "enum" in schema:
        labels = schema.get("choice_labels", {})
        return CatalogParameter(
            **common,
            type="enum",
            choices=[
                ParameterChoice(value=value, label=labels.get(value, value))
                for value in schema["enum"]
            ],
        )
    kind = schema["type"]
    if kind not in {"integer", "number"}:
        raise ValueError(f"策略参数 {key} 需要指定专用编辑器。")
    return CatalogParameter(
        **common,
        type=kind,
        min=schema["minimum"],
        max=schema["maximum"],
        step=schema.get("multipleOf", 1 if kind == "integer" else None),
    )


def strategy_catalog() -> list[CatalogStrategy]:
    catalog = []
    for definition in strategies().values():
        schema = definition.parameter_model.model_json_schema()
        defaults = (
            definition.default_params or definition.parameter_model()
        ).model_dump(mode="json")
        extra: dict[str, Any] = {}
        if definition.editor:
            extra = {
                "editor": definition.editor,
                "params_schema": schema,
                "default_params": defaults,
            }
        if definition.summary:
            extra["summary"] = list(definition.summary)
        if definition.preset_name:
            extra["preset_name"] = definition.preset_name
        catalog.append(
            CatalogStrategy(
                id=definition.id,
                name=definition.name,
                periods=list(definition.periods),
                description=definition.description,
                params=[]
                if definition.editor
                else [
                    _parameter(key, field, defaults[key])
                    for key, field in schema["properties"].items()
                ],
                rules=[
                    CatalogRule(**rule.catalog())
                    for rule in definition.parameter_model.parameter_rules
                ],
                **extra,
            )
        )
    return catalog
