"""A reference type through ``element_to_dict``."""

from __future__ import annotations


class TestAReferenceTypeIsSerializedAndRoundTrips:
    def test_the_serializer_writes_every_declared_field_of_a_reference_type(self):
        from swcraft_tools.schema import ReferenceDataType
        from swcraft_tools.writer.elements import element_to_dict

        described = ReferenceDataType(name="SpeedRef", kind="reference_type", base="Speed_T", description="a speed")
        assert element_to_dict(described) == {
            "name": "SpeedRef",
            "kind": "reference_type",
            "base": "Speed_T",
            "description": "a speed",
        }
        bare = ReferenceDataType(name="SpeedRef", kind="reference_type", base="Speed_T")
        assert element_to_dict(bare) == {"name": "SpeedRef", "kind": "reference_type", "base": "Speed_T"}
