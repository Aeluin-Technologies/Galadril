"""Reviewed numerical callbacks never expose native modules or host resources."""

from __future__ import annotations

import ast
import math
import re
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import PurePosixPath
from typing import (
    Literal,
    Protocol,
    TypedDict,
    TypeGuard,
    Unpack,
    runtime_checkable,
)

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.colors import is_color_like
from matplotlib.figure import Figure
from matplotlib.text import Text
from numpy.typing import NDArray
from pydantic_monty import ClassInstance

_RENDER_LOCK = threading.Lock()
_MAX_POINTS = 2048
_LINE_STYLES = frozenset(
    {"color", "linewidth", "alpha", "linestyle", "marker", "markersize"}
)
_PATCH_STYLES = frozenset({"color", "linewidth", "alpha", "linestyle"})
_SCATTER_STYLES = _PATCH_STYLES | {"marker"}


def number(value: object) -> float:
    """Convert a representable real callback value to a finite float."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Expected finite numbers")
    try:
        converted = float(value)
    except OverflowError:
        raise ValueError("Expected finite numbers") from None
    if not math.isfinite(converted):
        raise ValueError("Expected finite numbers")
    return converted


def _is_series(value: object) -> TypeGuard[Sequence[object]]:
    return isinstance(value, (list, tuple))


def vector(value: object) -> list[float]:
    """Parse a bounded Monty list or tuple of finite numbers."""
    if not _is_series(value) or len(value) > _MAX_POINTS:
        raise ValueError("Use at most 2048 numbers per series")
    return [number(item) for item in value]


def _require_finite_samples(values: NDArray[np.float64]) -> None:
    if not np.isfinite(values).all():
        raise ValueError("Calculation result must be finite")


class Numbers:
    __slots__ = ()
    pi = math.pi
    e = math.e

    def array(self, values: object) -> list[float]:
        return vector(values)

    def linspace(
        self, start: object, stop: object, num: object = 50
    ) -> list[float]:
        if (
            isinstance(num, bool)
            or not isinstance(num, int)
            or not 1 <= num <= _MAX_POINTS
        ):
            raise ValueError("Use 1 to 2048 samples")
        first, last = number(start), number(stop)
        if num == 1:
            return [first]
        if not math.isfinite(last - first):
            raise ValueError("Sampling requires a finite span")
        samples = np.linspace(first, last, num)
        _require_finite_samples(samples)
        return [float(item) for item in samples]

    def arange(
        self, start: object, stop: object = None, step: object = 1
    ) -> list[float]:
        first, last = (
            (0.0, number(start))
            if stop is None
            else (number(start), number(stop))
        )
        stride = number(step)
        if (
            stride == 0
            or not math.isfinite((last - first) / stride)
            or abs((last - first) / stride) > _MAX_POINTS
        ):
            raise ValueError("Use at most 2048 samples and a nonzero step")
        samples = np.arange(first, last, stride)
        _require_finite_samples(samples)
        return [float(item) for item in samples]

    def sin(self, values: object) -> float | list[float]:
        return self._map(values, "sin")

    def cos(self, values: object) -> float | list[float]:
        return self._map(values, "cos")

    def exp(self, values: object) -> float | list[float]:
        return self._map(values, "exp")

    def sqrt(self, values: object) -> float | list[float]:
        return self._map(values, "sqrt")

    def _map(
        self, values: object, operation: Literal["sin", "cos", "exp", "sqrt"]
    ) -> float | list[float]:
        callback = {
            "sin": math.sin,
            "cos": math.cos,
            "exp": math.exp,
            "sqrt": math.sqrt,
        }[operation]
        try:
            if _is_series(values):
                return [number(callback(item)) for item in vector(values)]
            return number(callback(number(values)))
        except OverflowError:
            raise ValueError("Calculation result must be finite") from None

    def mean(self, values: object) -> float:
        data = vector(values)
        if not data:
            raise ValueError("A sample is required")
        return number(float(np.mean(data)))

    def std(self, values: object) -> float:
        data = vector(values)
        if not data:
            raise ValueError("A sample is required")
        return number(float(np.std(data)))

    def sum(self, values: object) -> float:
        return number(math.fsum(vector(values)))

    def min(self, values: object) -> float:
        return min(vector(values))

    def max(self, values: object) -> float:
        return max(vector(values))


def label(value: object) -> str:
    if not isinstance(value, str) or len(value) > 256:
        raise ValueError("Chart labels must not exceed 256 characters")
    return value


class _ChartStyle(TypedDict, total=False):
    color: str
    linewidth: float
    alpha: float
    linestyle: str
    marker: str
    markersize: float


def _bounded_style(value: object, maximum: float) -> float:
    converted = number(value)
    if not 0 <= converted <= maximum:
        raise ValueError("Chart style exceeds limit")
    return converted


def style_options(
    options: dict[str, object], supported: frozenset[str] = _LINE_STYLES
) -> _ChartStyle:
    """Validate literal styling before native Matplotlib sees user values."""
    style: _ChartStyle = {}
    for key, value in options.items():
        if key not in supported:
            raise ValueError("Unsupported chart style")
        if key == "color":
            if (
                not isinstance(value, str)
                or len(value) > 64
                or not is_color_like(value)
            ):
                raise ValueError("Use a named color or a hex color")
            style["color"] = value
        elif key == "linewidth":
            style["linewidth"] = _bounded_style(value, 10)
        elif key == "alpha":
            style["alpha"] = _bounded_style(value, 1)
        elif key == "markersize":
            style["markersize"] = _bounded_style(value, 30)
        elif key == "linestyle":
            if not isinstance(value, str) or value not in {
                "-",
                "--",
                "-.",
                ":",
                "",
                "None",
            }:
                raise ValueError("Unsupported line style")
            style["linestyle"] = value
        elif key == "marker":
            if not isinstance(value, str) or value not in {
                "",
                ".",
                "o",
                "s",
                "^",
                "v",
                "+",
                "x",
                "*",
            }:
                raise ValueError("Unsupported marker")
            style["marker"] = value
        else:
            raise ValueError("Unsupported chart style")
    return style


type _SeriesKind = Literal["line", "scatter", "bar", "hline", "vline"]


@runtime_checkable
class _PlotAxes(Protocol):
    """Restricted adapter surface for pinned Matplotlib's broad style kwargs."""

    def plot(
        self,
        x: list[float],
        y: list[float],
        fmt: str,
        /,
        *,
        label: str,
        **style: Unpack[_ChartStyle],
    ) -> object: ...

    def scatter(
        self,
        x: list[float],
        y: list[float],
        /,
        *,
        label: str,
        **style: Unpack[_ChartStyle],
    ) -> object: ...

    def bar(
        self,
        x: list[float],
        y: list[float],
        /,
        *,
        label: str,
        **style: Unpack[_ChartStyle],
    ) -> object: ...

    def axhline(
        self,
        y: float,
        /,
        *,
        xmin: float,
        xmax: float,
        **style: Unpack[_ChartStyle],
    ) -> object: ...

    def axvline(
        self,
        x: float,
        /,
        *,
        ymin: float,
        ymax: float,
        **style: Unpack[_ChartStyle],
    ) -> object: ...

    def set_title(
        self, label: str, /, *, parse_math: Literal[False]
    ) -> object: ...
    def set_xlabel(
        self, label: str, /, *, parse_math: Literal[False]
    ) -> object: ...
    def set_ylabel(
        self, label: str, /, *, parse_math: Literal[False]
    ) -> object: ...
    def grid(self, visible: bool, /, **style: Unpack[_ChartStyle]) -> None: ...
    def legend(self) -> object: ...


