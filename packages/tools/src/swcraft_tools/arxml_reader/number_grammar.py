"""The XSD number grammars the reader parses a stated number by, and the spellings of an infinite limit.

A number is parsed by the grammar its XSD type declares (:class:`NumberGrammar`), its spelling kept
exactly (:func:`exact_decimal`, :func:`parse_exact_number`).
"""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation
from typing import Literal


def writable_as_decimal(value: int) -> bool:
    """Whether *value* can leave this reader as a decimal string.

    ``int(s, 16)``, ``int(s, 8)`` and ``int(s, 2)`` are exempt from ``sys.get_int_max_str_digits()`` (CPython
    applies that limit to non-power-of-2 bases only), so a prefixed literal reads without complaint and would raise
    much later, in the ``yaml.safe_dump`` that writes it back as a decimal scalar, mid-import. Both prefixed read
    paths ask this where the answer can still become a skip with a reason. It *does* the conversion rather than
    estimating the width, so the answer is exact and a limit of ``0`` means *no limit*, as in CPython.

    :func:`_read_constant_scalar`'s decimal branch cannot use this: ``int()`` of an over-limit decimal string
    raises on the way in, so its literal is measured before ``int()`` is called.
    """
    try:
        str(value)
    except ValueError:
        return False
    return True


def declared_text(node: ET.Element, tag: str) -> str | None:
    """``tag``'s text content without surrounding XML whitespace, or ``None`` when ``node`` has no such child.

    Every property this is used for is a token, a number or a boolean (``CATEGORY``, ``BYTE-ORDER``,
    ``MEM-ALIGNMENT``, ``QUEUE-LENGTH``, a scale's ``LOWER-LIMIT``, ``CAN-BE-INVOKED-CONCURRENTLY``), so an
    exporter that pretty-prints the value onto its own line reads as one that keeps it inline; otherwise the merge
    would refuse two identical declarations over indentation alone, and a conflicting group imports **neither**
    member. Every such type restricts ``xsd:string`` with a pattern or an enumeration in both licensed schemas, so
    no padding is the standard's: stripping XML's own white space (:data:`NUMBER_PADDING`) is the stated
    tolerance, and nothing wider -- a no-break space reaches the caller's grammar as written and gets that field's
    own line. An absent child is ``None``; a declared empty one is ``""``.

    **What this does not reach:** lexical differences that are not whitespace. ``8`` and ``08`` are one AUTOSAR
    alignment and stay two texts here (see :class:`SwBaseTypeInfo`), and so do ``0x10`` and ``16`` wherever a
    caller compares literals. Nor is it applied to a type that **preserves** whitespace: ``NATIVE-DECLARATION`` and
    ``BASE-TYPE-ENCODING`` are strings in both licensed schemas, reach a written model field and are read raw. Nor
    to the reader at large: ``SHORT-NAME``s and reference paths are read raw, because an identity is compared
    against the model's own strings.
    """
    text = node.findtext(tag)
    return None if text is None else text.strip(NUMBER_PADDING)


