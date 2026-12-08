"""清除原始 metadata，並寫入版權與禁止 AI 訓練聲明（EXIF + XMP/IPTC）。"""

from __future__ import annotations

import base64
import io
import struct
from dataclasses import dataclass
from xml.sax.saxutils import escape

from PIL import Image, ImageOps
from PIL.PngImagePlugin import PngInfo

# PLUS 資料探勘詞彙：禁止一切資料探勘，但允許搜尋引擎索引（作品仍可被搜尋到）
PLUS_DMI = "http://ns.useplus.org/ldf/vocab/DMI-PROHIBITED-EXCEPTSEARCHENGINEINDEXING"
NOAI_TOKENS = "noai, noimageai"

EXIF_ARTIST = 0x013B
EXIF_COPYRIGHT = 0x8298
EXIF_SOFTWARE = 0x0131
EXIF_IFD = 0x8769
EXIF_MAKERNOTE = 0x927C
PS_RESOLUTION_INFO = 1005
PS_HEADER = b"Photoshop 3.0\x00"


@dataclass
class Kept:
    """從原檔保留下來、不涉及隱私的資訊。"""

    icc: bytes | None = None
    dpi: tuple | None = None
    software: str | None = None  # EXIF Software
    makernote: bytes | None = None  # 只保留簡短文字型（如 CLIP STUDIO PAINT）
    ps_resolution: bytes | None = None  # Photoshop 區塊中的解析度資訊（resource 1005）

    def to_json(self) -> dict:
        b64 = lambda b: base64.b64encode(b).decode() if b else None  # noqa: E731
        return {
            "icc": b64(self.icc),
            "dpi": list(self.dpi) if self.dpi else None,
            "software": self.software,
            "makernote": b64(self.makernote),
            "ps_resolution": b64(self.ps_resolution),
        }

    @classmethod
    def from_json(cls, d: dict) -> Kept:
        unb64 = lambda s: base64.b64decode(s) if s else None  # noqa: E731
        return cls(
            icc=unb64(d.get("icc")),
            dpi=tuple(d["dpi"]) if d.get("dpi") else None,
            software=d.get("software"),
            makernote=unb64(d.get("makernote")),
            ps_resolution=unb64(d.get("ps_resolution")),
        )


def _text_makernote(value) -> bytes | None:
    """繪圖軟體會在 MakerNote 寫軟體名稱；相機則寫入可能含序號的二進位資料，後者一律丟棄。"""
    if isinstance(value, str):
        value = value.encode("latin-1", "ignore")
    if not isinstance(value, (bytes, bytearray)) or not 0 < len(value) <= 64:
        return None
    text = bytes(value).rstrip(b"\x00")
    return bytes(value) if text and all(32 <= c < 127 for c in text) else None


def _jpeg_ps_resolution(data: bytes) -> bytes | None:
    """從 JPEG 的 APP13（Photoshop IRB）只取出 resource 1005 的原始資料。"""
    if data[:2] != b"\xff\xd8":
        return None
    i = 2
    while i + 4 <= len(data) and data[i] == 0xFF:
        marker = data[i + 1]
        if marker in (0xD9, 0xDA):  # EOI / 開始影像資料
            break
        length = struct.unpack(">H", data[i + 2 : i + 4])[0]
        seg = data[i + 4 : i + 2 + length]
        if marker == 0xED and seg.startswith(PS_HEADER):
            j = len(PS_HEADER)
            while j + 12 <= len(seg) and seg[j : j + 4] == b"8BIM":
                rid = struct.unpack(">H", seg[j + 4 : j + 6])[0]
                name_len = seg[j + 6]
                j += 6 + 1 + name_len + ((1 + name_len) % 2)  # Pascal 字串補齊到偶數
                size = struct.unpack(">I", seg[j : j + 4])[0]
                body = seg[j + 4 : j + 4 + size]
                if rid == PS_RESOLUTION_INFO and size == 16:
                    return bytes(body)
                j += 4 + size + (size % 2)
        i += 2 + length
    return None


def load_clean(path, *, keep_software: bool = True, keep_resolution_block: bool = True) -> tuple[Image.Image, Kept]:
    """讀取圖片並丟棄所有 metadata，只保留像素與 Kept 裡列出的非隱私資訊。

    EXIF 方向會先套用到像素上，避免清除後圖片轉向。
    """
    kept = Kept()
    with Image.open(path) as src:
        src.load()
        kept.icc = src.info.get("icc_profile")
        dpi = src.info.get("dpi")
        if dpi:
            kept.dpi = (round(dpi[0]), round(dpi[1]))
        if keep_software:
            ex = src.getexif()
            sw = ex.get(EXIF_SOFTWARE)
            if isinstance(sw, str) and sw.strip() and sw.isascii():
                kept.software = sw.strip("\x00 ")
            kept.makernote = _text_makernote(ex.get_ifd(EXIF_IFD).get(EXIF_MAKERNOTE))
        if keep_resolution_block and src.format == "JPEG":
            with open(path, "rb") as f:
                kept.ps_resolution = _jpeg_ps_resolution(f.read())
        img = ImageOps.exif_transpose(src)
        has_alpha = img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info)
        img = img.convert("RGBA" if has_alpha else "RGB")
    # 新建一張乾淨的圖，確保 info 裡沒有殘留任何 metadata
    clean = Image.new(img.mode, img.size)
    clean.paste(img)
    return clean, kept


