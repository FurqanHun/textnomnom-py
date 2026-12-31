import hashlib
import logging
import os
import shutil
from dataclasses import dataclass, field
from io import BytesIO
from typing import Callable, List, Optional, Sequence, Set, Tuple

from PyPDF2 import PdfReader
from PyPDF2.generic import ArrayObject


def _get_image_xobjects(page):
    """Yield (name, xobject) for image XObjects on a page."""
    try:
        resources = page.get('/Resources')
        if hasattr(resources, 'get_object'):
            resources = resources.get_object()
        if not resources:
            return []
        xobject = resources.get('/XObject')
        if hasattr(xobject, 'get_object'):
            xobject = xobject.get_object()
        if not xobject:
            return []
        items = []
        for name in xobject:
            obj = xobject[name]
            if hasattr(obj, 'get_object'):
                obj = obj.get_object()
            try:
                if obj.get('/Subtype') == '/Image':
                    items.append((name, obj))
            except Exception:
                continue
        return items
    except Exception:
        return []


@dataclass
class PageSelectionError(ValueError):
    message: str

    def __str__(self) -> str:
        return self.message


@dataclass
class OperationResult:
    output_paths: List[str] = field(default_factory=list)
    failures: List[str] = field(default_factory=list)
    skipped: List[str] = field(default_factory=list)


def parse_page_selection(selection: Optional[str], total_pages: int) -> List[int]:
    """
    Parse a user page selection into sorted 1-based page numbers.

    Supported forms:
    - None / "" / "all": all pages
    - "3": single page
    - "2-10": inclusive range
    - "1,3,5-7": comma-separated mix
    """
    if total_pages < 1:
        raise PageSelectionError("The PDF contains no pages.")

    if selection is None:
        return list(range(1, total_pages + 1))

    raw = selection.strip().lower()
    if not raw or raw == "all":
        return list(range(1, total_pages + 1))

    selected: Set[int] = set()
    tokens = [t.strip() for t in raw.split(",")]
    if any(not t for t in tokens):
        raise PageSelectionError(
            f"Invalid page selection '{selection}': empty values are not allowed."
        )

    for token in tokens:
        if "-" in token:
            parts = token.split("-")
            if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
                raise PageSelectionError(
                    f"Invalid page range '{token}' in '{selection}'. Use start-end (e.g. 2-10)."
                )
            start_s, end_s = parts[0].strip(), parts[1].strip()
            if not start_s.isdigit() or not end_s.isdigit():
                raise PageSelectionError(
                    f"Invalid page range '{token}' in '{selection}': page numbers must be integers."
                )
            start, end = int(start_s), int(end_s)
            if start < 1 or end < 1:
                raise PageSelectionError(
                    f"Invalid page range '{token}': page numbers must be >= 1."
                )
            if start > end:
                raise PageSelectionError(
                    f"Invalid page range '{token}': start must be <= end."
                )
            if end > total_pages:
                raise PageSelectionError(
                    f"Page {end} is out of bounds for a PDF with {total_pages} page(s)."
                )
            for p in range(start, end + 1):
                selected.add(p)
        else:
            if not token.isdigit():
                raise PageSelectionError(
                    f"Invalid page value '{token}' in '{selection}': use integers, ranges, or commas."
                )
            page = int(token)
            if page < 1:
                raise PageSelectionError("Page numbers must be >= 1.")
            if page > total_pages:
                raise PageSelectionError(
                    f"Page {page} is out of bounds for a PDF with {total_pages} page(s)."
                )
            selected.add(page)

    return sorted(selected)


def _safe_stem(path: str) -> str:
    stem = os.path.splitext(os.path.basename(path))[0].strip()
    if not stem:
        stem = "document"
    cleaned = []
    for ch in stem:
        if ch.isalnum() or ch in ("-", "_", "."):
            cleaned.append(ch)
        elif ch.isspace():
            cleaned.append("_")
        else:
            cleaned.append("_")
    result = "".join(cleaned).strip("._")
    return result or "document"