@runtime_checkable
class _PngFigure(Protocol):
    """Render only to an in-memory PNG target."""

    def savefig(
        self,
        target: BytesIO,
        /,
        *,
        format: Literal["png"],
        metadata: dict[str, str],
    ) -> None: ...


def _plot_axes(axes: object) -> _PlotAxes:
    if not isinstance(axes, _PlotAxes):
        raise ValueError("Chart axes unavailable")
    return axes


def _chart_png(figure: object) -> bytes:
    if not isinstance(figure, _PngFigure):
        raise ValueError("Chart renderer unavailable")
    with BytesIO() as buffer:
        figure.savefig(buffer, format="png", metadata={"Software": "Galadril"})
        result = buffer.getvalue()
    if len(result) > 131072:
        raise ValueError("Chart output exceeds limit")
    return result


@dataclass(slots=True)
class Plot:
    series: list[
        tuple[_SeriesKind, list[float], list[float], str, str, _ChartStyle]
    ] = field(default_factory=list)
    heading: str = ""
    horizontal: str = ""
    vertical: str = ""
    legends: bool = False
    gridlines: bool = False
    grid_style: _ChartStyle = field(default_factory=lambda: _ChartStyle())

    def plot(
        self,
        x: object,
        y: object = None,
        fmt: object = "",
        *,
        label: object = "",
        **style: object,
    ) -> None:
        if not isinstance(fmt, str) or not re.fullmatch(
            r"[bgrcmykw]?[.ov^<>s*+xDd|_]?(?:--|-\.|-|:)?", fmt
        ):
            raise ValueError("Unsupported line format")
        self._series("line", x, y, fmt, label, style)

    def scatter(
        self, x: object, y: object, *, label: object = "", **style: object
    ) -> None:
        self._series("scatter", x, y, "", label, style)

    def bar(
        self, x: object, height: object, *, label: object = "", **style: object
    ) -> None:
        self._series("bar", x, height, "", label, style)

    def axhline(
        self, y: object = 0, xmin: object = 0, xmax: object = 1, **style: object
    ) -> None:
        if not 0 <= number(xmin) <= number(xmax) <= 1:
            raise ValueError("Use a bounded axis span")
        self._series("hline", [xmin, xmax], [y, y], "", "", style)

    def axvline(
        self, x: object = 0, ymin: object = 0, ymax: object = 1, **style: object
    ) -> None:
        if not 0 <= number(ymin) <= number(ymax) <= 1:
            raise ValueError("Use a bounded axis span")
        self._series("vline", [x, x], [ymin, ymax], "", "", style)

    def set(
        self,
        *,
        title: object = None,
        xlabel: object = None,
        ylabel: object = None,
    ) -> None:
        if title is not None:
            self.title(title)
        if xlabel is not None:
            self.xlabel(xlabel)
        if ylabel is not None:
            self.ylabel(ylabel)

    def _series(
        self,
        kind: _SeriesKind,
        x: object,
        y: object,
        fmt: str,
        heading: object,
        style: dict[str, object],
    ) -> None:
        horizontal = vector(x)
        vertical = vector(y) if y is not None else horizontal
        if y is None:
            horizontal = [float(index) for index in range(len(vertical))]
        if (
            len(horizontal) != len(vertical)
            or not horizontal
            or len(self.series) >= 8
        ):
            raise ValueError("Use up to eight nonempty, equally sized series")
        self.series.append(
            (
                kind,
                horizontal,
                vertical,
                fmt,
                label(heading),
                style_options(
                    style,
                    _PATCH_STYLES
                    if kind == "bar"
                    else _SCATTER_STYLES
                    if kind == "scatter"
                    else _LINE_STYLES,
                ),
            )
        )

    def title(self, value: object) -> None:
        self.heading = label(value)

    def xlabel(self, value: object) -> None:
        self.horizontal = label(value)

    def ylabel(self, value: object) -> None:
        self.vertical = label(value)

    set_title = title
    set_xlabel = xlabel
    set_ylabel = ylabel

    def subplots(
        self, nrows: object = 1, ncols: object = 1, *, figsize: object = None
    ) -> tuple[ClassInstance, ClassInstance]:
        """Expose one bounded figure and axes without native object traversal."""
        if (
            type(nrows) is not int
            or type(ncols) is not int
            or (nrows, ncols) != (1, 1)
        ):
            raise ValueError(
                "The default sandbox supports one plot per calculation"
            )
        self.figure(figsize=figsize)
        return (
            ClassInstance(self, allowed_methods=("savefig", "tight_layout")),
            ClassInstance(
                self,
                allowed_methods=(
                    "plot",
                    "scatter",
                    "bar",
                    "axhline",
                    "axvline",
                    "set",
                    "set_title",
                    "set_xlabel",
                    "set_ylabel",
                    "legend",
                    "grid",
                ),
            ),
        )

    def legend(self) -> None:
        self.legends = True

    def grid(self, visible: object = True, **style: object) -> None:
        if not isinstance(visible, bool):
            raise ValueError("Expected a boolean")
        validated = style_options(style, _PATCH_STYLES)
        self.gridlines = visible
        self.grid_style = validated

    def show(self) -> None:
        return None

    def tight_layout(self) -> None:
        return None

    def figure(self, *, figsize: object = None) -> None:
        if figsize is not None:
            size = vector(figsize)
            if len(size) != 2 or any(not 1 <= item <= 10 for item in size):
                raise ValueError("Use a bounded figure size")

    def savefig(self, filename: object) -> None:
        if (
            not isinstance(filename, str)
            or PurePosixPath(filename).name != filename
            or not filename.endswith(".png")
            or len(filename) > 128
        ):
            raise ValueError(
                "Use a PNG filename without a path; images are returned directly"
            )

    def render(self) -> bytes | None:
        """Fixed dimensions and literal labels bound native renderer work."""
        if not self.series:
            return None
        with _RENDER_LOCK:
            figure = Figure(figsize=(6, 4), dpi=100)
            FigureCanvasAgg(figure)
            axes = _plot_axes(figure.subplots())
            for kind, x, y, fmt, heading, style in self.series:
                if kind == "scatter":
                    axes.scatter(x, y, label=heading, **style)
                elif kind == "bar":
                    axes.bar(x, y, label=heading, **style)
                elif kind == "hline":
                    axes.axhline(y[0], xmin=x[0], xmax=x[1], **style)
                elif kind == "vline":
                    axes.axvline(x[0], ymin=y[0], ymax=y[1], **style)
                else:
                    axes.plot(x, y, fmt, label=heading, **style)
            axes.set_title(self.heading, parse_math=False)
            axes.set_xlabel(self.horizontal, parse_math=False)
            axes.set_ylabel(self.vertical, parse_math=False)
            axes.grid(self.gridlines, **self.grid_style)
            if self.legends:
                axes.legend()
            for text in figure.findobj(Text):
                text.set_parse_math(False)
            return _chart_png(figure)


