"""The names of Sphinx-Needs 9.2.0's ``needs.json`` that SWCraft knows, read from one declared table.

The table is the package-data file :data:`FORMAT_RESOURCE`, beside this module, read once into the frozen
:class:`SphinxNeedsFormat` that :data:`SPHINX_NEEDS` holds. The requirements import's reader, its answers, the
``needs.json`` export and the trace link leaf read a need key, an envelope key or a marker of the link grammar
from it and never spell one themselves. The release is in the file's name: a later Sphinx-Needs release is a
new file, never an edit of this one.

What it declares: the identity keys (``id``, ``type``), the body key (``content``), the keys the export writes
beside them, the bookkeeping keys group by group with each group's source, the backlink suffix, the link
grammar's markers, the labelling of a link field in a version's ``needs_schema``, the envelope's keys, and the
dynamic-function marker. ``data.py``'s ``NeedsCoreFields`` is split by who writes a key: the author's options
(the entries with ``allow_default: True``), the build's keys (every other entry
less ``id``, ``title``, ``type`` and the body key, ``docname`` among them marked *offered as a document*), and the
three keys the reader reads itself. A key sits in one group only; another group may name its keys the import does
not keep (``not_kept``). What it does not declare: SWCraft's own names
in the format (its need types, link types and fields, which the consumer's ``conf.py`` declares) and SWCraft's own
refusals.

It imports nothing of ``swcraft_tools`` and reads no model.
"""

from __future__ import annotations

from importlib.resources import files
from typing import Literal

from pydantic import BaseModel, ConfigDict, model_validator

#: The table's package-data file name, beside this module.
FORMAT_RESOURCE = "sphinx_needs_9_2_0.json"


