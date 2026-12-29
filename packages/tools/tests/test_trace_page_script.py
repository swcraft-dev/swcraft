"""The trace page script's **behaviour**, run in Node over a minimal HTML element stub.

The shipped ``trace_page.js`` runs unchanged against a DOM stub built from a generated page's own body (its markup and
its data block); clicks, choices and typed text are dispatched to its listeners and the page is read back after each.
The model is ``trace_models.every_link_state`` with a few requirements added for the chains.

The script runs against **this stub, never a browser**. What the stub does not reach: a real browser's event order and
hit-testing (a click names its target), layout (the picture's box is 0 wide unless a run gives it a width, and a text
measures the fixed width per character a run gives, else 0, so the script falls back to its own estimate, whose fit
no test asserts), the tooltip's position, the colours, scrolling and focus rules, and how the page looks. The selector
matcher understands exactly the forms the script uses (a tag, ``[attr]``, ``[attr="value"]``, a comma list) and
throws on any other, so a new form fails here; the element stub has the members the script uses and no other.
"""

from __future__ import annotations

import json
import re
import subprocess
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
from node_support import requires_node
from repo_paths import REPO_ROOT
from swcraft_tools.writer import trace_page
from trace_models import TraceModel, every_link_state

#: The shared vector of a requirement text's line breaks and character references, read by the tab's tests too.
MARKS = REPO_ROOT / "vscode_extension" / "src" / "fixtures" / "linking" / "marks.json"

#: The accepted mock-up's fixed texts, each with the view of the page that shows it, taken once from the mock-up.
MOCKUP_TEXTS = Path(__file__).resolve().parent / "fixtures" / "trace_page_mockup" / "texts.json"

