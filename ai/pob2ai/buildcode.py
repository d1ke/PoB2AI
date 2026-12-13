"""PoB build codes: URL-safe base64 of zlib-compressed build XML."""

from __future__ import annotations

import base64
import binascii
import re
import zlib

_CODE_CHARS = re.compile(r"^[A-Za-z0-9_\-+/=\s]+$")


class BuildCodeError(ValueError):
    pass


def decode_build_code(code: str) -> str:
    """Build code (as shown in PoB's Import/Export tab) -> build XML."""
    compact = re.sub(r"\s+", "", code)
    if not compact or not _CODE_CHARS.match(compact):
        raise BuildCodeError("not a PoB build code")
    compact = compact.replace("-", "+").replace("_", "/")
    compact += "=" * (-len(compact) % 4)
    try:
        raw = base64.b64decode(compact)
        # wbits=47: accept both zlib and gzip headers, like PoB's Inflate()
        xml = zlib.decompress(raw, wbits=47)
    except (binascii.Error, zlib.error) as exc:
        raise BuildCodeError(f"invalid build code: {exc}") from exc
    return xml.decode("utf-8")


def encode_build_code(xml: str) -> str:
    """Build XML -> build code that PoB can import."""
    compressed = zlib.compress(xml.encode("utf-8"), 9)
    return base64.urlsafe_b64encode(compressed).decode("ascii")


def looks_like_xml(text: str) -> bool:
    return text.lstrip().startswith("<")
