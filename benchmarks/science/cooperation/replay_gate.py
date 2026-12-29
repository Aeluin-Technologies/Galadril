"""Rebuild scoring inputs independently before the custodian opens outcomes."""

from dataclasses import dataclass
from hashlib import sha256

from pydantic import TypeAdapter
from science.cooperation.linker import prepare
from science.cooperation.matched.scores import Scores, compare
from science.cooperation.projection import Projected, identical_inputs
from science.cooperation.seal import Block
from science.registers.flat import Flat, train_flat
from science.registers.provider import Provider, train
from science.registers.triad_reader import Evidence, requests

_RECEIPTS = TypeAdapter(dict[str, tuple[Evidence, ...]])
_FRAME = TypeAdapter(Projected)
_JOINT = frozenset(("AL", "AGL", "AEL", "AGEL", "challengeL"))


@dataclass(frozen=True, slots=True)
class Inspector:
    """Independent model fit for a trusted networkless synthetic runtime."""

    model: Provider
    flat: Flat

    @classmethod
    def refit(cls, model_bytes: bytes, flat_bytes: bytes) -> "Inspector":
        """Refuse any worker that substituted the trained prediction surface."""
        instance = cls(train(), train_flat())
        if (
            instance.model.artifact != model_bytes
            or TypeAdapter(Flat).dump_json(instance.flat) != flat_bytes
        ):
            raise ValueError("Unreproducible model artifacts")
        return instance

    def inspect(
        self,
        data: Projected,
        block: Block,
        receipt: bytes,
        wires: dict[str, bytes],
    ) -> tuple[dict[str, Scores], dict[str, Scores]]:
        """Check each occurrence, including duplicate draws, before grading.

        The caller already bound block order to the sealed input. A complete
        context refusal has no accepted scores and no receipts to validate.
        Provider refusals remain disqualifying, even with valid sibling arms.
        """
        block.verify(sha256(_FRAME.dump_json(data)).hexdigest())
        prepared = prepare(data)
        rosters = prepared.rosters
        if (
            block.mandate != prepared.roles
            or block.history != prepared.mandate.receipt
            or block.challenged != (rosters["challenge"] != rosters["AGE"])
        ):
            raise ValueError("Substituted roles or historical choice")
        evidence = _RECEIPTS.validate_json(receipt, strict=True)
        if (
            _RECEIPTS.dump_json(evidence) != receipt
            or evidence.keys() != wires.keys()
            or evidence.keys() != _JOINT.intersection(block.scores)
        ):
            raise ValueError("Incomplete or noncanonical receipt set")
        scores = {
            k: tuple(self.flat.predict(row)[1] for row in roster)
            for k, roster in rosters.items()
        }
        matched: dict[str, Scores] = {}
        for arm, records in evidence.items():
            roster = rosters[arm.removesuffix("L")]
            result = compare(wires[arm], requests(roster, self.model), records)
            scores[arm] = result.empirical
            if arm != "challengeL":
                matched[arm.removesuffix("L")] = result
            if arm == "AGEL":
                scores["exact"] = result.exact
        if scores != block.scores:
            raise ValueError("Decisions disagree with the verified scores")
        common: dict[str, Scores] = {}
        if "AGEL" in evidence:
            for name, alternative in identical_inputs(
                data, prepared.mandate
            ).items():
                if alternative != rosters["matched"]:
                    raise ValueError("Different allowed booking roster")
                common[name] = compare(
                    wires["AGEL"],
                    requests(alternative, self.model),
                    evidence["AGEL"],
                )
        return matched, common
