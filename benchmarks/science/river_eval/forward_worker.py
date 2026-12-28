"""Run only on the anonymous history stream inside a networkless action."""

import sys

from science.river_eval.forward import History, predict


def main() -> None:
    """Keep predictions in the coordinator's order, with no mutable model state."""
    for _ in range(1440):
        history = History.model_validate_json(sys.stdin.buffer.readline(32768))
        print(predict(history).model_dump_json())
    if sys.stdin.buffer.read(1):
        raise ValueError("Surplus histories")


if __name__ == "__main__":
    main()
