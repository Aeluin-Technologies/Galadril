"""Exercise the bounded load collector without starting the lifecycle stack."""

import asyncio
import sys
from uuid import UUID, uuid4, uuid5

import pytest
from empirical_data import RETAIL_LOAD_STOCK, load_retail_load_cohort
from galadril_pipeline.events import StepResult
from vision_command_load import CorrelatedPipelineResults
from vision_cpu_load import CPU_LOAD_REQUESTS, CpuLoadResults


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


def test_load_cohort_is_one_sku_and_distinct_real_invoice_occurrences() -> None:
    rows = load_retail_load_cohort()

    assert len(rows) == CPU_LOAD_REQUESTS == 144
    assert {row.stock_code for row in rows} == {RETAIL_LOAD_STOCK}
    assert len({row.invoice_no for row in rows}) == len(rows)
    assert rows[-1].source_row == 29_734


def _durable_result(
    step: str, source: str, command: UUID, correlation: UUID
) -> StepResult:
    step_type, lane = {
        "infer": ("inference", "gpu"),
        "resolve": ("resolve", "cpu"),
        "sink": ("sink", "cpu"),
    }[step]
    return StepResult.model_validate(
        {
            "correlation_id": correlation,
            "causation_id": command,
            "command_id": command,
            "tenant_id": "tenant",
            "pipeline": "tenant/pipeline/revision",
            "step": step,
            "step_type": step_type,
            "resource_class": lane,
            "status": "completed",
            "duration_seconds": 0.1,
            "output": {"record": {"storage_path": f"s3://lake/{source}"}},
        }
    )


def test_durable_load_resolves_out_of_order_and_rejects_wrong_chain() -> None:
    async def exercise() -> None:
        collector = CorrelatedPipelineResults(
            "tenant", "tenant/pipeline/revision", capacity=1
        )
        source = "tenant/test"
        future = collector.reserve(source)
        with pytest.raises(ValueError, match="in-flight bound"):
            collector.reserve("tenant/other")

        correlation, command = uuid4(), uuid4()
        resolve = uuid5(command, "step:resolve")
        sink = _durable_result(
            "sink", source, uuid5(resolve, "step:sink"), correlation
        )
        collector.deliver(sink, 1.0)
        with pytest.raises(ValueError, match="Duplicate pipeline stage"):
            collector.deliver(sink, 2.0)
        with pytest.raises(ValueError, match="Unexpected pipeline command"):
            collector.deliver(
                _durable_result("resolve", source, uuid4(), correlation), 3.0
            )

        collector.deliver(
            _durable_result("resolve", source, resolve, correlation), 4.0
        )
        assert not future.done()
        collector.deliver(
            _durable_result("infer", source, command, correlation), 5.0
        )
        observation = await future
        assert observation.sink is sink
        assert observation.observed_at == 5.0
        assert collector.completed == 1
        assert collector.peak_pending == 1

    asyncio.run(exercise())


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
