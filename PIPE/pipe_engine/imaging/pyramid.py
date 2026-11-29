"""Build reduced tiles on demand from versioned, immutable source blocks."""

import base64
import hashlib
from io import BytesIO
from uuid import uuid4

import numpy as np
from PIL import Image, ImageCms
import pyvips

from pipe_engine.imaging.io import DTYPES, publish_new


def dimensions(meta, level):
    return tuple((meta[key] + (1 << level) - 1) >> level for key in ("width", "height"))


class Pyramid:
    def __init__(self, root, store, existing=False):
        self.root = root
        self.root.mkdir(exist_ok=existing)
        self.store = store

    def proxy(self, data, meta):
        original_dtype = data.dtype
        if original_dtype != np.uint8:
            if original_dtype.kind in "ui":
                bounds = np.iinfo(original_dtype)
                data = (data.astype(np.float64) - bounds.min) * (255 / (bounds.max - bounds.min))
            else:
                data = np.nan_to_num(data, nan=0, posinf=1, neginf=0) * 255
            data = np.clip(np.rint(data), 0, 255).astype(np.uint8)
        bands, color = meta["channels"], meta["colorSpace"]
        if color == "cmyk" and bands == 4:
            image = Image.fromarray(data, "CMYK")
        elif color in ("b-w", "grey16", "srgb", "rgb", "rgb16") and bands in (1, 2, 3, 4):
            image = Image.fromarray(data.squeeze(axis=2) if bands == 1 else data)
        else:
            pixels = pyvips.Image.new_from_memory(data.tobytes(), data.shape[1], data.shape[0],
                                                  bands, "uchar")
            pixels = pixels.copy(interpretation=color).colourspace("srgb")
            image = Image.frombytes("RGBA" if pixels.bands == 4 else "RGB",
                                    (pixels.width, pixels.height), bytes(pixels.write_to_memory()))
        icc = meta["blobs"].get("icc-profile-data")
        if icc:
            try:
                profile = ImageCms.ImageCmsProfile(BytesIO(base64.b64decode(icc)))
                alpha = image.getchannel("A") if "A" in image.getbands() else None
                base = image.convert("L") if image.mode == "LA" else image
                image = ImageCms.profileToProfile(base, profile, ImageCms.createProfile("sRGB"),
                                                  outputMode="RGB")
                if alpha is not None:
                    image.putalpha(alpha)
            except (ImageCms.PyCMSError, OSError, ValueError):
                pass
        return image.convert("RGB") if image.mode == "CMYK" else image

    def first_preview(self, image, meta, source, max_width, max_height):
        with source.open("rb") as stream:
            jpeg = stream.read(3) == b"\xff\xd8\xff"
        if jpeg:
            reduced = pyvips.Image.thumbnail(str(source), max_width, height=max_height, size="down")
        else:
            reduced = image.thumbnail_image(max_width, height=max_height, size="down", no_rotate=True)
        pixels = np.frombuffer(reduced.write_to_memory(), dtype=DTYPES[reduced.format])
        pixels = pixels.reshape(reduced.height, reduced.width, reduced.bands)
        path = self.root / f"source-preview-{max_width}-{max_height}.png"
        icc = ("icc-profile-data",)
        blobs = {name: base64.b64encode(reduced.get(name)).decode("ascii") for name in icc
                 if reduced.get_typeof(name)}
        self.write(self.proxy(pixels, dict(channels=reduced.bands, colorSpace=reduced.interpretation,
                                           blobs=blobs)), path)
        return dict(path=str(path), level=0, x=0, y=0, width=reduced.width, height=reduced.height,
                    sourceWidth=meta["width"], sourceHeight=meta["height"])

    def build(self, version, level, col, row, task):
        task.check()
        size = self.store.size
        width, height = dimensions(version.meta, level)
        w, h = min(size, width - col * size), min(size, height - row * size)
        children = []
        if level:
            prev_w, prev_h = dimensions(version.meta, level - 1)
            for j in range(2 * row, min(2 * row + 2, (prev_h + size - 1) // size)):
                for i in range(2 * col, min(2 * col + 2, (prev_w + size - 1) // size)):
                    child = (self.build(version, level - 1, i, j, task) if level > 1
                             else version.blocks[self.store.key(i, j)])
                    children.append((i, j, child))
            identifiers = [child.stem if level > 1 else child for _, _, child in children]
        else:
            identifiers = [version.blocks[self.store.key(col, row)]]
        color = version.meta["colorSpace"], version.meta["blobs"].get("icc-profile-data")
        key = hashlib.sha256(repr((level, w, h, color, identifiers)).encode()).hexdigest()
        path = self.root / (key + ".png")
        if path.exists():
            return path
        if children:
            canvas = None
            for i, j, child in children:
                if level == 1:
                    pixels = self.proxy(self.store.read(version, self.store.box(version.meta, i, j),
                                                        cache=False),
                                        version.meta)
                else:
                    with Image.open(child) as sample:
                        pixels = sample.copy()
                if canvas is None:
                    canvas = Image.new(pixels.mode, (min(2*size, prev_w - 2*col*size),
                                                     min(2*size, prev_h - 2*row*size)))
                canvas.paste(pixels, ((i - 2*col) * size, (j - 2*row) * size))
            display = canvas.reduce(2)
        else:
            display = self.proxy(self.store.read(version, (col * size, row * size, w, h)), version.meta)
        self.write(display, path)
        return path

    @staticmethod
    def write(display, path):
        temporary = path.parent / f".{uuid4().hex}.tmp"
        try:
            display.save(temporary, format="PNG")
            try:
                publish_new(temporary, path)
            except FileExistsError:
                pass
        finally:
            temporary.unlink(missing_ok=True)

    def preview(self, version, max_width, max_height, task):
        level = 0
        width, height = dimensions(version.meta, level)
        while (width + 1) // 2 >= max_width or (height + 1) // 2 >= max_height:
            if max(width, height) == 1:
                break
            level += 1
            width, height = dimensions(version.meta, level)
        path = self.root / f"preview-{version.id}-{max_width}-{max_height}.png"
        if not path.exists():
            size = self.store.size
            canvas = None
            for row, col in self.store.cells((0, 0, width, height)):
                with Image.open(self.build(version, level, col, row, task)) as tile:
                    if canvas is None:
                        canvas = Image.new(tile.mode, (width, height))
                    canvas.paste(tile, (col * size, row * size))
            canvas.thumbnail((max_width, max_height), Image.Resampling.LANCZOS)
            self.write(canvas, path)
        with Image.open(path) as display:
            w, h = display.size
        return dict(path=str(path), version=version.id, level=level, x=0, y=0, width=w, height=h,
                    sourceWidth=version.meta["width"], sourceHeight=version.meta["height"])
