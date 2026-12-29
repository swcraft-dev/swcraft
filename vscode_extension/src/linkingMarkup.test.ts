// A requirement's text read for its RST inline markup and admonition directives: what becomes
// code, emphasis, strong emphasis, a role's shown text and a directive's label, and what is left
// as it stands; HTML's line breaks and character references, read by the shared vector the trace
// page's tests read too (src/fixtures/linking/marks.json, written by test_requirement_link_view.py).
//
// What no test here reaches: the page's elements, escaping and marks (linkingPage.test.ts).

import assert from "node:assert/strict";
import { test } from "node:test";

import { markupPieces, plainPieces, shownText } from "./linkingMarkup";
import { readLinkingFixture } from "./linkingTestSupport";

test("inline markup is read by RST's rules and anything else is shown as it stands", () => {
  assert.deepEqual(markupPieces("Default value shall be: ``3``."), [
    { text: "Default value shall be: ", style: "plain" },
    { text: "3", style: "code" },
    { text: ".", style: "plain" },
  ]);
  assert.deepEqual(markupPieces("a *quick* and **bold** one"), [
    { text: "a ", style: "plain" },
    { text: "quick", style: "em" },
    { text: " and ", style: "plain" },
    { text: "bold", style: "strong" },
    { text: " one", style: "plain" },
  ]);
  assert.deepEqual(markupPieces("in the range ``<0..3>``"), [
    { text: "in the range ", style: "plain" },
    { text: "<0..3>", style: "code" },
  ]);
  // Not markup: a marker before a space, inside a word, alone, in brackets, unmatched.
  for (const text of ["2 * 3 * 4", "a*b*c", "(*)", "an ``open literal", "x ** y", "*", "``"]) {
    assert.deepEqual(markupPieces(text), [{ text, style: "plain" }], text);
  }
  assert.equal(shownText("be ``3`` or *x*"), "be 3 or x");
});

test("a role's interpreted text is shown as its text, whatever the role, and runs on with the plain text", () => {
  assert.deepEqual(markupPieces("The :term:`Launch Manager` shall start."), [
    { text: "The Launch Manager shall start.", style: "plain" },
  ]);
  assert.equal(shownText("a :term:`UID`/:term:`GID` pair"), "a UID/GID pair");
  assert.equal(
    shownText("see :need:`feat_req__x`, :ref:`intro` and :py:func:`run`."),
    "see feat_req__x, intro and run.",
  );
  assert.equal(shownText("a :c-role.x+y:`v` b"), "a v b");
  // The role after its text, as RST also writes it.
  assert.equal(shownText("the `Component`:term: fails"), "the Component fails");
});

test("a role with an explicit title and target is shown as the title alone", () => {
  assert.equal(shownText("all :term:`Processes <Process>` stop"), "all Processes stop");
  assert.equal(shownText("all :term:`Processes<Process>` stop"), "all Processes stop");
  assert.equal(shownText("a :term:`a < b <Less>` c"), "a a < b c");
  // Without a role a target is no target: the whole text is the literal.
  assert.deepEqual(markupPieces("`Processes <Process>`"), [
    { text: "Processes <Process>", style: "code" },
  ]);
});

test("interpreted text without a role is shown as code, like a literal", () => {
  assert.deepEqual(markupPieces("call `init` first"), [
    { text: "call ", style: "plain" },
    { text: "init", style: "code" },
    { text: " first", style: "plain" },
  ]);
  assert.deepEqual(markupPieces("(`a`)"), [
    { text: "(", style: "plain" },
    { text: "a", style: "code" },
    { text: ")", style: "plain" },
  ]);
});

test("an unbalanced backtick, a reference and any other unknown form stay exactly as they stand", () => {
  for (const text of [
    "an `open one",
    "it`s here",
    "a ` b ` c",
    "x:term:",
    ":term: alone",
    ":term:`open",
    ":term:` spaced`",
    "a link `Text <https://example.com>`_ here",
    "an anonymous `one`__.",
    "both sides :term:`x`:ref: here",
    "`x`_abc",
  ]) {
    assert.deepEqual(markupPieces(text), [{ text, style: "plain" }], text);
  }
});

test("nothing inside interpreted text is read for markup again", () => {
  assert.deepEqual(markupPieces(":term:`*x* and ``y```"), [
    { text: "*x* and ``y``", style: "plain" },
  ]);
  assert.deepEqual(markupPieces("`**z**`"), [{ text: "**z**", style: "code" }]);
});

