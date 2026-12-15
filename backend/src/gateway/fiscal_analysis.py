"""财政史表格的确定性计算。保留可复算的输入和证据定位。"""

from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Annotated, Literal

from pydantic import BaseModel, Field, HttpUrl, StringConstraints

Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Amount = Annotated[Decimal, Field(max_digits=24, decimal_places=8, allow_inf_nan=False)]


class FiscalSource(BaseModel):
    evidence_id: Label
    url: HttpUrl
    row: Label
    column: Label


class FiscalMeasure(BaseModel):
    indicator: Label
    unit: Label
    currency_system: Label
    basis: Label
    coverage: Label
    period: Label
    period_kind: Label


class FiscalValue(BaseModel):
    label: Label
    value: Amount | None
    measure: FiscalMeasure
    source: FiscalSource


class FiscalResult(BaseModel):
    status: Literal["calculated", "matched", "mismatch", "blocked"]
    formula: str | None = None
    result: Decimal | None = None
    result_unit: str | None = None
    reported: Decimal | None = None
    difference: Decimal | None = None
    tolerance: Decimal | None = None
    issues: list[str] = Field(default_factory=list)
    inputs: list[FiscalValue]


_COMPARABLE_FIELDS = {
    "indicator": "指标",
    "unit": "单位",
    "currency_system": "币制",
    "basis": "统计口径",
    "coverage": "统计范围",
    "period_kind": "期间类型",
}
_UNKNOWN = {"未知", "不详", "不明", "未记录", "未注明", "-", "unknown", "n/a"}


def _comparability(inputs: list[FiscalValue], *, same_period: bool) -> list[str]:
    fields = {**_COMPARABLE_FIELDS, **({"period": "时期"} if same_period else {})}
    issues = []
    if any(item.value is None for item in inputs):
        issues.append("有缺失读数，缺失值不能按零处理。")
    for field, label in fields.items():
        values = {getattr(item.measure, field) for item in inputs}
        if any(value.casefold() in _UNKNOWN for value in values):
            issues.append(f"{label}缺少可核对的定义。")
        elif len(values) > 1:
            issues.append(f"{label}不一致。")
    if not same_period and any(item.measure.period.casefold() in _UNKNOWN for item in inputs):
        issues.append("时期缺少可核对的定义。")
    return issues


def _duplicate_cells(inputs: list[FiscalValue]) -> bool:
    cells = {(str(item.source.url), item.source.row, item.source.column) for item in inputs}
    return len(cells) != len(inputs)


def _known_value(item: FiscalValue) -> Decimal:
    assert item.value is not None
    return item.value


def compare_fiscal_values(baseline: FiscalValue, target: FiscalValue, operation: Literal["difference", "growth_percent", "ratio"]) -> FiscalResult:
    inputs = [baseline, target]
    issues = _comparability(inputs, same_period=False)
    if _duplicate_cells(inputs):
        issues.append("对比两项引用了同一个表格单元格。")
    if operation != "difference" and baseline.value == 0:
        issues.append("基期读数为零，无法计算比值或增长率。")
    if issues:
        return FiscalResult(status="blocked", issues=issues, inputs=inputs)

    with localcontext(prec=50):
        first = _known_value(baseline)
        second = _known_value(target)
        if operation == "difference":
            formula, value, unit = "对比期 − 基期", second - first, target.measure.unit
        elif operation == "ratio":
            formula, value, unit = "对比期 ÷ 基期", second / first, "倍"
        else:
            formula, value, unit = "(对比期 − 基期) ÷ 基期 × 100", (second - first) / first * 100, "%"
        if operation != "difference":
            value = value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
    return FiscalResult(status="calculated", formula=formula, result=value, result_unit=unit, inputs=inputs)


def verify_fiscal_total(
    components: list[FiscalValue],
    reported: FiscalValue,
    tolerance: Decimal,
    components_are_disjoint: bool,
) -> FiscalResult:
    inputs = [*components, reported]
    issues = _comparability(inputs, same_period=True)
    if not components_are_disjoint:
        issues.append("缺少各分项互不重叠的依据。")
    if _duplicate_cells(inputs):
        issues.append("分项或原载合计重复引用了同一表格单元格。")
    if issues:
        return FiscalResult(status="blocked", issues=issues, inputs=inputs)

    with localcontext(prec=50):
        result = sum((_known_value(item) for item in components), Decimal(0))
        reported_value = _known_value(reported)
        difference = result - reported_value
    return FiscalResult(
        status="matched" if abs(difference) <= tolerance else "mismatch",
        formula="重算合计 = 各分项之和，差额 = 重算合计 − 原载合计",
        result=result,
        result_unit=reported.measure.unit,
        reported=reported_value,
        difference=difference,
        tolerance=tolerance,
        inputs=inputs,
    )
