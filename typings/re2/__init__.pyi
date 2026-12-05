"""RE2 operations used by Scribe, as exposed by google-re2 1.1.20251105."""

from collections.abc import Iterator
from typing import Literal, overload

class _Error(Exception): ...

error = _Error

class Options:
    case_sensitive: bool
    log_errors: bool
    max_mem: int

class _Match[Text: (str, bytes)]:
    def end(self, group: int = 0) -> int: ...
    def span(self, group: int = 0) -> tuple[int, int]: ...
    @overload
    def group(self, group: Literal[0] = 0, /) -> Text: ...
    @overload
    def group(self, group: int | str | bytes, /) -> Text | None: ...
    @overload
    def group(
        self,
        first: int | str | bytes,
        second: int | str | bytes,
        /,
        *rest: int | str | bytes,
    ) -> tuple[Text | None, ...]: ...

class _Regexp:
    def match[Text: (str, bytes)](
        self,
        text: Text,
        pos: int | None = None,
        endpos: int | None = None,
    ) -> _Match[Text] | None: ...
    def fullmatch[Text: (str, bytes)](
        self,
        text: Text,
        pos: int | None = None,
        endpos: int | None = None,
    ) -> _Match[Text] | None: ...
    def finditer[Text: (str, bytes)](
        self,
        text: Text,
        pos: int | None = None,
        endpos: int | None = None,
    ) -> Iterator[_Match[Text]]: ...
    def findall[Text: (str, bytes)](
        self,
        text: Text,
        pos: int | None = None,
        endpos: int | None = None,
    ) -> list[Text | tuple[Text, ...]]: ...

def compile(
    pattern: str | bytes | _Regexp, options: Options | None = None
) -> _Regexp: ...
def escape[Text: (str, bytes)](pattern: Text) -> Text: ...
