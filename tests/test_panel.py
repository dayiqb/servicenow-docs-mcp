"""The results panel (MCP Apps): wiring, and that the page stands on its own.

A host that supports MCP Apps renders the panel (`ui://servicenow-docs/panel-<digest>.html`) next
to the result of snow_docs_search and snow_docs_compare; every other client keeps getting the plain result.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import anyio
import pytest
from mcp import Client
from test_flow import SLA

from snow_docs_mcp import setup
from snow_docs_mcp.server import PANEL_URI, mcp, panel_html, panel_uri

APP_MIME = "text/html;profile=mcp-app"


@pytest.fixture(autouse=True)
def _no_setup(monkeypatch):
    monkeypatch.setattr(setup, "start", lambda: None)


def _run(coro_fn):
    async def go():
        async with Client(mcp) as client:
            return await coro_fn(client)

    return anyio.run(go)


def test_only_the_tools_that_show_something_point_at_the_panel():
    """Searching and browsing are how Claude finds its way; it does them many times for one
    answer. A panel for each of them fills the conversation with lists nobody asked to see, so
    the panel is drawn only for what is meant to be looked at."""
    tools = _run(lambda c: c.list_tools()).tools
    with_ui = {
        t.name for t in tools if (t.meta or {}).get("ui", {}).get("resourceUri") == PANEL_URI
    }
    assert with_ui == {"snow_docs_compare", "snow_docs_open", "snow_docs_summary"}


def test_the_panel_address_follows_what_the_panel_holds():
    """A host keeps the page it fetched under its address and does not ask again: after an
    upgrade Claude Desktop went on showing the previous panel, because the address was the same.
    So the address is made from the page, and another page has another address."""
    assert PANEL_URI == panel_uri(panel_html())
    assert re.fullmatch(r"ui://servicenow-docs/panel-[0-9a-f]{12}\.html", PANEL_URI)
    assert panel_uri(panel_html() + " ") != PANEL_URI


def test_the_panel_is_served_as_an_app_resource():
    listed = _run(lambda c: c.list_resources()).resources
    assert [str(r.uri) for r in listed if str(r.uri).startswith("ui://")] == [PANEL_URI]
    read = _run(lambda c: c.read_resource(PANEL_URI))
    (content,) = read.contents
    assert content.mime_type == APP_MIME and content.text == panel_html()


def test_an_older_panel_address_gets_the_panel_of_today():
    """Claude Desktop kept the tool list of 2.52.0 for days after 2.53.2 was installed, and
    the Code tab asked for that version's panel: "Unknown resource", and no card. Any address
    of a panel gets the one this server has, so a host's stale tool list still draws it."""
    old = "ui://servicenow-docs/panel-e57b18d1eb90.html"
    assert old != PANEL_URI
    (content,) = _run(lambda c: c.read_resource(old)).contents
    assert content.mime_type == APP_MIME and content.text == panel_html()
    assert (content.meta or {}).get("ui", {}).get("prefersBorder") is False
    listed = _run(lambda c: c.list_resources()).resources
    assert [str(r.uri) for r in listed if str(r.uri).startswith("ui://")] == [PANEL_URI]


def test_the_server_advertises_the_apps_extension():
    assert "io.modelcontextprotocol/ui" in mcp._lowlevel_server.extensions


def test_the_page_is_one_self_contained_document():
    html = panel_html()
    assert html.lstrip().lower().startswith("<!doctype html>") and len(html) < 120_000
    # the sandbox allows nothing external: no remote scripts, styles, fonts, images or fetches
    assert not re.search(r"""(?:src|href)\s*=\s*["']https?://""", html)
    assert not re.search(r"@import|url\(\s*['\"]?https?:|fetch\(|XMLHttpRequest|<link\b", html)
    assert "<script src" not in html


def test_the_page_speaks_the_apps_protocol_and_only_calls_read_only_tools():
    html = panel_html()
    for method in (
        "ui/initialize",
        "ui/notifications/initialized",
        "ui/notifications/tool-input",
        "ui/notifications/tool-result",
        "ui/notifications/host-context-changed",
        "ui/notifications/size-changed",
        "ui/open-link",
        "tools/call",
    ):
        assert method in html, method
    called = set(re.findall(r"callTool\(\s*[\"'](\w+)[\"']", html))
    assert called == {"snow_docs_read"}


def test_the_page_never_puts_tool_text_into_the_document_as_markup():
    html = panel_html()
    assert (
        "innerHTML" not in html
        and "insertAdjacentHTML" not in html
        and "document.write" not in html
    )
    assert "eval(" not in html and "new Function" not in html


def test_the_page_has_the_basics_of_an_accessible_document():
    html = panel_html()
    assert '<html lang="en"' in html and "<title>" in html
    assert "prefers-reduced-motion" in html and ":focus-visible" in html
    assert 'aria-live="polite"' in html and "color-scheme" in html


def test_the_card_draws_its_own_frame_and_asks_the_host_for_none():
    """Claude Desktop's frame put the page 12px inside it, so the text stood 36px from the edge,
    not the 24 the card is measured to. The resource asks the host for no border or background
    (prefersBorder false), and the page draws the frame: the host's line and large radius round
    the host's background. It takes the host's colours where it sends them, and keeps clear of
    what the host covers."""
    (listed,) = [r for r in _run(lambda c: c.list_resources()).resources if str(r.uri) == PANEL_URI]
    assert listed.meta == {"ui": {"prefersBorder": False}}
    html = panel_html()
    body = re.search(r"\bbody \{([^}]*)\}", html).group(1)
    assert "background: var(--bg)" in body and "transparent" not in body
    assert "border: 1px solid var(--line)" in body
    assert "border-radius: var(--radius-frame)" in body
    assert "var(--color-border-default" in html  # the name some hosts send for the line colour
    assert "safeAreaInsets" in html
    # the narrow layout keeps them too: a phone is where the host covers the most
    narrow = re.search(r"@media \(max-width: 30rem\) \{ body \{([^}]*)\}", html).group(1)
    assert "var(--safe-bottom" in narrow and "var(--safe-left" in narrow


def test_readme_describes_the_panel_and_the_stand_in_host_exists():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    assert "## The panel in Claude Desktop" in (root / "README.md").read_text(encoding="utf-8")
    host = (root / "scripts" / "panel_host.html").read_text(encoding="utf-8")
    assert "ui/initialize" in host and "/src/snow_docs_mcp/ui/panel.html" in host


def test_the_page_draws_no_diagrams():
    """Figures are Claude's to draw, where the client has a place for them (in Claude Code, the
    figures pane). The page had a drawing engine of its own, with a step list under every figure:
    long, and no match for a figure drawn for the concept. It is gone, and so is \"Show as flow\"."""
    html = panel_html()
    for gone in ("snow_docs_diagram", "showDiagram", "flowToggle", "chart-wrap", "<svg"):
        assert gone not in html


def test_the_page_shows_a_page_or_a_comparison_and_nothing_else():
    """Searching and browsing are Claude's own working steps and draw no panel. So the page has no
    view for a list of hits or for a folder of the docs, and nothing that only those views used."""
    html = panel_html()
    for gone in (
        "showSearch", "showBrowse", "switchRelease", "snow_docs_search", "snow_docs_browse",
        ".trail", ".rows", ".rank", "noHits", "nFolders", "stoppedSearch", "search results",
    ):  # fmt: skip
        assert gone not in html, gone
    # the stand-in host plays back what the page can show, and no more
    host = (ROOT / "scripts" / "panel_host.html").read_text(encoding="utf-8")
    for gone in ("snow_docs_search", "snow_docs_browse", "search-au", "browse-root"):
        assert gone not in host, gone


# ---- what the page puts on the screen ---------------------------------------------------------
#
# The page's own script is run by node against a small stand-in for the DOM (panel_harness.mjs),
# on real docs sections (tests/fixtures/panel, as snow_docs_read returns them).


ROOT = Path(__file__).resolve().parents[1]
PANEL = ROOT / "src" / "snow_docs_mcp" / "ui" / "panel.html"
FIXTURES = ROOT / "tests" / "fixtures" / "panel"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def _render(*cases):
    done = subprocess.run(
        [NODE, str(ROOT / "tests" / "panel_harness.mjs"), str(PANEL)],
        input=json.dumps(cases),
        capture_output=True,
        text=True,
        # Node writes UTF-8, whatever the system's own code page is (on Windows often not).
        encoding="utf-8",
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    results = json.loads(done.stdout)
    for result in results:
        assert not (isinstance(result, dict) and "error" in result), result["error"]
    return results


def _page(name: str) -> str:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))["content"]


def _dom(markup: str) -> ET.Element:
    return ET.fromstring(f"<root>{markup}</root>")


def _markdown(text: str) -> ET.Element:
    (markup,) = _render({"op": "markdown", "text": text})
    return _dom(markup)


def _text(node: ET.Element) -> str:
    return " ".join("".join(node.itertext()).split())


@needs_node
def test_sub_steps_stay_inside_their_step():
    # "You can trigger this workflow in two ways": step 1 has three sub-steps.
    root = _markdown(_page("steps-nested"))
    (steps,) = root.findall("./ol")
    assert steps.get("start") is None and len(steps.findall("./li")) == 2
    first, second = steps.findall("./li")
    assert _text(first.find("./p")) == "Recommend solutions button"
    assert len(first.findall("./ol/li")) == 3
    assert _text(second).startswith("Navigate to the ServiceNow Otto panel")


@needs_node
def test_a_procedure_keeps_its_numbers_and_what_belongs_to_each_step():
    source = _page("steps-substeps")
    top_level = [line for line in source.split("\n") if re.match(r"\d+\.\s", line)]
    assert len(top_level) == 3
    root = _markdown(source)
    (steps,) = root.findall("./ol")
    items = steps.findall("./li")
    assert steps.get("start") is None and len(items) == len(top_level)
    # step 1: its bullets and the paragraph after them belong to it
    assert len(items[0].findall("./ul/li")) == 2
    assert _text(items[0].findall("./p")[-1]).startswith("For details on installing")
    # step 3: numbered sub-steps, with their code block inside the sub-step
    assert len(items[2].findall("./ol/li")) >= 3
    assert items[2].find("./ol/li/pre") is not None
    # the list is the procedure: there is no second drawing of it as boxes
    assert root.findall(".//div[@class='flow-of']") == []


@needs_node
def test_a_list_that_restarts_after_a_paragraph_keeps_its_number():
    root = _markdown("1. One\n2. Two\n\nA word in between.\n\n3. Three\n4. Four\n")
    first, second = root.findall("./ol")
    assert first.get("start") is None and second.get("start") == "3"


@needs_node
def test_a_table_at_the_margin_after_a_step_belongs_to_that_step():
    # "3. Fill in the fields, as appropriate." <table> ... </table>4.  Click **Submit**.
    root = _markdown(_page("table-colspan"))
    (steps,) = root.findall("./ol")
    items = steps.findall("./li")
    assert len(items) == 4 and items[2].find("./div/table") is not None
    assert _text(items[3]) == "Click Submit."


@needs_node
def test_a_list_glued_to_the_end_of_a_line_is_a_list():
    root = _markdown(
        "This can be:-   Draft\n-   Published\n-   Closed\n\nOptions:1.  Low\n2.  High\n"
    )
    assert [_text(p) for p in root.findall("./p")] == ["This can be:", "Options:"]
    assert [_text(li) for li in root.findall("./ul/li")] == ["Draft", "Published", "Closed"]
    assert [_text(li) for li in root.findall("./ol/li")] == ["Low", "High"]
    plain = _markdown("A well-known - if rare - case, and version 1.  Two spaces.")
    assert (
        len(plain.findall("./p")) == 1 and plain.find("./ul") is None and plain.find("./ol") is None
    )


@needs_node
def test_bold_links_bold_code_and_italics_are_not_shown_as_markup():
    links = _markdown(_page("links-bold"))
    bold = [a for a in links.iter("a") if a.text == "Create a customer success definition record"]
    assert bold and bold[0].get("href", "").startswith("https://www.servicenow.com/docs/")
    assert any(strong.find("a") is not None for strong in links.iter("strong"))
    assert "](" not in _text(links) and "**" not in _text(links)

    code = _markdown(_page("code-bold"))
    names = [_text(c) for strong in code.iter("strong") for c in strong.findall("code")]
    assert "ReferenceError: X is not defined" in names
    assert "`" not in "".join(_text(s) for s in code.iter("strong"))

    italic = _markdown(_page("italic"))
    assert "additionally" in [_text(em) for em in italic.iter("em")]


@needs_node
def test_inline_text():
    cases = {
        "a __bold__ word": "<p>a <strong>bold</strong> word</p>",
        "***both***": "<p><strong><em>both</em></strong></p>",
        "the sys_user_has_role table and my_var_name": (
            "<p>the sys_user_has_role table and my_var_name</p>"
        ),
        r"a \*literal\* star and 5 * 3 * 2": "<p>a *literal* star and 5 * 3 * 2</p>",
        "See [Flow](https://en.wikipedia.org/wiki/Flow_(psychology)) now": (
            '<p>See <a href="https://en.wikipedia.org/wiki/Flow_(psychology)">Flow</a> now</p>'
        ),
        "``a `tick` b`` here": "<p><code>a `tick` b</code> here</p>",
        "**All** &gt; **System Definition** &amp; more": (
            "<p><strong>All</strong> &gt; <strong>System Definition</strong> &amp; more</p>"
        ),
        "[local](../other.md) and [bad](javascript:alert(1))": "<p>local and bad</p>",
        r"Plugin \[com.sn\_x\]. See [Plugins](https://example.com/p)": (
            '<p>Plugin [com.sn_x]. See <a href="https://example.com/p">Plugins</a></p>'
        ),
        "use `sys_select.<table name>.<field name>` here": (
            "<p>use <code>sys_select.&lt;table name&gt;.&lt;field name&gt;</code> here</p>"
        ),
    }
    results = _render(*({"op": "inline", "text": text} for text in cases))
    assert dict(zip(cases, results, strict=True)) == cases
    (plain,) = _render(
        {"op": "plain", "text": r"**Cost** types and [sub-vendor](https://x.example) \(new\)"}
    )
    assert plain == "Cost types and sub-vendor (new)"
    # the docs sometimes have bold around nothing, where a name was left out
    (empty,) = _render({"op": "plain", "text": "…Enterprise Architecture&gt;. - **** Set a rate"})
    assert empty == "…Enterprise Architecture>. - Set a rate"


