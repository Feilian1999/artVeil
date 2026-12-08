"""產生本機 C2PA 簽章憑證。

C2PA 不接受自簽的末端憑證，所以這裡建立一個本機根 CA，再用它簽發簽章憑證。
這套憑證不在任何公開信任清單裡，驗證工具會顯示「untrusted」，
但簽章本身有效，可以證明檔案自簽章後沒被改過，也能對應到你保管的私鑰。
日後若要被公開工具信任，可換成向 C2PA 認可的 CA 購買的憑證，路徑相同即可。
"""

from __future__ import annotations

import datetime
import os
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from . import config

CA_CERT = "ca.pem"
CA_KEY = "ca.key"
SIGNER_CERT = "signer.pem"
SIGNER_KEY = "signer.key"


def _name(cn: str, org: str) -> x509.Name:
    return x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, cn),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, org),
        ]
    )


def _key_usage(*, sign: bool, ca: bool) -> x509.KeyUsage:
    return x509.KeyUsage(
        digital_signature=sign,
        content_commitment=False,
        key_encipherment=False,
        data_encipherment=False,
        key_agreement=False,
        key_cert_sign=ca,
        crl_sign=ca,
        encipher_only=False,
        decipher_only=False,
    )


def _write_private(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


def exists() -> bool:
    d = config.keys_dir()
    return all((d / n).exists() for n in (CA_CERT, SIGNER_CERT, SIGNER_KEY))


def generate(artist: str, years: int = 10) -> Path:
    d = config.keys_dir()
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    now = datetime.datetime.now(datetime.timezone.utc)
    until = now + datetime.timedelta(days=365 * years)

    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = _name(f"{artist} ArtVeil Root CA", artist)
    ca = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(until)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(_key_usage(sign=False, ca=True), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )

    key = ec.generate_private_key(ec.SECP256R1())
    leaf = (
        x509.CertificateBuilder()
        .subject_name(_name(f"{artist} (ArtVeil)", artist))
        .issuer_name(ca_name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(until)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(_key_usage(sign=True, ca=False), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.EMAIL_PROTECTION]), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False
        )
        .sign(ca_key, hashes.SHA256())
    )

    pem = serialization.Encoding.PEM
    pkcs8 = serialization.PrivateFormat.PKCS8
    nokey = serialization.NoEncryption()
    (d / CA_CERT).write_bytes(ca.public_bytes(pem))
    _write_private(d / CA_KEY, ca_key.private_bytes(pem, pkcs8, nokey))
    # 簽章時要附上完整憑證鏈：末端憑證在前，CA 在後
    (d / SIGNER_CERT).write_bytes(leaf.public_bytes(pem) + ca.public_bytes(pem))
    _write_private(d / SIGNER_KEY, key.private_bytes(pem, pkcs8, nokey))
    return d


def signer_chain() -> bytes:
    return (config.keys_dir() / SIGNER_CERT).read_bytes()


def signer_key() -> bytes:
    return (config.keys_dir() / SIGNER_KEY).read_bytes()


def ca_cert() -> bytes:
    return (config.keys_dir() / CA_CERT).read_bytes()