#: The grammars an ARXML number field is written in, chosen by **the field's
#: XSD type at each call site** and never by the helper that reads the text:
#:
#: * ``"pattern"`` -- ``NUMERICAL-VALUE`` (XSD R4.3.0:86078; R4.2.2:74788), a
#:   simple type with a lexical pattern. A hexadecimal, an octal (``0[0-7]+``)
#:   and a binary spelling are **unsigned**: *"Negative numbers can only be
#:   expressed in decimal or float notation"* (R4.3.0:86066; R4.2.2:74776), so
#:   ``-010`` matches no alternative. A decimal has no leading zero, so ``08``
#:   and ``010.5`` match none either; its one-digit arm ``[+\-]?[0-9]`` signs
#:   zero, so ``-0`` and ``+0`` are zero.
#: * ``"integer"`` -- the signed integer types' patterns (``INTEGER``, R4.3.0:84188;
#:   R4.2.2:72915; ``UNLIMITED-INTEGER``, R4.3.0:88867; R4.2.2:77205): the
#:   pattern's radixes and unsigned prefixed literals, no fraction and no
#:   exponent, and a sign on a **nonzero** decimal only (``[+\-]?[1-9][0-9]*``)
#:   -- zero is the octal ``0[0-7]*``, so ``-0`` and ``+0`` are no integer spelling.
#: * ``"positive-integer"`` -- ``POSITIVE-INTEGER`` and ``POSITIVE-UNLIMITED-INTEGER``
#:   (R4.3.0:86393, :86410; R4.2.2:75075, :75092): the integer pattern with **no
#:   sign at all** (``[1-9][0-9]*|0[xX]...|0[bB]...|0[0-7]*``), so ``+8`` and
#:   ``-8`` are no spelling of it -- a ``BASE-TYPE-SIZE`` or a ``QUEUE-LENGTH``
#:   written so is unread and reported, never carried as eight.
#: * ``"formula"`` -- the mixed ``*-VALUE-VARIATION-POINT`` types and ``LIMIT``
#:   (R4.3.0:47492; R4.2.2:41124 -- *"in fact a NumericalValuationPoint"*), whose
#:   text is the formula language's: one literal (GST R4.3.0:4776-4800; R4.2.2:
#:   3932-3952), its integer literals in their radix, and **at most one sign**,
#:   which is the unary ``SumOperator`` (GST R4.3.0:4667-4668, 4710-4711;
#:   R4.2.2:3834-3835, 3878-3879) and not part of the literal -- so ``-010`` is
#:   minus octal ten, -8, and ``-0x10`` is -16. The language's ``WS`` token is
#:   hidden between any two tokens (GST R4.3.0:4809 -- space, tab, CR, LF;
#:   R4.2.2:3957-3958 -- space, tab, CR; the superset read at both releases), so
#:   whitespace between the sign and its literal is no part of the number and
#:   ``- 8`` is -8 (:func:`stripped_spelling`); whitespace inside a literal is never
#:   skipped, because a literal is one token. Nothing is evaluated: a text that
#:   is more than one signed literal is no number to this reader.
#:
#: A ``TIME-VALUE`` field is an ``xsd:double`` and neither: it is read by
#: :func:`parse_float_literal`, by ``xsd:double``'s lexical space
#: (:data:`_XSD_DOUBLE`), where ``010`` is ten. The reader accepts the
#: R4.3.0 pattern's spellings (``0X``, ``0B``, ``e``) at both releases, a superset
#: of R4.2.2's lowercase-prefix, uppercase-``E`` one.
NumberGrammar = Literal["pattern", "integer", "positive-integer", "formula"]

#: An integer spelling of each grammar; exactly one named group is set.
INTEGER_SPELLING: dict[NumberGrammar, re.Pattern[str]] = {
    "pattern": re.compile(
        r"0[xX](?P<hex>[0-9a-fA-F]+)|0[bB](?P<bin>[01]+)|0(?P<oct>[0-7]+)|(?P<dec>[+-]?(?:0|[1-9][0-9]*))"
    ),
    "integer": re.compile(
        r"0[xX](?P<hex>[0-9a-fA-F]+)|0[bB](?P<bin>[01]+)|0(?P<oct>[0-7]+)|(?P<dec>0|[+-]?[1-9][0-9]*)"
    ),
    "positive-integer": re.compile(
        r"0[xX](?P<hex>[0-9a-fA-F]+)|0[bB](?P<bin>[01]+)|0(?P<oct>[0-7]+)|(?P<dec>0|[1-9][0-9]*)"
    ),
    "formula": re.compile(
        r"(?P<sign>[+-]?)(?:0[xX](?P<hex>[0-9a-fA-F]+)|0[bB](?P<bin>[01]+)|0(?P<oct>[0-7]+)|(?P<dec>0|[1-9][0-9]*))"
    ),
}

#: Every other finite spelling of each grammar: the pattern's decimal-with-
#: fraction-or-exponent alternative and its ``.0``; none of the integer's; the formula's
#: ``DecimalLiteral`` and finite ``DoubleLiteral`` behind one optional sign.
#: ``INF``, ``-INF`` and ``NaN`` are in both grammars and are no finite number.
REAL_SPELLING: dict[NumberGrammar, re.Pattern[str]] = {
    "pattern": re.compile(r"[+-]?(?:[1-9][0-9]+|[0-9])(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?|\.0"),
    "integer": re.compile(r"(?!)"),
    "positive-integer": re.compile(r"(?!)"),
    "formula": re.compile(
        r"[+-]?(?:0?\.[0-9]+|[1-9][0-9]*\.[0-9]*|(?:0?\.[0-9]+|[1-9][0-9]*(?:\.[0-9]*)?)[eE][+-]?[0-9]+)"
    ),
}

