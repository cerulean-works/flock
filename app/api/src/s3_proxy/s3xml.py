"""Reading and writing the S3 server's XML bodies."""

import xml.etree.ElementTree as ET

NS = "http://s3.amazonaws.com/doc/2006-03-01/"
ET.register_namespace("", NS)


def local(tag: str) -> str:
    return tag.rpartition("}")[2]


def dump(root: ET.Element) -> bytes:
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root)


def parse_error(body: bytes) -> tuple[str, str] | None:
    """(code, message) of an upstream error body, if it is one."""
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return None
    if local(root.tag) != "Error":
        return None
    code = root.findtext("Code") or root.findtext(f"{{{NS}}}Code") or "InternalError"
    message = root.findtext("Message") or root.findtext(f"{{{NS}}}Message") or ""
    return code, message