@needs_node
def test_a_table_keeps_placeholders_lists_spans_and_code():
    placeholder = _markdown(_page("table-placeholder"))
    cells = [_text(td) for td in placeholder.iter("td")]
    assert 'Field to highlight in the following format: "<table-name>.<field-name>".' in cells
    values = [td for td in placeholder.iter("td") if _text(td).startswith("How long the label")]
    assert [_text(li) for li in values[0].findall("./ul/li")][:2] == [
        "2: Flashes for 1 second",
        "0: Flashes for 2 seconds",
    ]

    icons = _markdown(_page("table-list"))
    longest = max(len(td.findall("./ul/li")) for td in icons.iter("td"))
    assert longest >= 40

    assert any(td.get("colspan") == "2" for td in _markdown(_page("table-colspan")).iter("td"))
    assert any(td.get("rowspan") == "3" for td in _markdown(_page("table-rowspan")).iter("td"))
    assert any(td.find("./pre") is not None for td in _markdown(_page("table-code")).iter("td"))


@needs_node
def test_a_table_inside_a_table_is_a_table_and_what_follows_it_is_kept():
    root = _markdown(_page("table-nested"))
    outer = [t for t in root.iter("table") if t.find(".//table") is not None]
    assert len(outer) == 1
    inner = outer[0].find(".//td/div/table")
    assert inner is not None and len(inner.findall("./tr")) == 6
    assert [len(tr) for tr in outer[0].findall("./tr")] == [2, 2]
    assert not re.search(r"</?(?:td|tr|tbody|table)\b", _text(root))
    # the example that follows the table on the same line
    assert "nn.getStatus()" in _text(root.findall("./pre")[-1])


@needs_node
def test_text_that_looks_like_a_table_tag_is_text():
    root = _markdown("Before.\n\n<table-name> is a placeholder.\n\nUse `<table>` here.\n\nEnd.")
    assert [_text(p) for p in root.findall("./p")] == [
        "Before.",
        "<table-name> is a placeholder.",
        "Use <table> here.",
        "End.",
    ]


@needs_node
def test_the_servers_own_note_about_a_cut_section_is_not_shown():
    root = _markdown("Some text.\n\n[… truncated — raise max_chars to see more]")
    assert _text(root) == "Some text."


def _show(result: dict, args: dict | None = None, open: list[int] | None = None) -> ET.Element:
    (markup,) = _render({"op": "show", "result": result, "args": args or {}, "open": open or []})
    return _dom(markup)


@needs_node
def test_a_small_rewording_is_shown_with_its_words_marked():
    section = {
        "heading_path": "Retention > Closed cases", "change": "changed", "changed_words": 2,
        "small": True, "australia_id": "australia:markdown/x.md::A", "brazil_id": "brazil:markdown/x.md::A",
        "australia_excerpt": "…closed cases are kept for 30 days before they…",
        "brazil_excerpt": "…closed cases are kept for 90 days before they…",
    }  # fmt: skip
    page = {"page": "markdown/x.md", "page_title": "Retention", "product": "customer-service-management",
            "sections": [section, {**section, "small": False, "heading_path": "Retention > Overview"}],
            "minor_changes": 1, "sections_left_out": 0}  # fmt: skip
    root = _show({"ok": True, "message": "", "release_notes": [], "more_release_notes": [],
                  "changed_pages": [page], "only_in_australia": [], "only_in_brazil": []},
                 {"query": "retention"})  # fmt: skip
    kinds = [_text(k) for k in root.iter("span") if (k.get("class") or "").startswith("kind")]
    assert kinds == ["Small rewording", "Changed"]
    assert [_text(d) for d in root.iter("del")] == ["30", "30"]
    assert [_text(i) for i in root.iter("ins")] == ["90", "90"]
    assert "not listed" not in _text(root)


@needs_node
def test_each_reader_in_a_comparison_names_its_release():
    section = {"heading_path": "A > B", "change": "changed", "changed_words": 9, "small": False,
               "australia_id": "australia:markdown/x.md::A", "brazil_id": "brazil:markdown/x.md::A",
               "australia_excerpt": "one two", "brazil_excerpt": "one three"}  # fmt: skip
    page = {"page": "markdown/x.md", "page_title": "A", "product": "x", "sections": [section]}
    root = _show({"ok": True, "message": "", "release_notes": [], "more_release_notes": [],
                  "changed_pages": [page], "only_in_australia": [], "only_in_brazil": []})  # fmt: skip
    buttons = [_text(b) for b in root.iter("button") if b.get("class") == "act"]
    assert buttons == ["Read in Australia", "Read in Brazil"]


# ---- the page as text: rules that hold for every line of it -------------------------------------


def _style() -> str:
    return re.search(r"<style>(.*?)</style>", panel_html(), re.DOTALL).group(1)


@needs_node
def test_every_string_exists_in_english_and_norwegian():
    html = panel_html()
    (words,) = _render({"op": "words"})
    assert set(words["en"]) == set(words["nb"]) and len(words["en"]) > 25
    used = set(re.findall(r"""\b[tT]\(\s*["'](\w+)["']\s*[,)]""", html))  # T: the card's own language
    assert used <= set(words["en"]), used - set(words["en"])
    # every string is said somewhere: these are the ones whose name is put together when used
    made = {"stoppedCompare", "stoppedOpen", "stoppedSummary", "added", "removed", "changed"}
    assert set(words["en"]) - used == made, set(words["en"]) ^ used ^ made
    assert "sectionOf" not in html and "Ingen avsnitt passet" not in html
    assert "not listed" not in html and "ikke listet" not in html


def test_type_sizes_and_spacing_stay_on_the_scale():
    css = _style()
    # sizes come from the five variables; nothing sets a size of its own (note: footnote marks only)
    assert set(re.findall(r"--(?:note|meta|secondary|body|title): ([\d.]+rem)", css)) == {
        "0.625rem", "0.75rem", "0.875rem", "1rem", "1.25rem",
    }  # fmt: skip
    assert re.findall(r"font-size:\s*(?!\s|var\(--(?:note|meta|secondary|body|title)\))[^;]+;", css) == [
        "font-size: 16px;"
    ]
    for shorthand in re.findall(r"font:\s*([^;]+);", css):
        assert re.match(
            r"(?:inherit|(?:200|300|400|500|600) var\(--(?:note|meta|secondary|body|title)\))", shorthand
        ), shorthand
    assert set(re.findall(r"font-weight:\s*(\d+)", css)) <= {"300", "400", "500", "600"}
    # light as a weight of its own only for a field's value
    assert [b.strip().splitlines()[-1].strip() for b in re.findall(r"([^{}]+)\{[^}]*font-weight:\s*300", css)] == [".val, .opt"]
    # light only for the closed steps' sentences and the tabs: the rest keeps to three weights
    light = re.findall(r"([^{}]+)\{[^}]*font:\s*300 ", css)
    assert sorted(b.strip().splitlines()[-1].strip() for b in light) == [".step-text", ".tab", ".tabs"], light
    # and the hint under a field's value lighter still, 200: a note on the value
    lightest = re.findall(r"([^{}]+)\{[^}]*font:\s*200 ", css)
    assert [b.strip().splitlines()[-1].strip() for b in lightest] == [".field .hint"], lightest
    marks = _rule(css, ".cite")  # the footnote mark keeps an optical 2px, tested with it
    for name, value in re.findall(r"(?<![\w-])(padding|margin|gap)(?:-[a-z]+)?:\s*([^;]+);", css.replace(marks, "")):
        for size in re.findall(r"(?<![\w.-])(\d+(?:\.\d+)?)px", value):
            assert float(size) % 4 == 0, (name, value)


def test_marked_words_and_the_way_to_the_other_release_do_not_rely_on_colour():
    css = _style()
    assert re.search(r"\bdel\s*\{[^}]*text-decoration:\s*line-through", css)
    assert re.search(r"\bins\s*\{[^}]*text-decoration:\s*underline", css)
    # the release shown is said in words; the button to the other one is underlined text
    assert re.search(r"\.switch\s*\{[^}]*text-decoration:\s*underline", css)
    assert "radiogroup" not in panel_html() and 'type: "radio"' not in panel_html()


def test_focus_is_not_dropped_and_the_size_report_can_shrink():
    html = panel_html()
    # a focused control that is disabled loses the focus: the page marks it busy instead
    assert ".disabled = true" not in html and "aria-busy" in html
    assert "scrollHeight" not in html
    assert "DOMParser" not in html


def test_only_web_addresses_go_to_the_host():
    html = panel_html()
    assert "const WEB = /^https?:\\/\\//i;" in html
    assert html.count('request("ui/open-link"') == 1
    opener = html[html.index("function openLink") :][:200]
    assert "if (!WEB.test(String(url))) return;" in opener


# ---- accessibility audit of the rendered page (accesslint, 2026-11-13) ------------------------


@needs_node
def test_a_document_has_no_gap_in_its_heading_levels():
    """The page title is the h1, so the page's own headings start at h2; in a reader under a
    search hit (whose title is an h2) they start at h3."""
    text = "## Before you begin\n\nRole required: admin\n\n### Procedure\n\nDo it.\n"
    (document,) = _render({"op": "markdown", "text": text, "anchors": True})
    assert [n.tag for n in _dom(document) if n.tag.startswith("h")] == ["h2", "h3"]
    (reader,) = _render({"op": "markdown", "text": text})
    assert [n.tag for n in _dom(reader) if n.tag.startswith("h")] == ["h3", "h4"]


@needs_node
def test_a_note_is_a_note_not_a_page_landmark():
    """`aside` is a landmark that must be at the top of the page; a note sits in the text, in a
    step or in a table cell."""
    root = _markdown("Text.\n\n> **Note:** Activate the plugin first.\n")
    assert root.find(".//aside") is None
    (note,) = root.findall(".//div[@role='note']")
    assert "Activate the plugin first" in _text(note)


def test_the_status_for_screen_readers_is_inside_the_main_landmark():
    html = panel_html()
    main = html[html.index("<main>") : html.index("</main>")]
    assert 'id="app"' in main and 'id="live"' in main and 'role="status"' in main


@needs_node
def test_a_bold_label_is_not_glued_to_what_follows():
    """31,569 pages end with `**Parent Topic:**[Page](url)`, written without a space."""
    (markup,) = _render(
        {"op": "inline", "text": "**Parent Topic:**[Risk and issues page](https://x.test/y)"}
    )
    assert _text(_dom(markup)) == "Parent Topic: Risk and issues page"
    (spaced,) = _render({"op": "inline", "text": "**Role:** admin, **Time:**5 min. **Bold**text"})
    assert _text(_dom(spaced)) == "Role: admin, Time: 5 min. Boldtext"
    (after,) = _render({"op": "inline", "text": "the rule runs on.**Note:** The list is short."})
    assert _text(_dom(after)) == "the rule runs on. Note: The list is short."


@needs_node
def test_a_first_heading_that_repeats_the_title_is_not_shown_twice():
    text = "# Define priority lookup rules\n\nIntro.\n\n## Procedure\n\nDo it.\n"
    (shown,) = _render({"op": "document", "text": text, "title": "Define priority lookup rules"})
    (body,) = _dom(shown["html"])
    assert [n.tag for n in body] == ["p", "h2", "p"]
    assert shown["anchors"] == ["Procedure"]
    (other,) = _render({"op": "document", "text": text, "title": "Another title"})
    (body,) = _dom(other["html"])
    assert next(n.tag for n in body) == "h2" and len(other["anchors"]) == 2


# ---- results as a tree: closed rows that open in place (2026-11-13) -----------------------------


def _hit(n: int, product: str, title: str, section: str = "") -> dict:
    path = title + (" > " + section if section else "")
    return {"id": f"australia:markdown/{product}/p{n}.md::{section or title}", "page_title": title,
            "full_title": title, "heading_path": path, "product": product,
            "snippet": f"{path} Passage number {n} says something.",
            "url": f"https://docs.test/p{n}"}  # fmt: skip


def _has(node: ET.Element, name: str) -> bool:
    return name in (node.get("class") or "").split()


def _part(node: ET.Element, name: str) -> str:
    return " ".join(_text(s) for s in node.iter("span") if _has(s, name))


def _folds(root: ET.Element, heading: str) -> list[ET.Element]:
    return [h.find("button") for h in root.iter(heading) if h.find("button") is not None]


def _bodies(root: ET.Element) -> list[ET.Element]:
    return [d for d in root.iter("div") if _has(d, "fold-body")]


def _change(heading: str, change: str = "changed", small: bool = False) -> dict:
    return {"heading_path": heading, "change": change, "changed_words": 2, "small": small,
            "australia_id": "australia:markdown/x.md::A", "brazil_id": "brazil:markdown/x.md::A",
            "australia_excerpt": "kept for 30 days", "brazil_excerpt": "kept for 90 days"}  # fmt: skip


def _compare(pages: list[dict], notes: list[dict] | None = None) -> dict:
    return {"ok": True, "message": "", "release_notes": notes or [], "more_release_notes": [],
            "changed_pages": pages, "only_in_australia": [], "only_in_brazil": []}  # fmt: skip


@needs_node
def test_changed_pages_are_closed_rows_that_open_into_their_sections():
    pages = [
        {"page": "markdown/x.md", "page_title": "Retention", "product": "customer-service-management",
         "sections": [_change("Retention > Closed cases", small=True), _change("Retention > Overview", "added")]},
        {"page": "markdown/y.md", "page_title": "Archiving", "product": "it-service-management",
         "sections": [_change("Archiving > Rules")]},
    ]  # fmt: skip
    root = _show(_compare(pages), {"query": "retention"})
    rows = _folds(root, "h3")
    assert [(_part(r, "fold-name"), _part(r, "fold-more"), _part(r, "fold-count"), r.get("aria-expanded")) for r in rows] == [
        ("Retention", "Customer Service Management", "2 sections", "false"),
        ("Archiving", "IT Service Management", "1 section", "false"),
    ]  # fmt: skip
    sections = _folds(root, "h4")
    assert [
        (_part(s, "fold-name"), _part(s, "kind"), s.get("aria-expanded")) for s in sections
    ] == [
        ("Closed cases", "Small rewording", "false"),
        ("Overview", "Added", "false"),
        ("Rules", "Changed", "false"),
    ]
    assert all(b.get("hidden") is not None for b in _bodies(root))
    opened = _show(
        _compare(pages), {"query": "retention"}, open=[0, 1]
    )  # the page, then its first section
    shown = [b for b in _bodies(opened) if b.get("hidden") is None]
    assert len(shown) == 1 and [_text(d) for d in shown[0].iter("del")] == ["30"]