test("an admonition directive reads as its label, at the start or after white space, its text kept", () => {
  assert.deepEqual(markupPieces(".. note:: A snapshot is a point-in-time copy."), [
    { text: "Note:", style: "label" },
    { text: " A snapshot is a point-in-time copy.", style: "plain" },
  ]);
  // A flattened text (seen in a stored requirement): the directive stands mid-text after a space.
  assert.deepEqual(markupPieces("comp_req__kvs__snapshot_slot_index_vali`. .. note:: A snapshot"), [
    { text: "comp_req__kvs__snapshot_slot_index_vali`. ", style: "plain" },
    { text: "Note:", style: "label" },
    { text: " A snapshot", style: "plain" },
  ]);
  const labels: [string, string][] = [
    ["attention", "Attention:"],
    ["caution", "Caution:"],
    ["danger", "Danger:"],
    ["error", "Error:"],
    ["hint", "Hint:"],
    ["important", "Important:"],
    ["note", "Note:"],
    ["tip", "Tip:"],
    ["warning", "Warning:"],
  ];
  for (const [name, label] of labels) {
    assert.equal(
      markupPieces(`x .. ${name}:: y`)
        .map((piece) => `${piece.style}:${piece.text}`)
        .join("|"),
      `plain:x |label:${label}|plain: y`,
      name,
    );
  }
  // docutils' own reading: any white space after `..`, the name in any case, one optional space
  // before `::`, then white space or the end; the text's markup is read after it as anywhere.
  assert.deepEqual(markupPieces("a\n..   WARNING :: **hot**"), [
    { text: "a\n", style: "plain" },
    { text: "Warning:", style: "label" },
    { text: " ", style: "plain" },
    { text: "hot", style: "strong" },
  ]);
  assert.deepEqual(markupPieces(".. hint::"), [{ text: "Hint:", style: "label" }]);
  assert.deepEqual(markupPieces(".. tip::\tuse it"), [
    { text: "Tip:", style: "label" },
    { text: "\tuse it", style: "plain" },
  ]);
});

test("an unknown or malformed directive, or one not after white space, stays exactly as it stands", () => {
  for (const text of [
    ".. foo:: bar",
    ".. admonition:: A title",
    ".. seealso:: other",
    "..note:: no space after the dots",
    ".. note: one colon",
    ".. note::x no space after the colons",
    ".. note  :: two spaces before the colons",
    "x.. note:: glued to a word",
    "a ``.. note::`` literal",
    ". . note:: spaced dots",
    ".. notes:: a longer name",
  ]) {
    const pieces = markupPieces(text);
    assert.ok(
      pieces.every((piece) => piece.style !== "label"),
      `${text}: ${JSON.stringify(pieces)}`,
    );
    assert.equal(pieces.map((piece) => piece.text).join(""), text.replace(/``/g, ""), text);
  }
});

test("the shown text highlighting reads leaves a directive's label out and keeps the rest", () => {
  assert.equal(shownText("Keep it. .. note:: The note text."), "Keep it.  The note text.");
  assert.equal(shownText(".. important:: be ``3``"), " be 3");
  assert.equal(shownText(".. foo:: bar"), ".. foo:: bar");
});

/** The shared vector: a delivered text, and its pieces of text with `null` for a line break. */
const MARKS = JSON.parse(readLinkingFixture("marks.json")) as {
  text: string;
  shown: (string | null)[];
}[];

/** *pieces* as the vector writes them. */
function asShown(pieces: { text: string; style: string }[]): (string | null)[] {
  return pieces.map((piece) => (piece.style === "break" ? null : piece.text));
}

test("line breaks and character references are read by the shared vector, an unknown one left as it stands", () => {
  assert.equal(MARKS.length, 13, "every case of the vector is read");
  for (const { text, shown } of MARKS) {
    assert.deepEqual(asShown(markupPieces(text)), shown, text);
    assert.deepEqual(asShown(plainPieces(text)), shown, text);
  }
});

test("a break and a reference are read inside the source's markup too, and never make markup or a break", () => {
  assert.deepEqual(markupPieces("**a<br>b** and ``x &lt; y``"), [
    { text: "a", style: "strong" },
    { text: "\n", style: "break" },
    { text: "b", style: "strong" },
    { text: " and ", style: "plain" },
    { text: "x < y", style: "code" },
  ]);
  assert.deepEqual(markupPieces("&#42;not em&#42;"), [{ text: "*not em*", style: "plain" }]);
  assert.equal(shownText("one<br>two"), "one\ntwo", "a break parts the words it stands between");
});