def ensure_output_dir(output_dir: str) -> str:
    os.makedirs(output_dir, exist_ok=True)
    if not os.path.isdir(output_dir):
        raise OSError(f"Output path is not a directory: {output_dir}")
    return output_dir


def resolve_collision(path: str) -> str:
    """Return a non-existing path by appending a numeric suffix if needed."""
    if not os.path.exists(path):
        return path
    root, ext = os.path.splitext(path)
    counter = 1
    while True:
        candidate = f"{root}_{counter}{ext}"
        if not os.path.exists(candidate):
            return candidate
        counter += 1


def _open_pdf_reader(file_path: str) -> PdfReader:
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"PDF file not found: {file_path}")
    if not os.path.isfile(file_path):
        raise ValueError(f"Not a file: {file_path}")

    with open(file_path, "rb") as f:
        header = f.read(5)
    if header != b"%PDF-":
        raise ValueError(f"File is not a valid PDF: {file_path}")

    reader = PdfReader(file_path, strict=False)
    if getattr(reader, "is_encrypted", False):
        try:
            decrypted = reader.decrypt("")
        except Exception as e:
            raise PermissionError(
                f"PDF is encrypted and could not be opened without a password: {file_path}"
            ) from e
        # decrypt() returns 0/False when unsuccessful in PyPDF2
        if not decrypted:
            raise PermissionError(
                f"PDF is encrypted and requires a password: {file_path}"
            )
    # Force page access check early for obviously broken PDFs.
    _ = len(reader.pages)
    return reader


def _normalize_format(fmt: str) -> str:
    fmt_norm = (fmt or "").strip().lower()
    if fmt_norm in ("jpg", "jpeg"):
        return "jpeg"
    if fmt_norm == "png":
        return "png"
    raise ValueError(f"Unsupported image format '{fmt}'. Supported formats: png, jpg.")


def _format_extension(fmt: str) -> str:
    return ".jpg" if _normalize_format(fmt) == "jpeg" else ".png"


def _image_extension_from_filter(xobj: dict) -> str:
    filt = xobj.get("/Filter")
    if isinstance(filt, ArrayObject):
        filt = filt[0] if filt else None
    if filt == "/DCTDecode":
        return ".jpg"
    if filt == "/JPXDecode":
        return ".jp2"
    if filt == "/JBIG2Decode":
        return ".jbig2"
    if filt == "/CCITTFaxDecode":
        return ".tiff"
    # /FlateDecode, /LZWDecode, or no filter: preserve as PNG via PyPDF2's decoding path.
    return ".png"


