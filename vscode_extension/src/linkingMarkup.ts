// A requirement's text as the *Link Requirements* tab shows it: the source's RST inline markup and
// admonition directives read by RST's own recognition rules into pieces, never into the page's
// markup. HTML's line break and character references, as a delivered text may hold them, are read
// too: a break piece and the character. The page escapes each piece and wraps it in its own element;
// the stored text is never changed.
//
// No `vscode` import: it runs under plain `node --test`.

/**
 * A piece of a requirement's text as it is shown: plain, the source's inline markup, the label of
 * an admonition directive (*Note:*), which is the page's word and never the requirement's, or a
 * line break, whose text is `"\n"`.
 */
export interface MarkupPiece {
  text: string;
  style: "plain" | "code" | "em" | "strong" | "label" | "break";
}

/** HTML's line break as a delivered text holds it: `<br>`, `<br/>` or `<br />`, in any case. */
const BREAK = /<br(?: ?\/)?>/giu;
/**
 * A character reference a page shows as its character: the five XML entities, `&nbsp;`, and a
 * decimal or hexadecimal one. Any other stays as it stands.
 */
const REFERENCE = /&(?:(amp|lt|gt|quot|apos|nbsp)|#([0-9]{1,7})|#[xX]([0-9A-Fa-f]{1,6}));/gu;
const NAMED: Readonly<Record<string, string>> = {
  amp: "&",
  lt: "<",
  gt: ">",
  quot: '"',
  apos: "'",
  nbsp: "\u00a0",
};

/** The character of code point *code*, or `undefined` for a control character or no character. */
function character(code: number): string | undefined {
  const control = code <= 0x1f || (code >= 0x7f && code <= 0x9f);
  const none = (code >= 0xd800 && code <= 0xdfff) || code > 0x10ffff;
  return control || none ? undefined : String.fromCodePoint(code);
}

/** *text* with each character reference {@link REFERENCE} reads as its character. */
export function referencesShown(text: string): string {
  return text.replace(REFERENCE, (whole, name?: string, decimal?: string, hex?: string) => {
    if (name !== undefined) {
      return NAMED[name];
    }
    const code =
      decimal !== undefined ? Number.parseInt(decimal, 10) : Number.parseInt(hex ?? "", 16);
    return character(code) ?? whole;
  });
}

/**
 * *piece* split at its line breaks, each part's character references shown, a break piece between
 * two parts; an empty part is left out. A reference never becomes a break: the text is split first.
 */
function withBreaks(piece: MarkupPiece): MarkupPiece[] {
  const pieces: MarkupPiece[] = [];
  piece.text.split(BREAK).forEach((part, index) => {
    if (index > 0) {
      pieces.push({ text: "\n", style: "break" });
    }
    if (part !== "") {
      pieces.push({ text: referencesShown(part), style: piece.style });
    }
  });
  return pieces;
}

/** The inline markup a text is read for, longest first: RST's literal, strong and emphasis. */
const MARKUP: readonly { marker: string; style: MarkupPiece["style"] }[] = [
  { marker: "``", style: "code" },
  { marker: "**", style: "strong" },
  { marker: "*", style: "em" },
];

/** What may stand before a start-string and after an end-string (RST's inline markup recognition rules). */
const BEFORE_START = /[\s\-:/'"<([{]/u;
const AFTER_END = /[\s\-.,:;!?\\/'")\]}>]/u;
const PAIRS: Readonly<Record<string, string>> = {
  "'": "'",
  '"': '"',
  "<": ">",
  "(": ")",
  "[": "]",
  "{": "}",
};

/** A role's name: RST's simple reference name, alphanumerics with isolated `-`, `_`, `.`, `:` and `+`. */
const ROLE_NAME = String.raw`[\p{L}\p{N}]+(?:[-_.:+][\p{L}\p{N}]+)*`;
/** A role before its interpreted text, with the text's start-string: `:term:` followed by a backtick. */
const ROLE_PREFIX = new RegExp(`:${ROLE_NAME}:\``, "uy");
/** What may follow the end-string of interpreted text: a role, or `_`/`__` of a reference. */
const SUFFIX = new RegExp(`:${ROLE_NAME}:|__?`, "uy");
/** Sphinx's explicit title of a role's text, `Title <target>`: the title, before the target. */
const EXPLICIT_TITLE = /^(.+?)\s*<[^<]*>$/su;

/**
 * The label each of docutils' nine specific admonitions is shown with. The generic `admonition`
 * (whose title is its argument) and every other directive, Sphinx's included, stand as written.
 */
const ADMONITIONS: Readonly<Record<string, string>> = {
  attention: "Attention:",
  caution: "Caution:",
  danger: "Danger:",
  error: "Error:",
  hint: "Hint:",
  important: "Important:",
  note: "Note:",
  tip: "Tip:",
  warning: "Warning:",
};
/**
 * An admonition directive as docutils recognises one: the explicit markup start `..` and white
 * space, the directive's name (case-insensitive), an optional space, `::`, then white space or the
 * end. In a stored text a line break may have been flattened into a space, so the white space is
 * any.
 */
const DIRECTIVE = new RegExp(
  `\\.\\.\\s+(${Object.keys(ADMONITIONS).join("|")}) ?::(?=\\s|$)`,
  "iuy",
);

/**
 * The admonition directive at *at* in *text*, at the start or after white space: where it ends and
 * its label, or `undefined`.
 */
function directiveAt(text: string, at: number): { next: number; label: string } | undefined {
  if (text[at] !== "." || (at > 0 && !/\s/u.test(text[at - 1]))) {
    return undefined;
  }
  DIRECTIVE.lastIndex = at;
  const found = DIRECTIVE.exec(text);
  return found === null
    ? undefined
    : { next: at + found[0].length, label: ADMONITIONS[found[1].toLowerCase()] };
}

/** Whether *marker* at *at* in *text* opens inline markup by RST's rules. */
function opens(text: string, at: number, marker: string): boolean {
  const before = at === 0 ? "" : text[at - 1];
  const after = text[at + marker.length] ?? "";
  if (after === "" || /\s/u.test(after) || (before !== "" && !BEFORE_START.test(before))) {
    return false;
  }
  // `(*)` and the like are punctuation, not markup.
  return PAIRS[before] !== after && !(marker === "*" && after === "*");
}

/** Whether an end-string may end before *at* in *text*: the end of the text, or what RST allows. */
function endsBefore(text: string, at: number): boolean {
  const after = text[at] ?? "";
  return after === "" || AFTER_END.test(after);
}

/** Where the end-string of *marker* opened at *from* stands in *text*, or -1. */
function closes(text: string, from: number, marker: string): number {
  for (let at = text.indexOf(marker, from + 1); at >= 0; at = text.indexOf(marker, at + 1)) {
    if (!/\s/u.test(text[at - 1]) && endsBefore(text, at + marker.length)) {
      return at;
    }
  }
  return -1;
}

/** The suffix after the end-string of interpreted text at *end*, as RST takes it, or `null`. */
function suffixAt(text: string, end: number): string | null {
  SUFFIX.lastIndex = end + 1;
  const suffix = SUFFIX.exec(text)?.[0] ?? "";
  if (suffix !== "" && endsBefore(text, end + 1 + suffix.length)) {
    return suffix;
  }
  return endsBefore(text, end + 1) ? "" : null;
}

/**
 * Interpreted text at *at* in *text*, a role before it or not: where it ends, and its piece, or
 * `null` for a form shown as it stands (a reference, or a role on both sides). `undefined` when
 * none starts at *at*.
 */
function interpreted(
  text: string,
  at: number,
): { next: number; piece: MarkupPiece | null } | undefined {
  ROLE_PREFIX.lastIndex = at;
  const role = text[at] === ":" ? ROLE_PREFIX.exec(text) : null;
  const marker = role?.[0] ?? (text[at] === "`" ? "`" : "");
  const from = at + marker.length;
  // A second backtick makes a literal, never interpreted text.
  if (marker === "" || text[from] === "`" || !opens(text, at, marker)) {
    return undefined;
  }
  for (let end = text.indexOf("`", from + 1); end >= 0; end = text.indexOf("`", end + 1)) {
    const suffix = /\s/u.test(text[end - 1]) ? null : suffixAt(text, end);
    if (suffix === null) {
      continue;
    }
    const next = end + 1 + suffix.length;
    const inner = text.slice(from, end);
    if (suffix.startsWith("_") || (role !== null && suffix !== "")) {
      return { next, piece: null };
    }
    if (role === null && suffix === "") {
      return { next, piece: { text: inner, style: "code" } };
    }
    return { next, piece: { text: EXPLICIT_TITLE.exec(inner)?.[1] ?? inner, style: "plain" } };
  }
  return undefined;
}

/**
 * *text* read for the source's inline markup, by RST's recognition rules: a literal
 * (```` ``x`` ````) and interpreted text without a role (`` `x` ``) become code, strong emphasis
 * (`**x**`) and emphasis (`*x*`) pieces of their own, all without their markers; a role's text
 * (`` :term:`x` ``, `` `x`:term: ``) is plain text, its explicit title alone when it has one
 * (`` :term:`Processes <Process>` ``). An admonition directive (`.. note::`) at the start or after
 * white space is a label piece (*Note:*) in its place, the white space around it kept. Everything
 * else, an unmatched marker, a reference and an unknown directive included, is plain text as it
 * stands. Then each piece's HTML line breaks become break pieces and its character references their
 * characters ({@link referencesShown}); any other tag or reference stands as written. The stored
 * text is never changed: this is how it is shown.
 */
export function markupPieces(text: string): MarkupPiece[] {
  const pieces: MarkupPiece[] = [];
  let plain = "";
  // The plain text gathered so far as a piece, then *piece* after it.
  const push = (piece: MarkupPiece) => {
    if (plain !== "") {
      pieces.push({ text: plain, style: "plain" });
      plain = "";
    }
    pieces.push(piece);
  };
  let at = 0;
  while (at < text.length) {
    const directive = directiveAt(text, at);
    if (directive !== undefined) {
      push({ text: directive.label, style: "label" });
      at = directive.next;
      continue;
    }
    const found = MARKUP.find(
      ({ marker }) => text.startsWith(marker, at) && opens(text, at, marker),
    );
    const end = found === undefined ? -1 : closes(text, at + found.marker.length, found.marker);
    if (found !== undefined && end >= 0) {
      push({ text: text.slice(at + found.marker.length, end), style: found.style });
      at = end + found.marker.length;
      continue;
    }
    const read = found === undefined ? interpreted(text, at) : undefined;
    if (read === undefined) {
      plain += text[at];
      at += 1;
    } else if (read.piece === null || read.piece.style === "plain") {
      // A role's text runs on with the text around it, so a marked run may cross it.
      plain += read.piece?.text ?? text.slice(at, read.next);
      at = read.next;
    } else {
      push(read.piece);
      at = read.next;
    }
  }
  if (plain !== "") {
    pieces.push({ text: plain, style: "plain" });
  }
  return pieces.flatMap(withBreaks);
}

/**
 * *text* with only its HTML line breaks and character references read, as {@link markupPieces}
 * reads them: a requirement's title, which holds no inline markup.
 */
export function plainPieces(text: string): MarkupPiece[] {
  return withBreaks({ text, style: "plain" });
}

/**
 * The requirement's own words of *text* once its markup is shown: the pieces' texts, joined, a
 * directive's label left out, since it is the page's word, never counted or marked as the
 * requirement's.
 */
export function shownText(text: string): string {
  return markupPieces(text)
    .filter((piece) => piece.style !== "label")
    .map((piece) => piece.text)
    .join("");
}
