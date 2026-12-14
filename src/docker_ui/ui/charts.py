"""Charts drawn with the Libadwaita palette, each with its values as text.

Drawing uses ``Gtk.Snapshot`` and ``Gsk`` paths, so no cairo binding is
needed. Colors are from
https://gnome.pages.gitlab.gnome.org/libadwaita/doc/main/css-variables.html.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Sequence

from docker_ui.ui.formatting import axis_maximum, shares
from docker_ui.ui.gtk import Gdk, Graphene, Gsk, Gtk

PALETTE = ("#3584e4", "#33d17a", "#ff7800", "#9141ac", "#e5a50a", "#e01b24")
HISTORY = 60


def _color(value: str) -> Gdk.RGBA:
    color = Gdk.RGBA()
    color.parse(value)
    return color


def _rect(x: float, y: float, width: float, height: float) -> Graphene.Rect:
    return Graphene.Rect().init(x, y, width, height)


def _legend_entry(color: str, label: Gtk.Label) -> Gtk.Box:
    box = Gtk.Box(spacing=6)
    dot = Gtk.Label()
    dot.set_markup(f'<span foreground="{color}">●</span>')
    box.append(dot)
    box.append(label)
    return box


class _Bar(Gtk.Widget):
    def __init__(self) -> None:
        super().__init__(height_request=16, hexpand=True)
        self.segments: Sequence[tuple[float, str]] = ()

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:  # pylint: disable=arguments-differ
        """Draw the stacked segments inside a rounded track."""
        width, height = self.get_width(), self.get_height()
        clip = Gsk.RoundedRect()
        clip.init_from_rect(_rect(0, 0, width, height), height / 2)
        snapshot.push_rounded_clip(clip)
        track = self.get_color()
        track.alpha = 0.12
        snapshot.append_color(track, _rect(0, 0, width, height))
        offset = 0.0
        for share, color in self.segments:
            snapshot.append_color(_color(color), _rect(offset, 0, share * width, height))
            offset += share * width
        snapshot.pop()


class ShareChart(Gtk.Box):
    """A stacked bar showing how a total divides, with a legend of values."""

    def __init__(self) -> None:
        """Create an empty chart."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._bar = _Bar()
        self._legend = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=4, column_spacing=12
        )
        self.append(self._bar)
        self.append(self._legend)

    def set_segments(
        self, segments: Sequence[tuple[str, float]], format_value: Callable[[float], str]
    ) -> None:
        """Show labelled amounts."""
        colors = [PALETTE[index % len(PALETTE)] for index in range(len(segments))]
        self._bar.segments = tuple(
            zip(shares([value for _, value in segments]), colors, strict=True)
        )
        self._bar.queue_draw()
        self._legend.remove_all()
        for (name, value), color in zip(segments, colors, strict=True):
            label = Gtk.Label(label=f"{name}: {format_value(value)}", xalign=0)
            self._legend.append(_legend_entry(color, label))


class _Plot(Gtk.Widget):
    def __init__(self, series: int) -> None:
        super().__init__(height_request=110, hexpand=True)
        self.history: list[deque[float]] = [deque(maxlen=HISTORY) for _ in range(series)]
        self.maximum = 1.0

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:  # pylint: disable=arguments-differ
        """Draw gridlines and one line per series, newest on the right."""
        width, height = self.get_width(), self.get_height()
        grid = self.get_color()
        grid.alpha = 0.15
        for line in range(5):
            snapshot.append_color(grid, _rect(0, line * (height - 1) / 4, width, 1))
        step = width / (HISTORY - 1)
        for index, values in enumerate(self.history):
            if len(values) < 2:
                continue
            builder = Gsk.PathBuilder.new()
            start = width - step * (len(values) - 1)
            for position, value in enumerate(values):
                x = start + position * step
                y = height - 2 - (height - 4) * min(value / self.maximum, 1.0)
                if position:
                    builder.line_to(x, y)
                else:
                    builder.move_to(x, y)
            snapshot.append_stroke(builder.to_path(), Gsk.Stroke.new(2.0), _color(PALETTE[index]))


class LineChart(Gtk.Box):
    """Recent samples of one or more series over time."""

    def __init__(
        self,
        names: Sequence[str],
        format_value: Callable[[float], str],
        minimum: float = 1.0,
    ) -> None:
        """Create the chart; `minimum` is the smallest axis maximum."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._names = tuple(names)
        self._format = format_value
        self._minimum = minimum
        self._scale = Gtk.Label(xalign=1)
        self._scale.add_css_class("caption")
        self._scale.add_css_class("dim-label")
        self._plot = _Plot(len(names))
        self._values = [Gtk.Label(label=f"{name}: —", xalign=0) for name in names]
        legend = Gtk.Box(spacing=18)
        for index, label in enumerate(self._values):
            legend.append(_legend_entry(PALETTE[index], label))
        for widget in (self._scale, self._plot, legend):
            self.append(widget)

    def add_sample(self, values: Sequence[float | None]) -> None:
        """Append one value per series; None means not yet known."""
        for name, label, history, value in zip(
            self._names, self._values, self._plot.history, values, strict=True
        ):
            if value is None:
                continue
            history.append(value)
            label.set_label(f"{name}: {self._format(value)}")
        self._plot.maximum = axis_maximum(
            [value for history in self._plot.history for value in history], self._minimum
        )
        self._scale.set_label(self._format(self._plot.maximum))
        self._plot.queue_draw()