#: The radix of each integer spelling's named group, with the word a reason names it by.
_RADIX = (("hex", 16, "hexadecimal"), ("oct", 8, "octal"), ("bin", 2, "binary"), ("dec", 10, "decimal"))

#: A formula's leading sign and the ``WS`` the language hides after it (GST R4.3.0:4809;
#: R4.2.2:3957-3958): the whitespace between the unary operator and its literal only.
_SIGN_AND_WHITESPACE = re.compile(r"\A([+-])[ \t\r\n]+")

#: The whitespace a number text is stripped of at both ends: the formula's ``WS`` (GST
#: R4.3.0:4809), which is also XML's own whitespace -- never Python's wider Unicode set
#: (``str.strip()`` would also remove a no-break space, which no ARXML grammar skips).
NUMBER_PADDING = " \t\r\n"


def stripped_spelling(text: str, *, grammar: NumberGrammar) -> str:
    """*text* stripped, and in the formula grammar with the whitespace between its sign and its literal removed.

    The formula language hides its ``WS`` token between tokens, and the sign is a token of its own, so ``- 8``
    spells -8 there; the pattern grammar's sign is part of its decimal literal, so a pattern text is only stripped.
    Whitespace inside a literal stays and makes the text no number of either grammar.

    **A stated tolerance, beyond the standard:** a pattern-class text (``NUMERICAL-VALUE``, the integer types)
    restricts ``xsd:string`` and admits no padding, so ``" 8 "`` there is no number by the standard. This reader
    strips :data:`NUMBER_PADDING` from both ends in both grammars: the value is the one the digits state and
    nothing is lost. The input-vs-output oracle reads the standard and reports such a text as a difference.
    """
    stripped = text.strip(NUMBER_PADDING)
    return _SIGN_AND_WHITESPACE.sub(r"\1", stripped) if grammar == "formula" else stripped


def integer_digits(match: re.Match[str]) -> tuple[int, str, int, str]:
    """An :data:`INTEGER_SPELLING` match's sign (1 or -1), digit run, radix and the radix's word.

    The pattern and integer grammars' decimal carries its sign inside the ``dec`` group, which
    ``int()`` reads (the positive integer's has none); only the formula grammar has a ``sign``
    group of its own.
    """
    sign = -1 if match.groupdict().get("sign") == "-" else 1
    group, base, word = next(radix for radix in _RADIX if match[radix[0]] is not None)
    return sign, match[group], base, word


def _integer_spelling(text: str, grammar: NumberGrammar) -> int | None:
    """*text* (stripped) as the integer its grammar spells, or ``None``.

    The digit run is converted in its radix; a decimal run longer than
    ``sys.get_int_max_str_digits()`` makes ``int()`` raise, which this does not
    catch -- every caller decides first, or catches, what that means for it.
    """
    match = INTEGER_SPELLING[grammar].fullmatch(text)
    if match is None:
        return None
    sign, digits, base, _word = integer_digits(match)
    return sign * int(digits, base)


def _real_spelling(text: str, grammar: NumberGrammar) -> str | None:
    """*text* as its grammar's finite non-integer spelling (:func:`stripped_spelling`), or ``None`` where it is none."""
    spelled = stripped_spelling(text, grammar=grammar)
    return spelled if REAL_SPELLING[grammar].fullmatch(spelled) else None


