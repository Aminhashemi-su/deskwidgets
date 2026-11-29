"""Smooth circles and rounded rectangles for Tk on Windows.

Tk's arcs and ovals are not anti-aliased here. Each sprite is drawn at 4× in
memory: a pixel's coverage is how many of its 16 sub-samples fall inside the
shape, blended onto a known card colour. Tk photos have no partial transparency.
"""

import tkinter as tk

_cache = {}
# Coverage depends only on shape and size, never on colour, so it is computed once per
# geometry and reused for every colour and theme. Values are sub-sample hit counts 0..16.
_hits = {}


def circle(diameter, fill, bg, outline=None, width=0):
    """Filled circle, or a ring when outline and width are set.

    The ring's interior is `fill` (pass the card colour for a hollow ring).
    `diameter` and `width` are physical pixels.
    """
    diameter = max(1, int(diameter))
    width = float(width or 0)
    fill = _norm(fill)
    bg = _norm(bg)
    outline = _norm(outline) if outline else None
    key = ("circle", _theme_name(), diameter, fill, bg, outline, round(width, 3))
    image = _cache.get(key)
    if image is None:
        image = _render_circle(diameter, fill, bg, outline, width)
        _cache[key] = image
    return image


def rounded_rect(width, height, radius, fill, bg):
    """Filled rounded rectangle as one PhotoImage. Sizes are physical pixels."""
    width = max(1, int(width))
    height = max(1, int(height))
    radius = max(0, int(radius))
    fill = _norm(fill)
    bg = _norm(bg)
    key = ("round", _theme_name(), width, height, radius, fill, bg)
    image = _cache.get(key)
    if image is None:
        image = _render_round(width, height, radius, fill, bg)
        _cache[key] = image
    return image


def corners(radius, fill, bg):
    """Four anti-aliased r x r corner PhotoImages (tl, tr, bl, br) for 9-slice pills.

    Pixel-for-pixel identical to `rounded_rect` for any width >= 2*r and height >= 2*r,
    while using ~87x less Tk image memory on wide pills and panels.
    """
    radius = max(1, int(radius))
    fill = _norm(fill)
    bg = _norm(bg)
    key = ("corners", _theme_name(), radius, fill, bg)
    cached = _cache.get(key)
    if cached is None:
        cached = _render_corners(radius, fill, bg)
        _cache[key] = cached
    return cached


