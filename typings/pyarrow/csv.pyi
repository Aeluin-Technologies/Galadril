"""PyArrow 23.0.1 streaming CSV options used by the EVLP verifier."""

from typing import Literal

from . import DataType, RecordBatchReader, Table

class ReadOptions:
    def __init__(self, *, column_names: list[str], block_size: int) -> None: ...

class ParseOptions:
    def __init__(
        self,
        *,
        delimiter: str,
        quote_char: Literal[False],
        ignore_empty_lines: bool,
    ) -> None: ...

class ConvertOptions:
    def __init__(
        self, *, column_types: dict[str, DataType], null_values: list[str]
    ) -> None: ...

class WriteOptions:
    def __init__(self, *, include_header: bool, delimiter: str) -> None: ...

def open_csv(
    input_file: str,
    *,
    read_options: ReadOptions,
    parse_options: ParseOptions,
    convert_options: ConvertOptions,
) -> RecordBatchReader: ...
def write_csv(
    data: Table, output_file: str, *, write_options: WriteOptions
) -> None: ...