class _Frozen(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class IdentityKeys(_Frozen):
    """The two keys the reader reads itself and no answer may name."""

    id: str
    type: str


class WrittenKeys(_Frozen):
    """The keys of ``NeedsCoreFields`` the export writes beside the identity and the body."""

    title: str
    tags: str


class BookkeepingGroup(_Frozen):
    """One group of the need keys the reader skips unless an answer names one, with where it comes from.

    ``written_by`` names the two groups split from ``NeedsCoreFields``: ``author`` (the options an author writes)
    and ``build`` (the keys the build writes, with the ones ``offered_as_document`` and the one that
    ``names_the_type`` for display). Every other group carries neither, and may name in ``not_kept`` its keys the
    import does not keep (a back-link, a key written as null on every need).
    """

    group: str
    source: str
    written_by: Literal["author", "build"] | None = None
    keys: tuple[str, ...]
    offered_as_document: tuple[str, ...] = ()
    names_the_type: str | None = None
    not_kept: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _the_annotations_fit_the_group(self) -> BookkeepingGroup:
        if self.offered_as_document and self.written_by != "build":
            raise ValueError(f"group '{self.group}': only a key of the build's group is offered as a document")
        for key in self.offered_as_document:
            if key not in self.keys:
                raise ValueError(f"group '{self.group}': '{key}', offered as a document, is not one of its keys")
        if self.names_the_type is not None and self.written_by != "build":
            raise ValueError(f"group '{self.group}': only a key of the build's group names the type")
        if self.names_the_type is not None and self.names_the_type not in self.keys:
            raise ValueError(f"group '{self.group}': '{self.names_the_type}', naming the type, is not one of its keys")
        if self.not_kept and self.written_by is not None:
            raise ValueError(f"group '{self.group}': a split group of NeedsCoreFields names no key as not kept")
        for key in self.not_kept:
            if key not in self.keys:
                raise ValueError(f"group '{self.group}': '{key}', not kept, is not one of its keys")
        return self


class LinkGrammar(_Frozen):
    """The markers of a link value: ``ID.part[condition]``."""

    part_separator: str
    condition_open: str
    condition_close: str


class LinkFieldLabel(_Frozen):
    """How a version's ``needs_schema`` labels a link field: ``properties.<key>.field_type == "links"``."""

    properties: str
    field_type: str
    links: str


class Envelope(_Frozen):
    """The document's and a version's keys, each key the code names by its role, and the format version."""

    document_keys: tuple[str, ...]
    version_keys: tuple[str, ...]
    current_version: str
    versions: str
    project: str
    needs: str
    needs_amount: str
    format_version: int

    @model_validator(mode="after")
    def _roles_are_keys(self) -> Envelope:
        for role in (self.current_version, self.versions, self.project):
            if role not in self.document_keys:
                raise ValueError(f"'{role}' is not one of the document keys")
        for role in (self.needs, self.needs_amount):
            if role not in self.version_keys:
                raise ValueError(f"'{role}' is not one of the version keys")
        return self


class SphinxNeedsFormat(_Frozen):
    """What SWCraft knows of one Sphinx-Needs release's ``needs.json``."""

    release: str
    identity_keys: IdentityKeys
    body_key: str
    written_keys: WrittenKeys
    bookkeeping: tuple[BookkeepingGroup, ...]
    backlink_suffix: str
    link_grammar: LinkGrammar
    link_field_label: LinkFieldLabel
    envelope: Envelope
    dynamic_function_marker: str

    @property
    def bookkeeping_keys(self) -> tuple[str, ...]:
        """Return every bookkeeping key, group by group in the table's order."""
        return tuple(key for group in self.bookkeeping for key in group.keys)

    @property
    def author_keys(self) -> tuple[str, ...]:
        """Return the options an author writes, in the table's order."""
        return self._written_by("author").keys

    @property
    def build_keys(self) -> tuple[str, ...]:
        """Return the keys the build writes itself, in the table's order."""
        return self._written_by("build").keys

    @property
    def not_kept_keys(self) -> tuple[str, ...]:
        """Return the keys the import does not keep: the build's, then each other group's ``not_kept``."""
        return (*self.build_keys, *(key for group in self.bookkeeping for key in group.not_kept))

    @property
    def offered_as_document(self) -> tuple[str, ...]:
        """Return the build's keys a survey offers as a document field."""
        return self._written_by("build").offered_as_document

    @property
    def type_name_key(self) -> str:
        """Return the build's key that names a need's type for display; a survey lists its values per type."""
        key = self._written_by("build").names_the_type
        if key is None:
            raise ValueError("the build's group names no key that names the type")
        return key

    def _written_by(self, writer: Literal["author", "build"]) -> BookkeepingGroup:
        return next(group for group in self.bookkeeping if group.written_by == writer)

    @model_validator(mode="after")
    def _the_groups_hold_sense(self) -> SphinxNeedsFormat:
        keys = self.bookkeeping_keys
        if len(set(keys)) != len(keys):
            twice = sorted({key for key in keys if keys.count(key) > 1})
            raise ValueError(f"a bookkeeping key is listed twice, so it sits in two groups: {', '.join(twice)}")
        for writer in ("author", "build"):
            count = sum(group.written_by == writer for group in self.bookkeeping)
            if count != 1:
                raise ValueError(f"{count} groups are written by the {writer}; the table declares exactly one")
        read_itself = (self.identity_keys.id, self.identity_keys.type, self.written_keys.title)
        split = {*self.author_keys, *self.build_keys}
        for key in read_itself:
            if key in split:
                raise ValueError(f"'{key}' is read by the reader itself, so neither the author nor the build writes it")
        if self.body_key in keys:
            raise ValueError(f"the body key '{self.body_key}' is no bookkeeping key: an unmapped body is not skipped")
        named = (self.identity_keys.id, self.identity_keys.type, self.written_keys.title, self.written_keys.tags)
        for key in named:
            if key not in keys:
                raise ValueError(f"'{key}' is not one of the bookkeeping keys")
        return self


#: The declared table of Sphinx-Needs 9.2.0, read from the package data.
SPHINX_NEEDS: SphinxNeedsFormat = SphinxNeedsFormat.model_validate_json(
    (files("swcraft_tools") / FORMAT_RESOURCE).read_text(encoding="utf-8")
)
