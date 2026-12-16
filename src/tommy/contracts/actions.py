from typing import Annotated, Literal

from pydantic import Field

from .common import (
    Coordinate,
    ElementId,
    EntityRef,
    FilterSelection,
    Identifier,
    Label,
    Provenance,
    Scope,
    ScreenId,
    Text,
    TrueFlag,
    UTCDateTime,
    WireModel,
)


class ActionBase(WireModel):
    action_id: Identifier
    label: Label
    scope: Scope
    provenance: Provenance
    expires_at: UTCDateTime
    evidence_ids: tuple[Identifier, ...] = Field(min_length=1, max_length=20)


class NavigateData(WireModel):
    screen_id: ScreenId


class OpenEntityData(WireModel):
    screen_id: ScreenId
    entity: EntityRef


class ApplyFilterData(WireModel):
    screen_id: ScreenId
    filter: FilterSelection


class HighlightData(WireModel):
    screen_id: ScreenId
    element_id: ElementId


class FocusMapData(WireModel):
    screen_id: Literal["map"]
    center: Coordinate


class ShowReportData(WireModel):
    report_id: Identifier


class PrefillFormData(WireModel):
    screen_id: ScreenId
    draft_title: Label
    draft_notes: Text
    draft_only: TrueFlag


class CopyContentData(WireModel):
    content: Text


class NavigateAction(ActionBase):
    type: Literal["NAVIGATE"]
    data: NavigateData


class OpenEntityAction(ActionBase):
    type: Literal["OPEN_ENTITY"]
    data: OpenEntityData


class ApplyFilterAction(ActionBase):
    type: Literal["APPLY_FILTER"]
    data: ApplyFilterData


class HighlightAction(ActionBase):
    type: Literal["HIGHLIGHT_ELEMENT"]
    data: HighlightData


class FocusMapAction(ActionBase):
    type: Literal["FOCUS_MAP"]
    data: FocusMapData


class ShowReportAction(ActionBase):
    type: Literal["SHOW_REPORT"]
    data: ShowReportData


class PrefillFormAction(ActionBase):
    type: Literal["PREFILL_FORM"]
    data: PrefillFormData


class CopyContentAction(ActionBase):
    type: Literal["COPY_CONTENT"]
    data: CopyContentData


Action = Annotated[
    NavigateAction
    | OpenEntityAction
    | ApplyFilterAction
    | HighlightAction
    | FocusMapAction
    | ShowReportAction
    | PrefillFormAction
    | CopyContentAction,
    Field(discriminator="type"),
]


class ActionDecision(WireModel):
    allowed: bool = Field(strict=True)
    reason: Identifier
    action: Action | None = None
