"""Synthetic controls for wind treatment fidelity and outcome isolation."""

import unittest
from hashlib import sha256

from science.causal_memory.wind_input import (
    Design,
    decode,
    load,
    observed_design,
)
from science.causal_memory.wind_prior import SENSORS

_DESIGN = Design("hatch", "mic", 0, 2, 0, 45)
_CONTEXT = (
    "timestamp,config,counter,intervention,pot_1,pot_2,osr_1,osr_2,osr_mic,"
    "osr_in,osr_out,osr_upwind,osr_downwind,osr_ambient,osr_intake,v_1,v_2,"
    "v_mic,v_in,v_out,load_in,load_out,res_in,res_out"
)
_HEADER = ",".join(("flag", "hatch", _CONTEXT, *reversed(SENSORS)))
_EXTRA = "unused," * _CONTEXT.count(",")
_ROW = ",".join(map(str, reversed(range(11))))
_VALID = f"{_HEADER}\n1,45,{_EXTRA}secret,{_ROW}\n0,0,{_EXTRA}unused,{_ROW}\n"


class WindInputTest(unittest.TestCase):
    """Retain every randomized assignment, dropping only nuisance columns."""

    def test_outcomes_follow_sensor_contract_and_assignments_follow_file(
        self,
    ) -> None:
        experiment = decode(_VALID.encode(), _DESIGN)
        values = tuple(map(float, range(11)))
        self.assertEqual(experiment.source, "hatch")
        self.assertEqual(experiment.rows, ((1, values), (0, values)))
        self.assertEqual(
            _DESIGN.key, sha256(b"wind-v1/validate_hatch_mic").hexdigest()
        )
        self.assertEqual(
            Design("pot_1", "", 0, 200, 0, 255).stem, "validate_pot_1"
        )

    def test_mixed_nominal_and_binary32_levels_are_descriptive_only(
        self,
    ) -> None:
        design = Design("v_1", "", 0, 2, 1.1, 5)
        # Put the v_1 field in the second position by exchanging header names.
        header = _HEADER.replace("v_1", "hatch").replace(
            "flag,hatch", "flag,v_1"
        )
        rows = f"{header}\n0,1.1,{_EXTRA}a,{_ROW}\n0,1.100000023841858,{_EXTRA}b,{_ROW}\n"
        with self.assertRaises(ValueError):
            decode(rows.encode(), design)
        self.assertEqual(
            len(decode(rows.encode(), observed_design(design)).rows), 2
        )
        with self.assertRaises(ValueError):
            decode(
                rows.replace("858,", "859,").encode(), observed_design(design)
            )

    def test_fail_closed_without_resampling(self) -> None:
        for invalid in (
            _VALID.replace("1,45,", "0,45,"),
            _VALID.replace("1,45,", "2,45,"),
            _VALID.replace("1,45,", "1,44,"),
            _VALID.replace("1,45,", "1,45.00000000000000001,"),
            _VALID.replace("1,45,", "1.00000000000000001,45,"),
            _VALID.replace("1,45,", "1,nan,"),
            _VALID.replace("1,45,", "1, 45,"),
            _VALID.replace("secret,10,", "secret,nan,"),
            _VALID.replace("secret,10,", "secret,inf,"),
            _VALID.replace("secret,10,", "secret,,"),
            _VALID.replace("secret,10,", "secret,"),
            _VALID.replace("timestamp,", "flag,"),
            _VALID.replace("current_in", "other"),
            _VALID.splitlines()[0],
            _VALID + "\n",
        ):
            with self.assertRaises(ValueError):
                decode(invalid.encode(), _DESIGN)

    def test_release_identity_precedes_zip_decoding(self) -> None:
        for data in (b"", bytes(890_221)):
            with self.assertRaises(ValueError):
                load(data)


if __name__ == "__main__":
    unittest.main()
