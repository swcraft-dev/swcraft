"""The writer package's exported names for the task placement.

The hardware layer's rules on the write path, and the budgets and placements that name it, are asserted through the
editing engine in ``test_hardware_editing.py``.
"""

from __future__ import annotations


class TestSetTaskPartition:
    def test_the_old_name_is_gone(self):
        """The writer package exports no ``set_task_core`` alias."""
        import swcraft_tools.writer as writer_package

        assert not hasattr(writer_package, "set_task_core")