@needs_node
def test_one_page_asked_for_lists_its_sections_without_a_row_for_the_page():
    page = {"page": "markdown/x.md", "page_title": "Retention", "product": "customer-service-management",
            "sections": [_change("Retention > Closed cases"), _change("Retention > Overview")]}  # fmt: skip
    root = _show(_compare([page]), {"page": "australia:markdown/x.md::"})
    assert _text(root.find(".//h1")) == "Retention"
    sections = _folds(root, "h3")
    # the page's title is the heading of the panel, so a row does not say it again
    assert [_part(s, "fold-name") for s in sections] == ["Closed cases", "Overview"]
    assert [s.get("aria-expanded") for s in sections] == ["false", "false"] and not _folds(
        root, "h4"
    )
    assert "null" not in _text(root) and "undefined" not in _text(root)


@needs_node
def test_release_notes_are_closed_rows_too():
    note = {**_hit(1, "delta-brazil", "Combined Now Assist release notes for upgrades from Australia", "Changed"),
            "page_title": "Combined Now Assist release notes for upgrades from Australia"}  # fmt: skip
    root = _show(_compare([], [note]), {"query": "now assist"})
    (row,) = _folds(root, "h3")
    assert (_part(row, "fold-name"), _part(row, "fold-more"), row.get("aria-expanded")) == (
        "Now Assist",
        "Changed",
        "false",
    )
    (body,) = _bodies(root)
    assert body.get("hidden") is not None and [_text(b) for b in body.iter("button")] == [
        "Read section",
        "Open docs",
    ]


def test_what_is_hidden_is_not_drawn_and_long_text_scrolls_inside_the_panel():
    css = _style()
    assert re.search(r"\[hidden\]\s*\{\s*display:\s*none\s*!important", css)
    for box in (".reader-body", ".doc-body"):
        rule = re.escape(box) + r"\s*\{[^}]*max-height:\s*\d+rem[^}]*overflow:\s*auto"
        assert re.search(rule, css), box
    # the frame is as tall as its content, so a height taken from the frame feeds on itself
    assert "100vh" not in css


@needs_node
def test_a_document_that_scrolls_can_be_reached_with_the_keyboard():
    (shown,) = _render({"op": "document", "text": "Intro.\n", "title": "A page"})
    (body,) = _dom(shown["html"])
    assert (body.get("tabindex"), body.get("role"), body.get("aria-label")) == (
        "0",
        "region",
        "A page",
    )


# ---- the other release: one quiet button where the release is named (2026-11-13) ---------------


def _switch(root: ET.Element) -> ET.Element:
    (count,) = [p for p in root.iter("p") if _has(p, "count")]
    (button,) = [b for b in count.iter("button") if _has(b, "switch")]
    return button


@needs_node
def test_the_other_release_is_one_button_on_the_line_that_names_the_release():
    page = {"ok": True, "message": "", "id": "australia:markdown/x.md::", "focus": "", "title": "A page",
            "url": "", "release": "australia", "product": "it-service-management", "headings": []}  # fmt: skip
    root = _show(page)
    assert _text(_switch(root)) == "Switch to Brazil" and not list(root.iter("input"))
    (count,) = [s for s in root.iter("span") if _has(s, "count-text")]
    assert _text(count) == "IT Service Management, from the Australia docs"
    brazil = _show({**page, "release": "brazil", "id": "brazil:markdown/x.md::"})
    assert _text(_switch(brazil)) == "Switch to Australia"
    # nothing leads back to a listing: the page is all the panel was asked to show
    assert [_text(b) for b in root.iter("button")] == ["Switch to Brazil"]


# ---- the answer card: the task, its steps, the form a step fills, and its pages ----------------


_CARD = {
    "ok": True, "message": "", "title": "Create an SLA definition", "language": "en", "release": "australia",
    "where": ["All", "Service Level Management", "SLA", "SLA Definitions"],
    "steps": [
        {"name": "Open", "text": "Open **SLA Definitions** and select **New**.", "source": 1, "fields": []},
        {"name": "Fill in", "text": "Fill in the form.", "source": 1, "fields": [
            {"label": "Name", "value": "", "choice": False, "required": True, "hint": ""},
            {"label": "Duration type", "value": "User specified duration", "choice": True, "required": False,
             "hint": "A fixed time. A relative duration is calculated by a script."},
        ]},
        {"name": "Conditions", "text": "Set when the SLA starts, pauses and stops.", "source": 2, "fields": []},
    ],
    "flow": {"lanes": SLA.lanes, "boxes": [{**b.model_dump(), "source": 2} for b in SLA.boxes],
             "arrows": [a.model_dump(by_alias=True) for a in SLA.arrows]},
    "sources": [
        {"n": 1, "id": "australia:markdown/slm/t_Create.md::Create", "title": "Create an SLA definition", "section": "Procedure", "url": "https://www.servicenow.com/docs/y", "release": "australia"},
        {"n": 2, "id": "australia:markdown/slm/r_Cond.md::Conditions", "title": "SLA conditions", "section": "", "url": "https://www.servicenow.com/docs/z", "release": "australia"},
    ],
}  # fmt: skip


def _by_class(root: ET.Element, name: str) -> list[ET.Element]:
    return [n for n in root.iter() if name in (n.get("class") or "").split()]


def _card(press: list | None = None, context: dict | None = None, **changes) -> ET.Element:
    case = {"op": "show", "result": {**_CARD, **changes}, "args": {}, "open": [], "press": press or []}
    if context:
        case["context"] = context
    (markup,) = _render(case)
    return _dom(markup)


def _steps(root: ET.Element) -> list[ET.Element]:
    return _by_class(root, "step-head")


@needs_node
def test_the_card_heads_with_the_task_and_where():
    root = _card()
    assert _text(root.find(".//h1")) == "Create an SLA definition"
    assert _text(_by_class(root, "rel")[0]) == "Australia"
    (ctx,) = _by_class(root, "ctx")
    assert ctx.tag == "dl"
    # the menu's name as ServiceNow shows it, so the path's own first level, All, is not said twice
    assert [_text(d) for d in ctx.iter("dt")] == ["All"]
    # an older server still sends a role: whoever reads the card is an admin, so it says nothing
    old = _card(role="admin")
    assert [_text(d) for d in _by_class(old, "ctx")[0].iter("dt")] == ["All"] and "admin" not in _text(old)
    # the menu is something to follow on screen, not text to paste: it has nothing to copy
    for menu in (_by_class(root, "ctx")[0], _by_class(_card(where=["Self-Service"]), "ctx")[0]):
        assert not _by_class(menu, "ib"), "a copy button in the menu"


@needs_node
def test_the_menu_path_runs_down_and_folds_to_where_it_ends():
    """A path on one line broke mid-way on a phone. Folded, the menu shows where it ends, the
    name to type in the navigator; open, each level has its own line, indented under the last."""
    root = _card()
    (toggle,) = _by_class(root, "path-toggle")
    assert toggle.get("aria-expanded") == "false" and _text(toggle) == "SLA Definitions"
    (tree,) = _by_class(root, "path-tree")
    assert tree.tag == "ol" and tree.get("hidden") is not None and toggle.get("aria-controls") == tree.get("id")
    opened = _card(press=[["button.path-toggle", 0]])
    (toggle,) = _by_class(opened, "path-toggle")
    (tree,) = _by_class(opened, "path-tree")
    assert toggle.get("aria-expanded") == "true" and tree.get("hidden") is None
    # the button stays where it was and names the first level; the rest unfold under it, so
    # where it ends is said once, at the bottom
    assert _text(toggle) == "Service Level Management"
    levels = list(tree.iter("li"))
    assert [_text(li) for li in levels] == ["SLA", "SLA Definitions"]
    assert [li.get("style") for li in levels] == [f"--i: {i}" for i in (1, 2)]
    assert levels[-1].get("aria-current") == "location"
    # the label is All, so a path that starts there starts under it
    (one,) = _by_class(_card(where=["all", "Self-Service"]), "ctx")
    assert [_text(d) for d in one.iter("dt")] == ["All"] and _text(one.find("dd")) == "Self-Service"
    assert not _by_class(one, "path-toggle")


def _kind(node: ET.Element) -> str:
    (mark,) = _by_class(node, "node-icon")
    return next(k for k in ("folder", "page") if "is-" + k in mark.get("class").split())


@needs_node
def test_the_menu_path_reads_as_a_tree_of_folders_ending_in_a_page():
    """As a file tree draws it: a chevron before the row that folds, a folder for each menu
    level and a page for where it ends."""
    root = _card()
    (toggle,) = _by_class(root, "path-toggle")
    assert _by_class(toggle, "chev") and _kind(toggle) == "page"  # folded: where it ends
    opened = _card(press=[["button.path-toggle", 0]])
    (toggle,) = _by_class(opened, "path-toggle")
    assert _kind(toggle) == "folder"  # open: the first level
    (tree,) = _by_class(opened, "path-tree")
    assert [_kind(li) for li in tree.iter("li")] == ["folder", "page"]


def test_the_menu_path_is_in_the_text_face_not_the_code_face():
    """Menu names are labels the user reads on screen, not names typed into code."""
    for name in (r"\.path-tree", r"\.ctx dd"):
        rule = re.search(name + r"\s*\{([^}]*)\}", _style())
        assert rule and "--mono" not in rule.group(1), name


def test_each_level_of_the_menu_path_hangs_from_the_one_above_by_a_line():
    """Indentation alone did not read as a tree: a line runs down from each level and bends to
    the next, as a navigator draws it."""
    rule = re.search(r"\.path-tree li::before\s*\{([^}]*)\}", _style())
    assert rule, "no line before each level"
    for side in ("border-left", "border-bottom"):
        assert side in rule.group(1)
    assert "--i" in rule.group(1)  # placed under the level above, whatever the depth
    assert "border-bottom-left-radius" in rule.group(1)  # it bends, as a tree's line does


@needs_node
def test_a_menu_path_of_one_level_does_not_fold():
    root = _card(where=["Self-Service"])
    assert not _by_class(root, "path-toggle") and not _by_class(root, "path-tree")
    assert "Self-Service" in _text(_by_class(root, "ctx")[0])


@needs_node
def test_the_steps_are_one_list_down_the_card_the_first_open():
    """A list down the card, each step its sentence: a short name over the same sentence said
    the step twice ("Fill in", then "Fill in the fields on the form"). The first is open."""
    root = _card()
    (ol,) = _by_class(root, "steps")
    assert ol.tag == "ol"
    heads = _steps(root)
    assert [_text(_by_class(h, "dot")[0]) for h in heads] == ["1", "2", "3"]
    texts = _by_class(root, "step-text")
    assert [_text(t) for t in texts] == ["Open SLA Definitions and select New.1", "Fill in the form.1",
                                         "Set when the SLA starts, pauses and stops.2"]
    assert not _by_class(root, "step-name") and "Fill in" not in [_text(t) for t in texts]
    assert [h.get("aria-expanded") for h in heads] == ["true", "false", "false"]
    # the button is named by the sentence, not the number in its dot
    assert [h.get("aria-labelledby") for h in heads] == ["step-text-0", "step-text-1", "step-text-2"]
    assert [_text(c) for c in _by_class(_by_class(root, "step-row")[0], "cite")] == ["1"]


@needs_node
def test_what_to_do_leads_the_step_with_the_names_on_screen_in_bold():
    """The step's sentence is its row: the dot is the button, and its target covers the whole
    row, so pressing the words opens the step (WAI-ARIA APG disclosure); the source number sits
    above that target and still opens its page. The names to look for on screen are heavier,
    as the docs set them in bold."""
    (row,) = [r for r in _by_class(_card(), "step-row")][:1]
    assert [c.get("class").split()[0] for c in row] == ["step-head", "step-text"]
    (text,) = _by_class(row, "step-text")
    assert "**" not in _text(text) and [_text(b) for b in _by_class(text, "ui")] == ["SLA Definitions", "New"]
    assert not _by_class(_by_class(row, "step-head")[0], "cite")  # no button in a button
    css = _style()
    assert "position: relative" in _rule(css, ".step-row")
    target = _rule(css, ".step-head::after")
    assert "position: absolute" in target and "inset: 0" in target
    assert "position: relative" in _rule(css, ".step-text .cite")
    assert "font-weight: 400" in _rule(css, ".step-text .ui")  # over the closed sentence's 300
    assert "max-width: var(--prose)" in _rule(css, ".step-text")


@needs_node
def test_an_open_step_shows_its_fields_with_nothing_to_fold():
    """Opening a step shows its fields: the step's row is the one disclosure, so no chevron in
    the box folds them a second time. A step with no fields and no menu path has no box: its
    sentence says it all."""
    root = _card(press=[["button.step-head", 1]])
    (body,) = _by_class(root, "step-body")
    (fields,) = _by_class(body, "fields")
    assert fields.get("hidden") is None
    assert not _by_class(root, "say") and not _by_class(root, "say-toggle") and not _by_class(root, "chev")[1:]
    head = _steps(root)[1]
    assert head.get("aria-controls") == body.get("id")
    bare = _card(press=[["button.step-head", 2]])
    assert not _by_class(bare, "step-body") and _steps(bare)[2].get("aria-controls") is None
    assert ".say" not in _style()


