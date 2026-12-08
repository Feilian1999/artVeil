"""C2PA 簽章與驗證。

manifest 內容：
- c2pa.actions（由 intent 產生）：標記為「數位創作」
- cawg.training-mining：AI 訓練、生成式 AI 訓練、AI 推論、資料探勘一律 notAllowed
- stds.schema-org.CreativeWork：作者與版權
- c2pa.soft-binding：記錄 TrustMark 浮水印 ID，讓浮水印與 manifest 互相對應
"""

from __future__ import annotations

import io
import json

import c2pa

from . import __version__, certs

MIME = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}

TRAINING_KEYS = (
    "cawg.ai_training",
    "cawg.ai_generative_training",
    "cawg.ai_inference",
    "cawg.data_mining",
)


def build_manifest(
    *, title: str, artist: str, copyright: str, url: str, watermark_id: str | None, watermark_alg: str
) -> dict:
    work: dict = {
        "@context": "https://schema.org",
        "@type": "CreativeWork",
        "author": [{"@type": "Person", "name": artist}],
        "copyrightNotice": copyright,
    }
    if url:
        work["url"] = url
    assertions: list[dict] = [
        {
            "label": "cawg.training-mining",
            "data": {"entries": {k: {"use": "notAllowed"} for k in TRAINING_KEYS}},
        },
        {"label": "stds.schema-org.CreativeWork", "data": work},
    ]
    if watermark_id:
        assertions.append(
            {
                "label": "c2pa.soft-binding",
                "data": {"alg": watermark_alg, "blocks": [{"scope": {}, "value": watermark_id}]},
            }
        )
    return {
        "claim_generator_info": [{"name": "ArtVeil", "version": __version__}],
        "title": title,
        "assertions": assertions,
    }


def sign(data: bytes, fmt: str, manifest: dict, tsa_url: str = "") -> bytes:
    info = c2pa.C2paSignerInfo(
        c2pa.C2paSigningAlg.ES256, certs.signer_chain(), certs.signer_key(), tsa_url or None
    )
    signer = c2pa.Signer.from_info(info)
    builder = c2pa.Builder(manifest)
    builder.set_intent(c2pa.C2paBuilderIntent.CREATE, c2pa.C2paDigitalSourceType.DIGITAL_CREATION)
    out = io.BytesIO()
    builder.sign(signer, MIME[fmt], io.BytesIO(data), out)
    return out.getvalue()


def read(data: bytes, mime: str) -> dict | None:
    """讀取 manifest；把自己的 CA 加入信任錨點，這樣本機驗證能確認是自己簽的。"""
    ctx = None
    if certs.exists():
        settings = c2pa.Settings.from_dict(
            {"trust": {"user_anchors": certs.ca_cert().decode()}, "verify": {"verify_trust": True}}
        )
        ctx = c2pa.Context(settings)
    try:
        reader = c2pa.Reader(mime, io.BytesIO(data), context=ctx) if ctx else c2pa.Reader(
            mime, io.BytesIO(data)
        )
    except c2pa.C2paError as e:
        if "ManifestNotFound" in type(e).__name__ or "not found" in str(e).lower():
            return None
        raise
    return json.loads(reader.json())
