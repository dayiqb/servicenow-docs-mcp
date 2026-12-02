"""What the tools return: one model per result, as the client sees it (and as the panel and
the command line read it). Field descriptions are part of each tool's schema."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from snow_docs_mcp import config


class Hit(BaseModel):
    id: str = Field(description="Pass to snow_docs_read; cite it as [id].")
    release: str
    page_title: str
    url: str = Field(
        "", description="The page on docs.servicenow.com when the docs name it, else its source."
    )
    heading_path: str
    product: str
    snippet: str
    score: float = Field(description="Reranker relevance; higher is better.")


class SearchResult(BaseModel):
    ok: bool
    message: str
    release: str = ""
    snapshot: str = ""
    hits: list[Hit] = []


class ReadResult(BaseModel):
    ok: bool
    message: str
    id: str = ""
    title: str = ""
    url: str = ""
    heading_path: str = ""
    content: str = ""
    truncated: bool = False


class ReleaseStatus(BaseModel):
    release: str
    state: str
    message: str
    progress: float
    snapshot: str = Field("", description="Docs snapshot in use (date of the docs commit).")
    chunks: int | None = None


class StatusResult(BaseModel):
    ok: bool = Field(description="True when the default release can be searched.")
    default_release: str
    releases: list[ReleaseStatus]
    models: str
    update_note: str = ""
    data_folder: str
    server_version: str = config.VERSION


class SectionDiff(BaseModel):
    heading_path: str
    change: str = Field(description="added, removed or changed (australia -> brazil).")
    changed_words: int
    australia_id: str = Field("", description="Pass to snow_docs_read; empty when added.")
    brazil_id: str = Field("", description="Pass to snow_docs_read; empty when removed.")
    australia_excerpt: str = ""
    brazil_excerpt: str = ""
    small: bool = Field(
        False, description="A rewording of a few words; the excerpts show the words around it."
    )


class ChangedPage(BaseModel):
    page: str = Field(description="The page's path; pass it as `page` to compare it alone.")
    page_title: str
    product: str
    australia_url: str = ""
    brazil_url: str = ""
    sections: list[SectionDiff] = []
    minor_changes: int = Field(0, description="How many of the sections are marked small.")
    sections_left_out: int = Field(0, description="Dropped to keep the result short.")


class NotesPage(BaseModel):
    id: str = Field(description="Pass to snow_docs_read for the whole release-notes page.")
    application: str


class CompareResult(BaseModel):
    ok: bool
    message: str
    australia_snapshot: str = ""
    brazil_snapshot: str = ""
    release_notes: list[Hit] = Field(
        [], description="ServiceNow's own release notes for upgrades from Australia to Brazil."
    )
    more_release_notes: list[NotesPage] = Field(
        [],
        description="Other release-notes pages whose application name shares a word with the query.",
    )
    changed_pages: list[ChangedPage] = []
    only_in_australia: list[str] = []
    only_in_brazil: list[str] = []


class ApiParam(BaseModel):
    name: str
    type: str
    description: str


class ApiClass(BaseModel):
    class_name: str = Field(description='As the docs write it, e.g. "Scoped GlideRecord".')
    members: list[str] = Field(description="Signatures of its methods; properties by name.")
    page_ids: list[str] = Field(description="The class's page(s); pass to snow_docs_read.")


class ApiMethod(BaseModel):
    class_name: str
    name: str
    kind: str
    signature: str
    parameters: list[ApiParam] = []
    returns: str = ""
    returns_description: str = ""
    description: str = ""
    example: str = ""
    id: str = Field(description="Pass to snow_docs_read for the full section; cite it as [id].")
    url: str = ""


class ApiEndpoint(BaseModel):
    api: str
    verb: str
    path: str
    default_url: str = ""
    description: str = ""
    path_parameters: list[ApiParam] = []
    query_parameters: list[ApiParam] = []
    body_parameters: list[ApiParam] = []
    id: str = Field(description="Pass to snow_docs_read for the full section; cite it as [id].")
    url: str = ""


class ApiResult(BaseModel):
    ok: bool
    message: str
    release: str = ""
    snapshot: str = ""
    kind: str = Field("", description="class, method, rest_api, endpoint or not_found")
    classes: list[ApiClass] = []
    methods: list[ApiMethod] = []
    endpoints: list[ApiEndpoint] = []
    suggestions: list[str] = []


class BrowseFolder(BaseModel):
    name: str
    path: str = Field(description="Pass as `folder` to open it.")
    pages: int = Field(description="Pages in it, at any depth.")


class BrowsePage(BaseModel):
    title: str
    id: str = Field(description="Pass to snow_docs_read for the whole page; cite it as [id].")


class BrowseResult(BaseModel):
    ok: bool
    message: str
    release: str = ""
    snapshot: str = ""
    path: str = Field(
        "", description="Where this listing is, e.g. it-service-management/incident-management."
    )
    folders: list[BrowseFolder] = []
    pages: list[BrowsePage] = []
    pages_left_out: int = 0


class SdkInstance(BaseModel):
    alias: str
    host: str
    auth_type: str = Field(description="basic or oauth")
    default: bool


class SdkStatusResult(BaseModel):
    ok: bool
    message: str
    installed: bool = False
    version: str = ""
    instances: list[SdkInstance] = []


class SdkTopic(BaseModel):
    name: str
    keywords: str = ""


class SdkExplainResult(BaseModel):
    ok: bool
    message: str
    version: str = ""
    topic: str = ""
    content: str = ""
    truncated: bool = False
    topics: list[SdkTopic] = []


class OpenResult(BaseModel):
    ok: bool
    message: str
    id: str = Field("", description="The page's id.")
    focus: str = Field("", description="The section to start at; empty for the top of the page.")
    title: str = ""
    url: str = ""
    release: str = ""
    product: str = ""
    headings: list[str] = []


class SummaryFieldIn(BaseModel):
    label: str = Field(description="The field's label as the form shows it: Duration type.")
    value: str = Field(
        "",
        description="What to set here for this user's task, as the form shows it: a pick from the "
        "choices or the text to type. Never empty: ask the user first for what you cannot tell.",
    )
    options: list[str] = Field(
        [],
        description="For a list, its choices as the docs list them, to check the value against; else empty.",
    )
    choice: bool | list[str] = Field(
        False,
        description="True when the field is a list to pick from (or the choices themselves).",
    )
    required: bool = Field(False, description="True when the form marks it mandatory.")
    hint: str = Field(
        "", description="What the field is, from the docs, in a short sentence."
    )


class SummaryStepIn(BaseModel):
    name: str = Field(description="The step in a word or two: Open, Fill in. The card shows the text; the name heads it where only text is shown.")
    text: str = Field(
        description="What to do, in one sentence; the names on screen in **bold**: Select **New**."
    )
    source: str = Field(
        description="The id of the passage that says it, as the docs tools gave it."
    )
    fields: list[SummaryFieldIn] = Field([], description="The form fields this step fills.")


class SummaryTableIn(BaseModel):
    name: str = Field(description="The table's name as the docs write it in brackets: task_sla.")
    label: str = Field("", description="Its label as the docs write it before them: Task SLA.")
    parent: str = Field(
        "",
        description="The name of the table it extends, or whose records its records point to, "
        "as the docs say; that table needs a row of its own. Else empty.",
    )
    extends: bool = Field(
        False, description="True when it extends parent; false when it refers to it."
    )
    source: str = Field(description="The id of the passage that says it.")


class SummaryPropertyIn(BaseModel):
    name: str = Field(description="The property's name exactly as the docs write it.")
    default: str = Field("", description="Its default value as the docs give it; else empty.")
    description: str = Field("", description="What it does, in a few words from the docs.")
    source: str = Field(description="The id of the passage that says it.")


class SummaryField(BaseModel):
    label: str
    value: str = ""
    choice: bool = False
    options: list[str] = []
    required: bool = False
    hint: str = ""


class SummaryStep(BaseModel):
    name: str
    text: str
    source: int = Field(description="The number of its row in sources.")
    fields: list[SummaryField] = []


class SummaryTable(BaseModel):
    name: str
    label: str = ""
    parent: str = ""
    extends: bool = False
    source: int


class SummaryProperty(BaseModel):
    name: str
    default: str = ""
    description: str = ""
    source: int


class SummarySource(BaseModel):
    n: int
    id: str
    title: str
    section: str = ""
    url: str = ""
    release: str = ""


class FlowBoxIn(BaseModel):
    id: str = Field(description="A short id for this box, used by the arrows: c1, s2.")
    lane: str = Field(description="The lane it sits in, exactly as listed in lanes.")
    field: str = Field(description="The field it shows, one line: State.")
    value: str = Field(
        description="The value the field has here, at most 24 characters, no full stop."
    )
    source: str = Field(description="The id of the passage that says it.")


class FlowArrowIn(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    from_: str = Field(alias="from", description="The id of the box the arrow leaves.")
    to: str = Field(description="The id of the box it points at.")


class FlowIn(BaseModel):
    lanes: list[str] = Field(description="The lanes, top to bottom; at most 3.")
    boxes: list[FlowBoxIn] = Field(description="The boxes; at most 12.")
    arrows: list[FlowArrowIn] = Field([], description="What leads to what.")


class FlowBox(BaseModel):
    id: str
    lane: str
    field: str
    value: str
    source: int = Field(description="The number of its row in sources.")


class FlowArrow(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    from_: str = Field(alias="from")
    to: str


class Flow(BaseModel):
    lanes: list[str]
    boxes: list[FlowBox]
    arrows: list[FlowArrow] = []


class SummaryResult(BaseModel):
    ok: bool
    message: str
    title: str = ""
    language: str = Field("en", description="The language of the card's own words: en or nb.")
    release: str = Field("", description="The release of every source; empty when they differ.")
    where: list[str] = Field([], description="The menu path, one entry per level.")
    steps: list[SummaryStep] = []
    tables: list[SummaryTable] = []
    properties: list[SummaryProperty] = []
    sources: list[SummarySource] = []


class ScriptFinding(BaseModel):
    kind: str = Field(description="method or table")
    name: str = Field(description='"GlideRecord.addEncodedQuerry", or a table name')
    line: int
    suggestions: list[str] = []


class ScriptCheckResult(BaseModel):
    ok: bool
    message: str
    release: str = ""
    snapshot: str = ""
    checked_calls: int = Field(0, description="Calls on objects whose class could be told.")
    checked_tables: int = 0
    findings: list[ScriptFinding] = []