@needs_node
def test_a_step_cites_its_page_by_number_as_the_sources_list_it():
    """As footnotes are cited: a small raised number right after the sentence, the same number
    the page has in Sources, in a tiny box with a hairline edge. Not a pill, which read as a
    count beside the tabs' counts; no line of its own, no label. The number opens the page,
    names it to a screen reader and on hover, and is underlined on hover as a link is.

    It is a link, not a button: a button is a box the line may break before, so where the full
    stop ended a line the number fell to a line of its own. A link breaks as the text does."""
    body = _by_class(_card(), "step-row")[0]
    assert not _by_class(body, "from")
    (cite,) = _by_class(body, "cite")
    assert cite.tag == "a" and _text(cite) == "1" and cite.get("href", "").startswith("https://")
    assert cite.get("aria-label") == "Source 1: Create an SLA definition, Procedure"
    pages = _card(press=[["button.tab", 2]])
    assert [_text(n) for n in _by_class(pages, "src-n")] == ["1", "2"]
    css = _style()
    cite_css = _rule(css, ".cite")
    # smaller than any other text on the card, as a footnote mark is: 10px, under the 12px meta
    assert "vertical-align: super" in cite_css and "font: 500 var(--note)/0 var(--sans)" in cite_css
    assert re.search(r"--note:\s*0\.625rem", css)
    # 2px each side, an optical size for a mark (exempt from the 4px grid): about as wide as tall
    assert "padding: 0 2px" in cite_css and "border-radius: 2px" in cite_css
    assert "color: var(--ink-2)" in cite_css and "text-decoration: none" in cite_css
    # a tiny box: a hairline edge, no fill, so it is no pill
    assert "border: 1px solid var(--rail)" in cite_css
    assert "background" not in cite_css
    hover = _rule(css, "a.cite:hover")
    assert "text-decoration: underline" in hover and "color: var(--ink)" in hover
    # the target is wider than the digit, unseen: 8px round it
    assert "inset: calc(var(--s2) * -1)" in _rule(css, "a.cite::after")
    # in Sources the number heads its row, as a reference list numbers its entries
    src = _rule(css, ".src-n")
    assert "background" not in src and "color: var(--ink-2)" in src


@needs_node
def test_opening_a_step_closes_the_one_before_and_marks_it_done():
    root = _card(press=[["button.step-head", 1]])
    heads = _steps(root)
    assert [h.get("aria-expanded") for h in heads] == ["false", "true", "false"]
    assert "done" in (heads[0].get("class") or "").split()


@needs_node
def test_pressing_the_open_step_closes_it_and_keeps_what_is_done():
    """A disclosure opens and closes from the same press: the open step's row closes it, and no
    step is open then. The steps before it stay done; the next press opens a step again."""
    root = _card(press=[["button.step-head", 1], ["button.step-head", 1]])
    heads = _steps(root)
    assert [h.get("aria-expanded") for h in heads] == ["false", "false", "false"]
    assert not _by_class(root, "step-body")
    assert [("done" in (h.get("class") or "").split()) for h in heads] == [True, False, False]
    first = _card(press=[["button.step-head", 0]])
    assert [h.get("aria-expanded") for h in _steps(first)] == ["false", "false", "false"]
    again = _card(press=[["button.step-head", 0], ["button.step-head", 0]])
    assert _steps(again)[0].get("aria-expanded") == "true"


def test_the_open_step_reads_heavier_than_the_others():
    """The open step's sentence is 600, its names on screen with it; the closed ones are light,
    300, their names 400. The open step stands out by weight as well as colour."""
    css = _style()
    shown = _rule(css, '.step-head[aria-expanded="true"] + .step-text')
    assert "color: var(--ink)" in shown and "font-weight: 600" in shown
    assert "font-weight: 600" in _rule(css, '.step-head[aria-expanded="true"] + .step-text .ui')
    assert "font-weight: 400" in _rule(css, ".step-text .ui")


def test_a_label_on_two_lines_starts_level_with_its_value():
    """Lined up on their baselines, a label that wrapped (Duration type, on a phone) set its
    second line beside the value's first: a label with a note is a button, and a button's
    baseline is its last line. Both are trimmed to their own 14px capitals, so their tops are
    their first capitals: lined up at the start, the first lines read across."""
    css = _style()
    field = _rule(css, ".field")
    assert "align-items: start" in field and "baseline" not in field
    assert "text-box: trim-both cap alphabetic" in _rule(css, ".field > dt, .field > dd")
    # the label's line is trimmed to 14px capitals, its own, not the card's 16px: 1.4px lower
    dt = _rule(css, ".field dt")
    assert "font-size: var(--secondary)" in dt and "line-height: 1.4" in dt
    # a label with a note is a button, whose baseline is its last line: a block trimmed to its
    # own capitals instead, so its first line is its top; the last field's to its descenders
    tip = _rule(css, ".field .tip")
    for part in (
        "display: block",
        "width: fit-content",
        "text-align: left",
        "text-box: trim-both cap alphabetic",
    ):
        assert part in tip, part
    assert "text-box: trim-both cap text" in _rule(css, ".field:last-child .tip")
    # trimmed, a label is only as tall as its capitals: its target reaches 24px high again
    assert "inset: calc((24px - 1cap) / -2) calc(var(--s1) * -1)" in _rule(css, ".field .tip::after")


def test_the_card_reads_a_step_under_the_chat():
    """At 16px a step was as large as the answer in the chat beside it. The card is what the
    answer points to, so it reads one step under it: the steps 14px, as the fields, the tabs and
    the sources already were, and the title 16px. A step's sentence is trimmed to its capitals
    and its baseline, with (24px - capitals) / 2 over and under: its capitals stand on the
    middle of its 24px dot, and the air under its last baseline is the same for any number of
    lines."""
    css = _style()
    text = _rule(css, ".step-text")
    assert "font: 300 var(--secondary)/1.5 var(--sans)" in text
    assert "text-box: trim-both cap alphabetic" in text
    assert "padding-block: calc((24px - 1cap) / 2)" in text
    assert "font: 600 var(--body)/1.4 var(--sans)" in _rule(css, ".task-head h1")
    assert "var(--body)" not in "".join(
        _rule(css, s) for s in (".fl", ".val", ".row-text", ".tab", ".ctx dd")
    )


@needs_node
def test_fifteen_steps_stay_one_line_each():
    many = [{**_CARD["steps"][0], "name": f"Step {i}"} for i in range(1, 16)]
    root = _card(steps=many)
    assert len(_steps(root)) == 15 and len(_by_class(root, "step-body")) == 1


@needs_node
def test_a_step_that_fills_a_form_lists_its_fields_without_pretending_to_be_a_form():
    """Boxes that look like inputs, a caret and a red star read as a form to fill in here. The
    fields are a list: the label as the form shows it and what to do. No Required under the
    label: the form marks its mandatory fields itself."""
    root = _card(press=[["button.step-head", 1]])
    (fields,) = _by_class(root, "fields")
    assert fields.tag == "dl"
    assert [_text(_by_class(dt, "fl")[0]) for dt in fields.iter("dt")] == ["Name", "Duration type"]
    assert not _by_class(fields, "req") and "Required" not in _text(fields)
    assert ".req" not in _style()
    assert not list(root.iter("output")) and not _by_class(root, "caret") and not _by_class(root, "fld")


@needs_node
def test_each_field_is_its_label_beside_the_value_to_set():
    """A sentence per field ("Select User specified duration") hid the value in its words: the
    label stands on the left and the value on the right, so a glance down the right side reads
    every change the step makes."""
    root = _card(press=[["button.step-head", 1]])
    (fields,) = _by_class(root, "fields")
    rows = _by_class(fields, "field")
    for row in rows:
        assert [c.tag for c in row] == ["dt", "dd"]
    # where the docs give no value and no choices, the card says nothing it was not told
    assert [[_text(v) for v in _by_class(r, "val")] for r in rows] == [[], ["User specified duration"]]
    assert not _by_class(root, "todo")
    rule = re.search(r"\.field\s*\{([^}]*)\}", _style())
    assert rule and "grid-template-columns" in rule.group(1)


@needs_node
def test_a_field_without_a_value_says_only_what_the_card_was_told():
    """The tool now sends back a field with no value; a card an older server drew may still
    have one. It says nothing it was not told and no "Pick one": a list's choices stand as
    values, and a field with neither shows its hint on the right, in italics, as an example."""
    field = {"value": "", "choice": False, "options": [], "required": False, "hint": ""}
    typed = {**field, "label": "Duration", "value": "4 Hours"}
    marked = {**field, "label": "Schedule", "choice": True, "hint": "Pick the hours."}
    listed = {**field, "label": "Type", "options": ["SLA", "OLA"]}
    open_ = {**field, "label": "Days", "hint": "Days are 24-hour blocks."}
    fields = [typed, marked, listed, open_]
    root = _card(press=[["button.step-head", 1]], steps=[_CARD["steps"][0], {**_CARD["steps"][1], "fields": fields}])
    rows = _by_class(root, "field")
    assert [[_text(v) for v in _by_class(r, "val")] for r in rows] == [["4 Hours"], [], ["SLA or OLA"], []]
    assert [_text(h) for h in _by_class(rows[1], "hint")] == ["Pick the hours."]
    assert [_text(h) for h in _by_class(rows[3], "hint")] == ["Days are 24-hour blocks."]
    assert "Enter your own" not in _text(root) and "Pick one" not in _text(root)
    assert "font-style: italic" in _rule(_style(), ".field .hint")


@needs_node
def test_a_fields_label_opens_its_note_from_a_dotted_underline():
    """Where a field has a value or choices, its hint is a note on them: the label itself opens
    it, underlined in dots as an abbreviation with a title is, so no mark of its own stands in
    the label column (a ringed i read as borrowed, and as a cousin of the step rings). A
    toggletip: it shows on hover, on keyboard focus and on a tap (no hover on a phone), stays
    while the pointer is over it, and Esc hides it (WCAG 1.4.13). The button is named by the
    label and described by the note. A field with neither keeps its hint on the right: there it
    is what to enter."""
    field = {"value": "", "choice": False, "options": [], "required": False}
    valued = {**field, "label": "Duration type", "value": "User specified duration", "hint": "A fixed time."}
    listed = {**field, "label": "Target", "options": ["Response", "Resolution"], "hint": "What the SLA times."}
    typed = {**field, "label": "Name", "hint": "Name that identifies it, e.g. P1."}  # an older card: no value
    steps = [_CARD["steps"][0], {**_CARD["steps"][1], "fields": [valued, listed, typed]}]
    rows = _by_class(_card(press=[["button.step-head", 1]], steps=steps), "field")
    for row, (label, note) in zip(rows[:2], (("Duration type", "A fixed time."), ("Target", "What the SLA times.")), strict=True):
        dt = row.find("dt")
        (button,) = _by_class(dt, "tip")
        assert button.tag == "button" and _text(button) == label and "fl" in button.get("class").split()
        assert button.get("aria-label") is None and button.find(".//svg") is None
        (text,) = _by_class(dt, "tip-text")
        assert text.get("role") == "tooltip" and _text(text) == note
        assert button.get("aria-describedby") == text.get("id")
        assert not _by_class(row.find("dd"), "hint")
    assert not _by_class(rows[2], "tip") and _text(_by_class(rows[2], "hint")[0]) == "Name that identifies it, e.g. P1."
    assert len({_by_class(r, "tip-text")[0].get("id") for r in rows[:2]}) == 2  # one id each
    css = _style()
    tip = _rule(css, ".tip")
    for part in ("text-decoration: underline dotted 1px", "text-decoration-color: var(--ink-2)", "text-underline-offset: 3px"):
        assert part in tip, part
    assert "text-decoration-color: var(--ink)" in _rule(css, ".tip:hover, .tip:focus-visible")
    assert "display: none" in _rule(css, ".tip-text")
    assert "display: block" in _rule(css, ".tip-wrap:is(:hover, :focus-within):not(.tip-off) .tip-text")
    text = _rule(css, ".tip-text")
    for part in ("position: absolute", "bottom: calc(100% + var(--s2))", "background: var(--ink)", "color: var(--bg)",
                 "font: 400 var(--meta)/1.4 var(--sans)"):
        assert part in text, part
    html = panel_html()
    assert "Escape" in html and "tip-off" in html
    # hidden with Esc, it comes back on any new pointer or focus, not only when one leaves
    assert '[[button, "focus"], [button, "blur"], [wrap, "mouseenter"], [wrap, "mouseleave"]]' in html
    assert "helpIcon" not in html and ".tip svg" not in css and '"about"' not in html


@needs_node
def test_an_open_step_ends_with_its_fields_and_the_next_step_opens_from_its_name():
    """No Next button: the step names below are already one press away, so a button that opens
    the next one only repeats them."""
    for press in ([], [["button.step-head", 1]], [["button.step-head", 2]]):
        root = _card(press=press)
        assert not _by_class(root, "next") and not _by_class(root, "next-row")
        assert not [b for b in root.iter("button") if _text(b).startswith("Next")]
    css = _style()
    assert ".next" not in css


def test_a_tabs_count_stands_in_a_filled_pill_not_a_ring():
    """A bare number after a tab's name read as stray text. The count stands in a grey pill, as
    GitHub's and Primer's tab counters do: a circle round one digit, wider round two. Filled and
    smaller, so it does not read as a step's number, which is a ring."""
    css = _style()
    count = _rule(css, ".tab-count")
    for part in ("display: inline-grid", "place-items: center", "min-width: 20px", "height: 20px",
                 "padding: 0 var(--s1)", "border-radius: 999px", "background: var(--box)",
                 "color: var(--ink-2)", "font: 500 var(--meta)/20px var(--sans)",
                 "font-variant-numeric: tabular-nums"):
        assert part in count, part
    assert "border:" not in count


@needs_node
def test_the_card_shows_how_it_works_between_steps_and_sources():
    """One thing at a time, the card stays low: the steps first, then how what they set up runs,
    then the pages. How it works has no count: how many boxes it has says nothing."""
    root = _card()
    tabs = _by_class(root, "tab")
    assert [t.get("role") for t in tabs] == ["tab"] * 3
    assert [_text(_by_class(t, "tab-name")[0]) for t in tabs] == [
        "Steps",
        "How it works",
        "Sources",
    ]
    assert [[_text(c) for c in _by_class(t, "tab-count")] for t in tabs] == [["3"], [], ["2"]]
    assert [t.get("aria-selected") for t in tabs] == ["true", "false", "false"]
    assert _steps(root) and not _by_class(root, "row-box")
    flow = _card(press=[["button.tab", 1]])
    assert _by_class(flow, "flow") and not _steps(flow) and not _by_class(flow, "row-box")
    pages = _card(press=[["button.tab", 2]])
    assert [_text(t) for t in _by_class(pages, "src-title")] == [
        "Create an SLA definition",
        "SLA conditions",
    ]