#: The stub and the step runner. It reads ``{script, body, host, steps}`` on stdin and prints, after loading and
#: after each step, what the page shows (:func:`_snapshot`'s keys). A step is ``click`` (a target found by selector
#: and text), ``change`` or ``input`` (a control by id, with a value), or ``set`` (an attribute of a found element,
#: a forged page); an unknown step is an error.
HARNESS = r"""
"use strict";
const vm = require("vm");
const input = JSON.parse(require("fs").readFileSync(0, "utf8"));

class El {
  constructor(tag, attrs, svg) {
    this.svg = !!svg;
    this.tagName = this.svg ? tag : tag.toUpperCase();
    this.namespaceURI = this.svg ? "svg-namespace" : "html-namespace";
    this.attrs = Object.assign({}, attrs || {});
    this.children = [];
    this.parentNode = null;
    this.ownText = "";
    this.listeners = {};
    this.value = this.attrs.value || "";
    this.style = {};
    this.clientWidth = 0;
  }
  getComputedTextLength() { return this.textContent.length * (input.charWidth || 0); }
  get textContent() { return this.ownText + this.children.map((child) => child.textContent).join(""); }
  set textContent(text) {
    for (const child of this.children) child.parentNode = null;
    this.children = [];
    this.ownText = String(text);
  }
  get id() { return this.attrs.id || ""; }
  get hidden() { return "hidden" in this.attrs; }
  set hidden(value) { if (value) this.attrs.hidden = ""; else delete this.attrs.hidden; }
  getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; }
  hasAttribute(name) { return name in this.attrs; }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  addEventListener(type, listener) { (this.listeners[type] = this.listeners[type] || []).push(listener); }
  appendChild(child) {
    if (child.parentNode) child.parentNode.children.splice(child.parentNode.children.indexOf(child), 1);
    this.children.push(child);
    child.parentNode = this;
    return child;
  }
  replaceChildren(...nodes) {
    for (const child of this.children) child.parentNode = null;
    this.children = [];
    this.ownText = "";
    for (const node of nodes) this.appendChild(node);
  }
  focus() { focused.element = this; }
  scrollIntoView() { scrolled.push(this.id); }
  matches(selector) { return selector.split(",").some((part) => matchCompound(this, part.trim())); }
  closest(selector) {
    for (let element = this; element instanceof El; element = element.parentNode) {
      if (element.matches(selector)) return element;
    }
    return null;
  }
  querySelectorAll(selector) {
    const found = [];
    const walk = (element) => {
      for (const child of element.children) {
        if (!(child instanceof El)) continue;
        if (child.matches(selector)) found.push(child);
        walk(child);
      }
    };
    walk(this);
    return found;
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}

class Text {
  constructor(text) { this.ownText = String(text); this.parentNode = null; }
  get textContent() { return this.ownText; }
}

function matchCompound(element, selector) {
  let rest = selector;
  const tag = rest.match(/^[a-zA-Z][a-zA-Z0-9]*/);
  if (tag) {
    if (element.tagName.toLowerCase() !== tag[0].toLowerCase()) return false;
    rest = rest.slice(tag[0].length);
  }
  while (rest) {
    const token = rest.match(/^\[([-\w]+)(?:="([^"]*)")?\]/);
    if (!token) throw new Error("the stub does not understand the selector " + JSON.stringify(selector));
    if (!element.hasAttribute(token[1])) return false;
    if (token[2] !== undefined && element.getAttribute(token[1]) !== token[2]) return false;
    rest = rest.slice(token[0].length);
  }
  return true;
}

const focused = { element: null };
const scrolled = [];
function build(node, svg) {
  if (node.text !== undefined) return new Text(node.text);
  const inSvg = svg || node.tag === "svg";
  const element = new El(node.tag, node.attrs, inSvg);
  for (const child of node.children) element.appendChild(build(child, inSvg));
  return element;
}
const body = build(input.body, false);
if (input.flowWidth) body.querySelector('[id="flow"]').clientWidth = input.flowWidth;
const documentListeners = {};
const document = {
  body,
  getElementById: (id) => (id === "" ? null : body.querySelector('[id="' + id + '"]')),
  createElement: (tag) => new El(tag, {}, false),
  createElementNS: (namespace, tag) => {
    if (namespace !== "svg-namespace") throw new Error("not the page's svg namespace: " + namespace);
    return new El(tag, {}, true);
  },
  createTextNode: (text) => new Text(text),
  querySelectorAll: (selector) => body.querySelectorAll(selector),
  querySelector: (selector) => body.querySelector(selector),
  addEventListener: (type, listener) => (documentListeners[type] = documentListeners[type] || []).push(listener),
};
const opened = [];
const window = {
  innerWidth: 1200,
  addEventListener: () => {},
  swcraftHost: input.host ? { open: (...args) => opened.push(args) } : undefined,
};
const timers = [];
vm.runInNewContext(input.script, {
  window,
  document,
  setTimeout: (callback) => timers.push(callback),
  clearTimeout: () => {},
});

function text(element) { return element ? element.textContent : null; }
function all(selector, within) { return (within || body).querySelectorAll(selector); }

function options(id) {
  return all("option", document.getElementById(id)).map((option) => [option.getAttribute("value"), text(option)]);
}
function classes(element) { return (element.getAttribute("class") || "").split(" "); }

function nodes(picture) {
  return all("g", picture).map((g) => {
    const [, bar, label] = g.children;
    // A name on several lines is one tspan per line, read back joined as it was broken: after a "/", or at a space.
    const lines = label.children.filter((child) => child.getAttribute && child.getAttribute("class") === "ln");
    const named = lines.map(text);
    return {
      side: g.hasAttribute("data-d") ? "left" : "right",
      key: g.getAttribute("data-d") ?? g.getAttribute("data-e"),
      tip: g.getAttribute("data-tip"),
      text: named.length ? named.reduce((name, line) => name + (name.endsWith("/") ? "" : " ") + line) : text(label),
      lines: named.length ? named : [text(label)],
      x: Number(label.getAttribute("x")),
      y: Number(bar.getAttribute("y")),
      h: Number(bar.getAttribute("height")),
    };
  });
}

function snapshot() {
  const list = document.getElementById("list");
  return {
    head: text(document.querySelector("h1")),
    project: text(document.getElementById("head").querySelector("p")),
    states: all("[data-s]").map((button) => [text(button), button.getAttribute("aria-pressed")]),
    stateTags: all("[data-s]").map((button) => [button.tagName, button.getAttribute("type")]),
    by: all("[data-by]").map((button) => [text(button), button.getAttribute("aria-pressed")]),
    counted: text(list.querySelector("p")),
    rows: all("button[data-x]", list).map(text),
    rowTexts: all("div", list).filter((div) => div.getAttribute("class") === "row").map(text),
    groups: all("h3", list).map(text),
    buttons: all("button", list).filter((button) => !button.hasAttribute("data-x")).map(text),
    chains: all("ol", list).map((chain) => chain.children.map(text)),
    gaps: all("li", list).filter((li) => li.getAttribute("class") === "gap").map(text),
    say: text(document.getElementById("say")),
    opened,
    documents: options("doc"),
    documentTitles: all("option", document.getElementById("doc")).map((option) => option.getAttribute("title")),
    texts: all("p", list).map((p) =>
      p.children.map((child) => (child instanceof El ? (child.tagName === "BR" ? null : child.tagName) : text(child))),
    ),
    components: options("el"),
    clearHidden: document.getElementById("clear").hidden,
    clearPictureHidden: document.getElementById("clear-picture").hidden,
    notHeldHidden: document.getElementById("notheld").hidden,
    notHeld: document.getElementById("notheld-list").children.map((row) => row.children.map(text)),
    ribbons: all("path", document.getElementById("picture")).map((path) => path.getAttribute("data-tip")),
    lit: all("path", document.getElementById("picture")).filter((path) => classes(path).includes("on")).length,
    litBands: all("path", document.getElementById("picture"))
      .filter((path) => classes(path).includes("on"))
      .map((path) => path.getAttribute("data-r")),
    viewBox: document.getElementById("picture").getAttribute("viewBox"),
    width: document.getElementById("picture").style.width || "",
    nodes: nodes(document.getElementById("picture")),
    focused: focused.element ? text(focused.element) : null,
    page: text(body),
  };
}

function find(step) {
  const candidates = all(step.selector).filter((element) => step.text === undefined || text(element) === step.text);
  const element = candidates[step.index || 0];
  if (!element) throw new Error("no element for the step " + JSON.stringify(step));
  return element;
}

const out = [snapshot()];
for (const step of input.steps) {
  if (step.action === "click") {
    const target = find(step);
    for (const listener of documentListeners.click || []) listener({ target });
  } else if (step.action === "change" || step.action === "input") {
    const control = document.getElementById(step.id);
    control.value = step.value;
    for (const listener of control.listeners[step.action] || []) listener({ target: control });
  } else if (step.action === "set") {
    find(step).setAttribute(step.attribute, step.value);
  } else {
    throw new Error("unknown step " + JSON.stringify(step));
  }
  out.push(snapshot());
}
process.stdout.write(JSON.stringify(out));
"""


