"""Fixture scaffolding for the editing-protocol acceptance vectors.

``packages/tools/tests/test_editing_vectors.py`` executes the shipped vectors against the editing engine. A vector
states its baseline in ``context`` and the request/response pair in ``input``/``expected``, but ships no model. This
module builds that model, checks that it satisfies what the vector claims, and defines how to compare the values an
implementation may produce differently (the baseline token and the change-set id).

* **One base model plus a per-vector seed.** The base is ``examples/basic``; :data:`SEEDS` is the one table of
  overlays, keyed by the vector's ``name``, because the vectors state mutually incompatible starting states. The
  table is ``editing_vector_seeds``; the documents it shares are ``editing_vector_seed_documents``.
* **The contract JSON is never modified.** Every seed edit satisfies the vector's ``context`` or makes an accepted
  change set's outcome valid under :func:`swcraft_tools.validator.check_cross_layer_consistency`; each
  :class:`SeedEdit` records its rule.
* **The baseline need not be valid**: :attr:`Seed.baseline_valid` records the two seeds that are not, and a harness
  test holds every other seed to a valid baseline.

The address resolver is its own YAML-level walk rather than a call into ``editing/``, so the precondition check is
not vacuous when the engine's resolution is wrong.
"""

from __future__ import annotations

import hashlib
import re
import shutil
from collections import Counter
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

import yaml
from editing_vector_seeds import SEEDS
from jsonschema import Draft202012Validator
from referencing import Registry as SchemaRegistry
from referencing import Resource as SchemaResource
from repo_paths import REPO_ROOT
from test_editing_protocol_contracts import (
    ALL_VECTOR_FILES,
    PROTOCOL_PATH,
    _addresses_a_multiset_member,
    _hashable,
    _load,
)

# ---------------------------------------------------------------------------
# The base model and the layer vocabulary the harness needs to walk it.
# ---------------------------------------------------------------------------

#: The base every fixture starts from: the ``examples/basic`` model, copied.
BASE_MODEL_ROOT = REPO_ROOT / "examples" / "basic" / "model"

#: :func:`model_state_key` of that base, **pinned**. ``examples/basic`` is a
#: demo project an unrelated change may legitimately edit, and several vectors
#: state its exact contents. The digest turns "the acceptance suite quietly
#: started asserting something else" into one failing test. It moves with any
#: file of the base's model tree; re-pinning it is deliberate work: re-read and
#: re-record from the live engine the vectors whose ``context`` or ``expected``
#: depends on the base before changing this value.
BASE_MODEL_DIGEST = "444c5c68b8746ccfdb8238cd202cb3c299fdf375483cc5137efdd59dea197b75"

#: The base manifest, copied beside it. A vector that states a different project
#: name in its expected passport overrides only that key (`Seed.project_name`).
BASE_MANIFEST = REPO_ROOT / "examples" / "basic" / "swcraft.yaml"


#: Layer -> its storage directory under ``model/``, and layer -> its identity
#: field. Harness-local on purpose: the registry's own copy is what a parity gate
#: compares against the production tables, and a fixture builder that read the
#: registry could not tell a broken registry from a broken fixture.
LAYER_DIRECTORIES: dict[str, str] = {
    "swc": "swc",
    "interfaces": "interfaces",
    "connectors": "connectors",
    # The data description layers are stored one directory below `data_types/`,
    # which holds no element file of its own; the walk globs a flat layer's own
    # directory only, so no layer reads another's files.
    "application_types": "data_types/application",
    "implementation_types": "data_types/implementation",
    "base_types": "data_types/base",
    "requirements": "requirements",
    "compositions": "compositions",
    "tasks": "tasks",
    "sequences": "sequences",
    "hardware": "hardware",
    "mapping_sets": "data_types/mapping_sets",
    "units": "data_types/units",
    "compu_methods": "data_types/compu_methods",
    "data_constraints": "data_types/constraints",
}

#: ``requirements`` is identified by ``id``; every other layer by ``name``.
LAYER_IDENTITY_FIELDS: dict[str, str] = dict.fromkeys(LAYER_DIRECTORIES, "name") | {"requirements": "id"}

#: Collection field -> the identity field of its members, for the ``field``
#: member-identity strategy alone, and listing only the collections whose
#: answer is not ``name``. Harness-local for ``LAYER_IDENTITY_FIELDS``' reason.
#: ``maps``' members carry no ``name``: a pair is identified by the application
#: type it maps. What it does not reach: two collections of one name in two
#: layers whose members are identified differently; the table is keyed by the
#: field name alone, which the shipped contract makes unambiguous and nothing
#: here checks.
MEMBER_IDENTITY_FIELDS: dict[str, str] = {"maps": "application"}