@needs_node
def test_how_it_works_reads_as_a_list():
    """The figure is drawn for the eye; a screen reader reads the same as a list, one item an
    arrow, in ServiceNow's words, and skips the drawing so nothing is said twice."""
    root = _card(press=[["button.tab", 1]])
    (box,) = _by_class(root, "flow")
    (ol,) = list(box.iter("ol"))
    assert "sr" in ol.get("class").split()
    items = [_text(li) for li in ol]
    assert len(items) == len(SLA.arrows)
    assert items[0] == "Caller, State New, sets off SLA, Stage In progress"
    assert "SLA, Stage In progress, then Stage Paused" in items
    (host,) = _by_class(box, "flow-host")
    assert host.get("aria-hidden") == "true"


@needs_node
def test_how_it_works_reads_in_time_order():
    """By when the change happens, the column of the box an arrow points at: there, the cause
    (an arrow across lanes) before the step into the value."""
    root = _card(press=[["button.tab", 1]])
    (ol,) = list(_by_class(root, "flow")[0].iter("ol"))
    assert [_text(li) for li in ol] == [
        "Caller, State New, sets off SLA, Stage In progress",
        "Assigned to, State On Hold, sets off SLA, Stage Paused",
        "SLA, Stage In progress, then Stage Paused",
        "Assigned to, State In Progress, sets off SLA, Stage In progress",
        "SLA, Stage Paused, then Stage In progress",
        "Assigned to, State Resolved, sets off SLA, Stage Completed",
        "SLA, Stage In progress, then Stage Completed",
    ]


@needs_node
def test_how_it_works_without_arrows_lists_the_boxes():
    boxes = [{**b.model_dump(), "source": 2} for b in SLA.boxes if b.id in ("c1", "s1")]
    flow = {"lanes": ["Caller", "SLA"], "boxes": boxes, "arrows": []}
    root = _card(flow=flow, press=[["button.tab", 1]])
    (ol,) = list(_by_class(root, "flow")[0].iter("ol"))
    assert [_text(li) for li in ol] == ["Caller, State New", "SLA, Stage In progress"]


@needs_node
def test_a_card_without_a_flow_has_no_how_it_works_tab():
    """A task that sets up nothing that runs has steps and pages only; the tab names what it
    holds, so the box under it needs no heading."""
    root = _card(flow=None)
    assert [_text(_by_class(t, "tab-name")[0]) for t in _by_class(root, "tab")] == [
        "Steps",
        "Sources",
    ]
    empty = _card(flow={"lanes": ["Caller"], "boxes": [], "arrows": []})
    assert [_text(_by_class(t, "tab-name")[0]) for t in _by_class(empty, "tab")] == [
        "Steps",
        "Sources",
    ]


@needs_node
def test_an_old_card_with_tables_draws_steps_and_sources():
    """Claude Desktop draws an old answer's card again with the panel it has now: what an older
    server sent as tables, properties or one list is left out, and the rest draws."""
    tables = [
        {"name": "task_sla", "label": "Task SLA", "parent": "", "extends": False, "source": 1}
    ]
    properties = [{"name": "com.snc.sla.x", "default": "false", "description": "", "source": 2}]
    tech = [{"name": "task_sla", "value": "", "note": "", "source": 1}]
    for old in ({"tables": tables, "properties": properties}, {"tech": tech}):
        root = _card(flow=None, **old)
        assert [_text(_by_class(t, "tab-name")[0]) for t in _by_class(root, "tab")] == [
            "Steps",
            "Sources",
        ]
        assert "task_sla" not in _text(root)


def test_the_figure_adds_no_margin_and_takes_the_cards_tokens():
    """The figure's own geometry starts at its first box: the card's --pad is the space round it,
    so its box adds none. Its colours are the card's, so light and dark need no redraw."""
    css = _style()
    assert "display: block" in _rule(css, ".flow svg")
    assert not re.search(r"(?:^|[}\n])\s*\.flow\s*\{", css)
    assert "fill: var(--bg)" in _rule(css, ".flow-box") and "stroke: var(--line)" in _rule(
        css, ".flow-box"
    )
    arrow = _rule(css, ".flow-arrow")
    assert "stroke: var(--flow-arrow)" in arrow and "fill: none" in arrow
    # the arrows say what sets off what: 3:1 against the card (WCAG 1.4.11), not a guide line's --rail
    mix = "color-mix(in srgb, var(--ink-2) 70%, var(--bg))"
    assert mix in _rule(css, ".flow-arrow, .flow-head")
    assert "fill: var(--ink-2)" in _rule(css, ".flow-name, .flow-field")
    assert "fill: var(--ink)" in _rule(css, ".flow-value")
    assert "stroke: var(--line)" in _rule(css, ".flow-rule")


@needs_node
def test_a_page_in_sources_shows_its_address_on_one_line_cut_short():
    """Under the page's title its address, not the section's name: one line, the scheme left off
    as a browser's address bar does, cut with an ellipsis where it runs out of room, the whole
    address on hover. A page with no web address has no second line."""
    rows = _by_class(_card(press=[["button.tab", 2]]), "row-box")
    assert [[_text(u) for u in _by_class(r, "src-url")] for r in rows] == [["www.servicenow.com/docs/y"], ["www.servicenow.com/docs/z"]]
    assert [u.get("title") for r in rows for u in _by_class(r, "src-url")] == ["https://www.servicenow.com/docs/y", "https://www.servicenow.com/docs/z"]
    assert "Procedure" not in _text(rows[0]) and not _by_class(rows[0], "row-note")
    local = {**_CARD["sources"][0], "url": ""}
    (row,) = _by_class(_card(press=[["button.tab", 2]], sources=[local]), "row-box")
    assert not _by_class(row, "src-url")
    url = _rule(_style(), ".src-url")
    for part in ("display: block", "white-space: nowrap", "overflow-x: clip", "text-overflow: ellipsis"):
        assert part in url, part


@needs_node
def test_an_open_step_holds_its_fields_on_its_edge_with_no_box():
    """A box in the card was a frame in a frame: the open step's fields stand on the card, on
    the step's edge, the pairs read across with a thin line between them. 24px from the
    sentence's baseline to the first label's capitals (the sentence's (24px - capitals) / 2 and
    the row's 10px under it, and the rest), and about 34px from the last field to the next
    step's capitals, as from step to step: closer to its own sentence than to the next. 16 and
    42 read backwards; 24 under the fields read tight."""
    root = _card(press=[["button.step-head", 1]])
    (body,) = _by_class(root, "step-body")
    (card,) = list(body)
    assert "box" not in card.get("class").split() and "box" not in body.get("class").split()
    assert [c.get("class").split()[0] for c in card] == ["fields"]
    css = _style()
    assert "padding" not in _rule(css, ".step-body")
    # the dot's column and its gap on the right too, so the lines between fields sit centred
    assert "margin: 0 calc(24px + var(--s3))" in _rule(css, ".step-body")
    assert not re.search(r"(?:^|[}\n])\s*\.step-card\s*\{", css)  # no frame, no padding of its own
    # 24px under the sentence's baseline: it keeps (44px - capitals) / 2 with its row, both 14px
    first = _rule(css, ".fields > .field:first-child")
    assert "font-size: var(--secondary)" in first
    assert "padding-top: calc(var(--s6) - (44px - 1cap) / 2)" in first


@needs_node
def test_the_cards_words_are_english_whatever_the_host_speaks():
    """The card keeps the docs' language: its own words are English in any host, and stay so
    when the host's context arrives after the first draw."""
    root = _card(context={"locale": "nb-NO"}, language="nb")  # an older server
    assert [_text(d) for d in _by_class(root, "ctx")[0].iter("dt")] == ["All"]
    assert [_text(_by_class(t, "tab-name")[0]) for t in _by_class(root, "tab")] == ["Steps", "How it works", "Sources"]
    row = _by_class(root, "step-row")[0]
    assert [b for b in row.iter("a") if b.get("aria-label") == "Source 1: Create an SLA definition, Procedure"]


@needs_node
def test_a_list_field_left_to_the_user_lists_its_choices_and_one_with_a_value_does_not():
    """The choices are what someone needs when the docs leave the pick to them; once the docs
    say what to pick, the others are noise (an older server still sends them)."""
    open_ = {"label": "Target", "value": "", "choice": True, "options": ["Response", "Resolution"], "required": True, "hint": "What it times."}
    three = {"label": "Type", "value": "", "choice": True, "options": ["SLA", "OLA", "Underpinning contract"], "required": False, "hint": ""}
    given = {"label": "Type", "value": "SLA", "choice": True, "options": ["SLA", "OLA"], "required": False, "hint": ""}
    root = _card(press=[["button.step-head", 1]], steps=[_CARD["steps"][0], {**_CARD["steps"][1], "fields": [open_, three, given]}])
    # no "Pick one": the choices stand as values, drawn as a given value is
    assert [_text(v) for v in _by_class(root, "val")] == [
        "Response or Resolution", "SLA, OLA or Underpinning contract", "SLA",
    ]  # fmt: skip
    assert [_text(o) for o in _by_class(root, "opt")] == ["Response", "Resolution", "SLA", "OLA", "Underpinning contract"]
    assert not _by_class(root, "opts-row")
    # every value, given or one to pick from, is drawn alike
    rule = re.search(r"\.val,\s*\.opt\s*\{([^}]*)\}", _style())
    # lighter than the label: the colour tells a value from its label, so weight need not; the
    # step's sentence 600, the labels 500, the values 300 read in that order
    assert rule and "var(--field)" in rule.group(1) and "font-weight: 300" in rule.group(1)
    assert "font: 500 var(--secondary)/1.4 var(--sans)" in _rule(_style(), ".fl")


def test_a_hint_reads_as_a_note_under_the_value_not_a_third_instruction():
    rule = re.search(r"\.field \.hint\s*\{([^}]*)\}", _style())
    assert rule and "var(--meta)" in rule.group(1) and "var(--ink-2)" in rule.group(1)




def test_the_tabs_stay_on_one_line_and_scroll_sideways():
    """On a narrow screen the tabs broke onto a second line; they keep one line and scroll."""
    html = panel_html()
    tabs = re.search(r"\.tabs \{([^}]*)\}", html).group(1)
    assert "flex-wrap: nowrap" in tabs and "overflow-x: auto" in tabs
    assert "white-space: nowrap" in re.search(r"\.tab \{([^}]*)\}", html).group(1)


@needs_node
def test_a_page_opens_from_an_arrow_named_for_screen_readers():
    root = _card(press=[["button.tab", 2]])
    opens = [b for b in root.iter("button") if (b.get("aria-label") or "").startswith("Open page: ")]
    assert [b.get("aria-label") for b in opens] == ["Open page: Create an SLA definition", "Open page: SLA conditions"]
    assert all(_text(b) == "" and b.find(".//svg") is not None for b in opens)
    step = _card()
    assert not [b for b in step.iter("button") if (b.get("aria-label") or "").startswith("Open page: ")]


def _rule(css: str, selector: str) -> str:
    found = re.search(r"(?:^|[}\n])\s*" + re.escape(selector) + r"\s*\{([^}]*)\}", css)
    assert found, selector
    return found.group(1)


def test_the_cards_space_is_measured_to_its_letters():
    """Wherever text meets the edge of a box on the card, its line is trimmed to its capitals
    and its baseline, so the space set is the space seen (a 14px line puts 5px of air over its
    capitals). Controls (tabs, step rows, the menu row) keep their boxes: their text is centred
    in a fixed height and reads even already."""
    css = _style()
    trim = "text-box: trim-both cap alphabetic"
    for selector in (".task-head h1, .task-head .rel", ".row-text"):
        assert trim in _rule(css, selector), selector
    # the title's capitals stand 24px from the card's top, wide and on a phone alike: 16px of
    # the body's top padding and 8px more (on a phone it was 12 and 4, too tight at 16)
    assert "margin-top: var(--s2)" in _rule(css, ".task-head")
    narrow = css.split("@media (max-width: 30rem)", 1)[1]
    assert "margin-top: var(--s1)" not in _rule(narrow, ".task-head")
    assert "margin-top: var(--s1)" in _rule(narrow, ".task-head .rel")  # 8px under the title
    body = re.search(r"body\s*\{([^}]*)\}", narrow).group(1)  # the media rule opens on it
    assert "padding: calc(var(--s4) + var(--safe-top, 0px))" in body
    # 24px from the last line's letters to the card's foot: 20px under the line, whose 24px
    # holds about 5px under the baseline
    assert "calc(var(--s4) + var(--s1) + var(--safe-bottom, 0px))" in body
    # with the release under the title, the tabs stand 16px under it, not 32: the head is
    # one block, the tabs the next
    assert "margin-top: var(--s4)" in _rule(narrow, ".tabs")
    # a row: 16px to its letters all round; the copy or open button centred on the name's
    # capitals, overhanging the text by as much above as below so it adds no height
    assert "padding: var(--s4) 0" in _rule(css, ".row-box")
    assert "margin-block: calc((1cap - 32px) / 2)" in _rule(css, ".row-box > .ib")
    # the page icon on the first line's capitals, however many lines the line wraps to


@needs_node
def test_the_menu_stands_in_the_step_that_goes_there():
    """The path is what the step that goes there follows, so it stands in that step's box, under
    its sentence: the first step that names where the path ends. Where no step does, it opens
    the steps tab; without steps it stays in the head, which keeps the task's name and release."""
    root = _card()
    assert not _by_class(root.find(".//header"), "ctx")
    (panel,) = _by_class(root, "tab-panel")
    (view,) = list(panel)
    assert [c.get("class").split()[0] for c in view] == ["steps"]
    (card,) = _by_class(root, "step-card")
    assert [c.get("class").split()[0] for c in card] == ["ctx"]
    # open a later step and the path goes with the first one
    assert not _by_class(_card(press=[["button.step-head", 1]]), "ctx")
    # matched on the words, not the bold or the case
    named = _card(steps=[{**_CARD["steps"][0], "text": "Navigate to All > SLA > **sla definitions**."}, *_CARD["steps"][1:]])
    assert _by_class(_by_class(named, "step-card")[0], "ctx")
    # no step names it: it opens the steps tab
    elsewhere = _card(steps=[{**_CARD["steps"][0], "text": "Open the form."}, *_CARD["steps"][1:]])
    (view,) = list(_by_class(elsewhere, "tab-panel")[0])
    assert [c.get("class").split()[0] for c in view] == ["ctx", "steps"]
    assert not _by_class(_card(press=[["button.tab", 1]]), "ctx")  # how it works has no menu
    alone = _card(steps=[])
    assert _by_class(alone.find(".//header"), "ctx")