def draw_rounded_rect(canvas, x, y, width, height, radius, fill, bg, keep=None):
    """Draw a smooth rounded rectangle on `canvas` with 2 solid rects + 4 tiny corner sprites."""
    ix = int(round(x))
    iy = int(round(y))
    iw = max(1, int(round(width)))
    ih = max(1, int(round(height)))
    r = min(max(0, int(round(radius))), iw // 2, ih // 2)
    fill_hex = _hex(*_rgb(fill))
    if r <= 0:
        canvas.create_rectangle(ix, iy, ix + iw, iy + ih, fill=fill_hex, outline="", width=0)
        return
    if ih > 2 * r:
        canvas.create_rectangle(
            ix, iy + r, ix + iw, iy + ih - r, fill=fill_hex, outline="", width=0
        )
    if iw > 2 * r:
        canvas.create_rectangle(
            ix + r, iy, ix + iw - r, iy + ih, fill=fill_hex, outline="", width=0
        )
    tl, tr, bl, br = corners(r, fill, bg)
    canvas.create_image(ix, iy, image=tl, anchor="nw")
    canvas.create_image(ix + iw - r, iy, image=tr, anchor="nw")
    canvas.create_image(ix, iy + ih - r, image=bl, anchor="nw")
    canvas.create_image(ix + iw - r, iy + ih - r, image=br, anchor="nw")
    if keep is not None:
        keep.extend((tl, tr, bl, br))


def clear_cache():
    """Drop cached sprites (e.g. on theme switch) so inactive theme bitmaps are freed."""
    _cache.clear()


def warm(scale):
    """Render the small shared sprites and corner caps for the current theme."""
    from deskwidgets import theme

    def size(value):
        return theme.px(value, scale)

    circle(size(24), theme.RED, theme.CARD)
    circle(size(24), theme.HOVER, theme.CARD)
    circle(size(6), theme.RED, theme.CARD)
    grid_bg = theme.mix(theme.HOVER, theme.CARD, 0.55) if theme.current() == "dark" else theme.HOVER
    corners(size(10), grid_bg, theme.CARD)
    circle(size(26), theme.RED, grid_bg)
    task, add = theme.task_colours()
    corners(size(6), task, theme.CARD)
    corners(size(6), add, theme.CARD)
    circle(size(17), task, task, outline=theme.MUTED, width=1.5 * scale)
    circle(size(17), theme.BLUE, task)
    circle(size(6), theme.BLUE, theme.CARD)
    corners(size(16), theme.TEXT, theme.CARD)


def disk_coverage(x, y, diameter):
    """Share of pixel (x, y) inside a circle of this diameter. Centre is 1, outside is 0."""
    return _coverage(x, y, lambda sx, sy: _in_disk(sx, sy, diameter / 2, diameter / 2, diameter / 2))


def ring_coverage(x, y, diameter, width):
    """Share of the pixel inside the outline ring."""
    outer = diameter / 2
    inner = max(0.0, outer - float(width))
    return _coverage(x, y, lambda sx, sy: _in_ring(sx, sy, diameter / 2, diameter / 2, inner, outer))


def round_coverage(x, y, width, height, radius):
    """Share of the pixel inside a rounded rectangle."""
    radius = min(float(radius), width / 2, height / 2)
    return _coverage(x, y, lambda sx, sy: _in_round(sx, sy, width, height, radius))


def blend(amount, fill, bg):
    """Map coverage 0 to bg and 1 to fill."""
    fill_rgb = _rgb(fill)
    bg_rgb = _rgb(bg)
    if amount <= 0:
        return bg_rgb
    if amount >= 1:
        return fill_rgb
    return tuple(int(round(bg_rgb[i] + (fill_rgb[i] - bg_rgb[i]) * amount)) for i in range(3))




def _blend_table(fill, bg):
    """Colour for each possible coverage h/16. Same blend() as a per-pixel call."""
    return [_hex(*blend(hit / 16, fill, bg)) for hit in range(17)]


def _disk_hits(diameter):
    key = ("disk", diameter)
    rows = _hits.get(key)
    if rows is None:
        rows = tuple(
            bytes(round(disk_coverage(x, y, diameter) * 16) for x in range(diameter))
            for y in range(diameter)
        )
        _hits[key] = rows
    return rows


def _ring_hits(diameter, width):
    """Per pixel (fill hits, ring hits) for a ring: inside the inner edge, or on the ring."""
    key = ("ring", diameter, round(width, 3))
    rows = _hits.get(key)
    if rows is None:
        outer = diameter / 2
        inner = max(0.0, outer - width)
        built = []
        for y in range(diameter):
            row = []
            for x in range(diameter):
                fill_hit = 0
                ring_hit = 0
                for sx, sy in _samples(x, y):
                    dist = _dist(sx, sy, outer, outer)
                    if dist <= inner:
                        fill_hit += 1
                    elif dist <= outer:
                        ring_hit += 1
                row.append((fill_hit, ring_hit))
            built.append(tuple(row))
        rows = _hits[key] = tuple(built)
    return rows


def _corner_hits(radius):
    key = ("corner", radius)
    rows = _hits.get(key)
    if rows is None:
        diameter = radius * 2
        rows = tuple(
            bytes(round(round_coverage(x, y, diameter, diameter, radius) * 16) for x in range(radius))
            for y in range(radius)
        )
        _hits[key] = rows
    return rows


def _photo(width, height, rows):
    """One PhotoImage from rows of colour strings, in a single Tk call."""
    image = tk.PhotoImage(width=width, height=height)
    image.put(" ".join("{" + " ".join(row) + "}" for row in rows), to=(0, 0))
    return image


def _render_circle(diameter, fill, bg, outline, width):
    if outline and width > 0:
        fr, fg, fb = _rgb(fill)
        rr, rg, rb = _rgb(outline)
        br, bgg, bb = _rgb(bg)
        colours = {}

        def colour(hits):
            value = colours.get(hits)
            if value is None:
                fill_hit, ring_hit = hits
                outside = 16 - fill_hit - ring_hit

                def channel(fill_c, ring_c, bg_c):
                    return int(round((fill_c * fill_hit + ring_c * ring_hit + bg_c * outside) / 16))

                value = colours[hits] = _hex(channel(fr, rr, br), channel(fg, rg, bgg), channel(fb, rb, bb))
            return value

        rows = [[colour(hits) for hits in row] for row in _ring_hits(diameter, width)]
    else:
        table = _blend_table(fill, bg)
        rows = [[table[hit] for hit in row] for row in _disk_hits(diameter)]
    return _photo(diameter, diameter, rows)


def _render_corners(radius, fill, bg):
    """Compute one r x r top-left quadrant and mirror it into all four corners."""
    table = _blend_table(fill, bg)
    left = [[table[hit] for hit in row] for row in _corner_hits(radius)]
    right = [list(reversed(row)) for row in left]
    return (
        _photo(radius, radius, left),
        _photo(radius, radius, right),
        _photo(radius, radius, list(reversed(left))),
        _photo(radius, radius, list(reversed(right))),
    )


def _render_round(width, height, radius, fill, bg):
    """Only the corner squares need coverage; every other pixel is the plain fill.

    The image is filled solid with one tiled put, then each corner row is put
    on top. A 576 x 80 pill takes a few milliseconds instead of seconds.
    """
    image = tk.PhotoImage(width=width, height=height)
    image.put(_hex(*_rgb(fill)), to=(0, 0, width, height))
    corner = min(radius, width // 2, height // 2)
    if corner <= 0:
        return image
    for y in range(corner):
        left = [_hex(*blend(round_coverage(x, y, width, height, radius), fill, bg)) for x in range(corner)]
        top_left = "{" + " ".join(left) + "}"
        top_right = "{" + " ".join(reversed(left)) + "}"
        bottom = height - 1 - y
        image.put(top_left, to=(0, y))
        image.put(top_right, to=(width - corner, y))
        image.put(top_left, to=(0, bottom))
        image.put(top_right, to=(width - corner, bottom))
    return image




def _coverage(x, y, inside):
    hit = 0
    for sx, sy in _samples(x, y):
        if inside(sx, sy):
            hit += 1
    return hit / 16


def _samples(x, y):
    for i in range(4):
        for j in range(4):
            yield x + (i + 0.5) / 4, y + (j + 0.5) / 4


def _in_disk(sx, sy, cx, cy, radius):
    return _dist(sx, sy, cx, cy) <= radius


def _in_ring(sx, sy, cx, cy, inner, outer):
    dist = _dist(sx, sy, cx, cy)
    return inner < dist <= outer


def _in_round(sx, sy, width, height, radius):
    cx = min(max(sx, radius), width - radius)
    cy = min(max(sy, radius), height - radius)
    return (sx - cx) ** 2 + (sy - cy) ** 2 <= radius * radius


def _dist(sx, sy, cx, cy):
    return ((sx - cx) ** 2 + (sy - cy) ** 2) ** 0.5


def _theme_name():
    from deskwidgets import theme
    return theme.current()


def _norm(colour):
    text = str(colour).strip()
    if len(text) == 7 and text[0] == "#":
        return "#" + text[1:].upper()
    return text


def _rgb(colour):
    text = _norm(colour)
    return int(text[1:3], 16), int(text[3:5], 16), int(text[5:7], 16)


def _hex(red, green, blue):
    return f"#{red:02x}{green:02x}{blue:02x}"
