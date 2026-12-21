"""Negative controls for the private Grafana qualification probe."""

import unittest
from unittest.mock import patch

import probe


class ProbeTest(unittest.TestCase):
    """Reject duplicate series, extra spans and sensitive trace events."""

    def test_distinct_scopes_cannot_mask_duplicate_counts(self) -> None:
        """Only one scope may record a given operation and outcome."""
        count = "galadril_intake_operation_duration_seconds_count"
        samples = tuple(
            probe.MetricSample(
                metric={
                    "__name__": count,
                    "service_instance_id": "bronze-load",
                    "otel_scope_name": scope,
                    "galadril_intake_operation": "read",
                    "galadril_intake_outcome": "success",
                },
                value=(0, 42),
            )
            for scope in ("intake", "extra")
        )
        with self.assertRaises(SystemExit):
            probe.admission_counts(samples)

    def test_nested_trace_events(self) -> None:
        """Inspect the complete response before projecting its span links."""
        for marker in (b"renewed-0", b"original-40", b"delegation-40"):
            with self.assertRaises(SystemExit):
                probe.check_body(b'{"events":[{"name":"' + marker + b'"}]}')

    def test_extra_worker_span_outside_first_trace(self) -> None:
        """The search result alone cannot detect child spans in a later trace."""
        name = "galadril.intake.connector.acquire"
        ids = [f"{i:032x}" for i in range(1, 71)]
        search = probe.SearchResult(
            traces=tuple(
                probe.TraceHit(traceID=key, rootTraceName=name) for key in ids
            )
        )

        def spans(key: str) -> list[probe.TraceSpan]:
            root = probe.TraceSpan(name=name, traceId=key, spanId="11" * 8)
            return [root, root] if key == ids[-1] else [root]

        response = search.model_dump_json().encode()
        with (
            patch.object(probe, "_get", return_value=response),
            patch.object(probe, "_spans", new=spans),
            self.assertRaisesRegex(SystemExit, "Duplicate"),
        ):
            probe.check_worker_traces()


if __name__ == "__main__":
    unittest.main()
