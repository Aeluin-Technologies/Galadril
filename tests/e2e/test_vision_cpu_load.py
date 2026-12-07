"""Exercise the bounded load collector without starting the lifecycle stack."""

import asyncio
import sys
from uuid import uuid4

import pytest
from galadril_pipeline.events import StepResult
from vision_cpu_load import CpuLoadResults


def _result(source_row: int) -> StepResult:
    return StepResult.model_validate(
        {
            "correlation_id": uuid4(),
            "command_id": uuid4(),
            "tenant_id": "tenant",
            "pipeline": "tenant/pipeline/revision",
            "step": "infer",
            "step_type": "inference",
            "resource_class": "gpu",
            "status": "completed",
            "duration_seconds": 0.1,
            "output": {
                "data": {
                    "prediction": {
                        "scalar_evidence": {"source_row": source_row}
                    }
                }
            },
        }
    )


def test_matches_outstanding_rows_out_of_order_and_rejects_replay() -> None:
    async def exercise() -> None:
        results = CpuLoadResults(
            "tenant", "tenant/pipeline/revision", capacity=2
        )
        first = results.reserve(10)
        second = results.reserve(20)
        with pytest.raises(ValueError, match="in-flight bound"):
            results.reserve(30)

        last = _result(20)
        results.deliver(last, observed_at=4.0)
        assert (await second).result is last
        assert not first.done()
        assert results.completed == 1
        with pytest.raises(ValueError, match="Duplicate inference result"):
            results.deliver(last, observed_at=5.0)
        with pytest.raises(ValueError, match="Unexpected inference input"):
            results.deliver(_result(30), observed_at=6.0)

        results.deliver(_result(10), observed_at=7.0)
        assert (await first).observed_at == 7.0
        assert results.completed == 2
        assert results.peak_pending == 2

    asyncio.run(exercise())


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
