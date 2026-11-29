"""Decode and encode through libvips, with a Pillow fallback for BMP."""

import base64
from contextlib import contextmanager
import os
from pathlib import Path
from uuid import uuid4

import numpy as np
from PIL import Image
import pyvips

from pipe_engine.core.errors import EngineError, invalid
from pipe_engine.imaging.region import integer

FORMATS = {"jpg": "jpeg", "jpeg": "jpeg", "png": "png", "bmp": "bmp",
           "tif": "tiff", "tiff": "tiff", "webp": "webp", "bigtiff": "bigtiff"}
TIFF_HEADERS = (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+")
DTYPES = {"uchar": "uint8", "ushort": "uint16", "char": "int8", "short": "int16",
          "uint": "uint32", "int": "int32", "float": "float32", "double": "float64"}
BLOBS = ("icc-profile-data", "exif-data", "xmp-data", "iptc-data")

# Workspace files are transient, especially on Windows where open mappings lock files.
pyvips.cache_set_max(0)


def flag(params, name, default=False):
    value = params.get(name, default)
    if type(value) is not bool:
        raise invalid(f"{name} must be a boolean")
    return value


def path_param(params, name, required=True):
    value = params.get(name)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value or "\x00" in value:
        raise invalid(f"{name} must be a file path")
    return Path(value).expanduser().resolve()


def signature(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def check_source(path, fingerprint):
    try:
        unchanged = signature(path) == fingerprint
    except FileNotFoundError:
        unchanged = False
    if not unchanged:
        raise EngineError("SOURCE_CHANGED", f"Source changed on disk: {path}")


def image_format(value):
    if not isinstance(value, str) or value.lower() not in FORMATS:
        raise EngineError("UNSUPPORTED_FORMAT", f"Unsupported image format: {value}")
    return FORMATS[value.lower()]


@contextmanager
def vips_errors():
    try:
        yield
    except pyvips.Error as error:
        raise EngineError("IO_ERROR", str(error).strip()) from error


def load(path, page, access="sequential"):
    page = integer(page, "page")
    fingerprint = signature(path)
    with path.open("rb") as stream:
        magic = stream.read(12)
    if magic[:2] == b"BM":
        if page:
            raise invalid("page is outside the image")
        with Image.open(path) as bmp:
            dpi = bmp.info.get("dpi", (72, 72))
            mode = "L" if bmp.mode in ("1", "L") else ("RGBA" if bmp.mode == "RGBA" else "RGB")
            pixels = np.asarray(bmp.convert(mode))
            height, width = pixels.shape[:2]
            bands = len(mode)
            image = pyvips.Image.new_from_memory(pixels.tobytes(), width, height, bands, "uchar")
            image = image.copy(interpretation="b-w" if bands == 1 else "srgb",
                               xres=dpi[0] / 25.4, yres=dpi[1] / 25.4)
        pages = 1
    else:
        if magic[:4] in TIFF_HEADERS:
            header = pyvips.Image.tiffload(str(path), fail_on="error")
            pages = header.get("n-pages") if header.get_typeof("n-pages") else 1
            if page >= pages:
                raise invalid("page is outside the image")
            image = pyvips.Image.tiffload(str(path), page=page, access="random",
                                         fail_on="error")
        else:
            is_jpeg = magic.startswith(b"\xff\xd8\xff")
            is_png = magic.startswith(b"\x89PNG\r\n\x1a\n")
            is_webp = magic.startswith(b"RIFF") and magic[8:] == b"WEBP"
            if not (is_jpeg or is_png or is_webp):
                raise EngineError("UNSUPPORTED_FORMAT", f"Unsupported input: {path}")
            image = pyvips.Image.new_from_file(str(path), access=access, fail_on="error")
            pages = image.get("n-pages") if image.get_typeof("n-pages") else 1
            if page:
                raise invalid("Only TIFF supports explicit page selection")
        if image.get_typeof("orientation"):
            orientation = image.get("orientation")
            if orientation not in (1, 2) and magic[:4] not in TIFF_HEADERS:
                image = pyvips.Image.new_from_file(str(path), access="random", fail_on="error")
            xres, yres = image.xres, image.yres
            image = image.autorot()
            if orientation in (5, 6, 7, 8):
                image = image.copy(xres=yres, yres=xres)
    dtype = DTYPES.get(image.format)
    if dtype is None:
        raise EngineError("UNSUPPORTED_FORMAT", f"Unsupported pixel format: {image.format}")
    bits = np.dtype(dtype).itemsize * 8
    meta = dict(width=image.width, height=image.height, channels=image.bands,
                bitDepth=bits, colorSpace=image.interpretation, dpiX=image.xres * 25.4,
                dpiY=image.yres * 25.4, fileSizeBytes=fingerprint[2], pageCount=pages,
                page=page, dtype=dtype, pixelFormat=image.format, alpha=image.hasalpha(),
                estimatedDecodedBytes=image.width * image.height * image.bands * bits // 8,
                blobs={name: base64.b64encode(image.get(name)).decode("ascii")
                       for name in BLOBS if image.get_typeof(name)})
    return image, meta, fingerprint


def public_info(meta):
    return {key: value for key, value in meta.items() if key != "blobs"}


def import_blocks(image, meta, store, staged, task):
    blocks = {}
    decoder = pyvips.Region.new(image)
    size = store.size
    stripe_height = max(1, min(size, (32 << 20) // (meta["width"] * meta["channels"]
                                                   * np.dtype(meta["dtype"]).itemsize)))
    for top in range(0, image.height, size):
        task.check()
        height = min(size, image.height - top)
        # Read in row order even when the decoder supports only sequential access.
        buffers = [np.empty((height, min(size, image.width - x), image.bands), dtype=meta["dtype"])
                   for x in range(0, image.width, size)]
        for offset in range(0, height, stripe_height):
            rows = min(stripe_height, height - offset)
            memory = decoder.fetch(0, top + offset, image.width, rows)
            stripe = np.frombuffer(memory, dtype=meta["dtype"]).reshape(rows, image.width, -1)
            for col, tile in enumerate(buffers):
                tile[offset:offset + rows] = stripe[:, col * size:col * size + tile.shape[1]]
        for col, tile in enumerate(buffers):
            blocks[store.key(col, top // size)] = store.put(tile, staged)
        task.progress((top + height) / image.height, "Imported rows")
    return blocks


def encode(image, path, fmt, params, meta):
    quality = integer(params.get("quality", 90), "quality", 1)
    if quality > 100:
        raise invalid("quality must be <= 100")
    keep = flag(params, "preserveMetadata", True)
    compression = params.get("compression")
    warnings_list = []
    supported = {
        "jpeg": {"icc-profile-data", "exif-data", "xmp-data", "iptc-data"},
        "png": {"icc-profile-data", "exif-data", "xmp-data"},
        "webp": {"icc-profile-data", "exif-data", "xmp-data"},
        "tiff": {"icc-profile-data", "xmp-data", "iptc-data"},
        "bigtiff": {"icc-profile-data", "xmp-data", "iptc-data"},
        "bmp": set(),
    }[fmt]
    if keep:
        for name, value in meta["blobs"].items():
            if name in supported:
                image.set_type(pyvips.GValue.blob_type, name, base64.b64decode(value))
            else:
                warnings_list.append(f"{fmt} output does not preserve {name}")
        if "exif-data" in supported and "exif-data" in meta["blobs"]:
            image.set_type(pyvips.GValue.gint_type, "orientation", 1)
            image.set_type(pyvips.GValue.gstr_type, "exif-ifd0-Orientation", "1")
    else:
        image = image.copy(xres=72 / 25.4, yres=72 / 25.4)
    if not keep and fmt != "bmp":
        options = {"keep": 0}
    else:
        options = {}
    bands, bits = meta["channels"], meta["bitDepth"]
    color = meta["colorSpace"]
    if fmt in ("jpeg", "bmp", "webp") and meta["dtype"] != "uint8":
        raise EngineError("UNSUPPORTED_FORMAT", f"{fmt} cannot preserve {bits}-bit pixels")
    if fmt == "png" and (meta["dtype"] not in ("uint8", "uint16")
                         or color not in ("b-w", "grey16", "srgb", "rgb16", "rgb")
                         or bands not in (1, 2, 3, 4)):
        raise EngineError("UNSUPPORTED_FORMAT", "PNG requires unsigned grayscale or RGB pixels")
    if fmt in ("jpeg", "bmp") and meta["alpha"]:
        raise EngineError("UNSUPPORTED_FORMAT", f"{fmt} cannot preserve alpha")
    if fmt == "tiff" or fmt == "bigtiff":
        compression = "deflate" if compression is None else compression
        if compression not in ("none", "lzw", "deflate", "packbits", "zstd", "jpeg"):
            raise invalid("Unsupported TIFF compression")
        if compression == "jpeg" and (bits != 8 or meta["alpha"]):
            raise EngineError("UNSUPPORTED_FORMAT", "JPEG-in-TIFF requires 8-bit pixels without alpha")
        image.tiffsave(str(path), tile=True, compression=compression, Q=quality,
                       bigtiff=(fmt == "bigtiff" or meta["estimatedDecodedBytes"] >= 2**32 - 2**26),
                       **options)
    elif fmt == "png":
        compression = 6 if compression is None else integer(compression, "compression")
        if compression > 9:
            raise invalid("PNG compression must be 0–9")
        image.pngsave(str(path), compression=compression, bitdepth=bits, **options)
    elif compression is not None:
        raise invalid(f"compression is unsupported for {fmt}")
    elif fmt == "jpeg":
        if color not in ("srgb", "rgb", "b-w", "cmyk"):
            warnings_list.append("JPEG converts the working color space")
        image.jpegsave(str(path), Q=quality, **options)
    elif fmt == "webp":
        if color not in ("srgb", "rgb") or bands not in (3, 4):
            warnings_list.append("WebP converts the working color space to RGB")
        if (image.width > 16383 or image.height > 16383):
            raise EngineError("UNSUPPORTED_FORMAT", "WebP dimensions cannot exceed 16383 pixels")
        image.webpsave(str(path), Q=quality, lossless=True, **options)
    else:
        if bands not in (1, 3) or color not in ("b-w", "srgb", "rgb"):
            raise EngineError("UNSUPPORTED_FORMAT", "BMP requires grayscale or RGB pixels")
        bmp = Image.frombytes("L" if bands == 1 else "RGB", (image.width, image.height),
                              bytes(image.write_to_memory()))
        bmp.save(path, format="BMP", dpi=(image.xres * 25.4, image.yres * 25.4))
    return warnings_list


def write_raw(path, version, store, task):
    meta = version.meta
    stride = meta["width"] * meta["channels"] * np.dtype(meta["dtype"]).itemsize
    rows = max(1, min(store.size, (32 << 20) // stride))
    with path.open("wb") as stream:
        for y in range(0, meta["height"], rows):
            task.check()
            pixels = store.read(version, (0, y, meta["width"], min(rows, meta["height"] - y)),
                                cache=False)
            stream.write(memoryview(pixels).cast("B"))


def publish_new(source, destination):
    if os.name == "nt":
        os.rename(source, destination)
    else:
        os.link(source, destination)


def encode_pending(version, store, raw_path, pending, fmt, params, task):
    write_raw(raw_path, version, store, task)
    meta = version.meta
    image = pyvips.Image.rawload(str(raw_path), meta["width"], meta["height"], meta["channels"],
                                 format=meta["pixelFormat"], interpretation=meta["colorSpace"])
    image = image.copy(xres=meta["dpiX"] / 25.4, yres=meta["dpiY"] / 25.4)
    notes = encode(image, pending, fmt, params, meta)
    del image
    validated, saved_meta, _ = load(pending, 0)
    if any(saved_meta[key] != meta[key] for key in ("width", "height", "dtype", "alpha")):
        raise EngineError("IO_ERROR", "Encoded image dimensions, pixel type or alpha do not match")
    validated.avg()
    del validated
    with pending.open("r+b") as stream:
        os.fsync(stream.fileno())
    return notes


def save(version, store, raw_path, output, params, task, source=None, fingerprint=None,
         prepare=encode_pending):
    fmt = image_format(params.get("format", output.suffix.lstrip(".")))
    overwrite = flag(params, "overwrite")
    if source == output:
        check_source(source, fingerprint)
    if output.exists() and not overwrite:
        raise invalid(f"Output already exists: {output}")
    pending = output.parent / f".pipe-{uuid4().hex}.{fmt}"
    with pending.open("xb"):
        pass
    try:
        notes = prepare(version, store, raw_path, pending, fmt, params, task)
        with task.commit():
            if source == output:
                check_source(source, fingerprint)
            if overwrite:
                os.replace(pending, output)
            else:
                try:
                    publish_new(pending, output)
                except FileExistsError as error:
                    raise invalid(f"Output already exists: {output}") from error
        return {"path": str(output), "warnings": notes}
    finally:
        pending.unlink(missing_ok=True)
        raw_path.unlink(missing_ok=True)