def parse_int_literal(text: str | None, *, grammar: NumberGrammar) -> int | None:
    """Parse an ARXML integer spelling of *grammar* (:data:`NumberGrammar`) into a Python ``int``.

    The caller names the grammar of its field's XSD type: ``"pattern"`` for a ``NUMERICAL-VALUE`` field,
    ``"integer"`` for a signed integer field, ``"positive-integer"`` for a ``POSITIVE-INTEGER`` field, ``"formula"``
    for a ``LIMIT`` or a ``*-VALUE-VARIATION-POINT``. All four read decimal, hexadecimal (``0x``/``0X``), binary
    (``0b``/``0B``) and **octal** (``0`` followed by octal digits: ``010`` is eight) -- never ``int(text, 0)``,
    whose own grammar is none of them -- and they differ in the sign: the pattern signs a decimal only, the integer
    a nonzero decimal only (``-0`` is zero in the pattern and nothing in the integer), the positive integer nothing
    at all (``+8`` is eight in the integer and nothing in the positive integer), the formula puts one sign before
    any literal (``-0x0A`` is -10 there and nothing in the other three). ``08``, ``010.5``, an exponent and
    Python's own extras (``1_000``) are no integer spelling of any.

    Returns ``None`` (never raises) for missing text, text that is no integer spelling of the grammar and a value
    CPython could not write back as a decimal string, so every caller's "None -> skip and report" handling covers
    all three.
    """
    if text is None:
        return None
    try:
        value = _integer_spelling(stripped_spelling(text, grammar=grammar), grammar)
    except ValueError:
        # A decimal run above `sys.get_int_max_str_digits()`.
        return None
    if value is None:
        return None
    # The power-of-two radixes read an oversized literal without complaint (`writable_as_decimal`), so the
    # question is asked here, where the answer joins the "None -> skip and report" path instead of aborting
    # mid-import.
    if not writable_as_decimal(value):
        return None
    return value


#: ``xsd:double``'s lexical space (XML Schema Part 2, 3.2.5.1, its mantissa by
#: ``decimal``'s rule, 3.2.3.1, and its exponent by ``integer``'s): ASCII digits
#: only, and ``INF``, ``-INF`` and ``NaN``, which are no finite number. Every
#: AUTOSAR type :func:`parse_float_literal` serves restricts it with no facet of
#: its own (``TIME-VALUE--SIMPLE``, XSD R4.3.0:88606-88608; R4.2.2:76972-76974).
#: The type's ``whiteSpace`` facet is ``collapse``, so the XML whitespace around
#: the token is no part of it -- and nothing else is (:data:`NUMBER_PADDING`).
_XSD_DOUBLE = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?|-?INF|NaN")


def parse_float_literal(text: str | None) -> float | None:
    """Parse an AUTOSAR ``TIME-VALUE`` string -- an ``xsd:double`` -- into a Python ``float``.

    Used for TIMING-EVENT ``PERIOD``, RUNNABLE-ENTITY ``MINIMUM-START-INTERVAL`` and a com-spec's
    ``ALIVE-TIMEOUT``; :func:`parse_exact_number` also hands it a text ``_real_spelling`` has already matched. The
    text is read by ``xsd:double``'s lexical space (:data:`_XSD_DOUBLE`), never by ``float()``'s, which also
    reads ``1_000``, Unicode digits and whitespace, and ``infinity`` or ``nan`` in any case. A non-finite value
    must never reach a mapper's numeric guard.

    Returns ``None`` (never raises) for missing, unparsable or non-finite text, so every caller's "None -> skip
    and report" handling covers a malformed literal.
    """
    if text is None:
        return None
    stripped = text.strip(NUMBER_PADDING)
    if _XSD_DOUBLE.fullmatch(stripped) is None:
        return None
    value = float(stripped)
    if not math.isfinite(value):
        return None
    return value


def stated_decimal(text: str) -> Decimal | None:
    """*text* as the exact finite decimal it states, or ``None`` when ``decimal`` reads no such number from it.

    The **one** place a source's float spelling becomes a ``Decimal``, so every exactness judgement -- a bound and a
    coefficient (:func:`parse_exact_number`), an init (:func:`_read_constant_scalar`), a dropped scale limit and a
    merge row's limit (:func:`exact_decimal`) -- refuses the same texts the same way. ``None`` covers a text that
    is no number, a non-finite one, and a spelling whose **exponent is beyond what ``decimal`` constructs**
    (``1e-99999999999999999999`` raises ``InvalidOperation`` where ``float()`` answers ``0.0``). The caller decides
    what ``None`` means; none may let the exception out.

    What this does not reach: arithmetic on the result. A decimal with an exponent near the limit
    (``1e999999999999999999``) still overflows when multiplied, which is the caller's to guard.
    """
    try:
        number = Decimal(text.strip())
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def exact_decimal(text: str | None, *, grammar: NumberGrammar) -> Decimal | None:
    """*text* as an exact decimal (an integer spelling in any radix as its integer), or ``None`` for no finite number.

    The proof of a dropped scale limit and the merge row's limit comparison are exact decimal arithmetic on the
    source's text, never float, so ``0x10``, ``16`` and ``16.0`` are one number. The text is read by its field's
    *grammar* (:data:`NumberGrammar`): a spelling outside it is ``None``, as is whatever :func:`stated_decimal`
    refuses.
    """
    if text is None:
        return None
    integer = parse_int_literal(text, grammar=grammar)
    if integer is not None:
        return Decimal(integer)
    spelled = _real_spelling(text, grammar)
    return None if spelled is None else stated_decimal(spelled)


