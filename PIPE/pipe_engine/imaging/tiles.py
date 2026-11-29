"""Read a display tile addressed in the requested pyramid level."""

from pipe_engine.core.errors import invalid
from pipe_engine.imaging.pyramid import dimensions
from pipe_engine.imaging.region import integer


def tile(pyramid, version, params, task):
    level = integer(params.get("level", 0), "level")
    if level > (max(version.meta["width"], version.meta["height"]) - 1).bit_length():
        raise invalid("level is outside the pyramid")
    col = integer(params.get("col", params.get("x", 0)), "col")
    row = integer(params.get("row", params.get("y", 0)), "row")
    size = pyramid.store.size
    x, y = col * size, row * size
    width, height = dimensions(version.meta, level)
    if x >= width or y >= height:
        raise invalid("Tile is outside the image")
    path = pyramid.build(version, level, col, row, task)
    return dict(path=str(path), version=version.id, level=level, col=col, row=row, x=x, y=y,
                width=min(size, width - x), height=min(size, height - y))
