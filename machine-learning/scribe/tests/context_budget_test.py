"""Exercise context planning without any provider, dossier or reference corpus."""

import unittest

from galadril_scribe.context_budget import (
    Forecast,
    project_evidence,
    unique_blocks,
)
from galadril_scribe.contracts import TokenWindow
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.messages import ModelRequest, ToolReturnPart


class PlanningTests(unittest.TestCase):
    def test_reserved_synthesis_measures_retained_evidence_without_open_tools(
        self,
    ) -> None:
        from galadril_scribe.context_budget import Components
        from pydantic_ai.models import (
            ModelRequestContext,
            ModelRequestParameters,
        )
        from pydantic_ai.models.test import TestModel
        from pydantic_ai.tools import ToolDefinition

        turn = ModelRequestContext(
            model=TestModel(),
            messages=[
                ModelRequest(
                    parts=[ToolReturnPart("document_search", "evidence" * 400)]
                )
            ],
            model_settings=None,
            model_request_parameters=ModelRequestParameters(
                function_tools=[
                    ToolDefinition(name="read", description="x" * 6000)
                ]
            ),
        )
        opened = Components.for_turn(turn, (), closing=False)
        closed = Components.for_turn(turn, (), closing=True)
        self.assertGreater(opened.tools, 1500)
        self.assertEqual(closed.tools, 0)
        self.assertEqual(closed.evidence, opened.evidence)
        self.assertGreater(closed.evidence, 1000)
        self.assertGreater(closed.instructions, opened.instructions)
        self.assertLess(closed.total, opened.total)
        self.assertEqual(Components.measure(turn, ()), opened)

    def test_tool_media_cannot_replace_the_request_or_introduce_a_source(
        self,
    ) -> None:
        from galadril_scribe.context_budget import observed_output
        from galadril_scribe.project_output import project_output
        from pydantic_ai.messages import BinaryContent, UserPromptPart

        contract = project_output('application/json\n{"source":"seen:D"}')
        assert contract is not None
        owner = ModelRequest(parts=[UserPromptPart(["@sources D01=direct"])])
        for extra in (
            UserPromptPart(
                [BinaryContent(data=b"fixture", media_type="image/png")]
            ),
            UserPromptPart("@sources D02=direct"),
        ):
            tool = ModelRequest(
                parts=[ToolReturnPart("open", "attachment"), extra]
            )
            answer = observed_output(contract, [owner, tool])
            assert answer is not None
            self.assertIn("D01", str(answer.json_schema))
            self.assertNotIn("D02", str(answer.json_schema))
            with self.assertRaises(ValueError):
                observed_output(contract, [tool])

    def test_owner_prompt_bounds_receipts_even_across_detached_media(
        self,
    ) -> None:
        from galadril_scribe.context_budget import observed_output
        from galadril_scribe.project_output import project_output
        from pydantic_ai.messages import BinaryContent, UserPromptPart

        contract = project_output('application/json\n{"source":"seen:D"}')
        owner = "@sources D01=direct"
        attachment = ModelRequest(
            parts=[
                UserPromptPart(
                    [BinaryContent(data=b"fixture", media_type="image/png")]
                )
            ]
        )
        answer = observed_output(
            contract,
            [ModelRequest(parts=[UserPromptPart([owner])]), attachment],
            owner=owner,
        )
        assert answer is not None
        self.assertIn("D01", str(answer.json_schema))
        with self.assertRaises(ValueError):
            observed_output(contract, [attachment], owner=owner)
        with self.assertRaises(ValueError):
            observed_output(
                contract,
                [ModelRequest(parts=[UserPromptPart(owner)])],
                owner="new question",
            )

    def test_repeated_expensive_tool_round_would_displace_synthesis(
        self,
    ) -> None:
        from galadril_scribe.context_budget import closing_due

        self.assertTrue(closing_due(0.39, 0.18))
        self.assertFalse(closing_due(0.39, 0.38))
        self.assertFalse(closing_due(0.2, 0.0))
        self.assertTrue(closing_due(0.5, 0.49))

    def test_only_current_retrieval_and_declared_direct_sources_shape_the_answer(
        self,
    ) -> None:
        from hashlib import sha256

        from galadril_scribe.context_budget import observed_output
        from galadril_scribe.project_output import project_output
        from pydantic_ai.messages import UserPromptPart

        marker = "trace" + "a" * 32
        digest = sha256(marker.encode()).hexdigest()[:24]
        contract = project_output(
            'application/json\n{"facts":[{"source":"seen:D"},1,10],"other":"code:D"}'
        )
        assert contract is not None
        result = ModelRequest(
            parts=[
                ToolReturnPart(
                    "document_search", {"hits": [{"text": marker}]}, "r"
                )
            ]
        )
        query = ModelRequest(
            parts=[
                UserPromptPart(
                    f"@sources D01=direct D02={digest} D03={'b' * 24}\n"
                )
            ]
        )
        multipart = ModelRequest(
            parts=[
                UserPromptPart(
                    [
                        f"@sources D01=direct D02={digest}\n",
                        "Attachment text\n@sources D03=direct",
                    ]
                )
            ]
        )
        for empty in ((), ("no declaration", "@sources D03=direct")):
            with self.assertRaises(ValueError):
                observed_output(
                    contract,
                    [
                        query,
                        result,
                        ModelRequest(parts=[UserPromptPart(empty)]),
                    ],
                )
        for messages, expected in [
            ([result, query], ["D01"]),
            ([query, result], ["D01", "D02"]),
            ([multipart, result], ["D01", "D02"]),
        ]:
            answer = observed_output(contract, messages)
            assert answer is not None
            self.assertIn(
                str({"type": "string", "enum": expected}),
                str(answer.json_schema),
            )
            self.assertIn("^[D][0-9]{2,3}$", str(answer.json_schema))
        with self.assertRaises(ValueError):
            observed_output(contract, [result])
        self.assertNotIn("enum", str(contract.json_schema))

    def test_structured_closing_reserves_recent_evidence_growth(self) -> None:
        def forecast(growth: int) -> Forecast:
            return Forecast.plan(
                limit=250000,
                spent=84000,
                incoming=66000,
                maximum=8192,
                calls=4,
                window=TokenWindow(context=400000, output=128000),
                recent_growth=growth,
            )

        stable = forecast(0)
        self.assertFalse(stable.final)
        self.assertEqual(stable, forecast(-100))
        for growth in range(0, 80001, 1000):
            plan = forecast(growth)
            self.assertLessEqual(plan.output + plan.reserved, 100000)
            if plan.final:
                self.assertEqual(plan.reserved, 0)
            else:
                self.assertGreaterEqual(plan.reserved, 66000 + 16384 + growth)
        self.assertTrue(forecast(40000).final)

    def test_one_review_turn_even_if_next_tool_result_is_small(self) -> None:
        window = TokenWindow(context=400000, output=128000)
        review = Forecast.plan(
            limit=250000,
            spent=70000,
            incoming=43000,
            maximum=8192,
            calls=5,
            window=window,
            elapsed_fraction=0.35,
        )
        self.assertTrue(review.review)
        for calls in range(1, 6):
            writing = Forecast.plan(
                limit=250000,
                spent=117000,
                incoming=43000,
                maximum=8192,
                calls=calls,
                window=window,
                elapsed_fraction=0.39,
                synthesis_due=review.review,
            )
            self.assertTrue(writing.final)
            self.assertFalse(writing.review)
            self.assertEqual(writing.reserved, 0)
        with self.assertRaises(UsageLimitExceeded):
            Forecast.plan(
                limit=250000,
                spent=117000,
                incoming=43000,
                maximum=8192,
                calls=0,
                window=window,
                synthesis_due=True,
            )

    def test_structured_clock_reserves_review_then_synthesis(self) -> None:
        def forecast(elapsed: float, calls: int = 9) -> Forecast:
            return Forecast.plan(
                limit=250000,
                spent=20000,
                incoming=12000,
                maximum=4096,
                calls=calls,
                window=TokenWindow(context=400000, output=128000),
                elapsed_fraction=elapsed,
            )

        self.assertFalse(forecast(0.24).review)
        self.assertTrue(forecast(0.25).review)
        self.assertTrue(forecast(0.49).review)
        for seconds in range(120, 241):
            closing = forecast(seconds / 240)
            self.assertTrue(closing.final)
            self.assertFalse(closing.review)
            self.assertEqual(closing.reserved, 0)
            self.assertLessEqual(closing.output + 32000, 250000)
        self.assertTrue(forecast(0.1, 1).final)
        with self.assertRaises(UsageLimitExceeded):
            forecast(0.99, 0)

    def test_instruction_receipts_only_match_delivered_blocks(self) -> None:
        import hashlib

        from galadril_scribe.context_budget import instruction_receipts

        self.assertEqual(
            instruction_receipts(
                ("public skill", "sealed", "public skill"),
                ("preface public skill",),
            ),
            {hashlib.sha256(b"public skill").hexdigest()},
        )

    def test_delivery_matches_only_receipts_inside_actual_search_hits(
        self,
    ) -> None:
        import hashlib

        from galadril_scribe.context_budget import delivery_receipts

        marker = "trace" + "e" * 32
        page = {"hits": [{"text": marker}], "query": "trace" + "a" * 32}
        message = ModelRequest(parts=[ToolReturnPart("document_search", page)])
        self.assertEqual(
            delivery_receipts([message, message]),
            {hashlib.sha256(marker.encode()).hexdigest()},
        )
        self.assertFalse(
            delivery_receipts(
                [ModelRequest(parts=[ToolReturnPart("other", page)])]
            )
        )

    def test_record_delivery_requires_a_whole_nonempty_result_row(self) -> None:
        import hashlib
        import json

        from galadril_scribe.context_budget import delivery_receipts

        stamp = "entry" + "e" * 32
        row = json.dumps({"receipt": stamp, "text": "contenu", "page": 3})
        digest = hashlib.sha256(stamp.encode()).hexdigest()

        def observed(text: str) -> set[str]:
            page = {"hits": [{"text": text}]}
            part = ToolReturnPart("document_search", page)
            return delivery_receipts([ModelRequest(parts=[part])])

        self.assertEqual(observed(row), {digest})
        self.assertEqual(observed("other\n" + row + "\r\n" + row), {digest})
        self.assertFalse(observed(row[:-1]))
        self.assertFalse(observed(row.replace("contenu", " ")))
        self.assertFalse(observed(json.dumps({"text": stamp})))
        self.assertFalse(observed(stamp))
        self.assertFalse(observed(row + "excess"))

    def test_reserve_writing_and_verification_before_a_provider_request(
        self,
    ) -> None:
        regular = Forecast.plan(
            limit=90000, spent=9000, incoming=12000, maximum=4096, calls=7
        )
        self.assertFalse(regular.final)
        last = Forecast.plan(
            limit=90000, spent=60000, incoming=13000, maximum=4096, calls=5
        )
        self.assertTrue(last.final)
        self.assertTrue(
            Forecast.plan(
                limit=90000, spent=0, incoming=500, maximum=4096, calls=1
            ).final
        )
        for left in (0, 10, 1024, 12000):
            with self.assertRaises(UsageLimitExceeded):
                Forecast.plan(
                    limit=90000,
                    spent=90000 - left,
                    incoming=12000,
                    maximum=4096,
                    calls=1,
                )

    def test_review_precedes_last_turn(self) -> None:
        review = Forecast.plan(
            limit=90000, spent=52000, incoming=13000, maximum=4096, calls=4
        )
        self.assertTrue(review.review)
        self.assertFalse(review.final)
        self.assertGreaterEqual(review.reserved, 13000 + 4096)
        for calls in range(1, 7):
            for remaining in range(15000, 90001, 1000):
                plan = Forecast.plan(
                    limit=90000,
                    spent=90000 - remaining,
                    incoming=13000,
                    maximum=4096,
                    calls=calls,
                )
                self.assertLessEqual(
                    13000 + plan.output + plan.reserved, remaining
                )
                self.assertGreater(plan.output, 0)
                self.assertFalse(plan.final and plan.review)

    def test_ranking_score_changes_cannot_duplicate_or_erase_evidence(
        self,
    ) -> None:
        source = {
            "sourceId": "s",
            "unitId": "page",
            "sourceChecksum": "a" * 64,
            "text": "x" * 1500,
        }
        first = ToolReturnPart(
            "document_search", {"hits": [{**source, "relevance": 0.95}]}, "left"
        )
        repeat = ToolReturnPart(
            "document_search",
            {"hits": [{**source, "relevance": 0.87}]},
            "right",
        )
        grouped = project_evidence([ModelRequest(parts=[first, repeat])])
        self.assertIn("0.87", str(grouped))
        self.assertEqual(str(grouped).count("x" * 1500), 1)
        self.assertIn("identical_hit_of", str(grouped))

    def test_extra_output_is_drawn_only_from_remaining_synthesis_budget(
        self,
    ) -> None:
        for left in (1000, 4000, 8192, 12500, 20000, 75000):
            for calls in (1, 2, 12):
                plan = Forecast.plan(
                    limit=250000,
                    spent=250000 - 50000 - left,
                    incoming=50000,
                    maximum=8192,
                    calls=calls,
                    window=TokenWindow(context=400000, output=16384),
                )
                self.assertLessEqual(plan.output + plan.reserved, left)
                self.assertEqual(
                    plan.output,
                    min(left, 16384)
                    if plan.final
                    else min(16384, left - plan.reserved),
                )
                if not plan.final:
                    self.assertGreaterEqual(plan.reserved, 50000 + 16384)
        self.assertEqual(
            Forecast.plan(
                limit=250000, spent=0, incoming=50000, maximum=8192, calls=1
            ).output,
            8192,
        )

    def test_conclusion_signal_receives_the_writing_reserve(self) -> None:
        for calls in (1, 2, 3, 4, 5):
            plan = Forecast.plan(
                limit=300000,
                spent=168499,
                incoming=26499,
                maximum=8192,
                calls=calls,
                window=TokenWindow(context=400000, output=16384),
            )
            self.assertEqual(plan.final, calls <= 3)
            self.assertEqual(plan.review, calls == 4)
            self.assertEqual(
                plan.output, min(16384, 300000 - 168499 - 26499 - plan.reserved)
            )

    def test_shared_pool_caps_only_at_remaining_total_and_provider_limits(
        self,
    ) -> None:
        window = TokenWindow(context=400000, output=128000)
        for calls in (1, 4, 9):
            for incoming, spent in (
                (20000, 0),
                (90000, 345000),
                (390000, 1000),
            ):
                plan = Forecast.plan(
                    limit=500000,
                    spent=spent,
                    incoming=incoming,
                    maximum=8192,
                    calls=calls,
                    window=window,
                )
                self.assertEqual(
                    plan.output,
                    min(
                        128000,
                        400000 - incoming,
                        500000 - spent - incoming - plan.reserved,
                    ),
                )
                self.assertGreater(plan.output, 8192)
        with self.assertRaises(UsageLimitExceeded):
            Forecast.plan(
                limit=500000,
                spent=0,
                incoming=400000,
                maximum=8192,
                calls=1,
                window=window,
            )

    def test_partial_overlap_preserves_new_sources(self) -> None:
        hit = {
            "text": "x" * 1500,
            "sourceId": "s",
            "unitId": "u",
            "sourceChecksum": "a" * 64,
        }
        other = {**hit, "sourceId": "other"}
        first = ToolReturnPart("document_search", {"hits": [hit]}, "left")
        second = ToolReturnPart(
            "document_search", {"hits": [hit, other]}, "right"
        )
        grouped = project_evidence([ModelRequest(parts=[first, second])])
        payload = str(grouped[0].parts[1])
        self.assertEqual(payload.count("x" * 1500), 1)
        self.assertIn("left", payload)
        self.assertIn("other", payload)
        self.assertEqual(str(second).count("x" * 1500), 2)

    def test_project_format_rejects_unbounded_or_executable_schemas(
        self,
    ) -> None:
        from galadril_scribe.project_output import project_output

        self.assertIsNone(project_output("Markdown and JSON"))
        for raw in (
            "{}",
            '{"bad":"$ref"}',
            '{"$ref":"string"}',
            '{"key":["string","string"]}',
            '{"key":42}',
            '{"a":[[[[["string"]]]]]}',
        ):
            with self.assertRaises(ValueError):
                project_output("application/json\n" + raw)

    def test_fixed_prefix_serials_never_accept_labels_or_patterns(self) -> None:
        import re

        from galadril_scribe.project_output import project_output

        template = 'application/json\n{"key":"serial:%s"}'
        contract = project_output(template % "DOC|FILE:6")
        assert contract is not None
        pattern = "^(DOC|FILE)[0-9]{6}$"
        self.assertIn(pattern, str(contract.json_schema))
        for value in ("FILE000123", "DOC456789"):
            self.assertIsNotNone(re.fullmatch(pattern, value))
        for value in ("OTHER000123", "DOC123", "DOC 123456", "document 1"):
            self.assertIsNone(re.fullmatch(pattern, value))
        for invalid in ("DOC:0", "DOC:17", "DOC.*:2", "DOC|DOC:6", "A||B:2"):
            with self.assertRaises(ValueError):
                project_output(template % invalid)

    def test_native_shape_limits_and_choices(self) -> None:
        from galadril_scribe.project_output import project_output

        result = project_output(
            'application/json\n{"type":"enum:one|two","items":["date",1,5]}'
        )
        assert result is not None
        codes = project_output('application/json\n{"evidence":"code:MD"}')
        assert codes is not None
        self.assertIn("^[MD][0-9]{2,3}$", str(codes.json_schema))
        with self.assertRaises(ValueError):
            project_output('application/json\n{"evidence":"code:.*"}')
        self.assertIn("minItems", str(result.json_schema))
        self.assertIn("maxItems", str(result.json_schema))
        self.assertIn("enum", str(result.json_schema))
        for bad in (
            '["string",3,2]',
            '["string",0,10000]',
            '"enum:a|a"',
            '"enum:one|!"',
        ):
            with self.assertRaises(ValueError):
                project_output('application/json\n{"type":' + bad + "}")

    def test_exact_repetition_only(self) -> None:
        self.assertEqual(
            unique_blocks(("safety", "skill", "safety", "Skill")),
            ("safety", "skill", "Skill"),
        )
        part = ToolReturnPart(
            "document_search",
            {"hits": [{"text": "a" * 1500, "sourceId": "s"}]},
            "first",
        )
        other = ToolReturnPart("document_search", part.content, "next")
        third = ToolReturnPart(
            "document_search",
            {"hits": [{"text": "a" * 1500, "sourceId": "different"}]},
            "different",
        )
        messages = [
            ModelRequest(parts=[part]),
            ModelRequest(parts=[other, third]),
        ]
        projection = project_evidence(messages)
        self.assertEqual(projection[0], messages[0])
        self.assertLess(len(str(projection[1].parts[0])), 500)
        self.assertIn("first", str(projection[1].parts[0]))
        self.assertEqual(projection[1].parts[1], third)
        self.assertEqual(other.content, part.content)
        self.assertEqual(project_evidence([messages[1]]), [messages[1]])


if __name__ == "__main__":
    unittest.main()
