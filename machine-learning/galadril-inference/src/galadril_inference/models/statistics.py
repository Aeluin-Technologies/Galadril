"""Location estimators with different context, overlap and composition requirements."""

from abc import abstractmethod
from math import ceil, fsum, isfinite, log, sqrt
from pathlib import Path
from statistics import fmean, median, pstdev

from galadril_inference.common.types import ModelMeta
from galadril_inference.partition.contracts import (
    Capabilities,
    ConfidenceInterval,
    Estimate,
    Node,
    Policy,
    Values,
    Work,
)
from galadril_inference.partition.execution import PartitionModel


class _Location(PartitionModel):
    """Stateless estimators packaged as versioned CPU model artifacts."""

    scenario_safe = True

    def meta(self) -> ModelMeta:
        """Use the installed class identity for ordinary model discovery."""
        return ModelMeta(
            f"{type(self).__module__}.{type(self).__name__}", "1.0.0"
        )

    def download(self, target_path: str) -> None:
        """Materialize the algorithm identity without downloading weights."""
        Path(target_path, "algorithm").write_text(
            self.meta().name, encoding="utf-8"
        )

    def load(self, artifact_path: str) -> None:
        """Refuse an artifact belonging to another estimator."""
        if (
            Path(artifact_path, "algorithm").read_text(encoding="utf-8")
            != self.meta().name
        ):
            raise ValueError("Invalid estimator artifact")

    def cleanup(self) -> None:
        """No native resources are retained."""

    def evaluate(
        self, estimate: Estimate, observed: tuple[float, ...]
    ) -> dict[str, float]:
        """Score the single fitted location against held-out values."""
        if not observed or any(
            isinstance(v, bool) or not isfinite(v) for v in observed
        ):
            raise ValueError("Invalid observations")
        (location,) = (
            v for v in estimate.values.values() if isinstance(v, float)
        )
        mae = fmean(abs(v - location) for v in observed)
        if not isfinite(mae):
            raise ValueError("Invalid score")
        return {"mae": mae}

    @abstractmethod
    def _fit(self, samples: list[float], context: Estimate | None) -> Estimate:
        """Fit one location parameter on the admitted sample."""

    def estimate(self, batch: tuple[Work, ...]) -> tuple[Estimate, ...]:
        """Accept exactly one numeric feature and preserve batch order."""
        results: list[Estimate] = []
        for work in batch:
            (feature,) = work.features
            samples: list[float] = []
            for row in work.rows:
                value = row[feature]
                if isinstance(value, bool) or not isinstance(
                    value, (int, float)
                ):
                    raise ValueError("Expected numeric observations")
                samples.append(float(value))
            results.append(self._fit(samples, work.context))
        return tuple(results)


class RobustLocation(_Location):
    """Independent median and MAD. Overlapping cuts reuse the unique root sample."""

    def capabilities(self) -> Capabilities:
        """Permit overlapping groups and parallel vector batches."""
        return Capabilities(
            overlap=True,
            max_batch=32,
            parallelism=8,
            reusable=True,
            evaluation="mean_absolute_residual",
            composition="unique_root_median",
        )

    def _fit(self, samples: list[float], context: Estimate | None) -> Estimate:
        location = median(samples)
        residuals = [abs(x - location) for x in samples]
        mad = median(residuals)
        return Estimate(
            values={"location": location},
            heterogeneity=mad,
            uncertainty=mad / sqrt(len(samples)),
            loss=fmean(residuals),
        )


