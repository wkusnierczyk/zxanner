"""What an output says about how it was made, as XMP."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Final
from xml.sax.saxutils import escape

NAMESPACE: Final = "https://github.com/wkusnierczyk/zxanner/ns/1.0/"
#: The properties of our own, described here once for people and for PDF/A, which demands it.
PROPERTIES: Final = {
    "Preset": "The preset the pages were scanned with",
    "Recipe": "The recipe of each page, by name and version",
    "RecipeHash": "The hash of each page's recipe: equal hashes render equally",
    "Device": "The identifier of the device each page came from",
    "Settings": "The settings each page was scanned with, as JSON",
    "Master": "The SHA-256 of each page's master",
}


def packet(
    *, title: str, created: datetime, tool: str, own: Mapping[str, str], archival: bool
) -> bytes:
    stamp = f"{created:%Y-%m-%dT%H:%M:%S}+00:00"
    parts = [
        '<rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/"'
        ' xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:pdf="http://ns.adobe.com/pdf/1.3/"'
        f' xmlns:zx="{NAMESPACE}">',
        f"<xmp:CreateDate>{stamp}</xmp:CreateDate>",
        f"<xmp:CreatorTool>{escape(tool)}</xmp:CreatorTool>",
    ]
    if title:
        text = f'<rdf:Alt><rdf:li xml:lang="x-default">{escape(title)}</rdf:li></rdf:Alt>'
        parts.append(f"<dc:title>{text}</dc:title>")
    parts += [f"<zx:{name}>{escape(value)}</zx:{name}>" for name, value in own.items() if value]
    parts.append("</rdf:Description>")
    if archival:
        parts.append(_archival())
    body = "\n".join(parts)
    return (
        '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">\n'
        '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        f'{body}\n</rdf:RDF>\n</x:xmpmeta>\n<?xpacket end="w"?>'
    ).encode()


def _archival() -> str:
    described = "".join(
        '<rdf:li rdf:parseType="Resource">'
        f"<pdfaProperty:name>{name}</pdfaProperty:name>"
        "<pdfaProperty:valueType>Text</pdfaProperty:valueType>"
        "<pdfaProperty:category>external</pdfaProperty:category>"
        f"<pdfaProperty:description>{escape(text)}</pdfaProperty:description></rdf:li>"
        for name, text in PROPERTIES.items()
    )
    return (
        '<rdf:Description rdf:about="" xmlns:pdfaid="http://www.aiim.org/pdfa/ns/id/">'
        "<pdfaid:part>2</pdfaid:part><pdfaid:conformance>B</pdfaid:conformance></rdf:Description>\n"
        '<rdf:Description rdf:about=""'
        ' xmlns:pdfaExtension="http://www.aiim.org/pdfa/ns/extension/"'
        ' xmlns:pdfaSchema="http://www.aiim.org/pdfa/ns/schema#"'
        ' xmlns:pdfaProperty="http://www.aiim.org/pdfa/ns/property#">'
        '<pdfaExtension:schemas><rdf:Bag><rdf:li rdf:parseType="Resource">'
        "<pdfaSchema:schema>zxanner</pdfaSchema:schema>"
        f"<pdfaSchema:namespaceURI>{NAMESPACE}</pdfaSchema:namespaceURI>"
        "<pdfaSchema:prefix>zx</pdfaSchema:prefix>"
        f"<pdfaSchema:property><rdf:Seq>{described}</rdf:Seq></pdfaSchema:property>"
        "</rdf:li></rdf:Bag></pdfaExtension:schemas></rdf:Description>"
    )