def _resolve_colorspace(colorspace):
    """Resolve a PDF colorspace to (mode, components, base_colorspace_name)."""
    if colorspace is None:
        return None, None, None
    if hasattr(colorspace, "get_object"):
        colorspace = colorspace.get_object()

    if isinstance(colorspace, ArrayObject) and len(colorspace) > 0:
        cs_name = str(colorspace[0])
        if cs_name == "/ICCBased" and len(colorspace) > 1:
            icc = colorspace[1]
            if hasattr(icc, "get_object"):
                icc = icc.get_object()
            n = None
            try:
                n = int(icc.get("/N", 0))
            except Exception:
                n = None
            alternate = icc.get("/Alternate") if hasattr(icc, "get") else None
            if alternate:
                mode, comps, _ = _resolve_colorspace(alternate)
                if mode:
                    return mode, comps, cs_name
            mode_map = {1: ("L", 1), 3: ("RGB", 3), 4: ("CMYK", 4)}
            if n in mode_map:
                return mode_map[n][0], mode_map[n][1], cs_name
            return "RGB", 3, cs_name
        if cs_name == "/Indexed" and len(colorspace) > 1:
            base = colorspace[1]
            # palette may be colorspace[3]
            mode, comps, _ = _resolve_colorspace(base)
            return (mode or "RGB", comps or 3, cs_name)
        if cs_name == "/DeviceN" and len(colorspace) > 1:
            # Try to infer from alternate colorspace
            if len(colorspace) > 2:
                alt = colorspace[2]
                mode, comps, _ = _resolve_colorspace(alt)
                if mode:
                    return mode, comps, cs_name
            # Fallback: guess from number of names
            try:
                names = colorspace[1]
                n = len(names) if hasattr(names, "__len__") else 0
                if n == 1:
                    return "L", 1, cs_name
                if n == 4:
                    return "CMYK", 4, cs_name
                if n == 3:
                    return "RGB", 3, cs_name
            except Exception:
                pass
            return "RGB", 3, cs_name
        if cs_name == "/CalRGB":
            return "RGB", 3, cs_name
        if cs_name == "/CalGray":
            return "L", 1, cs_name
        if cs_name == "/Separation" and len(colorspace) > 2:
            alt = colorspace[2]
            mode, comps, _ = _resolve_colorspace(alt)
            if mode:
                return mode, comps, cs_name
            return "L", 1, cs_name
        return None, None, cs_name

    cs_name = str(colorspace)
    simple = {
        "/DeviceRGB": ("RGB", 3),
        "/DeviceGray": ("L", 1),
        "/DeviceCMYK": ("CMYK", 4),
        "/CalRGB": ("RGB", 3),
        "/CalGray": ("L", 1),
    }
    if cs_name in simple:
        mode, comps = simple[cs_name]
        return mode, comps, cs_name
    return None, None, cs_name