def parse_exact_number(text: str | None, *, grammar: NumberGrammar) -> tuple[int | float | None, bool]:
    """A ``Limit`` / ``Numerical`` text as the model value that holds it **exactly**, and whether none does.

    Both primitives are strings with a pattern, not doubles (Generic Structure Template, tables *Limit* and
    *Numerical*): an integer spelling of any width is a legal value, and a 64-bit bound above 2**53 has no binary
    float. A ``float`` holds a text exactly when ``Decimal(str(value))`` -- the number the writer prints for that
    float (``format_float``) -- equals the text's own decimal (:func:`stated_decimal`).

    * An integer spelling of the field's *grammar* (any radix; the value, never the radix) is the ``float`` of that
      integer where the float holds it, and the ``int`` itself where it does not (``18446744073709551615``, and
      ``-9223372036854775808`` too, whose float prints ``-9223372036854776000``). The writer prints an integral
      float without a fraction, so a model written by SWCraft reads back as the bytes it was written from.
    * Any other finite spelling of the grammar is a ``float`` only when the float holds it (``0.1`` passes,
      ``16777217.000000001`` does not); a spelling outside the grammar (``08``, ``010.5``) is no number.

    Returns ``(value, False)``, ``(None, False)`` for a text that is no finite number, and ``(None, True)`` for a
    finite number no model value holds exactly -- the caller reports the two differently.

    What this does not reach: an integer written with an exponent (``1E3``) is a float spelling, held as
    ``1000.0``.
    """
    integer = parse_int_literal(text, grammar=grammar)
    if integer is not None:
        try:
            as_float = float(integer)
        except OverflowError:
            return integer, False
        return (as_float if Decimal(str(as_float)) == Decimal(integer) else integer), False
    if text is None:
        return None, False
    spelled = _real_spelling(text, grammar)
    if spelled is None:
        return None, False
    value = parse_float_literal(spelled)
    if value is None:
        return None, False
    # `stated` is None only for an exponent `decimal` does not construct; no float is shown to hold it.
    stated = stated_decimal(spelled)
    if stated is None or Decimal(str(value)) != stated:
        return None, True
    return value, False


#: The spellings of an infinite limit, by the side each bounds nothing on.
_INFINITE_LIMIT_SPELLINGS: dict[str, frozenset[str]] = {
    "LOWER-LIMIT": frozenset({"-INF"}),
    "UPPER-LIMIT": frozenset({"INF", "+INF"}),
}
#: The other limit of a pair.
OTHER_LIMIT = {"LOWER-LIMIT": "UPPER-LIMIT", "UPPER-LIMIT": "LOWER-LIMIT"}


def is_infinite_limit(text: str, side: str) -> bool:
    """Whether *text* spells the infinity of *side* (``LOWER-LIMIT`` / ``UPPER-LIMIT``): any case, padding aside.

    ``-INF`` on a lower limit and ``INF`` / ``+INF`` on an upper one bound nothing, which is what an absent limit
    states and what the writer writes for an absent bound: such a limit is read as no bound and nothing is lost.
    Asked with the **other** side (:data:`OTHER_LIMIT`) it finds the spelling that is not that -- a lower limit of
    ``INF``, an upper one of ``-INF`` -- which admits no value at all and is not carried and named whatever its
    ``INTERVAL-TYPE``.

    The one judgement for both ranges the reader reads (a value type's ``INTERNAL-CONSTRS`` through
    :func:`_value_type_bound`, a ``PHYS-CONSTRS`` through :func:`phys_limit_bounds_nothing`, both adding
    ``INFINITE``), the merge's limit signature and a scale's limits, so a spelling that bounds nothing to one of them
    bounds nothing to all.
    """
    return text.strip(NUMBER_PADDING).upper() in _INFINITE_LIMIT_SPELLINGS[side]