def build_xmp(*, artist: str, copyright: str, url: str, title: str, watermark_id: str | None) -> bytes:
    a, c, t = escape(artist), escape(copyright), escape(title)
    web = f"<xmpRights:WebStatement>{escape(url)}</xmpRights:WebStatement>" if url else ""
    wm = (
        f"<artveil:WatermarkID>{escape(watermark_id)}</artveil:WatermarkID>" if watermark_id else ""
    )
    return f"""<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about=""
    xmlns:dc="http://purl.org/dc/elements/1.1/"
    xmlns:xmpRights="http://ns.adobe.com/xap/1.0/rights/"
    xmlns:photoshop="http://ns.adobe.com/photoshop/1.0/"
    xmlns:plus="http://ns.useplus.org/ldf/xmp/1.0/"
    xmlns:artveil="urn:artveil:ns:1.0:">
   <dc:title><rdf:Alt><rdf:li xml:lang="x-default">{t}</rdf:li></rdf:Alt></dc:title>
   <dc:creator><rdf:Seq><rdf:li>{a}</rdf:li></rdf:Seq></dc:creator>
   <dc:rights><rdf:Alt><rdf:li xml:lang="x-default">{c}</rdf:li></rdf:Alt></dc:rights>
   <photoshop:Credit>{a}</photoshop:Credit>
   <xmpRights:Marked>True</xmpRights:Marked>
   <xmpRights:UsageTerms><rdf:Alt><rdf:li xml:lang="x-default">{c} Use of this work for AI/ML training, data mining or generative AI is prohibited ({NOAI_TOKENS}).</rdf:li></rdf:Alt></xmpRights:UsageTerms>
   {web}
   <plus:DataMining>{PLUS_DMI}</plus:DataMining>
   <plus:OtherConstraints><rdf:Alt><rdf:li xml:lang="x-default">{NOAI_TOKENS}</rdf:li></rdf:Alt></plus:OtherConstraints>
   {wm}
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>
<?xpacket end="w"?>""".encode("utf-8")


def encode(
    img: Image.Image,
    fmt: str,
    *,
    kept: Kept,
    xmp: bytes,
    artist: str,
    copyright: str,
    jpeg_quality: int,
) -> bytes:
    """把圖片編碼成最終格式，只寫入我們自己的 metadata。"""
    exif = Image.Exif()
    # EXIF 字串欄位規定是 ASCII；含中文等字元時只寫在 XMP（XMP 支援 Unicode）
    for tag, value in ((EXIF_ARTIST, artist), (EXIF_COPYRIGHT, copyright)):
        ascii_value = value.replace("©", "(C)")
        if ascii_value.isascii():
            exif[tag] = ascii_value
    if kept.software:
        exif[EXIF_SOFTWARE] = kept.software
    if kept.makernote:
        exif.get_ifd(EXIF_IFD)[EXIF_MAKERNOTE] = kept.makernote
    buf = io.BytesIO()
    kw: dict = {}
    if kept.icc:
        kw["icc_profile"] = kept.icc
    if kept.dpi and fmt in ("JPEG", "PNG"):
        kw["dpi"] = kept.dpi
    if fmt == "JPEG":
        if img.mode == "RGBA":
            img = _flatten(img)
        img.save(buf, "JPEG", quality=jpeg_quality, subsampling=0, exif=exif, xmp=xmp, **kw)
        if kept.ps_resolution:
            return _insert_app13(buf.getvalue(), kept.ps_resolution)
    elif fmt == "PNG":
        info = PngInfo()
        info.add_itxt("XML:com.adobe.xmp", xmp.decode("utf-8"))
        info.add_text("Author", artist)
        info.add_text("Copyright", copyright)
        img.save(buf, "PNG", pnginfo=info, exif=exif, optimize=True, **kw)
    elif fmt == "WEBP":
        img.save(buf, "WEBP", quality=jpeg_quality, exif=exif, xmp=xmp, **kw)
    else:
        raise ValueError(f"不支援的輸出格式: {fmt}")
    return buf.getvalue()


def _insert_app13(jpeg: bytes, resolution: bytes) -> bytes:
    """在 JPEG 的 APP 區段之後插入只含解析度資訊的 Photoshop APP13。"""
    irb = b"8BIM" + struct.pack(">H", PS_RESOLUTION_INFO) + b"\x00\x00" + struct.pack(">I", len(resolution)) + resolution
    payload = PS_HEADER + irb
    segment = b"\xff\xed" + struct.pack(">H", len(payload) + 2) + payload
    i = 2
    while i + 4 <= len(jpeg) and jpeg[i] == 0xFF and 0xE0 <= jpeg[i + 1] <= 0xEF:
        i += 2 + struct.unpack(">H", jpeg[i + 2 : i + 4])[0]
    return jpeg[:i] + segment + jpeg[i:]


def _flatten(img: Image.Image) -> Image.Image:
    bg = Image.new("RGB", img.size, (255, 255, 255))
    bg.paste(img, mask=img.getchannel("A"))
    return bg