def test_the_menu_in_a_step_stands_under_its_sentence_as_the_fields_do():
    """The path stands under the sentence of the step that goes there, its letters 24px under the
    sentence's baseline as the fields' are: a 32px row holds (32px - capitals) / 2 of air over
    its letters, given back. Where the step holds the path and fields, a thin line parts them."""
    css = _style()
    menu = _rule(css, ".step-card > .ctx")
    for part in (
        "--air: calc((32px - 1cap) / 2)",
        "margin-top: calc(var(--s6) - (44px - 1cap) / 2 - var(--air))",
        "padding: 0 0 calc(var(--s4) - var(--air))",
    ):
        assert part in menu, part
    assert "border-top: 0.5px solid var(--line)" in _rule(css, ".step-card > * + *")
    assert ".step-card .path-tree" not in css and ".step-card .path-toggle" not in css
    # on a phone the label stands over the path, trimmed, its letters on the same 24px
    narrow = css.split("@media (max-width: 30rem)", 1)[1]
    assert "margin-top: calc(var(--s6) - (44px - 1cap) / 2)" in _rule(narrow, ".step-card > .ctx")
    assert "text-box: trim-both cap alphabetic" in _rule(narrow, ".step-card > .ctx dt")


def test_a_rail_runs_down_from_the_open_step_beside_its_fields_only():
    """A line through the open step's dot runs from 6px under it down beside the fields it opened,
    to 6px over the next dot, or to the last field where it is the last step: it ties the
    fields to their step. None between closed steps, where short dashes read as joined dots,
    and none on a step with nothing under it. 6px clear of the dots: at 4px it read as joined."""
    css = _style()
    # the open step's body margin stays in its item, so the line reaches 6px over the next dot
    assert "position: relative" in _rule(css, ".steps > li") and "display: flow-root" in _rule(css, ".steps > li")
    rail = _rule(css, ".steps > li:has(> .step-body)::before")
    for part in ('content: ""', "position: absolute", "left: 11.5px", "border-left: 1px solid var(--line)",
                 "top: calc((44px - 24px) / 2 + 24px + 6px)", "bottom: calc(((44px - 24px) / 2 - 6px) * -1)"):
        assert part in rail, part
    assert "bottom: 0" in _rule(css, ".steps > li:last-child:has(> .step-body)::before")
    assert ".steps > li:not(:last-child)::before" not in css


def test_the_tabs_fade_out_only_on_a_side_that_hides_more():
    """Where the tabs scroll, a side fades where more tabs lie past it: none on the left at the
    start, none on the right at the end, both in between. A mask the tabs' scroll turns on and
    off by side; a script reads the scroll, so it works in every host, and a side with nothing
    past it keeps a hard edge."""
    css = _style()
    tabs = _rule(css, ".tabs")
    assert "--fade-s: 0px" in tabs and "--fade-e: 0px" in tabs
    assert "mask-image: linear-gradient(to right, transparent, #000 var(--fade-s), #000 calc(100% - var(--fade-e)), transparent)" in tabs
    assert "--fade-s: var(--s8)" in _rule(css, ".tabs.fade-start")
    assert "--fade-e: var(--s8)" in _rule(css, ".tabs.fade-end")
    html = panel_html()
    assert 'tabs.classList.toggle("fade-start", tabs.scrollLeft > 1)' in html
    assert 'tabs.classList.toggle("fade-end", tabs.scrollLeft + tabs.clientWidth < tabs.scrollWidth - 1)' in html
    assert 'tabs.addEventListener("scroll", fade' in html


def test_the_tabs_are_underlined_on_one_line_under_a_head_without_one():
    """The head is the task and its release, set apart from the tabs by 24px of air, not a
    line. The tabs are words; the one shown has a 2px stroke standing on one hairline, edge to
    edge, that sets the tabs apart from what they hold. The stroke is a border, which forced
    colours keep (they drop shadows)."""
    css = _style()
    head = _rule(css, ".task-head")
    assert "border-bottom" not in head and "padding-bottom" not in head
    tabs = _rule(css, ".tabs")
    # the tabs scroll inside the card's padding, so on a phone they are cut 16px from the edge,
    # not at it; the hairline still runs edge to edge, as the top of what they hold
    assert "border-bottom" not in tabs and "padding: 0" not in tabs and "var(--pad) * -1" not in tabs
    assert "overflow-x: auto" in tabs
    panel = _rule(css, ".tab-panel")
    for part in ("margin-inline: calc(var(--pad) * -1)", "padding-inline: var(--pad)", "border-top: 1px solid var(--line)"):
        assert part in panel, part
    # 32px from the title's baseline to the tabs' capitals: the line's air over them taken off
    assert "calc(var(--s8) - (1lh - 1cap) / 2)" in tabs
    tab = _rule(css, ".tab")
    assert "border-bottom: 2px solid transparent" in tab and "background" not in tab
    # the tabs' names light, 300, as the closed steps are; the one shown 500
    assert "font: 300 var(--secondary)/1.4 var(--sans)" in tab and "font: 300 var(--secondary)/1.4 var(--sans)" in tabs
    shown = _rule(css, '.tab[aria-selected="true"]')
    assert "border-bottom-color: var(--ink)" in shown and "background" not in shown
    assert "font-weight: 500" in shown
    assert "padding-top: var(--pad)" in _rule(css, ".tab-panel")
    assert "margin-top: -10px" in _rule(css, ".steps")


def test_the_menu_in_the_steps_stands_on_the_card_with_its_end_in_grey():
    """In the steps the menu needs no box of its own: it stands on the card, on the steps'
    edge, and the row where the path ends is the grey one. In the head (a card without steps)
    it keeps its box, the end row white on it."""
    css = _style()
    assert "background: var(--box)" in _rule(css, ".path-tree li[aria-current]")
    assert not re.search(r"\.ctx\.box \.path-tree li\[aria-current\]\s*\{", css)  # white box
    # 16px from the tabs' line to the menu's letters and from them, or the end row, to the
    # first step: a 32px row holds (32px - capitals) / 2 of air over and under its letters
    view = _rule(css, ".steps-view > .ctx")
    assert "--air: calc((32px - 1cap) / 2)" in view
    assert "margin: calc(var(--air) * -1) 0 calc(var(--s4) - var(--air))" in view
    assert "padding-bottom: var(--air)" in _rule(css, ".steps-view .path-tree")


@needs_node
def test_the_menu_has_a_box_only_in_the_head():
    (menu,) = _by_class(_card(), "ctx")  # in the step's box, so no box of its own
    assert "box" not in menu.get("class").split()
    (alone,) = _by_class(_card(steps=[]), "ctx")
    assert "box" in alone.get("class").split()


def test_the_pages_stand_on_the_card_with_a_line_between_rows():
    """No box round the rows of a tab: they stand on the card, as the steps do. The list gives
    back the 16px over its first row's letters and under its last, so the letters sit the card's
    padding from the tabs' line and from the card's foot, and a hairline runs between rows."""
    css = _style()
    rows = _rule(css, ".row-boxes")
    assert "margin: calc(var(--s4) * -1) 0" in rows and "padding" not in rows
    row = _rule(css, ".row-box")
    assert "padding: var(--s4) 0" in row and "background" not in row
    assert "border-top: 0.5px solid var(--line)" in _rule(css, ".row-box + .row-box")


@needs_node
def test_how_it_works_and_the_pages_have_no_box():
    root = _card(press=[["button.tab", 2]])
    (rows,) = _by_class(root, "row-boxes")
    assert "box" not in rows.get("class").split()
    assert not _by_class(root, "box")
    flow = _card(press=[["button.tab", 1]])
    assert _by_class(flow, "flow") and not _by_class(flow, "box")


def test_every_tab_holds_its_words_on_the_steps_edge():
    """The steps set the edge: a 24px column for the dot, 12px, then the words. The pages put
    their number in that column."""
    css = _style()
    slot = _rule(css, ".src-slot")
    assert "width: 24px" in slot and "justify-content: center" in slot
    assert "gap: var(--s3)" in _rule(css, ".row-box")


def test_the_card_has_24px_from_the_tabs_line_and_to_its_foot():
    """What a tab holds starts 24px under the tabs' line (a box's edge, or the menu's letters)
    and ends 24px over the card's foot. The last step row keeps 10px of its 44px under its dot,
    and an open last step a 12px margin under its box: both are taken off."""
    css = _style()
    assert "padding-top: var(--pad)" in _rule(css, ".tab-panel")
    assert "margin-bottom: -10px" in _rule(css, ".steps > li:last-child > .step-row:last-child")
    assert "margin-bottom: 0" in _rule(css, ".steps > li:last-child > .step-body")


def test_the_boxes_round_by_the_rule_for_nested_corners():
    """A box inside another rounds by the nesting rule: its radius is the outer one less the
    space between their edges (Cloud Four, "The math behind nesting rounded corners"). Where
    that comes to 0 or less, square corners do not feel right (Chris Coyier), so each level has
    a floor: 12px for a box on the card, a softer corner than the 8px of a button, so the box
    reads as a part of the card and not a control. The card is the host's frame (its large
    radius, 14px where it sends none) with the panel's padding inside it. Every box stands on
    the card, so one level is all there is."""
    css = _style()
    body = _rule(css, "body")
    assert "--radius-frame: var(--border-radius-lg, 14px)" in body
    assert "--radius-lg: max(12px, calc(var(--radius-frame) - var(--pad)))" in body
    assert "--radius-nest" not in css
    assert "border-radius: var(--radius-lg)" in _rule(css, ".box")
    assert "border-radius" not in _rule(css, ".fields")


def test_a_box_ends_the_cards_padding_under_its_last_letters_descenders_and_all():
    """Measured to the baseline, the last line of a box hung its descenders into the box's foot:
    the p of Stop condition stood 20.5px over the edge where the grey row at the end of a path
    stood 24. Where text ends a box, its last line is trimmed to the descenders, so the foot is
    the card's padding under the letters as they are drawn."""
    css = _style()
    assert "text-box: trim-both cap text" in _rule(css, ".field:last-child > dt, .field:last-child > dd")


def test_the_cards_lines_are_the_hosts_lightest_border_as_its_frame_is():
    """The host frames the card in its lightest border; the card drew its lines, the tabs' rule,
    the step box and the step rings in the host's primary border, the strongest, so they stood
    darker than the frame round them. Every line on the card is the host's tertiary border."""
    css = _style()
    assert "--line: var(--color-border-tertiary, var(--color-border-primary, var(--color-border-default," in css
    assert "border: 1.5px solid var(--line)" in _rule(css, ".dot")


def test_a_steps_fields_fill_their_box_16px_from_its_edges_with_no_rail():
    """With the sentence on the step's row there is no chevron to hang a line from: the fields
    fill the box, 16px from its edges on both sides (it was 30 on the left, 24 on the right),
    a thin line between them and none over the first."""
    css = _style()
    assert "padding" not in _rule(css, ".fields")
    field = _rule(css, ".field")
    assert "border-top" not in field and "padding: var(--s4) 0" in field
    assert "border-top: 0.5px solid var(--line)" in _rule(css, ".field + .field")
    assert ".field::before" not in css and "--say-cap" not in css


def test_a_phone_keeps_16px_where_a_wide_card_has_24():
    """The space under the tabs' line and inside the boxes follows the card's own padding:
    24px wide, 16px on a phone, where 24 would crowd the text."""
    css = _style()
    assert "--pad: var(--s4)" in css.split("@media (max-width: 30rem)", 1)[1]
    assert "padding-top: var(--pad)" in _rule(css, ".tab-panel")


def test_a_steps_fields_share_one_outlined_box_with_a_line_between_them():
    """A box for each field made a stack of boxes; one box holds the step's fields, 16px round
    them, and a thin line between them. Every box on the
    card is outlined in the card's line colour, not filled: drawn inside its edge, so the space
    to the letters stays as measured."""
    css = _style()
    lst = re.search(r"\.fields\s*\{([^}]*)\}", css).group(1)
    # measured to the letters, not the line box: each field's text is trimmed to its capitals
    # and its baseline, so 16px in a field reads as 16px to the box's edges and either side of
    # a line (untrimmed, 24px read as 28 above the first label)
    assert "background" not in lst
    box = _rule(css, ".box")
    # its outline as thin as the lines between the fields, so it reads no heavier than they do
    assert "background" not in box and "box-shadow: inset 0 0 0 0.5px var(--line)" in box
    # in forced colours a shadow is not drawn: there the box has a border
    assert ".box { border: 1px solid CanvasText; }" in css or ".dot, .box { border: 1px solid CanvasText; }" in css
    field = re.search(r"\.field\s*\{([^}]*)\}", css).group(1)
    assert "background" not in field and "padding: var(--s4) 0" in field
    # a line between fields, none over the first: the box's edge is above it
    assert "border-top" not in field
    trim = re.search(r"\.field > dt,\s*\.field > dd\s*\{([^}]*)\}", css)
    assert trim and "text-box: trim-both cap alphabetic" in trim.group(1)


def _pair(css: str, name: str) -> tuple[str, str]:
    # a host colour where the host sends one, else the panel's own pair
    found = re.search(
        r"--" + name + r":\s*(?:var\(--[\w-]+,\s*)?light-dark\((#[0-9a-f]{6}),\s*(#[0-9a-f]{6})\)", css
    )
    assert found, name
    return found.group(1), found.group(2)