class _Body(HTMLParser):
    """The page's ``<body>`` as a tree of ``{tag, attrs, children}`` and ``{text}``; the executable script left out."""

    VOID = frozenset({"input", "meta", "br", "img", "hr", "link"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root: dict[str, Any] | None = None
        self.stack: list[dict[str, Any]] = []
        self.skipping = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "script" and not attrs:
            self.skipping = True
            return
        node = {"tag": tag, "attrs": {name: value or "" for name, value in attrs}, "children": []}
        if tag == "body":
            self.root = node
        elif self.stack:
            self.stack[-1]["children"].append(node)
        if tag not in self.VOID and (tag == "body" or self.stack):
            self.stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        if self.skipping and tag == "script":
            self.skipping = False
            return
        if self.stack and self.stack[-1]["tag"] == tag:
            self.stack.pop()

    def handle_data(self, data: str) -> None:
        if self.stack and not self.skipping and data.strip():
            self.stack[-1]["children"].append({"text": data})


def _body(page: str) -> dict[str, Any]:
    parser = _Body()
    parser.feed(page)
    assert parser.root is not None
    return parser.root


def chains_model() -> TraceModel:
    """:func:`every_link_state` with three levels (``C-0`` to ``C-2``), a cycle (``Y-1``, ``Y-2``) and a self-loop."""
    model = every_link_state()
    model.requirement("C-0", "Level zero", "the bottom", document="Spec C", derived_from=["C-1@1"])
    model.requirement("C-1", "Level one", document="Spec C", derived_from=["C-2@1"])
    model.requirement("C-2", "Level two", document="Spec C")
    model.requirement("Y-1", "Cycle one", document="Spec C", derived_from=["Y-2@1"])
    model.requirement("Y-2", "Cycle two", document="Spec C", derived_from=["Y-1@1"])
    model.requirement("Z-1", "Itself", document="Spec C", derived_from=["Z-1@1"])
    return model


def spread_model(loads: dict[str, dict[str, int]], *, unlinked: int = 1) -> TraceModel:
    """Components named by *loads*, each linked by that many fresh requirements of each document, in order.

    The requirements are ``S-00001`` onwards in the order of *loads*; *unlinked* more, ``U-…``, name no element.
    """
    model = TraceModel()
    serial = 0
    for name, by_document in loads.items():
        links = []
        for document, count in by_document.items():
            for _ in range(count):
                serial += 1
                model.requirement(f"S-{serial:05d}", f"Spread {serial}", document=document)
                links.append(f"S-{serial:05d}@1")
        model.component(name, satisfies=links)
    for index in range(unlinked):
        model.requirement(f"U-{index:05d}", "Unlinked", document="Spec A")
    return model


#: Thirteen components ``K01`` to ``K13``, ``K<n>`` linked by ``n`` requirements of one document.
THIRTEEN = {f"K{n:02d}": {"Spec A": n} for n in range(1, 14)}


def _run(
    node: str,
    tmp_path: Path,
    steps: list[dict[str, Any]],
    *,
    model: TraceModel | None = None,
    host: bool = False,
    layout: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    """Run the page's script over *model* (``flowWidth`` and ``charWidth`` in *layout* size the box and the text)."""
    page = trace_page.render_trace_page((model or chains_model()).write(tmp_path / "model"), "Vehicle Control")
    harness = tmp_path / "harness.js"
    harness.write_text(HARNESS, encoding="utf-8", newline="\n")
    payload = {"script": trace_page.page_script(), "body": _body(page), "host": host, "steps": steps, **(layout or {})}
    completed = subprocess.run(
        [node, str(harness)], input=json.dumps(payload), capture_output=True, encoding="utf-8", check=False
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


def click(selector: str, text: str | None = None, index: int = 0) -> dict[str, Any]:
    step: dict[str, Any] = {"action": "click", "selector": selector, "index": index}
    if text is not None:
        step["text"] = text
    return step


def open_row(identifier: str) -> dict[str, Any]:
    return click("button[data-x]", identifier)


@pytest.fixture(scope="module")
def node() -> str:
    return requires_node()


#: The rows of :func:`chains_model`, in the page's order (id order, then storage order).
ROWS = [
    "A-1", "C-0", "C-1", "C-2", "R-BAD", "R-BARE", "R-DOC", "R-DUP", "R-DUP", "R-MIXED", "R-NONE", "R-OK", "R-STALE",
    "Y-1", "Y-2", "Z-1",
]  # fmt: skip


class TestTheCountsAndTheFilters:
    def test_the_counts_are_the_states_of_the_rows(self, node: str, tmp_path: Path) -> None:
        (first,) = _run(node, tmp_path, [])
        assert first["head"] == "7 of 16 requirements are linked to the architecture"
        assert (
            first["project"]
            == "Vehicle Control, drawn by SWCraft from the model. The same model always gives the same page."
        )
        assert first["states"] == [["2Linked", "false"], ["5Confirm again", "false"], ["9Not linked", "false"]]
        assert first["counted"] == "All 16 requirements"
        assert first["rows"] == ROWS
        assert first["clearHidden"] is True

    def test_a_state_filters_the_list_and_a_second_click_keeps_it(self, node: str, tmp_path: Path) -> None:
        steps = [click("[data-s]", "5Confirm again")] * 2 + [click("[data-s]", "2Linked")]
        _, chosen, again, other = _run(node, tmp_path, steps)
        assert chosen["rows"] == ["R-BAD", "R-BARE", "R-DUP", "R-DUP", "R-STALE"]
        assert chosen["counted"] == "5 requirements of 16"
        assert chosen["states"][1] == ["5Confirm again", "true"]
        assert chosen["clearHidden"] is False and chosen["clearPictureHidden"] is False
        assert chosen["lit"] > 0
        assert again == chosen
        assert other["states"] == [["2Linked", "true"], ["5Confirm again", "false"], ["9Not linked", "false"]]
        assert other["rows"] == ["R-MIXED", "R-OK"]

    def test_a_document_filters_the_list_and_no_document_is_a_document(self, node: str, tmp_path: Path) -> None:
        first, spec_b, none = _run(
            node,
            tmp_path,
            [{"action": "change", "id": "doc", "value": "1"}, {"action": "change", "id": "doc", "value": "3"}],
        )
        assert first["documents"] == [
            ["", "All documents"], ["0", "Spec A"], ["1", "Spec B"], ["2", "Spec C"], ["3", "No document"],
        ]  # fmt: skip
        assert spec_b["rows"] == ["R-BAD", "R-DUP", "R-DUP", "R-NONE"]
        assert none["rows"] == ["A-1", "R-DOC"]

    def test_an_element_filters_the_list_and_not_linked_is_a_choice(self, node: str, tmp_path: Path) -> None:
        first, ctl, unlinked = _run(
            node,
            tmp_path,
            [{"action": "change", "id": "el", "value": "3"}, {"action": "change", "id": "el", "value": "nl"}],
        )
        assert first["components"] == [
            ["", "All components"], ["3", "Ctl"], ["4", "Other"], ["1", "core Core0"], ["2", "interface IFlow"],
            ["5", "task Cyclic"], ["nl", "Not linked"],
        ]  # fmt: skip
        assert ctl["rows"] == ["R-BARE", "R-MIXED", "R-OK", "R-STALE"]
        assert unlinked["rows"] == ["A-1", "C-0", "C-1", "C-2", "R-DOC", "R-NONE", "Y-1", "Y-2", "Z-1"]

    def test_the_search_reads_ids_texts_parents_and_elements(self, node: str, tmp_path: Path) -> None:
        steps = [{"action": "input", "id": "q", "value": value} for value in ("  BAD SUFFIX ", "level two", "cyclic")]
        _, suffix, parent, element = _run(node, tmp_path, steps)
        assert suffix["rows"] == ["R-BAD"]
        assert parent["rows"] == ["C-1", "C-2"], "C-1 names C-2 as its parent"
        assert element["rows"] == ["R-OK"]
        assert element["counted"] == "1 requirement of 16"

    def test_clear_filter_shows_everything_again(self, node: str, tmp_path: Path) -> None:
        steps = [{"action": "input", "id": "q", "value": "nothing like this"}, click("button", "Clear filter")]
        _, empty, cleared = _run(node, tmp_path, steps)
        assert empty["rows"] == [] and "Nothing matches. Clear the filter to see everything." in empty["page"]
        assert cleared["rows"] == ROWS and cleared["clearHidden"] is True

    def test_a_band_of_the_picture_filters_by_document_element_and_state(self, node: str, tmp_path: Path) -> None:
        (first, band) = _run(node, tmp_path, [click("path[data-r]")])
        assert first["ribbons"][0] == "2 links, linked: Spec A to Ctl"
        assert band["rows"] == ["R-MIXED", "R-OK"]
        assert band["lit"] == 1


#: The selectors of each kind of selectable thing, and of another one of that kind.
SELECTABLE = {
    "band": ("path[data-r]", "path[data-r]", 1),
    "document name": ('g[data-d="0"]', 'g[data-d="1"]', 0),
    "component name": ('g[data-e="nl"]', 'g[data-e="3"]', 0),
}


class TestAClickOnlySelects:
    @pytest.mark.parametrize("kind", SELECTABLE)
    def test_a_second_click_keeps_the_selection_and_another_one_selects_it(
        self, node: str, tmp_path: Path, kind: str
    ) -> None:
        selector, other, index = SELECTABLE[kind]
        _, chosen, again, changed = _run(node, tmp_path, [click(selector), click(selector), click(other, index=index)])
        assert chosen["rows"] != ROWS and chosen["lit"] > 0 and chosen["clearPictureHidden"] is False
        assert again == chosen
        assert changed["rows"] not in (ROWS, chosen["rows"]) and changed["litBands"] != chosen["litBands"]

    def test_a_second_click_keeps_the_page_of_the_list(self, node: str, tmp_path: Path) -> None:
        model = every_link_state()
        for index in range(60):
            model.requirement(f"M-{index:02d}", f"Many {index}", document="Spec M")
        steps = [click('[data-s="N"]'), click("button", "Show 25 more"), click('[data-s="N"]')]
        *_, shown, again = _run(node, tmp_path, steps, model=model)
        assert len(shown["rows"]) == 50 and again == shown

    def test_a_parent_as_a_filter_follows_the_same_rule(self, node: str, tmp_path: Path) -> None:
        parent = [click("button[data-u]", "R-OK")]
        steps = [open_row("A-1"), *parent, *parent, click("button[data-u]", "R-STALE")]
        *_, chosen, again, other = _run(node, tmp_path, steps)
        assert chosen["counted"] == "1 requirement of 16, derived from R-OK: Confirmed"
        assert again == chosen
        assert other["counted"].endswith("derived from R-STALE: Stale")

    def test_show_all_of_a_component_keeps_its_selection(self, node: str, tmp_path: Path) -> None:
        show_all = click("button", "Show all 9")
        steps = [click("[data-by]", "By component"), show_all, click("[data-by]", "By component"), show_all]
        _, _, shown, grouped, again = _run(node, tmp_path, steps)
        assert grouped["groups"] == ["Not linked9 requirements"]
        assert again["rows"] == shown["rows"] and again["by"] == shown["by"]

    @pytest.mark.parametrize("target", ['[id="clear"]', '[id="clear-picture"]', '[id="picture"]'])
    def test_clear_filter_and_the_pictures_empty_place_clear_it(self, node: str, tmp_path: Path, target: str) -> None:
        first, chosen, cleared = _run(node, tmp_path, [click("path[data-r]"), click(target)])
        assert first["clearPictureHidden"] is True and chosen["clearPictureHidden"] is False
        assert cleared["rows"] == ROWS and cleared["lit"] == 0
        assert cleared["clearHidden"] is True and cleared["clearPictureHidden"] is True

    def test_the_pictures_empty_place_clears_a_search_too(self, node: str, tmp_path: Path) -> None:
        steps = [{"action": "input", "id": "q", "value": "cyclic"}, click('[id="picture"]')]
        _, searched, cleared = _run(node, tmp_path, steps)
        assert searched["rows"] == ["R-OK"] and searched["clearHidden"] is False
        assert cleared["rows"] == ROWS and cleared["clearHidden"] is True

    def test_an_icon_in_the_list_is_no_empty_place_of_the_picture(self, node: str, tmp_path: Path) -> None:
        _, chosen, after = _run(node, tmp_path, [click("[data-s]", "5Confirm again"), click('[class="ic C"]', index=1)])
        assert after == chosen

    def test_every_count_button_is_a_button_so_enter_and_space_click_it(self, node: str, tmp_path: Path) -> None:
        (first,) = _run(node, tmp_path, [])
        assert first["stateTags"] == [["BUTTON", "button"]] * 3


class TestTheViews:
    def test_by_component_groups_the_rows_under_each_element_and_not_linked(self, node: str, tmp_path: Path) -> None:
        _, grouped = _run(node, tmp_path, [click("[data-by]", "By component")])
        assert grouped["by"] == [["By requirement", "false"], ["By component", "true"]]
        assert grouped["groups"] == [
            "Ctl4 requirements", "Other3 requirements", "core Core01 requirement", "interface IFlow1 requirement",
            "task Cyclic1 requirement", "Not linked9 requirements",
        ]  # fmt: skip
        assert "Show all 9" in grouped["buttons"]

    def test_show_all_of_a_component_lists_its_rows_by_requirement(self, node: str, tmp_path: Path) -> None:
        _, _, shown = _run(node, tmp_path, [click("[data-by]", "By component"), click("button", "Show all 9")])
        assert shown["by"][0] == ["By requirement", "true"]
        assert len(shown["rows"]) == 9

    def test_the_list_shows_25_rows_then_25_more_then_the_rest(self, node: str, tmp_path: Path) -> None:
        model = every_link_state()
        for index in range(60):
            model.requirement(f"M-{index:02d}", f"Many {index}", document="Spec M")
        steps = [click("button", "Show 25 more"), click("button", "Show 20 more")]
        first, second, third = _run(node, tmp_path, steps, model=model)
        assert len(first["rows"]) == 25 and first["buttons"][-1] == "Show 25 more"
        assert len(second["rows"]) == 50 and second["buttons"][-1] == "Show 20 more"
        assert len(third["rows"]) == 70 and not any(button.startswith("Show ") for button in third["buttons"])


class TestTheChain:
    def test_an_unlinked_requirement_shows_the_gap(self, node: str, tmp_path: Path) -> None:
        _, opened = _run(node, tmp_path, [open_row("R-NONE")])
        assert opened["gaps"] == ["Component No component fulfils it yet."]
        (chain,) = opened["chains"]
        assert chain[0] == "System requirementNone. This requirement names no parent."
        assert chain[1] == "Software requirementR-NONE Not linked"

    def test_a_linked_requirement_shows_each_element_with_its_members(self, node: str, tmp_path: Path) -> None:
        _, opened = _run(node, tmp_path, [open_row("R-OK")])
        (chain,) = opened["chains"]
        assert chain[2] == "CoreCore0InterfaceIFlowComponentCtlPort or runnableThe whole component is linked.TaskCyclic"
        _, mixed = _run(node, tmp_path / "mixed", [open_row("R-MIXED")])
        assert mixed["chains"][0][2] == "ComponentCtlRunnableStep"

    def test_each_unconfirmed_site_says_why_on_its_row_and_in_its_chain(self, node: str, tmp_path: Path) -> None:
        (first, stale) = _run(node, tmp_path, [open_row("R-STALE")])
        texts = dict(zip(first["rows"], first["rowTexts"], strict=True))
        assert texts["R-BAD"].endswith("Confirm againOther.Run: the version suffix is not a version")
        assert texts["R-BARE"].endswith("Confirm againCtl.Step: no version stated")
        assert texts["R-DUP"].endswith("Confirm againOther.pIn: the id is declared twice")
        assert texts["R-STALE"].endswith("Confirm againCtl.pOut: linked at version 1, now version 2")
        assert stale["chains"][0][1] == "Software requirementR-STALE Confirm again: linked at version 1, now version 2"

    def test_one_chain_per_parent_in_id_order_and_an_element_parent(self, node: str, tmp_path: Path) -> None:
        _, opened = _run(node, tmp_path, [open_row("A-1")])
        assert [chain[0] for chain in opened["chains"]] == [
            "System requirementR-MISSINGThe text was not delivered with the requirements.",
            "System requirementR-OKConfirmed",
            "System requirementR-STALEStale Confirm again",
            "System requirementR-STUBThe text was not delivered with the requirements.",
            "CoreCore0",
            "Elementswc:GhostThe model does not hold this element.",
        ]

    def test_a_parent_level_opens_on_a_click_and_closes_on_the_next(self, node: str, tmp_path: Path) -> None:
        steps = [open_row("C-0"), click("button", "Show its parent"), click("button", "Hide its parent")]
        _, opened, upward, closed = _run(node, tmp_path, steps)
        assert opened["chains"] == [
            ["System requirementC-1Level oneShow its parent", "Software requirementC-0 Not linked",
             "Component No component fulfils it yet."],
        ]  # fmt: skip
        assert upward["chains"][0][:2] == [
            "Parent requirementC-2Level two",
            "System requirementC-1Level oneHide its parent",
        ]
        assert closed["chains"] == opened["chains"]

    def test_a_member_that_repeats_an_id_on_the_path_is_marked_and_not_opened(self, node: str, tmp_path: Path) -> None:
        steps = [open_row("Y-1"), click("button", "Show its parent"), open_row("Z-1")]
        _, opened, upward, itself = _run(node, tmp_path, steps)
        assert opened["chains"][0][0] == "System requirementY-2Cycle twoShow its parent"
        assert upward["chains"][0][0] == "Parent requirementY-1Cycle onerepeats, already on this chain"
        assert "Show its parent" not in upward["chains"][0][0]
        assert itself["chains"][1][0] == "System requirementZ-1Itselfrepeats, already on this chain"


#: The page's greatest picture height and the greatest height one link takes, as the script's ``LIMITS`` holds them.
GREATEST_HEIGHT = 540
LINK_HEIGHT = 24


def height(snapshot: dict[str, Any]) -> float:
    return float(snapshot["viewBox"].split()[3])


def right_side(snapshot: dict[str, Any]) -> list[str]:
    return [node["text"] for node in snapshot["nodes"] if node["side"] == "right"]


class TestThePictureAtScale:
    def test_twelve_elements_each_keep_a_band_of_their_own(self, node: str, tmp_path: Path) -> None:
        twelve = {name: loads for name, loads in THIRTEEN.items() if name != "K13"}
        (first,) = _run(node, tmp_path, [], model=spread_model(twelve))
        assert right_side(first) == [f"K{n:02d} {n}" for n in range(12, 0, -1)] + ["Not linked 1"]
        assert "Other" not in first["page"]
        assert [value for value, _ in first["components"]][-1] == "nl"

    def test_thirteen_give_the_eleven_largest_and_one_other_band(self, node: str, tmp_path: Path) -> None:
        (first,) = _run(node, tmp_path, [], model=spread_model(THIRTEEN))
        assert right_side(first) == [f"K{n:02d} {n}" for n in range(13, 2, -1)] + [
            "Other: 2 components 3",
            "Not linked 1",
        ]
        assert first["components"][-2:] == [["other", "Other: 2 components"], ["nl", "Not linked"]]
        assert "The eleven components with the most links have their own band, the others share one." in first["page"]

    def test_the_right_side_is_ordered_by_its_main_document_then_by_size(self, node: str, tmp_path: Path) -> None:
        loads = {
            "Zeta": {"Spec B": 3},
            "Mu": {"Spec A": 2},
            "Alpha": {"Spec A": 1},
            "Beta": {"Spec A": 1, "Spec B": 2},
        }
        (first,) = _run(node, tmp_path, [], model=spread_model(loads))
        assert right_side(first) == ["Mu 2", "Alpha 1", "Beta 3", "Zeta 3", "Not linked 1"]

    def test_a_click_on_other_filters_the_list_to_exactly_its_components(self, node: str, tmp_path: Path) -> None:
        steps = [click('[data-e="other"]'), click("[data-by]", "By component")]
        _, other, grouped = _run(node, tmp_path, steps, model=spread_model(THIRTEEN))
        assert other["rows"] == ["S-00001", "S-00002", "S-00003"], "K01's one requirement and K02's two"
        assert other["counted"] == "3 requirements of 92"
        assert other["litBands"] and all("|other|" in band for band in other["litBands"])
        assert grouped["groups"] == ["K011 requirement", "K022 requirements"]

    def test_an_element_chosen_inside_other_lights_the_other_band(self, node: str, tmp_path: Path) -> None:
        first = _run(node, tmp_path / "first", [], model=spread_model(THIRTEEN))[0]
        k01 = next(value for value, label in first["components"] if label == "K01")
        _, chosen = _run(node, tmp_path, [{"action": "change", "id": "el", "value": k01}], model=spread_model(THIRTEEN))
        assert chosen["rows"] == ["S-00001"]
        assert chosen["litBands"] and all("|other|" in band for band in chosen["litBands"])

    def test_by_component_shows_ten_components_then_ten_more(self, node: str, tmp_path: Path) -> None:
        steps = [click("[data-by]", "By component"), click("button", "Show 4 more components")]
        _, ten, all_of_them = _run(node, tmp_path, steps, model=spread_model(THIRTEEN))
        assert ten["groups"][0] == "K011 requirement" and len(ten["groups"]) == 10
        assert "Show 4 more components" in ten["buttons"] and "4 left" in ten["page"]
        assert len(all_of_them["groups"]) == 14 and all_of_them["groups"][-1] == "Not linked1 requirement"
        assert not any(button.endswith("more components") for button in all_of_them["buttons"])

    def test_13000_links_draw_the_greatest_height(self, node: str, tmp_path: Path) -> None:
        large = spread_model({f"K{n:02d}": {f"Spec {n:02d}": 1000} for n in range(13)}, unlinked=0)
        many, other = _run(node, tmp_path, [click('[data-d="-1"]')], model=large)
        assert many["head"] == "13,000 of 13,000 requirements are linked to the architecture"
        assert height(many) == GREATEST_HEIGHT
        assert all(0 <= n["y"] and n["y"] + n["h"] <= GREATEST_HEIGHT for n in many["nodes"]), "every band fits"
        left = [n["text"] for n in many["nodes"] if n["side"] == "left"]
        assert left == [f"Spec {n:02d} 1,000" for n in range(11)] + ["Other: 2 documents 2,000"]
        assert "The eleven documents with the most requirements have their own band" in many["page"]
        assert other["counted"] == "2,000 requirements of 13,000"

    def test_few_links_draw_only_the_height_they_need(self, node: str, tmp_path: Path) -> None:
        small = spread_model({"K1": {"Spec A": 6}, "K2": {"Spec B": 4}}, unlinked=0)
        (ten,) = _run(node, tmp_path, [], model=small)
        assert len(ten["ribbons"]) == 2
        bands = [6 * LINK_HEIGHT, 4 * LINK_HEIGHT]
        assert [n["h"] for n in ten["nodes"]] == [*bands, *bands, 4], "the scale is at its cap; Not linked is empty"
        # The taller side, the right: the top margin, each band and the gap after it, the empty band's 20 px slot.
        assert height(ten) == 8 + (bands[0] + 14) + (bands[1] + 14) + (20 + 14)

    def test_the_height_never_exceeds_the_greatest(self, node: str, tmp_path: Path) -> None:
        heights = []
        for count in (1, 10, 22, 40):
            model = spread_model({f"K{n:02d}": {f"Spec {n:02d}": 1} for n in range(count)}, unlinked=0)
            (first,) = _run(node, tmp_path / str(count), [], model=model)
            assert all(0 <= n["y"] and n["y"] + n["h"] <= height(first) for n in first["nodes"]), count
            heights.append(height(first))
        assert heights == sorted(heights) and heights[0] < heights[-1] == GREATEST_HEIGHT

    def test_in_a_narrow_window_no_name_is_cut(self, node: str, tmp_path: Path) -> None:
        long_document = "A document whose name is far longer than the margin the picture keeps"
        loads = {"AComponentWhoseNameIsLongerThanTheRightMarginOfThePicture": {long_document: 2}, "K": {"Spec A": 1}}
        char = 8
        for width in (644, 1180):
            (first,) = _run(
                node,
                tmp_path / str(width),
                [],
                model=spread_model(loads),
                layout={"flowWidth": width, "charWidth": char},
            )
            picture_width = float(first["viewBox"].split()[2])
            for n in first["nodes"]:
                for line in n["lines"]:
                    if n["side"] == "left":
                        assert n["x"] - char * len(line) >= 0, n
                    else:
                        assert n["x"] + char * len(line) <= picture_width, n
            assert first["width"] == "", "the picture is drawn at its box's width, smaller when laid out wider"
        (short,) = _run(
            node, tmp_path / "short", [], model=spread_model({"K": {"Spec A": 1}}), layout={"flowWidth": 1180}
        )
        assert short["viewBox"].split()[:3] == ["0", "0", "1180"] and short["width"] == ""

    def test_a_long_path_takes_two_lines_so_the_picture_fits_its_box(self, node: str, tmp_path: Path) -> None:
        # The walk project's case in a 1200 px VS Code window, a box of 775: two documents whose names are equal
        # ("score / communication") are shown by their whole paths.
        path = "score/docs/features/communication/requirements/index.rst"
        twin = path.removesuffix(".rst") + ".md"
        loads = {"composition Communication_Feature": {path: 3}, "K": {"Spec A": 1, twin: 1}}
        layout = {"flowWidth": 775, "charWidth": 7}
        (narrow,) = _run(node, tmp_path / "narrow", [], model=spread_model(loads), layout=layout)
        long_name = next(n for n in narrow["nodes"] if n["text"] == path + " 3")
        # The left side's room: the box, less the middle (144) and the right name's margin (35 x 7 + 14), less 14.
        assert long_name["lines"] == ["score/docs/features/communication/requirements/", "index.rst 3"], (
            "broken after the last / that fits, the count with the last word"
        )
        assert narrow["viewBox"].split()[2] == "775" and narrow["width"] == "", "the picture fits its box"
        long_names = (path + " 3", twin + " 1")
        assert all(len(n["lines"]) == 1 for n in narrow["nodes"] if n["text"] not in long_names), "a name that fits"
        (tight,) = _run(node, tmp_path / "tight", [], model=spread_model(loads), layout={**layout, "flowWidth": 400})
        assert float(tight["viewBox"].split()[2]) > 400 and tight["width"] == "", "laid out wider, drawn smaller"
        (wide,) = _run(node, tmp_path / "wide", [], model=spread_model(loads), layout={**layout, "flowWidth": 1180})
        assert all(len(n["lines"]) == 1 for n in wide["nodes"]), "with room, every name keeps one line"

    def test_in_a_566_px_tab_the_right_names_and_counts_are_whole_and_inside_the_box(
        self, node: str, tmp_path: Path
    ) -> None:
        # A picture laid out wider than its box was scrolled in it and read "persistency_k" and "Not linked 39" in a
        # 566 px VS Code tab. The box of a 566 px tab: 521 in a browser, 510 in VS Code beside its 10 px scroll bar,
        # 481 with VS Code's own padding.
        model = spread_model({"persistency_kvs": {"persistency/score/kvs/docs/requirements/index": 41}}, unlinked=0)
        unlinked = {
            "lifecycle/score/launch_manager/docs/requirements/requirements": 72,
            "score/docs/modules/feo/feo/docs/requirements/component_requirements": 12,
            "score/docs/features/communication/requirements/index": 314,
        }
        serial = 0
        for document, count in unlinked.items():
            for _ in range(count):
                serial += 1
                model.requirement(f"U-{serial:05d}", "Unlinked", document=document)
        char = 7
        for width in (481, 510, 521, 775, 1180):
            (first,) = _run(
                node, tmp_path / str(width), [], model=model, layout={"flowWidth": width, "charWidth": char}
            )
            picture_width = float(first["viewBox"].split()[2])
            right = [n for n in first["nodes"] if n["side"] == "right"]
            assert [n["text"] for n in right] == ["persistency_kvs 41", "Not linked 398"], width
            assert all(len(n["lines"]) == 1 for n in right), "each right name whole on one line"
            for n in first["nodes"]:
                for line in n["lines"]:
                    if n["side"] == "left":
                        assert n["x"] - char * len(line) >= 0, (width, n)
                    else:
                        assert n["x"] + char * len(line) <= picture_width, (width, n)
            assert first["width"] == "", "never wider than its box: drawn smaller, never scrolled"
            # The documents are named as the Link Requirements tab names them, short enough to fit every box here.
            assert picture_width == width, "the right side keeps only its own names' room, so the picture fits"


def _style_rules(css: str) -> dict[str, dict[str, str]]:
    """Return *css*'s top-level rules, each selector's declarations by property; a selector list counts per member."""
    rules: dict[str, dict[str, str]] = {}
    outside_media = re.sub(r"@media[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", css)
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", outside_media):
        declarations = dict(
            (name.strip(), value.strip())
            for name, _, value in (part.partition(":") for part in body.split(";"))
            if name.strip()
        )
        for selector in selectors.split(","):
            rules.setdefault(" ".join(selector.split()), {}).update(declarations)
    return rules


class TestThePicturesBox:
    """The picture is as wide as its box, drawn smaller rather than cut or scrolled: the served style sheet's part."""

    def test_the_picture_takes_its_boxs_width_and_the_box_never_scrolls(self) -> None:
        rules = _style_rules(trace_page.page_style())
        assert rules[".flow svg"].get("width") == "100%", rules[".flow svg"]
        assert "min-width" not in rules[".flow svg"], "a minimum width would make the box scroll again"
        assert not {"overflow", "overflow-x"} & set(rules.get(".flow", {})), rules.get(".flow")

    def test_the_rule_reader_reads_a_scrolling_box(self) -> None:
        rules = _style_rules(".flow{overflow-x:auto}.flow svg{display:block;min-width:548px}@media(x){.flow{a:b}}")
        assert rules == {".flow": {"overflow-x": "auto"}, ".flow svg": {"display": "block", "min-width": "548px"}}


class TestTheHost:
    def test_a_name_opens_its_file_in_the_host_and_is_said_in_a_browser(self, node: str, tmp_path: Path) -> None:
        steps = [click("button[data-open]", "Ctl"), click("button[data-open]", "Other")]
        hosted = _run(node, tmp_path / "host", steps, host=True)
        assert hosted[-1]["opened"] == [["swc/app/Ctl.yaml"], ["swc/app/Other.yaml"]]
        browser = _run(node, tmp_path / "browser", steps[:1])
        assert browser[-1]["say"] == "In VS Code this opens swc/app/Ctl.yaml."

    def test_the_host_is_asked_only_for_a_name_the_data_block_holds(self, node: str, tmp_path: Path) -> None:
        forged = [
            {"action": "set", "selector": "button[data-open]", "text": "Ctl", "attribute": "data-open", "value": value}
            for value in ("../outside.yaml", "/etc/passwd", "requirements/R-OK.yaml")
        ]
        steps = [step for forgery in forged for step in (forgery, click("button[data-open]", "Ctl"))]
        hosted = _run(node, tmp_path, steps, host=True)
        assert hosted[-1]["opened"] == []


class TestWhatTheModelDoesNotHold:
    def test_links_to_a_stub_and_to_an_undeclared_id_are_listed_apart(self, node: str, tmp_path: Path) -> None:
        (first,) = _run(node, tmp_path, [])
        assert first["notHeldHidden"] is False
        assert first["notHeld"] == [["Ctl", "R-MISSING", "not declared"], ["Ctl.pOut", "R-STUB", "stub"]]
        assert "R-STUB" not in first["rows"] and "R-MISSING" not in first["rows"]

    def test_a_model_with_none_hides_the_section(self, node: str, tmp_path: Path) -> None:
        model = TraceModel()
        model.requirement("R-1", "One")
        (first,) = _run(node, tmp_path, [], model=model)
        assert first["notHeldHidden"] is True
        assert first["head"] == "0 of 1 requirements are linked to the architecture"


def test_every_fixed_text_of_the_mockups_appears_in_the_view_that_holds_it(node: str, tmp_path: Path) -> None:
    """The committed fixture is the mock-ups' fixed texts; the mock-up files themselves are not in the open copy."""
    texts = json.loads(MOCKUP_TEXTS.read_text(encoding="utf-8"))
    model = chains_model()
    for index in range(30):
        model.requirement(f"W-{index:02d}", f"Many {index}", document="Spec W")
    large = spread_model(THIRTEEN)
    views = {
        "page": ([], model),
        "row": ([open_row("R-STALE"), open_row("R-NONE"), open_row("A-1"), open_row("R-OK")], model),
        "component": ([click("[data-by]", "By component")], model),
        "filter": ([{"action": "change", "id": "doc", "value": "0"}], model),
        "parent": ([open_row("C-0"), click("button[data-u]", "C-1")], model),
        "open": ([click("button[data-open]", "Ctl")], model),
        "large": ([], large),
        "large-component": ([click("[data-by]", "By component")], large),
    }
    shown = {}
    for name, (steps, view_model) in views.items():
        snapshot = _run(node, tmp_path / name, steps, model=view_model)[-1]
        shown[name] = snapshot["page"] + " " + snapshot["say"]
    missing = [f"{entry['view']}: {entry['text']}" for entry in texts if entry["text"] not in shown[entry["view"]]]
    assert missing == []
    assert len(texts) == 36, "the fixture's texts are read, every one"


def test_a_data_block_that_cannot_be_read_says_so_and_draws_nothing(node: str, tmp_path: Path) -> None:
    page = trace_page.render_trace_page(TraceModel().write(tmp_path / "model"), "P")
    body = _body(page)
    block = next(child for child in body["children"] if child.get("attrs", {}).get("id") == trace_page.DATA_SCRIPT_ID)
    block["children"] = [{"text": "{not json"}]
    harness = tmp_path / "harness.js"
    harness.write_text(HARNESS, encoding="utf-8", newline="\n")
    payload = {"script": trace_page.page_script(), "body": body, "host": False, "steps": []}
    completed = subprocess.run(
        [node, str(harness)], input=json.dumps(payload), capture_output=True, encoding="utf-8", check=False
    )
    assert completed.returncode == 0, completed.stderr
    (first,) = json.loads(completed.stdout)
    assert first["head"] == "This page holds no traceability it can read."
    assert first["rows"] == [] and first["ribbons"] == []


class TestWhatTheTextsAndTheDocumentsShow:
    def test_a_text_shows_its_line_breaks_and_character_references_by_the_shared_vector(
        self, node: str, tmp_path: Path
    ) -> None:
        """Each case's title as the row's text and its description once opened: text nodes, a ``<br>`` per break."""
        cases = json.loads(MARKS.read_text(encoding="utf-8"))
        model = TraceModel()
        for index, case in enumerate(cases):
            model.requirement(f"M-{index:02d}", case["text"], case["text"])
        steps = [open_row(f"M-{index:02d}") for index in range(len(cases))]
        last = _run(node, tmp_path, steps, model=model)[-1]
        counted, *texts = last["texts"]
        assert counted == ["All 13 requirements"]
        assert len(cases) == 13
        assert texts == [shown for case in cases for shown in (case["shown"], case["shown"])]

    def test_a_document_shows_the_tabs_name_its_value_on_hover_and_the_value_where_names_are_equal(
        self, node: str, tmp_path: Path
    ) -> None:
        model = TraceModel()
        values = ["docs/score/time.rst", "docs/other/time.rst", "x/plain.rst", "x/plain.md", "Spec A"]
        for index, value in enumerate(values):
            model.requirement(f"D-{index}", f"Text {index}", document=value)
        model.component("Ctl", satisfies=[f"D-{index}@1" for index in range(len(values))])
        (first,) = _run(node, tmp_path, [], model=model)
        assert first["documents"][1:] == [
            ["0", "Spec A"], ["1", "other / time"], ["2", "score / time"], ["3", "x/plain.md"], ["4", "x/plain.rst"],
        ]  # fmt: skip
        assert first["documentTitles"] == [None, None, "docs/other/time.rst", "docs/score/time.rst", None, None]
        tips = {node["text"]: node["tip"] for node in first["nodes"] if node["side"] == "left"}
        assert tips == {
            "Spec A 1": None,
            "other / time 1": "docs/other/time.rst",
            "score / time 1": "docs/score/time.rst",
            "x/plain.md 1": None,
            "x/plain.rst 1": None,
        }
        ribbons = sorted(tip for tip in first["ribbons"] if "time" in tip)
        assert ribbons == ["1 link, linked: other / time to Ctl", "1 link, linked: score / time to Ctl"]