#: The one layer stored one directory deeper than its layer root, on the
#: ``group`` placement field.
NESTED_LAYERS = frozenset({"swc"})

#: ``$defs/revisionToken``'s pattern, and the change-set id form. Both are *structural*
#: comparisons: no implementation can reproduce a vector's stand-in token, so the
#: harness checks the shape and the relations instead of the bytes.
REVISION_TOKEN_PATTERN = re.compile(r"^rev[0-9]+:[A-Za-z0-9_-]{8,512}$")
AUDIT_REF_PATTERN = re.compile(r"^cs-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{6}$")


# ---------------------------------------------------------------------------
# Vector loading.
# ---------------------------------------------------------------------------


def load_vectors() -> dict[str, dict[str, Any]]:
    """Every shipped vector, keyed by its stable ``name``.

    ``name`` and not the file name: the name is a vector's stable handle, and
    ``test_editing_protocol_contracts`` pins that names are unique across both
    directories.
    """
    return {_load(path)["name"]: _load(path) for path in ALL_VECTOR_FILES}


VECTORS: dict[str, dict[str, Any]] = load_vectors()


def with_the_summary_defaults_restored(layers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """*layers* of a ``summary`` answer with ``false`` written back where it omits one.

    The ``summary`` omits a layer's ``optional`` and a field's ``required`` and
    ``immutable`` where they are ``false`` (absent means ``false``). The three
    positions are WRITTEN OUT BY HAND and never read from
    ``discovery.SUMMARY_OMITTED_DEFAULTS``: the oracles that call this restore
    what the table dropped, so a helper built from the table would pass a
    widened table by construction. Widening it has to fail there first.
    """
    restored = deepcopy(layers)
    for layer in restored:
        layer.setdefault("optional", False)
        for element_kind in layer["element_kinds"]:
            for field in element_kind["fields"]:
                field.setdefault("required", False)
                field.setdefault("immutable", False)
    return restored


# ---------------------------------------------------------------------------
# Fixture construction.
# ---------------------------------------------------------------------------


def _write_yaml(path: Path, document: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(dict(document), default_flow_style=False, sort_keys=False), encoding="utf-8", newline="\n"
    )


def build_fixture(destination: Path, vector_name: str) -> Path:
    """Materialize *vector_name*'s baseline project at *destination*.

    Args:
        destination: a directory that does not exist yet; it becomes the project
            root (the manifest sits directly inside it, the model under
            ``model/``).
        vector_name: the vector's stable ``name``.

    Returns:
        The project root.

    Raises:
        KeyError: if the vector has no seed entry. Every vector needs one, so a
            newly shipped vector cannot silently run against the bare base.
    """
    seed = SEEDS[vector_name]
    destination.mkdir(parents=True)
    model_root = destination / "model"
    shutil.copytree(BASE_MODEL_ROOT, model_root)

    manifest = yaml.safe_load(BASE_MANIFEST.read_text(encoding="utf-8"))
    manifest["name"] = seed.project_name
    _write_yaml(destination / "swcraft.yaml", manifest)

    for layer in seed.absent_layers:
        shutil.rmtree(model_root / LAYER_DIRECTORIES[layer])

    for edit in seed.edits:
        target = model_root / edit.path
        if edit.document is None:
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
        else:
            _write_yaml(target, edit.document)

    return destination


def make_stale(project: Path) -> None:
    """Move the model after its token has been read (``context.baseline_state: "stale"``).

    The edit is valid and unrelated to the vector's own operations, so the change
    set fails for staleness rather than incidentally for something else.
    """
    path = project / "model" / "swc" / "example" / "ExampleConsumerSWC.yaml"
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    document["description"] = f"{document['description']} (moved after the baseline token was read)"
    _write_yaml(path, document)


def model_state_key(model_root: Path) -> str:
    """A digest of the whole model tree — two fixtures agree iff this agrees.

    The relational half of the token contract is stated over *model states*, so
    the harness needs its own notion of one that does not come from the engine.
    """
    digest = hashlib.sha256()
    for path in sorted((p for p in model_root.rglob("*") if p.is_file()), key=lambda path: path.as_posix()):
        digest.update(path.relative_to(model_root).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# Address resolution against a built fixture.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Resolution:
    """The outcome of resolving one address against a fixture.

    ``occurrences`` is a count, not a boolean: a ``whole_value`` list member can
    be held more than once.
    """

    found: bool
    value: Any = None
    occurrences: int = 0
    missing_step: str = ""


def _member_matches(item: Any, identity: Any, identity_field: str = "name") -> bool:
    """Whether *item* is the collection member *identity* names.

    Three strategies, exactly the three ``collectionDescriptor.member_identity``
    publishes: a string identity against a member carrying *identity_field* is
    the ``field`` strategy; anything else is compared by canonical value
    equality, which covers both ``composite`` keys (``{swc, runnable}``) and
    ``whole_value`` members (a ``links`` string, an ``events`` object).
    *identity_field* is ``name`` for every collection but those
    :data:`MEMBER_IDENTITY_FIELDS` lists.
    """
    if isinstance(identity, str) and isinstance(item, Mapping) and identity_field in item:
        return item[identity_field] == identity
    return _hashable(item) == _hashable(identity)


def _element_documents(model_root: Path, layer: str) -> list[tuple[Path, dict[str, Any]]]:
    directory = model_root / LAYER_DIRECTORIES[layer]
    if not directory.is_dir():
        return []
    paths = sorted(directory.rglob("*.yaml") if layer in NESTED_LAYERS else directory.glob("*.yaml"))
    return [(path, yaml.safe_load(path.read_text(encoding="utf-8"))) for path in paths]


def _composed_target(model_root: Path, address: Mapping[str, Any]) -> Path:
    """The file the layer's composition rule puts one element address at.

    A glob for the one nested layer: whether the place is taken has the same
    answer whichever ``swc/{group}/`` holds it. A path that exists nowhere is
    returned un-nested, so the caller's ``.exists()`` is false.
    """
    directory = model_root / LAYER_DIRECTORIES[address["layer"]]
    filename = f"{address['element']}.yaml"
    if address["layer"] in NESTED_LAYERS:
        matches = sorted(directory.glob(f"*/{filename}"), key=lambda path: path.as_posix())
        if matches:
            return matches[0]
    return directory / filename


def resolve(model_root: Path, address: Mapping[str, Any]) -> Resolution:
    """Resolve *address* against the YAML tree under *model_root*, independently of ``editing/``."""
    layer = address["layer"]
    if layer not in LAYER_DIRECTORIES:
        return Resolution(found=False, missing_step=f"layer {layer!r}")
    if not (model_root / LAYER_DIRECTORIES[layer]).is_dir():
        return Resolution(found=False, missing_step=f"layer {layer!r} is absent")

    element = address.get("element")
    if element is None:
        return Resolution(found=True, value=[document for _path, document in _element_documents(model_root, layer)])

    identity_field = LAYER_IDENTITY_FIELDS[layer]
    matches = [
        document for _path, document in _element_documents(model_root, layer) if document.get(identity_field) == element
    ]
    if not matches:
        return Resolution(found=False, missing_step=f"element {element!r}")

    value: Any = matches[0]
    occurrences = 1
    owning_field = ""
    for step in address.get("path", []):
        if "field" in step or "key" in step:
            key = step.get("field", step.get("key"))
            if not isinstance(value, Mapping) or key not in value:
                return Resolution(found=False, missing_step=str(step))
            value = value[key]
            owning_field = key if "field" in step else ""
            occurrences = 1
            continue
        identity = step["member"]
        if not isinstance(value, list):
            return Resolution(found=False, missing_step=str(step))
        identity_field = MEMBER_IDENTITY_FIELDS.get(owning_field, "name")
        found = [item for item in value if _member_matches(item, identity, identity_field)]
        if not found:
            return Resolution(found=False, missing_step=str(step))
        value, occurrences = found[0], len(found)
    return Resolution(found=True, value=value, occurrences=occurrences)


# ---------------------------------------------------------------------------
# Preconditions: `context` is checked, never generated from.
# ---------------------------------------------------------------------------


def _is_well_formed_request(vector: Mapping[str, Any]) -> bool:
    """Whether the vector's ``input`` is a request the address model can parse.

    The ``protocol-schema`` negatives deliberately carry inputs it cannot, so the
    create-address check would fail on the malformedness they exist to state.
    """
    if vector["kind"] == "example":
        return True
    return vector["expected"].get("violation_layer") == "semantic"


def check_preconditions(project: Path, vector: Mapping[str, Any]) -> None:
    """Assert the built fixture really is the baseline the vector states.

    Four properties, all failures of the fixture rather than of the engine:

    * every layer in ``context.layers_present`` exists and no other does (when
      the vector states the key);
    * every address in ``context.existing_elements`` resolves;
    * every address in ``context.occupied_targets`` resolves to no element while
      a file holds its plain composed file name (such a ``create`` is accepted:
      the new file takes a collision suffix);
    * every ``create`` address is tri-state: absent is the accepted case, present
      must be an ``identity-conflict`` vector, and present in a ``whole_value``
      list is legal either way.

    Raises:
        AssertionError: naming the vector and the property that does not hold.
    """
    name = vector["name"]
    model_root = project / "model"
    context = vector["context"]

    if "layers_present" in context:
        present = set(context["layers_present"])
        for layer, directory in LAYER_DIRECTORIES.items():
            exists = (model_root / directory).is_dir()
            if layer in present:
                assert exists, f"{name}: `layers_present` states {layer!r}, but the fixture has no such layer"
            else:
                assert not exists, f"{name}: `layers_present` omits {layer!r}, but the fixture has it"

    for element in context.get("existing_elements", []):
        assert resolve(model_root, element).found, (
            f"{name}: `context.existing_elements` states {element}, which the seeded fixture does not hold"
        )

    for element in context.get("occupied_targets", []):
        assert not resolve(model_root, element).found, (
            f"{name}: `context.occupied_targets` states {element}, but an element of that layer DECLARES that "
            "identity — which makes it an `existing_elements` entry and a different precondition"
        )
        assert _composed_target(model_root, element).exists(), (
            f"{name}: `context.occupied_targets` states {element}, but nothing occupies the place the layer's "
            "composition rule puts it"
        )

    if not _is_well_formed_request(vector) or vector["input"].get("operation") != "change_set":
        return

    expected = vector["expected"]
    reported = {expected.get("expected_error")} | {entry["expected_error"] for entry in expected.get("additional", [])}
    occupied = {_hashable(dict(element)) for element in context.get("occupied_targets", [])}
    for operation in vector["input"]["operations"]:
        if operation["operation"] != "create":
            continue
        address = operation["address"]
        if _addresses_a_multiset_member(address):
            # A `whole_value` list is a multiset: creating a value it already
            # holds adds a second occurrence rather than colliding, so the
            # address may legally be in either state.
            continue
        if resolve(model_root, address).found:
            assert "identity-conflict" in reported, (
                f"{name}: the fixture already holds the `create` target {address}, so this exchange can only be "
                f"an identity-conflict — but the vector expects {sorted(code for code in reported if code)}"
            )
        elif _hashable(dict(address)) in occupied:
            assert "identity-conflict" not in reported, (
                f"{name}: the `create` target {address} is in `context.occupied_targets` — its plain file name is "
                "held by another element's file while its identity is free — and the store gives "
                "the new element's file a collision suffix, so this exchange cannot be an identity-conflict"
            )


# ---------------------------------------------------------------------------
# The seam between the harness and the engine.
# ---------------------------------------------------------------------------


def dispatch(
    request: Any,
    *,
    project: Path,
    approved_scope: list[dict[str, Any]] | None,
    review: Any = None,
    discover_default: str | None = None,
    limit: Any = None,
) -> dict[str, Any]:
    """Send *request* to the editing engine and return its response.

    The one seam between this harness and ``editing/``. The import is inside the
    function so that an engine that fails to import is caught by the per-vector
    ``xfail`` rather than failing collection for the whole runner.

    Args:
        request: the protocol request, exactly as it goes on the wire.
        project: the project root (the directory holding ``swcraft.yaml``).
        approved_scope: ``None`` for an unscoped run, a possibly-empty list of
            ``{operation, address}`` entries for a scoped one. Empty means
            *nothing is approved*, which is not the same as unscoped.
        review: the host's review boundary, or ``None`` for an exchange in which
            no host answered (:func:`host_review`).
        discover_default: ``handle_request``'s channel keyword — the form a
            project-wide ``discover`` naming none is served in; ``None`` keeps
            the protocol's ``summary`` (:func:`discover_default_for`).
        limit: how large a change set the host takes without a plan, or ``None`` for a
            host that keeps no plans (:func:`host_limit`).
    """
    from swcraft_tools.editing.change_plans import PlanBook
    from swcraft_tools.editing.engine import HostChannel, handle_request

    plans = None if limit is None else PlanBook(limit)

    return handle_request(
        request,
        project=project,
        host=HostChannel(approved_scope=approved_scope, review=review, plans=plans),
        discover_default=discover_default,  # type: ignore[arg-type]
    )


def as_sent(response: dict[str, Any]) -> dict[str, Any]:
    """*response* as the MCP server sends it: a whole element's removal with its ``before`` summarised.

    The projection ``swcraft_mcp.server._run_engine`` applies
    (``editing.delta.summarize_response``), and the form the example vectors
    record; the identity for a response without a whole-element ``remove``.
    Imported lazily for :func:`dispatch`'s reason.
    """
    from swcraft_tools.editing.delta import summarize_response

    return summarize_response(response)


#: The vectors recorded on the MCP server's channel
#: (``swcraft_mcp.server.HOST_DISCOVER_DEFAULT``) rather than the protocol's
#: default one: a vector's context has no key that could state a channel.
HOST_CHANNEL_VECTORS: Mapping[str, str] = MappingProxyType({"discover-project-baseline": "baseline"})


def discover_default_for(vector_name: str) -> str | None:
    """The ``discover_default`` keyword *vector_name* was recorded under."""
    return HOST_CHANNEL_VECTORS.get(vector_name)


def host_limit(vector: Mapping[str, Any]) -> Any:
    """The limit of the host *vector* is stated behind, or ``None`` where it names no host."""
    from swcraft_tools.editing.plan_review import ReviewLimit

    host = vector["context"].get("host")
    return None if host is None else ReviewLimit(**host["limit"])


def host_review(vector: Mapping[str, Any]) -> Any:
    """The host act a vector's ``expected.response.status`` states, as a callback.

    Commit and abandon are host-side acts with no request of their own, so the
    harness plays the host: ``staged`` offers no review boundary, ``committed``
    approves, ``abandoned`` declines. The decision is bound to the proposal's own
    change-set id and baseline, so it answers this change set only.
    """
    expected = vector.get("expected", {}).get("response")
    if not isinstance(expected, Mapping) or expected.get("response") != "change_set":
        return None
    status = expected.get("status")
    if status == "staged":
        return None

    def review(proposal: Any) -> Any:
        from swcraft_tools.editing.authorization import ApprovalDecision

        return ApprovalDecision(
            change_set_id=proposal.change_set_id,
            baseline=proposal.baseline,
            approved=status == "committed",
            # The safety guard is the host's second question: a committed vector
            # that weakens (removing a memory pool) says the human said yes to
            # both. The engine still refuses a weakening whenever this is False,
            # which `test_editing_engine.py`'s safety-guard class pins.
            safety_approved=status == "committed",
        )

    return review


def current_baseline_token(project: Path) -> str:
    """The fixture's real baseline token, taken through ``discover`` (the token is opaque)."""
    response = dispatch({"operation": "discover"}, project=project, approved_scope=None)
    return response["baseline"]


def baseline_token(project: Path, vector_name: str) -> str | None:
    """*vector_name*'s baseline token, or ``None`` where its seed has none.

    A seed on a retired layout (:attr:`Seed.retired_layout`) gets ``None``; its
    ``discover`` refusal is asserted, so a retired-layout model that became
    readable fails instead of quietly answering ``None``.
    """
    if not SEEDS[vector_name].retired_layout:
        return current_baseline_token(project)
    response = dispatch({"operation": "discover"}, project=project, approved_scope=None)
    assert response.get("error") == "consistency-violation", response
    assert "addresses" not in response, response
    return None


def approved_scope(vector: Mapping[str, Any]) -> list[dict[str, Any]] | None:
    """The vector's approved scope: ``None`` when unscoped, a list when scoped.

    An empty list means nothing is approved, which is not the same as unscoped.
    """
    authorization = vector["context"].get("authorization")
    if authorization is None:
        return None
    return deepcopy(authorization["approved_scope"])


def prepare_request(vector: Mapping[str, Any], token: str) -> Any:
    """The vector's ``input`` with its stand-in baseline replaced by *token*.

    A vector's ``input.baseline`` is a stand-in no real fixture produces;
    verbatim, it would fail almost every change set as ``stale-baseline``.
    """
    request = deepcopy(vector["input"])
    if isinstance(request, dict) and "baseline" in request:
        request["baseline"] = token
    return request


# ---------------------------------------------------------------------------
# The comparison contract.
# ---------------------------------------------------------------------------


def assert_response_matches(actual: Mapping[str, Any], expected: Mapping[str, Any], *, request: Any) -> None:
    """Compare an example's actual response against its expected one.

    Three fields are not compared by value, because no implementation can
    reproduce a vector's stand-in:

    * ``baseline`` — against ``$defs/revisionToken``'s pattern, and relationally:
      ``staged``/``abandoned`` return the request's token, ``committed`` another;
    * ``audit_ref`` — present exactly where the vector says, of the
      ``cs-<UTC>-<6 hex>`` form;
    * ``delta`` — by :func:`assert_delta_matches`.

    Every other field is compared by value.

    Raises:
        AssertionError: on the first field that disagrees.
    """
    actual_rest = dict(actual)
    expected_rest = dict(expected)

    actual_baseline = actual_rest.pop("baseline", None)
    expected_baseline = expected_rest.pop("baseline", None)
    assert (actual_baseline is None) == (expected_baseline is None), (
        f"the response carries baseline={actual_baseline!r} where the vector expects {expected_baseline!r}"
    )
    if actual_baseline is not None:
        assert REVISION_TOKEN_PATTERN.fullmatch(actual_baseline), (
            f"{actual_baseline!r} is not a revisionToken ({REVISION_TOKEN_PATTERN.pattern})"
        )

    actual_audit = actual_rest.pop("audit_ref", None)
    expected_audit = expected_rest.pop("audit_ref", None)
    assert (actual_audit is None) == (expected_audit is None), (
        "audit_ref is a security decision, not a convenience: it is omitted on `staged` and present on "
        f"`committed`. Got {actual_audit!r} where the vector expects {expected_audit!r}"
    )
    if actual_audit is not None:
        assert AUDIT_REF_PATTERN.fullmatch(actual_audit), (
            f"{actual_audit!r} is not a change-set id ({AUDIT_REF_PATTERN.pattern})"
        )

    actual_delta = actual_rest.pop("delta", None)
    expected_delta = expected_rest.pop("delta", None)
    assert (actual_delta is None) == (expected_delta is None), (
        f"the response carries delta={actual_delta!r} where the vector expects {expected_delta!r}"
    )
    if expected_delta is not None:
        assert_delta_matches(actual_delta, expected_delta, request=request)

    if expected.get("response") == "change_set":
        carried = request.get("baseline") if isinstance(request, Mapping) else None
        if expected["status"] == "committed":
            assert actual_baseline != carried, (
                "a committed response returns the token the commit produced, not the one the request carried"
            )
        else:
            assert actual_baseline == carried, (
                f"a {expected['status']} response leaves the model byte-identical, so it returns the request's "
                "own token"
            )

    assert actual_rest == expected_rest


def assert_delta_matches(
    actual: Sequence[Mapping[str, Any]],
    expected: Sequence[Mapping[str, Any]],
    *,
    request: Any = None,
) -> None:
    """Compare a ``staged``/``committed`` response's delta against the vector's.

    ``{operation, address}`` is the contract and is compared exactly. The other keys are compared only as the contract
    allows:

    * **``before`` / ``after`` are compared where the vector states them**; a key it omits is not asserted absent. The
      contract's rules hold for every entry (:func:`_assert_the_delta_is_well_formed`): ``create`` carries ``after`` and
      no ``before``, ``remove`` the reverse, ``update`` both; and at the address of a requested ``create`` or
      ``update``, ``after`` agrees with the payload (containment for an object, equality for a scalar).
    * **``summary`` is asserted to exist and never matched**: it is prose with no derivation rule.
    * **The delta is compared as an unordered multiset**: ``delta`` has no ordering statement, and one operation may
      produce two entries or none. A missing, extra or repeated entry still fails.

    Raises:
        AssertionError: naming the entry that has no counterpart.
    """
    _assert_the_delta_is_well_formed(actual, request)
    remaining = list(actual)
    # Most-constrained first, so an entry stating `before`/`after` is not left
    # holding the one candidate a laxer expectation already consumed.
    for want in sorted(expected, key=lambda entry: -len(entry)):
        for index, got in enumerate(remaining):
            if _delta_entry_matches(got, want):
                del remaining[index]
                break
        else:
            raise AssertionError(f"no delta entry matches {want!r}; unmatched entries: {remaining!r}")
    assert not remaining, f"the delta carries {len(remaining)} entries the vector does not state: {remaining!r}"


#: Which of ``before``/``after`` each delta operation carries: the one statement
#: about a delta's values that holds for every entry, whatever a vector spells out.
DELTA_VALUE_KEYS: dict[str, tuple[str, ...]] = {
    "create": ("after",),
    "remove": ("before",),
    "update": ("before", "after"),
}


def _assert_the_delta_is_well_formed(actual: Sequence[Mapping[str, Any]], request: Any) -> None:
    """The two value rules every delta entry obeys — see :func:`assert_delta_matches`.

    Raises:
        AssertionError: naming the entry and the rule it breaks.
    """
    for entry in actual:
        operation = entry.get("operation")
        assert operation in DELTA_VALUE_KEYS, f"a delta entry carries operation {operation!r}: {entry!r}"
        for key in ("before", "after"):
            if key in DELTA_VALUE_KEYS[operation]:
                assert key in entry, f"a {operation} delta entry carries no {key!r}: {entry!r}"
            else:
                assert key not in entry, f"a {operation} delta entry carries a {key!r}: {entry!r}"

    if not isinstance(request, Mapping) or request.get("operation") != "change_set":
        return
    for operation in request.get("operations", []):
        if operation.get("operation") not in ("create", "update"):
            continue
        wanted = _hashable(dict(operation["address"]))
        for entry in actual:
            if entry.get("operation") != operation["operation"]:
                continue
            if _hashable(dict(entry.get("address", {}))) != wanted:
                continue
            _assert_after_carries_the_requested_payload(entry, operation["value"])


def _payload_disagreement(after: Any, requested: Any, where: str) -> str | None:
    """Where *after* disagrees with the payload *requested*, or ``None``.

    Recursive containment, not equality: a materialized element carries every
    schema default its ``create`` did not spell out, at every nesting level.
    ``group`` is skipped at the top level: it is a placement field that no
    persisted element holds.
    """
    if isinstance(requested, Mapping):
        if not isinstance(after, Mapping):
            return f"{where} is {after!r} where the request sent an object"
        for key, wanted in requested.items():
            if key == "group" and not where.endswith("]"):
                continue
            if key not in after:
                return f"{where} drops the requested {key!r}"
            if (found := _payload_disagreement(after[key], wanted, f"{where}.{key}")) is not None:
                return found
        return None
    if isinstance(requested, list):
        if not isinstance(after, list) or len(after) != len(requested):
            return f"{where} is {after!r} where the request sent {len(requested)} item(s)"
        for index, wanted in enumerate(requested):
            if (found := _payload_disagreement(after[index], wanted, f"{where}[{index}]")) is not None:
                return found
        return None
    if _hashable(after) != _hashable(requested):
        return f"{where} is {after!r} where the request sent {requested!r}"
    return None


def _assert_after_carries_the_requested_payload(entry: Mapping[str, Any], value: Any) -> None:
    """``after`` at a requested address agrees with the payload the request sent."""
    disagreement = _payload_disagreement(entry.get("after"), value, "the delta's `after`")
    assert disagreement is None, f"{disagreement} (at {entry.get('address')!r})"


def _delta_entry_matches(actual: Mapping[str, Any], expected: Mapping[str, Any]) -> bool:
    """One delta entry against one expectation — see :func:`assert_delta_matches`."""
    if actual.get("operation") != expected["operation"]:
        return False
    if _hashable(dict(actual.get("address", {}))) != _hashable(dict(expected["address"])):
        return False
    for key in ("before", "after"):
        if key in expected and (key not in actual or _hashable(actual[key]) != _hashable(expected[key])):
            return False
    if "summary" in expected and not (isinstance(actual.get("summary"), str) and actual["summary"]):
        return False
    return True


def _protocol_def_validator(definition: str) -> Draft202012Validator:
    """A validator for ``protocol.schema.json#/$defs/<definition>``.

    Not reused from ``test_editing_protocol_contracts``, whose registry is a
    pytest fixture.
    """
    schema = _load(PROTOCOL_PATH)
    registry = SchemaRegistry().with_resources([(schema["$id"], SchemaResource.from_contents(schema))])
    return Draft202012Validator({"$ref": f"{schema['$id']}#/$defs/{definition}"}, registry=registry)


def _error_result_validator() -> Draft202012Validator:
    """A validator for ``protocol.schema.json#/$defs/errorResult``."""
    return _protocol_def_validator("errorResult")


def response_validator() -> Draft202012Validator:
    """A validator for ``protocol.schema.json#/$defs/response``, every success response's union."""
    return _protocol_def_validator("response")


_ERROR_RESULT_VALIDATOR = _error_result_validator()


def assert_error_matches(actual: Mapping[str, Any], expected: Mapping[str, Any]) -> None:
    """Compare a negative's actual rejection against its expected one.

    Codes are contract and messages are not, so the message is asserted to exist
    and never matched. ``additional`` is compared in order, on code, class and
    addresses, and is asserted absent when the vector states none. ``hints`` and
    ``measured`` get the same absence assertion: ``$defs/errorDetail`` admits both
    on any code, so the schema check cannot tell an ``over-budget``-only key from
    one that has spread.

    **It does not compare the chain itself**: ``vector.schema.json`` has no key
    for an expected ``hints`` array; ``test_editing_vectors.py``'s
    ``TestTheOverBudgetChainTheVectorDescribes`` is that chain's oracle.

    ``addresses`` within one violation is compared as an unordered multiset,
    deliberately: ``additional``'s order is stated by ``errorResult``'s
    description (pass order, then operation order), while ``addresses`` is a plain
    array naming a set of equally responsible places. The multiset still bites
    on a missing, an extra or a different address.
    """
    assert actual.get("response") == "error", f"expected a rejection, got {actual.get('response')!r}"
    assert actual.get("error") == expected["expected_error"]
    assert actual.get("failure_class") == expected["failure_class"]
    assert isinstance(actual.get("message"), str) and actual["message"], (
        "a rejection carries a human-readable message; its text is deliberately not contract"
    )

    if "addresses" in expected:
        assert _address_keys(actual.get("addresses", [])) == _address_keys(expected["addresses"])
    else:
        # Some negatives state no addresses (an envelope refusal, a stale
        # baseline); without this a spurious address on one of them would pass.
        assert "addresses" not in actual, (
            f"the vector states no addresses for this rejection; the response names {actual.get('addresses')!r}"
        )

    if "additional" in expected:
        actual_additional = actual.get("additional", [])
        assert len(actual_additional) == len(expected["additional"]), (
            f"expected {len(expected['additional'])} secondary violations, got {len(actual_additional)}"
        )
        for got, want in zip(actual_additional, expected["additional"], strict=True):
            assert got["error"] == want["expected_error"]
            assert got["failure_class"] == want["failure_class"]
            if "addresses" in want:
                assert _address_keys(got.get("addresses", [])) == _address_keys(want["addresses"])
    else:
        assert "additional" not in actual, (
            "`additional` is omitted rather than empty when the primary is the only violation"
        )

    # `hints` and `measured` are `over-budget`'s alone, but `$defs/errorDetail`
    # admits both on any code, so the schema check below would not catch a chain
    # grown onto another code.
    if expected["expected_error"] != "over-budget":
        for key in ("hints", "measured"):
            assert key not in actual, (
                f"`{key}` is carried by `over-budget` alone; this rejection is "
                f"`{expected['expected_error']}` and names {actual.get(key)!r}"
            )
    else:
        # `measured` alone: an `over-budget` refusal at the chain's terminal step
        # carries no `hints` key (`Violation.to_json` omits an empty tuple).
        assert "measured" in actual, "an `over-budget` rejection states `measured`"

    # The checks above say nothing about an extra key; `$defs/errorResult` is
    # `additionalProperties: false`, so the schema holds the closed shape.
    _ERROR_RESULT_VALIDATOR.validate(dict(actual))


def _address_keys(addresses: Sequence[Mapping[str, Any]]) -> Counter[Any]:
    """Addresses as one comparable multiset — see :func:`assert_error_matches`.

    A :class:`~collections.Counter`: a ``set`` would equate a repeated address
    with a single one, and ``sorted`` cannot order the mixed-type tuples
    :func:`_hashable` produces.
    """
    return Counter(_hashable(dict(address)) for address in addresses)


#: The relational half of the token contract is stated across vectors, so it is
#: checked over a registry of ``vector name -> (model state key, token)`` that
#: one test assembles for the whole vector set (``test_editing_vectors.py``'s
#: token class), so the property does not depend on which cases ran (``-k``,
#: ``xdist``). Both directions below are pure functions over that registry.


def assert_tokens_distinct(registry: Mapping[str, tuple[str, str]]) -> None:
    """Two vectors describing two different model states must not share a token.

    Raises:
        AssertionError: naming the token and the states that collided.
    """
    states_by_token: dict[str, set[str]] = {}
    for _name, (state, token) in registry.items():
        states_by_token.setdefault(token, set()).add(state)
    offenders = {token: sorted(states) for token, states in states_by_token.items() if len(states) > 1}
    assert not offenders, (
        f"one baseline token is produced by {len(offenders)} distinct model states: {sorted(offenders)}"
    )


def assert_equal_states_share_a_token(registry: Mapping[str, tuple[str, str]]) -> None:
    """The converse: one model state always produces one token.

    Without it a random token satisfies the distinctness rule, and a ``staged``
    response's "the model has not moved" claim would be unverifiable.

    Raises:
        AssertionError: naming the state and the tokens it produced.
    """
    tokens_by_state: dict[str, set[str]] = {}
    for _name, (state, token) in registry.items():
        tokens_by_state.setdefault(state, set()).add(token)
    offenders = {state: sorted(tokens) for state, tokens in tokens_by_state.items() if len(tokens) > 1}
    assert not offenders, f"one model state produced several baseline tokens: {sorted(offenders)}"