def _ratio(a: str, b: str) -> float:
    def lum(hex_: str) -> float:
        rgb = [int(hex_[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_text_on_the_card_and_on_its_grey_boxes_reads_at_4_5_to_1():
    """The values are blue on the grey of the fields' box now, not on white: 4.49:1 failed
    WCAG 1.4.3 there. Every text colour holds 4.5:1 on both grounds, light and dark."""
    css = _style()
    for text in ("ink", "ink-2", "field"):
        for ground in ("bg", "box"):
            for i, scheme in enumerate(("light", "dark")):
                ratio = _ratio(_pair(css, text)[i], _pair(css, ground)[i])
                assert ratio >= 4.5, (text, ground, scheme, round(ratio, 2))


# ---- how it works: a flow laid out as swimlanes ------------------------------------------------


def _flow(flow, width: int, svg: bool = False):
    """The layout flowLayout gives a flow at `width` (a letter 6.5px wide), or flowSvg's markup."""
    (out,) = _render(
        {"op": "flow", "flow": flow.model_dump(by_alias=True), "width": width, "svg": svg}
    )
    return out


def _flow_flows():
    from test_flow import SLA, UP

    return SLA, UP


def _shape(lanes, boxes, arrows):
    """A flow of plain boxes: `boxes` is (id, lane) pairs, `arrows` (from, to) pairs."""
    from snow_docs_mcp.results import FlowIn

    return FlowIn.model_validate(
        {
            "lanes": lanes,
            "boxes": [
                {"id": i, "lane": lane, "field": "State", "value": "x", "source": "x"}
                for i, lane in boxes
            ],
            "arrows": [{"from": a, "to": b} for a, b in arrows],
        }
    )


def _harder_flows():
    # a tie across three lanes, pushed right by a chain in the top lane and one in the bottom
    tie = _shape(
        ["A", "B", "C"],
        [("a0", "A"), ("a1", "A"), ("b1", "B"), ("c0", "C"), ("c1", "C"), ("c2", "C")],
        [("a0", "a1"), ("a1", "b1"), ("c1", "b1"), ("c0", "c1"), ("c1", "c2")],
    )
    # a long chain in one lane ties to the middle of a short one and pushes the rest right
    pushed = _shape(
        ["A", "B"],
        [("a0", "A"), ("a1", "A"), ("a2", "A"), ("b0", "B"), ("b1", "B"), ("b2", "B"), ("b3", "B")],
        [("a0", "a1"), ("a1", "a2"), ("b0", "b1"), ("b1", "b2"), ("b2", "b3"), ("b3", "a1")],
    )
    return tie, pushed


@needs_node
@pytest.mark.parametrize("which", ["sla", "up", "tie", "pushed"])
def test_flow_columns_match_the_server(which):
    """The panel places a box in the column flow.py's columns() gives it, and within a lane the
    boxes stand left to right in that order: the two copies of the rule cannot drift apart."""
    from snow_docs_mcp.flow import columns, shape_problem

    flow = dict(zip(["sla", "up", "tie", "pushed"], [*_flow_flows(), *_harder_flows()]))[which]
    assert shape_problem(flow) == ""
    layout = _flow(flow, 650)
    assert {b["id"]: b["col"] for b in layout["boxes"]} == columns(flow)
    lane_of = {b.id: b.lane for b in flow.boxes}
    for lane in flow.lanes:
        row = sorted((b for b in layout["boxes"] if lane_of[b["id"]] == lane), key=lambda b: b["x"])
        assert [b["col"] for b in row] == sorted(b["col"] for b in row)


@needs_node
def test_flow_leaves_out_an_arrow_to_no_box():
    """The server refuses such an arrow; the panel still draws the rest as if it were not sent."""
    sla, _ = _flow_flows()
    data = sla.model_dump(by_alias=True)
    data["arrows"].append({"from": "c1", "to": "ghost"})
    data["arrows"].append({"from": "ghost", "to": "s4"})
    stray = _flow(type(sla).model_validate(data), 650)
    clean = _flow(sla, 650)
    assert stray["boxes"] == clean["boxes"] and stray["arrows"] == clean["arrows"]


@needs_node
def test_flow_breaks_a_word_wider_than_its_box():
    """A name wider than its box breaks after "_" or "." where it can, else between letters:
    it wraps and the box grows, and no line is wider than the box's text."""
    sla, _ = _flow_flows()
    data = sla.model_dump(by_alias=True)
    words = {
        "s4": "u_sla_definition_stage",
        "s2": "abcdefghijklmnopqrstuvwx",
        "a3": "sla.stage.paused",
    }
    for b in data["boxes"]:
        b["value"] = words.get(b["id"], b["value"])
    layout = _flow(type(sla).model_validate(data), 328)
    assert layout["turned"] is True
    box = {b["id"]: b for b in layout["boxes"]}
    assert box["s4"]["value"] == ["u_sla_", "definition_", "stage"]
    assert box["s2"]["value"] == ["abcdefghijk", "lmnopqrstuv", "wx"]
    assert box["a3"]["value"] == ["sla.stage.", "paused"]
    for b in layout["boxes"]:
        for line in b["field"] + b["value"]:
            assert len(line) * 6.5 <= b["w"] - 2 * 8, (b["id"], line)
    assert box["s4"]["h"] >= (1 + 3) * 16 + 16


@needs_node
def test_flow_wide_adds_no_margin():
    """Wide, the figure starts at its first box and ends at its last, the lane names on its left
    edge and the last box on its right: the card's --pad is the only space around it. The name
    column is the widest name and the 24px gap, so no name wraps."""
    sla, _ = _flow_flows()
    layout = _flow(sla, 650)
    boxes = layout["boxes"]
    assert layout["turned"] is False
    assert min(b["y"] for b in boxes) == 0
    assert max(b["y"] + b["h"] for b in boxes) == layout["height"]
    assert min(n["x"] for n in layout["names"]) == 0
    assert max(b["x"] + b["w"] for b in boxes) == pytest.approx(650)
    assert min(b["x"] for b in boxes) == -(-len("Assigned to") * 6.5 // 1) + 24
    lane_of = {b.id: b.lane for b in sla.boxes}
    for lane in sla.lanes:
        assert len({b["y"] for b in boxes if lane_of[b["id"]] == lane}) == 1


@needs_node
def test_flow_turns_when_boxes_would_be_narrow():
    """When the wide boxes would come out under 86px, the lanes become columns with their names
    on top and time runs down, as on a phone."""
    sla, _ = _flow_flows()
    assert _flow(sla, 650)["turned"] is False
    layout = _flow(sla, 328)
    assert layout["turned"] is True
    assert len({b["x"] for b in layout["boxes"]}) == 3
    assert min(b["w"] for b in layout["boxes"]) >= 86
    assert {n["y"] for n in layout["names"]} == {9}
    assert min(b["y"] for b in layout["boxes"]) == 24
    assert max(b["x"] + b["w"] for b in layout["boxes"]) == pytest.approx(328)


def _ends(d: str) -> tuple[float, float]:
    """The first and last coordinate of a straight arrow: M x y V y2 (or H x2)."""
    numbers = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", d)]
    return numbers[1 if "V" in d else 0], numbers[-1]


@needs_node
def test_flow_arrows_point_both_ways():
    """A reply to an earlier lane points up, from the top of its box to 2px under the box it
    points at; an arrow down ends 2px over its box."""
    _, up = _flow_flows()
    layout = _flow(up, 650)
    box = {b["id"]: b for b in layout["boxes"]}
    arrow = {(a["from"], a["to"]): a["d"] for a in layout["arrows"]}
    start, end = _ends(arrow["p2", "r2"])
    assert end < start
    assert start == box["p2"]["y"]
    assert end == box["r2"]["y"] + box["r2"]["h"] + 2
    start, end = _ends(arrow["r1", "p1"])
    assert start == box["r1"]["y"] + box["r1"]["h"]
    assert end == box["p1"]["y"] - 2


def _flow_figure(flow, width: int) -> ET.Element:
    return ET.fromstring(_flow(flow, width, svg=True))


@needs_node
def test_flow_svg_says_only_lanes_fields_and_values():
    """No arrow text, note or legend: the figure's words are the lane names and each box's field
    and value, all 12px: names 400, fields 300, values 500."""
    for flow in _flow_flows():
        figure = _flow_figure(flow, 650)
        texts = list(figure.iter("text"))
        expected = [*flow.lanes, *(b.field for b in flow.boxes), *(b.value for b in flow.boxes)]
        assert sorted(t.text for t in texts) == sorted(expected)
        assert {t.get("font-size") for t in texts} == {"12"}
        weight = {"flow-name": "400", "flow-field": "300", "flow-value": "500"}
        for t in texts:
            assert t.get("font-weight") == weight[t.get("class")], ET.tostring(t)
        # the host is aria-hidden and the hidden list says it all: the figure has no role
        assert figure.get("role") is None


@needs_node
def test_flow_redraws_at_a_new_width():
    """Drawn again at a phone's width, the figure is as wide as it is given, and turned."""
    sla, _ = _flow_flows()
    wide, narrow = _flow_figure(sla, 650), _flow_figure(sla, 328)
    assert wide.get("viewBox").split()[2] == "650"
    assert narrow.get("viewBox").split()[2] == "328"

    def anchors(figure):
        return {t.get("text-anchor") for t in figure.iter("text") if t.get("class") == "flow-name"}

    assert anchors(wide) == {"start"}
    assert anchors(narrow) == {"middle"}


def test_a_field_left_open_shows_its_hint_level_with_its_label():
    """A field the user left open shows its hint where the value would stand, in italics: it
    starts level with the label, as a value does, with no gap above it of its own."""
    css = _style()
    assert "margin-top: 0" in _rule(css, ".field dd > .hint:first-child")


def test_the_card_is_set_in_the_system_font_whatever_font_the_host_sends():
    """Claude Desktop sends its own sans as --font-sans, and the card's weights, set and measured
    in the system font, ran heavy in it. The card keeps the system font in every host, as the
    instance's own neutral sans, so the words read as they do on screen."""
    css = _style()
    root = _rule(css, ":root")
    assert "--sans: ui-sans-serif, system-ui, -apple-system" in root
    assert "--mono: ui-monospace" in root
    assert "var(--font-sans" not in css and "var(--font-mono" not in css


# ---- the first card: drawn from Claude's arguments while the server checks them ---------------
#
# The server reads every cited passage before it answers, and the host can take a while to pass
# the result on (or pass on a stand-in for it). After a second the panel draws the card from the
# arguments it already has; the result then takes its place and keeps what the user has open.


# ids as the docs tools return them, so the first card's id check passes them as the server does
A = "australia:markdown/slm/a.md::Create an SLA definition"
B = "australia:markdown/slm/b.md::SLA conditions"
C = "australia:markdown/slm/c.md::SLA stages"

ARGS = {
    "title": "Create an SLA definition",
    "where": "All > Service Level Management > SLA Definitions",
    "steps": [
        {"name": "Fill in", "text": "Open **SLA Definitions**, select **New** and fill in the form.", "source": A,
         "fields": [{"label": "Duration type", "value": "", "options": ["User specified", "Relative"],
                     "required": False, "hint": ""}]},
        {"name": "Conditions", "text": "Set when the SLA starts, pauses and stops.", "source": B, "fields": []},
    ],
    "flow": {"lanes": ["Incident", "SLA"],
             "boxes": [{"id": "i1", "lane": "Incident", "field": "State", "value": "New", "source": B},
                       {"id": "s1", "lane": "SLA", "field": "Stage", "value": "In progress", "source": C}],
             "arrows": [{"from": "i1", "to": "s1"}]},
}  # fmt: skip

RESULT = {
    "ok": True, "message": "Showing the card 'Create an SLA definition' to the user.",
    "title": "Create an SLA definition", "language": "en", "release": "australia",
    "where": ["All", "Service Level Management", "SLA Definitions"],
    "steps": [
        {"name": "Fill in", "text": "Open **SLA Definitions**, select **New** and fill in the form.", "source": 1,
         "fields": [{"label": "Duration type", "value": "", "choice": True, "options": ["User specified", "Relative"],
                     "required": False, "hint": ""}]},
        {"name": "Conditions", "text": "Set when the SLA starts, pauses and stops.", "source": 2, "fields": []},
    ],
    "flow": {"lanes": ["Incident", "SLA"],
             "boxes": [{"id": "i1", "lane": "Incident", "field": "State", "value": "New", "source": 2},
                       {"id": "s1", "lane": "SLA", "field": "Stage", "value": "In progress", "source": 3}],
             "arrows": [{"from": "i1", "to": "s1"}]},
    "sources": [
        {"n": 1, "id": A, "title": "Create an SLA definition", "section": "", "url": "https://www.servicenow.com/docs/a", "release": "australia"},
        {"n": 2, "id": B, "title": "SLA conditions", "section": "", "url": "https://www.servicenow.com/docs/b", "release": "australia"},
        {"n": 3, "id": C, "title": "SLA stages", "section": "", "url": "https://www.servicenow.com/docs/c", "release": "australia"},
    ],
}  # fmt: skip


def _with_first_step(**changes) -> dict:
    return {**ARGS, "steps": [{**ARGS["steps"][0], **changes}, ARGS["steps"][1]]}


_BOXES = ARGS["flow"]["boxes"]


def _with_flow(**changes) -> dict:
    return {**ARGS, "flow": {**ARGS["flow"], **changes}}


def _box(id: str, lane: str, **changes) -> dict:
    return {**_BOXES[0], "id": id, "lane": lane, **changes}


# Flows whose shape flow.py's shape_problem refuses with no docs to read; the first card refuses
# each too, and test_the_server_refuses_every_flow_the_first_card_refuses holds the two together.
FLOWS_REFUSED = [
    pytest.param({"lanes": ["Incident"]}, id="a box in a lane not listed"),
    pytest.param({"lanes": ["Incident", "SLA", "Task", "Problem"],
                  "boxes": _BOXES + [_box("t1", "Task"), _box("p1", "Problem")]}, id="4 lanes"),
    pytest.param({"lanes": ["Incident"], "arrows": [],
                  "boxes": [_box(f"b{i}", "Incident") for i in range(13)]}, id="13 boxes"),
    pytest.param({"lanes": ["Incident", "SLA", " "]}, id="an empty lane name"),
    pytest.param({"lanes": ["Incident", "SLA", "SLA"]}, id="a lane listed twice"),
    pytest.param({"lanes": ["Incident", "SLA", "Task"]}, id="a lane with no boxes"),
    pytest.param({"arrows": [{"from": "i1", "to": "x9"}]}, id="an arrow to no box"),
    pytest.param({"lanes": ["Incident", "S\nLA"], "boxes": [_BOXES[0], {**_BOXES[1], "lane": "S\nLA"}]},
                 id="a lane name with a line break"),
    pytest.param({"lanes": ["Incident", "L" * 25], "boxes": [_BOXES[0], {**_BOXES[1], "lane": "L" * 25}]},
                 id="a 25-character lane name"),
    pytest.param({"lanes": ["Incident", "SLA."], "boxes": [_BOXES[0], {**_BOXES[1], "lane": "SLA."}]},
                 id="a lane name with a full stop"),
    pytest.param({"boxes": [{**_BOXES[0], "field": " "}, _BOXES[1]]}, id="an empty field"),
    pytest.param({"boxes": [_BOXES[0], {**_BOXES[1], "value": ""}]}, id="an empty value"),
    pytest.param({"boxes": [_BOXES[0], {**_BOXES[1], "value": "In\nprogress"}]}, id="a value with a line break"),
    pytest.param({"boxes": [{**_BOXES[0], "field": "F" * 25}, _BOXES[1]]}, id="a 25-character field"),
    pytest.param({"boxes": [_BOXES[0], {**_BOXES[1], "value": "In progress."}]}, id="a value with a full stop"),
    pytest.param({"arrows": [{"from": "i1", "to": "s1"}] * 2}, id="an arrow listed twice"),
    pytest.param({"lanes": ["Incident"], "boxes": [_box("i1", "Incident"), _box("i2", "Incident")],
                  "arrows": [{"from": "i1", "to": "i2"}, {"from": "i2", "to": "i1"}]}, id="arrows that loop back"),
    pytest.param({"lanes": ["Incident"], "boxes": [_box("i1", "Incident")],
                  "arrows": [{"from": "i1", "to": "i1"}]}, id="an arrow to its own box"),
    pytest.param({"boxes": _BOXES + [_box("i2", "Incident")],
                  "arrows": [{"from": "i1", "to": "s1"}, {"from": "i2", "to": "s1"}]},
                 id="two boxes of a lane tied into one column"),
    pytest.param({"lanes": ["Incident"], "boxes": [_box("i1", "Incident"), _box("i2", "Incident")], "arrows": []},
                 id="two boxes of a lane in one column"),
    pytest.param({"lanes": ["Incident"], "boxes": [_box(f"b{i}", "Incident") for i in range(9)],
                  "arrows": [{"from": f"b{i}", "to": f"b{i + 1}"} for i in range(8)]}, id="9 columns"),
    pytest.param({"lanes": ["Incident"], "boxes": [_box(f"b{i}", "Incident") for i in range(3)],
                  "arrows": [{"from": "b0", "to": "b1"}, {"from": "b1", "to": "b2"}, {"from": "b0", "to": "b2"}]},
                 id="an arrow under a box of its lane"),
    pytest.param({"lanes": ["Incident", "SLA", "Task"], "boxes": _BOXES + [_box("t1", "Task")],
                  "arrows": [{"from": "i1", "to": "t1"}]}, id="an arrow through a box of another lane"),
]  # fmt: skip

REFUSED = [
    pytest.param({**ARGS, "steps": [ARGS["steps"][1]] * 13}, id="13 steps"),
    pytest.param(_with_first_step(name="x" * 21), id="a 21-character name"),
    pytest.param(_with_first_step(source=""), id="a step with no source"),
    pytest.param(_with_first_step(fields=ARGS["steps"][0]["fields"] * 9), id="9 fields"),
    pytest.param(
        _with_first_step(fields=[{**ARGS["steps"][0]["fields"][0], "value": "Fixed"}]),
        id="a value that is not one of the choices",
    ),
    pytest.param(_with_first_step(source="https://www.servicenow.com/docs/r/slm/a.html"), id="a URL as a source"),
    pytest.param(_with_flow(boxes=[{**_BOXES[0], "source": "SLA conditions"}, _BOXES[1]]),
                 id="a page title as a box's source"),
    *[pytest.param(_with_flow(**p.values[0]), id=p.id) for p in FLOWS_REFUSED],
]  # fmt: skip


def _first(args: dict, **kw) -> ET.Element:
    (markup,) = _render({"op": "input", "args": args, **kw})
    return _dom(markup)


def tabs(dom: ET.Element) -> list[str]:
    return [_text(n) for n in _by_class(dom, "tab-name")]


def _picked_tab(dom: ET.Element) -> str:
    (tab,) = [t for t in _by_class(dom, "tab") if t.get("aria-selected") == "true"]
    return _text(_by_class(tab, "tab-name")[0])


@needs_node
def test_a_card_with_every_value_set_waits_for_the_servers_answer():
    """Only a card with a value left open is held while the user fills in the form, after the
    server's checks have passed. One with every value set comes straight back: a first card
    drawn before the server's word could show a flow the docs do not back, then vanish."""
    filled = _with_first_step(fields=[{**ARGS["steps"][0]["fields"][0], "value": "Relative"}])
    dom = _first(filled, elapse=True)
    assert not dom.findall(".//*[@role='tablist']")
    # a stand-in for its result still draws it from the arguments
    stand_in = {"content": [{"type": "text", "text": "ctx_search(...) (6913 B)"}]}
    assert "Steps" in tabs(_first(filled, elapse=True, result=stand_in))
    # and the result itself draws it
    assert "Sources" in tabs(_first(filled, elapse=True, result={"structuredContent": RESULT}))


@needs_node
def test_after_a_second_without_a_result_the_card_draws_from_the_arguments():
    dom = _first(ARGS, elapse=True)
    assert "Steps" in tabs(dom) and "How it works" in tabs(dom) and "Sources" not in tabs(dom)
    cites = [c for c in dom.iter() if "cite" in (c.get("class") or "").split()]
    # numbered by first use, as the server numbers them; no page to open yet
    assert [c.text for c in cites] == ["1", "2"] and not any(c.tag == "a" for c in cites)
    # an open field shows its options
    assert "User specified" in _text(dom) and "Relative" in _text(dom)
    assert "SLA Definitions" in _text(dom)  # where, split on ">"


@needs_node
def test_before_the_second_is_up_the_panel_is_still_busy():
    dom = _first(ARGS)
    assert not dom.findall(".//*[@role='tablist']") and "Making the card" in _text(dom)


@needs_node
def test_a_result_within_the_second_draws_only_the_results_card():
    dom = _first(ARGS, result={"structuredContent": RESULT})
    assert "Sources" in tabs(dom)
    assert any(c.tag == "a" for c in _by_class(dom, "cite"))


@needs_node
@pytest.mark.parametrize("bad", REFUSED)
def test_arguments_the_server_would_refuse_draw_no_card(bad):
    dom = _first(bad, elapse=True)
    assert not dom.findall(".//*[@role='tablist']")  # still the busy state
    assert "Making the card" in _text(dom)


def test_the_server_refuses_every_flow_the_first_card_refuses():
    from snow_docs_mcp.flow import shape_problem
    from snow_docs_mcp.results import FlowIn

    assert shape_problem(FlowIn.model_validate(ARGS["flow"])) == ""
    for p in FLOWS_REFUSED:
        assert shape_problem(FlowIn.model_validate({**ARGS["flow"], **p.values[0]})), p.id


ID_SAMPLES = [
    A,
    "brazil:markdown/slm/t_CreateAnSLADefinition.md::Create > Procedure::2",
    "markdown/slm/a.md::Create an SLA definition",
    "australia:markdown/slm/a.md::",
    "https://www.servicenow.com/docs/r/slm/a.html",
    "Create an SLA definition",
    "australia:markdown/slm/a.md",
    "australia:slm/a.md::Create",
]


@needs_node
def test_the_first_card_reads_a_source_id_as_the_server_does():
    from snow_docs_mcp.search import parse_id

    (got,) = _render({"op": "ids", "ids": ID_SAMPLES})
    assert got == [parse_id(i) is not None for i in ID_SAMPLES]
    assert got[:4] == [True] * 4 and not any(got[4:])  # a URL, a title, no "::", no "markdown/"


@needs_node
def test_a_stopped_call_draws_no_first_card_after_it():
    dom = _first(ARGS, cancel=True, elapse=True)
    assert not dom.findall(".//*[@role='tablist']") and "The card was stopped" in _text(dom)


@needs_node
def test_a_refusal_after_the_first_card_leaves_only_the_failure_notice():
    refused = {"isError": True, "structuredContent": {"ok": False, "message": "No such passage."},
               "content": [{"type": "text", "text": "No such passage."}]}  # fmt: skip
    dom = _first(ARGS, elapse=True, result=refused)
    assert not dom.findall(".//*[@role='tablist']") and "No such passage." in _text(dom)
    # a refusal that carries only its text says that text
    plain = {"isError": True, "content": [{"type": "text", "text": "Not a passage id."}]}
    assert "Not a passage id." in _text(_first(ARGS, result=plain))


@needs_node
def test_a_stand_in_result_leaves_the_first_card():
    stand_in = {"content": [{"type": "text", "text": "ctx_search(...) (6913 B)"}]}
    dom = _first(ARGS, elapse=True, result=stand_in)
    assert "Steps" in tabs(dom) and "failed" not in _text(dom).lower()
    assert "wrong" not in _text(dom).lower()
    # within the second, the card is drawn from the arguments in its place
    alone = _first(ARGS, result=stand_in)
    assert "Steps" in tabs(alone) and "ctx_search" not in _text(alone)


@needs_node
def test_a_text_only_result_within_the_second_draws_the_card_from_the_arguments():
    # the server's text for a card it showed is one sentence, not the card
    said = {
        "content": [
            {"type": "text", "text": "Showing the card 'Create an SLA definition' to the user."}
        ]
    }
    dom = _first(ARGS, result=said)
    assert (
        "Steps" in tabs(dom) and "How it works" in tabs(dom) and "wrong" not in _text(dom).lower()
    )


@needs_node
def test_a_stand_in_with_nothing_to_draw_says_it_failed():
    stand_in = {"content": [{"type": "text", "text": "ctx_search(...) (6913 B)"}]}
    bad = _first({**ARGS, "steps": [ARGS["steps"][1]] * 13}, result=stand_in)
    assert "Something went wrong" in _text(bad) and "ctx_search" not in _text(bad)
    page = _first({"id": "australia:markdown/x.md::"}, result=stand_in)
    assert "Something went wrong" in _text(page)


@needs_node
def test_the_result_keeps_the_open_step_and_tab():
    dom = _first(
        ARGS, elapse=True, press=[["button.step-head", 1]], result={"structuredContent": RESULT}
    )
    assert dom.find(".//*[@id='step-head-1']").get("aria-expanded") == "true"
    assert "done" in dom.find(".//*[@id='step-head-0']").get("class").split()
    assert "Sources" in tabs(dom)
    # with the How it works tab picked before the result, that tab stays selected
    dom = _first(ARGS, elapse=True, press=[["button.tab", 1]], result={"structuredContent": RESULT})
    assert _picked_tab(dom) == "How it works" and "Sources" in tabs(dom)


def _focused(dom: ET.Element) -> str:
    return next((n.get("id") or n.tag for n in dom.iter() if n.get("data-focus") is not None), "")


@needs_node
def test_the_result_keeps_the_keyboard_where_it_was():
    for where in ("step-head-1", "card-tab-1"):
        dom = _first(ARGS, elapse=True, focus=where, result={"structuredContent": RESULT})
        assert _focused(dom) == where and "Sources" in tabs(dom)
    # and the menu path the user unfolded stays unfolded
    dom = _first(
        ARGS, elapse=True, press=[["button.path-toggle", 0]], result={"structuredContent": RESULT}
    )
    (toggle,) = _by_class(dom, "path-toggle")
    assert (
        toggle.get("aria-expanded") == "true"
        and dom.find(".//*[@id='menu-path']").get("hidden") is None
    )


@needs_node
def test_the_first_cards_sources_are_named_by_their_section():
    page = "australia:markdown/slm/t_CreateAnSLADefinition.md::"
    args = {**_with_first_step(source=page + "Create an SLA definition > Procedure"), "flow": None}
    args["steps"][1] = {**args["steps"][1], "source": page}
    dom = _first(args, elapse=True)
    assert [c.get("title") for c in _by_class(dom, "cite")] == [
        "Source 1: Create an SLA definition > Procedure", "Source 2: t_CreateAnSLADefinition"]  # fmt: skip
    again = _first(
        {**args, "steps": [{**args["steps"][0], "source": page + "Create::2"}]}, elapse=True
    )
    assert [c.get("title") for c in _by_class(again, "cite")] == ["Source 1: Create"]


@needs_node
def test_the_same_arguments_again_keep_the_first_card_as_it_is():
    # a host can send the arguments again on the form's second round, before any result
    open_second = {"elapse": True, "press": [["button.step-head", 1]], "focus": "step-head-1"}
    dom = _first(ARGS, again=ARGS, **open_second)
    assert "Steps" in tabs(dom) and "Making the card" not in _text(dom)
    assert dom.find(".//*[@id='step-head-1']").get("aria-expanded") == "true"
    assert _focused(dom) == "step-head-1"
    # the same arguments in another key order are the same arguments
    reordered = dict(reversed(list(ARGS.items())))
    assert "Steps" in tabs(_first(ARGS, again=reordered, **open_second))
    # other arguments are another card: it starts over
    other = _first(ARGS, again={**ARGS, "title": "Create an OLA"}, **open_second)
    assert not other.findall(".//*[@role='tablist']") and "Making the card" in _text(other)


def _said(**case) -> list[str]:
    (got,) = _render({"op": "input", "said": True, **case})
    return got["said"]


@needs_node
def test_a_result_in_place_of_the_first_card_is_not_announced_again():
    title = ARGS["title"]
    said = _said(args=ARGS, elapse=True, result={"structuredContent": RESULT})
    assert said.count(title) == 1
    # without a first card, the result's card is announced
    assert _said(args=ARGS, result={"structuredContent": RESULT}).count(title) == 1


@needs_node
def test_a_late_tool_input_does_not_wipe_a_drawn_result():
    (markup,) = _render({"op": "show", "result": RESULT, "then_input": ARGS})
    assert "Steps" in tabs(_dom(markup))


def test_the_first_cards_limits_are_the_servers():
    from snow_docs_mcp.flow import MAX_BOXES, MAX_CHARS, MAX_COLUMNS, MAX_LANES
    from snow_docs_mcp.server import SUMMARY_MAX_FIELDS, SUMMARY_MAX_STEPS, SUMMARY_NAME_MAX

    page = PANEL.read_text(encoding="utf-8")
    assert (
        f"steps: {SUMMARY_MAX_STEPS}, fields: {SUMMARY_MAX_FIELDS}, name: {SUMMARY_NAME_MAX}, "
        f"lanes: {MAX_LANES}, boxes: {MAX_BOXES}, columns: {MAX_COLUMNS}, chars: {MAX_CHARS}"
        in page
    )
    assert "FIRST_CARD_WAIT_MS = 1000" in page
