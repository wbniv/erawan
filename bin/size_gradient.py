"""Truecolor finish for the curses size maps; curses glyphs remain the fallback."""

from dataclasses import dataclass
import hashlib
import os
import sys
import unicodedata


FOLDER_COLORS = (
    ((48, 137, 149), (24, 82, 94)),    # teal
    ((193, 130, 73), (128, 76, 43)),   # copper
    ((74, 145, 105), (39, 94, 67)),    # green
    ((60, 124, 180), (32, 75, 120)),   # blue
    ((126, 99, 173), (74, 55, 113)),   # violet
    ((170, 94, 133), (111, 57, 91)),   # rose
)
DIRECT_FILES = ((96, 117, 137), (52, 68, 85))
STATUS_COLORS = {
    'covered elsewhere': ((62, 158, 113), (36, 100, 72)),
    'already in KEEP': ((62, 158, 113), (36, 100, 72)),
    'unique/unverified': ((60, 138, 190), (32, 83, 128)),
    'copy from this root': ((60, 138, 190), (32, 83, 128)),
    'copy from another FROM': ((198, 146, 72), (132, 88, 40)),
    'keep-both copy': ((198, 146, 72), (132, 88, 40)),
    'conflict': ((195, 91, 103), (124, 51, 62)),
    'unresolved conflict': ((195, 91, 103), (124, 51, 62)),
}
SELECTION = (245, 190, 101)


def truecolor_available():
    """Match the progress screen's terminal opt-in, and require a real TTY."""
    return sys.stdout.isatty() and (
        os.environ.get('COLORTERM', '').lower() in ('truecolor', '24bit') or
        'direct' in os.environ.get('TERM', '').lower())


def folder_color(path):
    """Keep a folder name's hue stable across browser and review screens."""
    name = os.path.basename(os.fsdecode(path).rstrip('/'))
    number = hashlib.blake2b(os.fsencode(name), digest_size=2).digest()
    return FOLDER_COLORS[int.from_bytes(number, 'big') % len(FOLDER_COLORS)]


def _blend(start, end, share):
    return tuple(round(a + (b - a) * share) for a, b in zip(start, end))


def _lighten(color, amount):
    return tuple(min(255, round(component + (255 - component) * amount))
                 for component in color)


def _rgb(color, foreground=False):
    code = 38 if foreground else 48
    return f'\x1b[{code};2;{color[0]};{color[1]};{color[2]}m'


def _clip_text(value, cells):
    used = 0
    result = []
    for char in value:
        if not char.isprintable():
            char = '?'
        size = 0 if unicodedata.combining(char) else (
            2 if unicodedata.east_asian_width(char) in ('W', 'F') else 1)
        if used + size > cells:
            break
        result.append(char)
        used += size
    return ''.join(result)


@dataclass(frozen=True)
class Tile:
    x: int
    y: int
    width: int
    height: int
    colors: tuple
    labels: tuple
    selected: bool = False
    depth: int = 0


class GradientCanvas:
    """Record map geometry while curses draws its accessible glyph fallback."""

    def __init__(self, width, height, enabled=None):
        self.width = width
        self.height = height
        self.enabled = truecolor_available() if enabled is None else enabled
        self.tiles = []
        self.bars = []

    def tile(self, x, y, width, height, colors, labels=(), selected=False, depth=0):
        if self.enabled and width > 0 and height > 0:
            self.tiles.append(Tile(x, y, width, height, colors,
                                   tuple(labels), selected, depth))

    def bar(self, x, y, width, filled, colors, selected=False):
        if self.enabled and width > 0 and not selected:
            self.bars.append((x, y, width, max(0, min(width, filled)), colors))

    def commands(self):
        """Return bounded ANSI drawing commands for the current frame."""
        if not self.enabled or (not self.tiles and not self.bars):
            return ''
        out = ['\x1b7']
        for tile in self.tiles:
            left = max(0, tile.x)
            right = min(self.width - 1, tile.x + tile.width)
            top = max(0, tile.y)
            bottom = min(self.height, tile.y + tile.height)
            if right <= left or bottom <= top:
                continue
            for row in range(top, bottom):
                share = (row - tile.y) / max(1, tile.height - 1)
                first, last = tile.colors
                if tile.depth:
                    first = _lighten(first, min(.18, tile.depth * .08))
                    last = _lighten(last, min(.18, tile.depth * .08))
                color = _blend(first, last, share)
                out.extend((f'\x1b[{row + 1};{left + 1}H', _rgb(color),
                            ' ' * (right - left)))
        # Labels are painted after every fill so nested children cannot erase them.
        for tile in self.tiles:
            for offset, label in tile.labels:
                row = tile.y + offset
                left = max(0, tile.x + 1)
                available = min(self.width - 1, tile.x + tile.width - 1) - left
                if row < 0 or row >= self.height or available < 1:
                    continue
                rendered = _clip_text(label, available)
                if not rendered:
                    continue
                dark = tuple(round(component * .55) for component in tile.colors[1])
                out.extend((f'\x1b[{row + 1};{left + 1}H', _rgb(dark),
                            _rgb((246, 249, 250), True), rendered))
        for tile in self.tiles:
            if not tile.selected:
                continue
            left = max(0, tile.x)
            right = min(self.width - 1, tile.x + tile.width)
            top = max(0, tile.y)
            bottom = min(self.height, tile.y + tile.height)
            if right - left < 2 or bottom - top < 2:
                continue
            out.append(_rgb(SELECTION, True))
            for row in range(top, bottom):
                out.extend((f'\x1b[{row + 1};{left + 1}H', '▏',
                            f'\x1b[{row + 1};{right}H', '▕'))
            out.extend((f'\x1b[{top + 1};{left + 1}H', '▔' * (right - left),
                        f'\x1b[{bottom};{left + 1}H', '▁' * (right - left)))
        for x, y, width, filled, colors in self.bars:
            if y < 0 or y >= self.height:
                continue
            for index in range(width):
                column = x + index
                if column < 0 or column >= self.width - 1:
                    continue
                color = (_blend(*colors, index / max(1, width - 1))
                         if index < filled else (77, 88, 99))
                out.extend((f'\x1b[{y + 1};{column + 1}H', _rgb(color, True),
                            '█' if index < filled else '░'))
        out.extend(('\x1b[0m', '\x1b8'))
        return ''.join(out)

    def paint(self):
        result = self.commands()
        if result:
            pending = memoryview(result.encode())
            while pending:
                pending = pending[os.write(sys.stdout.fileno(), pending):]