def scientific_source(code: str, plot: Plot) -> tuple[str, dict[str, object]]:
    """Rewrite only reviewed import bindings; all user execution stays in Monty."""
    tree = ast.parse(code)
    if sum(1 for _ in ast.walk(tree)) > 2048:
        raise ValueError("Calculation syntax exceeds limit")
    numbers = ClassInstance(
        Numbers(),
        eager_attrs=("pi", "e"),
        allowed_methods=(
            "array",
            "linspace",
            "arange",
            "sin",
            "cos",
            "exp",
            "sqrt",
            "mean",
            "std",
            "sum",
            "min",
            "max",
        ),
    )
    charts = ClassInstance(
        plot,
        allowed_methods=(
            "plot",
            "scatter",
            "bar",
            "axhline",
            "axvline",
            "title",
            "xlabel",
            "ylabel",
            "legend",
            "grid",
            "show",
            "tight_layout",
            "figure",
            "subplots",
            "savefig",
        ),
    )
    bindings: dict[str, object] = {
        "__galadril_numpy": numbers,
        "__galadril_pyplot": charts,
    }
    modules = {
        "numpy": "__galadril_numpy",
        "matplotlib.pyplot": "__galadril_pyplot",
    }

    class Imports(ast.NodeTransformer):
        def visit_Import(self, node: ast.Import) -> ast.stmt | list[ast.stmt]:
            replacements: list[ast.stmt] = []
            for alias in node.names:
                if alias.name in modules and (
                    alias.asname or "." not in alias.name
                ):
                    replacements.append(
                        ast.Assign(
                            targets=[
                                ast.Name(
                                    id=alias.asname or alias.name,
                                    ctx=ast.Store(),
                                )
                            ],
                            value=ast.Name(
                                id=modules[alias.name], ctx=ast.Load()
                            ),
                        )
                    )
                else:
                    replacements.append(ast.Import(names=[alias]))
            return replacements

        def visit_ImportFrom(
            self, node: ast.ImportFrom
        ) -> ast.stmt | list[ast.stmt]:
            if (
                node.module == "matplotlib"
                and node.level == 0
                and all(alias.name == "pyplot" for alias in node.names)
            ):
                return [
                    ast.Assign(
                        targets=[
                            ast.Name(
                                id=alias.asname or alias.name, ctx=ast.Store()
                            )
                        ],
                        value=ast.Name(id="__galadril_pyplot", ctx=ast.Load()),
                    )
                    for alias in node.names
                ]
            if node.module in modules and node.level == 0:
                if any(
                    alias.name == "*" or alias.name.startswith("_")
                    for alias in node.names
                ):
                    raise ValueError("Use explicit public scientific imports")
                return [
                    ast.Assign(
                        targets=[
                            ast.Name(
                                id=alias.asname or alias.name, ctx=ast.Store()
                            )
                        ],
                        value=ast.Attribute(
                            value=ast.Name(
                                id=modules[node.module], ctx=ast.Load()
                            ),
                            attr=alias.name,
                            ctx=ast.Load(),
                        ),
                    )
                    for alias in node.names
                ]
            return node

    rewritten = ast.fix_missing_locations(Imports().generic_visit(tree))
    return ast.unparse(rewritten), bindings