def _manual_decode_image_stream(xobj, raw_bytes: Optional[bytes]) -> bytes:
    """Best-effort manual decode for image streams when PyPDF2's get_data() fails."""
    if not raw_bytes:
        raise ValueError("No raw image stream bytes available")

    filt = xobj.get("/Filter")
    if isinstance(filt, ArrayObject):
        filters = [str(f) for f in filt]
    elif filt is None:
        filters = []
    else:
        filters = [str(filt)]

    data = bytes(raw_bytes)
    # Most image streams use a single FlateDecode filter.
    for f in filters:
        if f == "/FlateDecode":
            import zlib
            data = zlib.decompress(data)
        elif f in ("/ASCIIHexDecode", "/AHx"):
            from PyPDF2.filters import ASCIIHexDecode
            data = ASCIIHexDecode.decode(data)
        elif f in ("/ASCII85Decode", "/A85"):
            from PyPDF2.filters import ASCII85Decode
            data = ASCII85Decode.decode(data)
        elif f == "/LZWDecode":
            from PyPDF2.filters import LZWDecode
            data = LZWDecode.decode(data)
        elif f in ("/RunLengthDecode", "/RL"):
            from PyPDF2.filters import RunLengthDecode
            data = RunLengthDecode.decode(data)
        elif f == "/DCTDecode":
            return data
        else:
            raise ValueError(f"Unsupported manual filter decode: {f}")

    decode_parms = xobj.get("/DecodeParms") or xobj.get("/DP")
    if isinstance(decode_parms, ArrayObject):
        decode_parms = decode_parms[0] if len(decode_parms) > 0 else None
    if hasattr(decode_parms, "get_object"):
        decode_parms = decode_parms.get_object()

    predictor = 1
    columns = 1
    colors = 1
    bpc = int(xobj.get("/BitsPerComponent", 8) or 8)
    if isinstance(decode_parms, dict) or hasattr(decode_parms, "get"):
        try:
            predictor = int(decode_parms.get("/Predictor", 1) or 1)
        except Exception:
            predictor = 1
        try:
            columns = int(decode_parms.get("/Columns", 1) or 1)
        except Exception:
            columns = 1
        try:
            colors = int(decode_parms.get("/Colors", 1) or 1)
        except Exception:
            colors = 1
        try:
            bpc = int(decode_parms.get("/BitsPerComponent", bpc) or bpc)
        except Exception:
            pass

    if predictor == 1:
        return data

    # PNG predictors (10-15): each row prefixed by filter byte
    if 10 <= predictor <= 15:
        import math
        row_bytes = math.ceil(columns * colors * bpc / 8)
        stride = row_bytes + 1
        if len(data) % stride != 0:
            raise ValueError(f"PNG predictor data length {len(data)} is not divisible by stride {stride}")
        rows = len(data) // stride
        out = bytearray(rows * row_bytes)

        def paeth(a, b, c):
            p = a + b - c
            pa = abs(p - a)
            pb = abs(p - b)
            pc = abs(p - c)
            if pa <= pb and pa <= pc:
                return a
            if pb <= pc:
                return b
            return c

        prev_row = bytearray(row_bytes)
        for row in range(rows):
            in_off = row * stride
            filt_byte = data[in_off]
            row_in = data[in_off + 1: in_off + 1 + row_bytes]
            out_off = row * row_bytes
            if filt_byte == 0:  # None
                out[out_off:out_off + row_bytes] = row_in
            elif filt_byte == 1:  # Sub
                for i in range(row_bytes):
                    left = out[out_off + i - 1] if i >= 1 else 0
                    out[out_off + i] = (row_in[i] + left) & 0xFF
            elif filt_byte == 2:  # Up
                for i in range(row_bytes):
                    out[out_off + i] = (row_in[i] + prev_row[i]) & 0xFF
            elif filt_byte == 3:  # Average
                for i in range(row_bytes):
                    left = out[out_off + i - 1] if i >= 1 else 0
                    up = prev_row[i]
                    out[out_off + i] = (row_in[i] + ((left + up) // 2)) & 0xFF
            elif filt_byte == 4:  # Paeth
                for i in range(row_bytes):
                    left = out[out_off + i - 1] if i >= 1 else 0
                    up = prev_row[i]
                    up_left = prev_row[i - 1] if i >= 1 else 0
                    out[out_off + i] = (row_in[i] + paeth(left, up, up_left)) & 0xFF
            else:
                raise ValueError(f"Unsupported PNG predictor filter byte: {filt_byte}")
            prev_row = out[out_off:out_off + row_bytes]
        return bytes(out)

    # TIFF predictor (2) not implemented manually; let caller fail/fallback
    raise ValueError(f"Unsupported predictor: {predictor}")


def _decode_image_to_png(xobj, data: bytes) -> bytes:
    """Decode raw PDF image sample data to PNG bytes using Pillow."""
    from PIL import Image

    width = int(xobj.get("/Width"))
    height = int(xobj.get("/Height"))
    size = (width, height)

    colorspace = xobj.get("/ColorSpace")
    mode, components, cs_name = _resolve_colorspace(colorspace)

    bpc = 8
    try:
        bpc_val = xobj.get("/BitsPerComponent", 8)
        bpc = int(bpc_val) if bpc_val is not None else 8
    except Exception:
        bpc = 8

    if bool(xobj.get("/ImageMask")):
        mode = "1"
        components = 1
        bpc = 1

    if mode is None or components is None:
        pixel_count = width * height
        if bpc == 8 and pixel_count > 0:
            ratio = len(data) / pixel_count
            if abs(ratio - 1) < 0.01:
                mode, components = "L", 1
            elif abs(ratio - 3) < 0.01:
                mode, components = "RGB", 3
            elif abs(ratio - 4) < 0.01:
                # Could be CMYK or RGBA; prefer CMYK for PDF
                mode, components = "CMYK", 4
        if mode is None:
            mode, components = "RGB", 3

    # Let Pillow unpack 1-bit pixels where it can.
    if bpc == 1 and not bool(xobj.get("/ImageMask")):
        try:
            img = Image.frombytes("1", size, data)
            img = img.convert("L")
            buf = BytesIO()
            img.save(buf, format="PNG")
            return buf.getvalue()
        except Exception:
            pass

    # If row padding exists (common for 1-bit or odd widths), try to account for it.
    expected = width * height * components * max(1, bpc // 8)
    padded_img = None
    if bpc == 8 and len(data) != expected and height > 0:
        row_bytes = width * components
        padded_row = ((row_bytes + 3) // 4) * 4
        if padded_row * height == len(data):
            try:
                padded_img = Image.frombytes(mode, size, data, "raw", mode, padded_row, 0)
            except Exception:
                padded_img = None
        if padded_img is None and len(data) % height == 0:
            stride = len(data) // height
            try:
                padded_img = Image.frombytes(mode, size, data, "raw", mode, stride, 0)
            except Exception:
                padded_img = None
        if padded_img is None:
            for m, comps in (("L", 1), ("RGB", 3), ("RGBA", 4), ("CMYK", 4)):
                rb = width * comps
                pr = ((rb + 3) // 4) * 4
                if pr * height == len(data):
                    try:
                        padded_img = Image.frombytes(m, size, data, "raw", m, pr, 0)
                        mode = m
                        components = comps
                        break
                    except Exception:
                        continue
                if len(data) % height == 0:
                    stride = len(data) // height
                    if stride >= width * comps:
                        try:
                            padded_img = Image.frombytes(m, size, data, "raw", m, stride, 0)
                            mode = m
                            components = comps
                            break
                        except Exception:
                            continue

    if padded_img is not None:
        img = padded_img
        images_to_try = [(img, mode)]
    else:
        images_to_try = []

    attempts = [(mode, components)]
    if bpc == 8 and len(data) == width * height * 1:
        attempts.extend([("L", 1)])
    if bpc == 8 and len(data) == width * height * 3:
        attempts.extend([("RGB", 3)])
    if bpc == 8 and len(data) == width * height * 4:
        attempts.extend([("CMYK", 4), ("RGBA", 4)])

    last_err = None
    attempt_modes = []
    if images_to_try:
        attempt_modes.append(("__padded__", None))
    for m, c in attempts:
        if (m, c) not in attempt_modes:
            attempt_modes.append((m, c))

    for m, _c in attempt_modes:
        try:
            if m == "__padded__":
                img = images_to_try[0][0]
            else:
                img = Image.frombytes(m, size, data)

            if isinstance(colorspace, ArrayObject) and len(colorspace) > 0 and str(colorspace[0]) == "/Indexed":
                try:
                    from PyPDF2.generic import ByteStringObject
                    lookup = colorspace[3] if len(colorspace) > 3 else None
                    if hasattr(lookup, "get_object"):
                        lookup = lookup.get_object()
                    if isinstance(lookup, (bytes, bytearray, ByteStringObject)):
                        lut = bytes(lookup)
                        base = colorspace[1]
                        if hasattr(base, "get_object"):
                            base = base.get_object()
                        base_name = str(base[0]) if isinstance(base, ArrayObject) and len(base) > 0 else str(base)
                        if img.mode != "P":
                            img = img.convert("P")
                        img.putpalette(list(lut))
                        if base_name in ("/DeviceGray", "/CalGray"):
                            img = img.convert("L")
                        else:
                            img = img.convert("RGB")
                except Exception:
                    if img.mode == "P":
                        img = img.convert("RGB")

            smask = xobj.get("/SMask")
            if smask:
                try:
                    if hasattr(smask, "get_object"):
                        smask = smask.get_object()
                    smask_data = smask.get_data()
                    sw = int(smask.get("/Width", width))
                    sh = int(smask.get("/Height", height))
                    alpha = None
                    try:
                        alpha = Image.frombytes("L", (sw, sh), smask_data)
                    except Exception:
                        if sh > 0 and len(smask_data) % sh == 0:
                            astride = len(smask_data) // sh
                            alpha = Image.frombytes("L", (sw, sh), smask_data, "raw", "L", astride, 0)
                        else:
                            raise
                    if alpha.size != img.size:
                        alpha = alpha.resize(img.size)
                    if img.mode == "CMYK":
                        img = img.convert("RGB")
                    if img.mode != "RGBA":
                        img = img.convert("RGBA")
                    img.putalpha(alpha)
                except Exception:
                    pass

            if img.mode == "CMYK":
                img = img.convert("RGB")
            if img.mode == "P":
                img = img.convert("RGB")
            if img.mode == "1":
                img = img.convert("L")

            buf = BytesIO()
            img.save(buf, format="PNG")
            return buf.getvalue()
        except Exception as e:
            last_err = e
            continue

    if last_err:
        raise last_err
    raise ValueError("Could not decode image data")


def _extract_image_bytes(xobj) -> Tuple[str, bytes]:
    """
    Extract image bytes, preserving original encoded bytes when safe.

    For JPEG/JP2/JBIG2 we return the raw stream when possible to preserve
    original quality/encoding. For other filters we rely on PyPDF2's image
    decoding which produces a PNG.
    """
    filt = xobj.get("/Filter")
    if isinstance(filt, ArrayObject):
        # Common case: single filter wrapped in array.
        filt_name = filt[0] if len(filt) > 0 else None
    else:
        filt_name = filt

    # Preserve original encoded bytes for formats that map cleanly to files.
    if filt_name in ("/DCTDecode", "/JPXDecode", "/JBIG2Decode"):
        ext = _image_extension_from_filter(xobj)
        data = xobj._data  # raw encoded stream
        if isinstance(data, (bytes, bytearray)) and data:
            return ext, bytes(data)
        data = xobj.get_data()
        return ext, bytes(data)

    # For CCITT, prefer raw bytes with tiff extension where possible.
    if filt_name == "/CCITTFaxDecode":
        data = xobj._data
        if isinstance(data, (bytes, bytearray)) and data:
            return ".tiff", bytes(data)

    # Let PyPDF2 decode common filters before attempting manual decoding.
    from PyPDF2.filters import _xobj_to_image

    try:
        extension, data = _xobj_to_image(xobj)
        if extension:
            return extension, data
    except Exception:
        extension, data = None, None

    # PyPDF2 fails on array filters and uncommon colorspaces; decode manually.
    raw = getattr(xobj, "_data", None)
    raw_bytes = bytes(raw) if isinstance(raw, (bytes, bytearray)) and raw else None

    if data is None:
        try:
            data = xobj.get_data()
        except Exception:
            # PyPDF2 get_data() fails on PNG-predictor image streams.
            try:
                data = _manual_decode_image_stream(xobj, raw_bytes)
            except Exception:
                # Last resort: try raw stream bytes; sometimes usable for passthrough formats.
                if raw_bytes:
                    data = raw_bytes
                else:
                    raise

    # Magic-bytes passthrough (some PDFs store already-encoded image bytes)
    if isinstance(data, (bytes, bytearray)):
        if data[:3] == b"\xff\xd8\xff":
            return ".jpg", bytes(data)
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            return ".png", bytes(data)
        if data[:4] in (b"II*\x00", b"MM\x00*"):
            return ".tiff", bytes(data)
        if data[:4] == b"\x00\x00\x00\x0c" and data[4:8] == b"jP  ":
            return ".jp2", bytes(data)

    try:
        png_bytes = _decode_image_to_png(xobj, data)
        return ".png", png_bytes
    except Exception as decode_err:
        # Last fallback: PyPDF2's image helper handles some masks and filters.
        try:
            from PyPDF2._page import _xobj_to_image as _pypdf_xobj_to_image
            ext, out = _pypdf_xobj_to_image(xobj)
            if out:
                return ext or ".bin", out
        except Exception:
            pass
        candidate_datas = [data]
        if raw_bytes and raw_bytes != data:
            candidate_datas.append(raw_bytes)
        for candidate in candidate_datas:
            try:
                from PIL import Image
                width = int(xobj.get("/Width"))
                height = int(xobj.get("/Height"))
                for mode, comps in (("L", 1), ("RGB", 3), ("CMYK", 4), ("RGBA", 4)):
                    expected = width * height * comps
                    if len(candidate) == expected:
                        img = Image.frombytes(mode, (width, height), candidate)
                        if mode == "CMYK":
                            img = img.convert("RGB")
                        buf = BytesIO()
                        img.save(buf, format="PNG")
                        return ".png", buf.getvalue()
                if height > 0 and len(candidate) % height == 0:
                    stride = len(candidate) // height
                    for mode in ("L", "RGB", "RGBA", "CMYK"):
                        comps = 1 if mode == "L" else 4 if mode in ("CMYK", "RGBA") else 3
                        if stride >= width * comps:
                            img = Image.frombytes(mode, (width, height), candidate, "raw", mode, stride, 0)
                            if mode == "CMYK":
                                img = img.convert("RGB")
                            buf = BytesIO()
                            img.save(buf, format="PNG")
                            return ".png", buf.getvalue()
            except Exception:
                pass
        raise RuntimeError(f"Could not decode PDF image stream: {decode_err}") from decode_err


def _xobject_id(xobj) -> Optional[int]:
    # PyPDF2 indirect objects usually expose .idnum.
    try:
        if hasattr(xobj, "idnum") and xobj.idnum:
            return int(xobj.idnum)
    except Exception:
        pass
    try:
        return id(xobj)
    except Exception:
        return None


def extract_embedded_images(
    file_path: str,
    output_dir: str,
    pages: Optional[Sequence[int]] = None,
    page_selection: Optional[str] = None,
    overwrite: bool = False,
    dedupe: bool = True,
    callback: Optional[Callable[[int], None]] = None,
) -> OperationResult:
    """
    Extract embedded image XObjects from a PDF.

    Args:
        file_path: Input PDF path.
        output_dir: Directory to write images to.
        pages: Optional explicit 1-based page numbers.
        page_selection: Optional selection string (used when pages is None).
        overwrite: If False, collisions get numeric suffixes.
        dedupe: Skip repeated/shared image objects across selected pages.
        callback: Called with 1 after each processed page.
    """
    reader = _open_pdf_reader(file_path)
    total_pages = len(reader.pages)
    selected_pages = list(pages) if pages is not None else parse_page_selection(page_selection, total_pages)
    for p in selected_pages:
        if p < 1 or p > total_pages:
            raise PageSelectionError(
                f"Page {p} is out of bounds for a PDF with {total_pages} page(s)."
            )

    ensure_output_dir(output_dir)
    stem = _safe_stem(file_path)
    result = OperationResult()
    seen_object_ids: Set[int] = set()
    seen_hashes: Set[str] = set()

    for page_num in selected_pages:
        try:
            page = reader.pages[page_num - 1]
            xobjects = _get_image_xobjects(page)
            image_index = 0
            page_had_images = False

            for name, xobj in xobjects:
                try:
                    if hasattr(xobj, "get_object"):
                        xobj = xobj.get_object()
                    subtype = xobj.get("/Subtype")
                    if subtype != "/Image":
                        continue
                    page_had_images = True

                    obj_id = _xobject_id(xobj)
                    if dedupe and obj_id is not None and obj_id in seen_object_ids:
                        result.skipped.append(
                            f"page {page_num} object {name}: duplicate shared image object"
                        )
                        continue

                    ext, data = _extract_image_bytes(xobj)
                    if not data:
                        result.failures.append(
                            f"page {page_num} object {name}: empty image data"
                        )
                        continue

                    data_hash = hashlib.sha1(data).hexdigest()
                    if dedupe:
                        if obj_id is not None:
                            # If object id was new but bytes are identical, still dedupe by hash.
                            if data_hash in seen_hashes:
                                seen_object_ids.add(obj_id)
                                result.skipped.append(
                                    f"page {page_num} object {name}: duplicate image content"
                                )
                                continue
                        elif data_hash in seen_hashes:
                            result.skipped.append(
                                f"page {page_num} object {name}: duplicate image content"
                            )
                            continue

                    image_index += 1
                    filename = f"{stem}_page{page_num}_img{image_index}{ext}"
                    out_path = os.path.join(output_dir, filename)
                    if not overwrite:
                        out_path = resolve_collision(out_path)

                    with open(out_path, "wb") as f:
                        f.write(data)

                    result.output_paths.append(out_path)
                    if obj_id is not None:
                        seen_object_ids.add(obj_id)
                    seen_hashes.add(data_hash)
                except Exception as e:
                    logging.error(
                        f"Failed to extract image object {name} on page {page_num} from {file_path}: {e}"
                    )
                    result.failures.append(f"page {page_num} object {name}: {e}")

            if not page_had_images:
                logging.info(f"No embedded images found on page {page_num} of {file_path}")

        except Exception as e:
            logging.error(f"Failed to process page {page_num} of {file_path}: {e}")
            result.failures.append(f"page {page_num}: {e}")
        finally:
            if callback:
                callback(1)

    return result


def render_pdf_pages(
    file_path: str,
    output_dir: str,
    pages: Optional[Sequence[int]] = None,
    page_selection: Optional[str] = None,
    dpi: int = 150,
    image_format: str = "png",
    overwrite: bool = False,
    poppler_path: Optional[str] = None,
    callback: Optional[Callable[[int], None]] = None,
) -> OperationResult:
    """
    Render PDF pages to images using pdf2image/poppler.

    Renders each selected page individually to avoid holding the whole document
    in memory.
    """
    if not shutil.which("pdftoppm") and not poppler_path:
        raise FileNotFoundError(
            "Poppler (pdftoppm) is not installed or not in PATH. PDF page rendering requires Poppler."
        )

    if not isinstance(dpi, int) or dpi < 1:
        raise ValueError("DPI must be a positive integer.")

    fmt = _normalize_format(image_format)
    ext = _format_extension(fmt)
    reader = _open_pdf_reader(file_path)
    total_pages = len(reader.pages)
    selected_pages = list(pages) if pages is not None else parse_page_selection(page_selection, total_pages)
    for p in selected_pages:
        if p < 1 or p > total_pages:
            raise PageSelectionError(
                f"Page {p} is out of bounds for a PDF with {total_pages} page(s)."
            )

    ensure_output_dir(output_dir)
    stem = _safe_stem(file_path)
    result = OperationResult()

    # Import locally so extraction works even if pdf2image is unavailable.
    from pdf2image import convert_from_path

    for page_num in selected_pages:
        try:
            images = convert_from_path(
                file_path,
                dpi=dpi,
                first_page=page_num,
                last_page=page_num,
                poppler_path=poppler_path,
            )
            if not images:
                result.failures.append(f"page {page_num}: renderer returned no image")
                continue

            # convert_from_path should return one image for a single-page range.
            for idx, image in enumerate(images, start=1):
                suffix = f"_p{idx}" if len(images) > 1 else ""
                filename = f"{stem}_page{page_num}{suffix}{ext}"
                out_path = os.path.join(output_dir, filename)
                if not overwrite:
                    out_path = resolve_collision(out_path)

                save_kwargs = {}
                if fmt == "jpeg":
                    # JPEG has no alpha; normalize mode.
                    if image.mode not in ("RGB", "L"):
                        image = image.convert("RGB")
                    save_kwargs["quality"] = 95
                    save_kwargs["optimize"] = True
                image.save(out_path, format="JPEG" if fmt == "jpeg" else "PNG", **save_kwargs)
                result.output_paths.append(out_path)
        except Exception as e:
            logging.error(f"Failed to render page {page_num} of {file_path}: {e}")
            result.failures.append(f"page {page_num}: {e}")
        finally:
            if callback:
                callback(1)

    return result


def default_image_output_dir(input_path: str, mode: str) -> str:
    base_dir = os.path.dirname(os.path.abspath(input_path)) or os.getcwd()
    folder = "extracted_images" if mode == "extract" else "rendered_pages"
    return os.path.join(base_dir, folder)
