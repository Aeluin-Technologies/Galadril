"""Exercise the acceptance rules for inferred annotations."""

import unittest

from typing_inference import Origin, plan_annotations


class TypingInferenceTest(unittest.TestCase):
    """Keep observations and implementation-derived contracts distinct."""

    def test_normalizes_path_and_read_only_containers(self) -> None:
        source = """\
def read(path, names, aliases, limit: int):  # Retain this comment.
    return path.read_text(), names[0], aliases.get("key"), limit
"""
        inferred = """\
from pathlib import PosixPath

def read(path: PosixPath, names: list[str], aliases: dict[str, str], limit: bool) -> tuple:
    return path.read_text(), names[0], aliases.get("key"), limit
"""
        result = plan_annotations(
            source,
            inferred,
            {(1, name) for name in ("path", "names", "aliases")},
            origin="inferred",
        )
        self.assertIn("from pathlib import Path", result.source)
        self.assertIn("names: Sequence[str]", result.source)
        self.assertIn("aliases: Mapping[str, str]", result.source)
        self.assertIn("limit: int):  # Retain this comment.", result.source)
        self.assertEqual(len(result.proposals), 4)
        self.assertEqual(
            sum(proposal.status == "accepted" for proposal in result.proposals),
            3,
        )

    def test_leaves_observations_and_mutating_contracts_for_review(
        self,
    ) -> None:
        cases: tuple[tuple[Origin, str, str], ...] = (
            ("observed", "return values[0]", "observation_only"),
            ("inferred", "values.append('entry')", "contract_unproven"),
            ("inferred", "return str(values)", "contract_unproven"),
        )
        for origin, body, expected in cases:
            with self.subTest(origin=origin, body=body):
                source = f"def read(values):\n    {body}\n"
                inferred = f"def read(values: list[str]):\n    {body}\n"
                result = plan_annotations(
                    source, inferred, {(1, "values")}, origin=origin
                )
                self.assertEqual(result.source, source)
                self.assertEqual(result.proposals[0].status, expected)

    def test_rejects_dynamic_types_and_decorated_functions(self) -> None:
        before = """\
@register
def read(path):
    return path.read_text()

def take(value):
    return value.upper()
"""
        after = (
            ("from pathlib import Path\n\n" + before)
            .replace("read(path)", "read(path: Path)")
            .replace("take(value)", "take(value: Any)")
        )
        result = plan_annotations(
            before, after, {(2, "path"), (5, "value")}, origin="inferred"
        )
        self.assertEqual(result.source, before)
        self.assertEqual(
            {proposal.status for proposal in result.proposals},
            {"contract_unproven", "unsupported_type"},
        )

    def test_reports_positions_without_replacing_existing_types(self) -> None:
        before = """\
def outer():
    try:
        def format_id(value):
            return value.upper()
        return format_id('id')
    except ValueError:
        return 'fallback'
"""
        after = before.replace("format_id(value)", "format_id(value: str)")
        result = plan_annotations(
            before, after, {(3, "value")}, origin="inferred"
        )
        self.assertIn("format_id(value: str)", result.source)
        self.assertEqual(result.proposals[0].line, 3)

    def test_ignored_callback_parameters_accept_any_object_without_inference(
        self,
    ) -> None:
        source = """\
def outer():
    def deliver(config, consume, *args, **kwargs):
        consume('message')
    return deliver
"""
        positions = {
            (2, name) for name in ("config", "consume", "args", "kwargs")
        }
        result = plan_annotations(source, source, positions, origin="inferred")
        self.assertIn(
            "deliver(config: object, consume, *args: object, **kwargs: object)",
            result.source,
        )
        self.assertEqual(len(result.proposals), 3)
        self.assertEqual(
            {proposal.evidence for proposal in result.proposals},
            {"contractual"},
        )

    def test_normalizes_quoted_path_observations_without_applying_them(
        self,
    ) -> None:
        source = "def read(path):\n    return path.read_text()\n"
        observed = source.replace(
            "read(path)", 'read(path: "pathlib.PosixPath")'
        )
        result = plan_annotations(
            source, observed, {(1, "path")}, origin="observed"
        )
        self.assertEqual(result.source, source)
        self.assertEqual(result.proposals[0].normalized, "Path")
        self.assertEqual(result.proposals[0].evidence, "observed")


if __name__ == "__main__":
    unittest.main()