class MedianInterval(RobustLocation):
    """Fixed-slice median with a DKW interval under independent IID sampling."""

    def capabilities(self) -> Capabilities:
        """Eight samples suffice for both 95% DKW ranks to be interior."""
        return Capabilities(
            min_rows=8,
            overlap=True,
            max_batch=32,
            parallelism=8,
            reusable=True,
            uncertainty="confidence_interval",
            refinement="positive_interval_width",
            evaluation="mean_absolute_residual",
            composition="unique_root_median",
        )

    def refine(self, node: Node, policy: Policy) -> str:
        """Expand only when the median interval has positive width."""
        interval = node.estimate.statistical
        if not interval:
            raise ValueError("Missing median interval")
        decision = super().refine(node, policy)
        return "keep" if interval.lower == interval.upper else decision

    def _fit(self, samples: list[float], context: Estimate | None) -> Estimate:
        estimate = super()._fit(samples, context)
        ordered = sorted(samples)
        size = len(ordered)
        epsilon = sqrt(log(40) / (2 * size))
        if epsilon >= 0.5:
            raise ValueError("Insufficient independent samples")
        return Estimate(
            values=estimate.values,
            heterogeneity=estimate.heterogeneity,
            loss=estimate.loss,
            statistical=ConfidenceInterval(
                samples=size,
                method="dkw_iid_median",
                target="location",
                level=0.95,
                lower=ordered[ceil((0.5 - epsilon) * size) - 1],
                upper=ordered[ceil((0.5 + epsilon) * size) - 1],
            ),
        )


class PooledMean(_Location):
    """Partial pooling with one parent pseudo-observation and coherent totals."""

    def capabilities(self) -> Capabilities:
        """Each sibling set requires disjoint observations and its parent estimate."""
        return Capabilities(
            context="parent",
            max_batch=16,
            parallelism=4,
            reusable=True,
            aggregation="custom",
            reconcile=True,
            evaluation="pre_reconciliation_mae",
            composition="weighted_reconciled_cut",
        )

    def _fit(self, samples: list[float], context: Estimate | None) -> Estimate:
        mean = (
            fmean(samples)
            if context is None
            else (fsum(samples) + context.number("mean")) / (len(samples) + 1)
        )
        deviation = pstdev(samples)
        return Estimate(
            values={"mean": mean},
            heterogeneity=deviation,
            uncertainty=deviation / sqrt(len(samples)),
            loss=fmean(abs(x - mean) for x in samples),
        )

    def reconcile(
        self, parent: Estimate, children: tuple[Node, ...]
    ) -> tuple[Estimate, ...]:
        """Project sibling means onto their parent's weighted conservation constraint."""
        correction = parent.number("mean") - self._weighted(children)
        return tuple(
            Estimate(
                values={"mean": node.estimate.number("mean") + correction},
                heterogeneity=node.estimate.heterogeneity,
                uncertainty=node.estimate.uncertainty,
                loss=node.estimate.loss,
            )
            for node in children
        )

    @staticmethod
    def _weighted(nodes: tuple[Node, ...]) -> float:
        return fsum(
            node.size * node.estimate.number("mean") for node in nodes
        ) / sum(node.size for node in nodes)

    def aggregate(self, root: Node, frontier: tuple[Node, ...]) -> Values:
        """Compute the weighted estimate from the reconciled adaptive cut."""
        return {"mean": self._weighted(frontier)}


class WindowSmoother(_Location):
    """Exponentially smooth nonempty ordered windows independently per series."""

    def capabilities(self) -> Capabilities:
        """Consume the preceding level within each disjoint time series."""
        return Capabilities(
            context="previous",
            evaluation="mean_absolute_residual",
            composition="sequential_smoothing",
            required=frozenset({"time"}),
            max_batch=16,
            parallelism=4,
            reusable=True,
        )

    def _fit(self, samples: list[float], context: Estimate | None) -> Estimate:
        mean = fmean(samples)
        previous = mean if context is None else context.number("level")
        deviation = pstdev(samples)
        return Estimate(
            values={
                "level": 0.5 * mean + 0.5 * previous,
                "direction": "initial"
                if context is None
                else "up"
                if mean > previous
                else "down"
                if mean < previous
                else "steady",
            },
            heterogeneity=deviation,
            uncertainty=deviation / sqrt(len(samples)),
            loss=fmean(abs(x - previous) for x in samples),
        )
