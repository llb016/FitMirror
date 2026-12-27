"""为局域网 HTTPS 生成/缓存自签名证书（含当前 IP 的 SAN）。

手机浏览器只有在安全上下文（HTTPS 或 localhost）下才允许调用摄像头
getUserMedia；本模块让 FitMirror 在本机局域网提供 HTTPS 入口。
"""

from __future__ import annotations

import datetime
import ipaddress
import os
from typing import Iterable, Optional, Tuple

def _data_dir() -> str:
    import sys
    if os.environ.get("FITMIRROR_DATA_DIR"):
        return os.environ["FITMIRROR_DATA_DIR"]
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "FitMirrorData")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "FitMirrorData")


CERT_DIR = os.path.join(_data_dir(), "cert")
CERT_FILE = os.path.join(CERT_DIR, "fitmirror.crt")
KEY_FILE = os.path.join(CERT_DIR, "fitmirror.key")
VALID_DAYS = 3650


def _extended_key_usage_oid():
    from cryptography.x509.oid import ExtendedKeyUsageOID
    return ExtendedKeyUsageOID.SERVER_AUTH


def _wanted_ips(ips: Iterable[str]) -> list:
    out = []
    for text in ["127.0.0.1", *ips]:
        try:
            addr = ipaddress.ip_address(text)
        except ValueError:
            continue
        if addr not in out:
            out.append(addr)
    return out


def _cert_matches(ips: Iterable[str]) -> bool:
    if not (os.path.isfile(CERT_FILE) and os.path.isfile(KEY_FILE)):
        return False
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization

        with open(CERT_FILE, "rb") as f:
            cert = x509.load_pem_x509_certificate(f.read())
        with open(KEY_FILE, "rb") as f:
            key = serialization.load_pem_private_key(f.read(), password=None)
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        have = set(san.get_values_for_type(x509.IPAddress))
        want = set(_wanted_ips(ips))
        if not want.issubset(have):
            return False
        if cert.not_valid_after_utc < datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=30):
            return False
        # 校验证书与私钥配对
        return cert.public_key().public_numbers() == key.public_key().public_numbers()
    except Exception:  # noqa: BLE001
        return False


def ensure_cert(ips: Iterable[str]) -> Optional[Tuple[str, str]]:
    """返回 (证书路径, 私钥路径)；无法生成时返回 None。"""
    try:
        if _cert_matches(ips):
            return CERT_FILE, KEY_FILE
        os.makedirs(CERT_DIR, exist_ok=True)
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID

        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "FitMirror Local HTTPS")])
        now = datetime.datetime.now(datetime.timezone.utc)
        san_entries = [x509.DNSName("localhost"), *[x509.IPAddress(ip) for ip in _wanted_ips(ips)]]
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=VALID_DAYS))
            .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([_extended_key_usage_oid()]), critical=False)
            .sign(key, hashes.SHA256())
        )
        with open(CERT_FILE, "wb") as f:
            f.write(cert.public_bytes(serialization.Encoding.PEM))
        with open(KEY_FILE, "wb") as f:
            f.write(key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.TraditionalOpenSSL,
                encryption_algorithm=serialization.NoEncryption(),
            ))
        return CERT_FILE, KEY_FILE
    except Exception as exc:  # noqa: BLE001
        print(f"[FitMirror HTTPS] 证书生成失败：{exc}", flush=True)
        return None
