"""Cryptographic integrity utilities: SHA-256 content fingerprinting & RSA-2048 digest signing."""

import base64
import hashlib
import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from src.config import Config


def sha256_fingerprint(text: str) -> str:
    """Compute a deterministic SHA-256 hex digest for article content."""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def canonical_json_bytes(payload: Any) -> bytes:
    """Serialize payload deterministically for hashing and RSA signing."""
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


class DigestSigner:
    """Manages an RSA-2048 keypair to sign and verify exported Chinese tech news digests."""

    def __init__(self, keys_dir: Optional[str] = None):
        self.keys_dir = keys_dir or Config.KEYS_DIR
        os.makedirs(self.keys_dir, exist_ok=True)
        self.private_key_path = os.path.join(self.keys_dir, "digest_private.pem")
        self.public_key_path = os.path.join(self.keys_dir, "digest_public.pem")
        self._private_key = self._load_or_create_keypair()

    def _load_or_create_keypair(self):
        if os.path.exists(self.private_key_path):
            with open(self.private_key_path, "rb") as f:
                return serialization.load_pem_private_key(f.read(), password=None)

        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        priv_pem = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        pub_pem = private_key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        with open(self.private_key_path, "wb") as f:
            f.write(priv_pem)
        with open(self.public_key_path, "wb") as f:
            f.write(pub_pem)
        return private_key

    def public_key_pem(self) -> str:
        return self._private_key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        ).decode("utf-8")

    def key_fingerprint(self) -> str:
        return hashlib.sha256(self.public_key_pem().encode("utf-8")).hexdigest()[:16]

    def sign_digest(self, articles: List[Dict[str, Any]], topic: str = "all") -> Dict[str, Any]:
        """Build a curated briefing payload and sign it with RSA-PSS + SHA-256."""
        digest_payload = {
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "topic": topic,
            "count": len(articles),
            "items": [
                {
                    "id": a["id"],
                    "title_zh": a["title_zh"],
                    "title_en": a.get("title_en", ""),
                    "source_name": a["source_name"],
                    "url": a["url"],
                    "summary_zh": a["summary_zh"],
                    "summary_en": a.get("summary_en", ""),
                    "sentiment": a["sentiment"],
                    "topics": a.get("topics", []),
                    "content_hash": a["content_hash"],
                }
                for a in articles
            ],
        }
        raw = canonical_json_bytes(digest_payload)
        payload_sha256 = hashlib.sha256(raw).hexdigest()
        signature = self._private_key.sign(
            raw,
            padding.PSS(
                mgf=padding.MGF1(hashes.SHA256()),
                salt_length=padding.PSS.MAX_LENGTH,
            ),
            hashes.SHA256(),
        )
        return {
            "algorithm": "RSA-2048-PSS-SHA256",
            "key_fingerprint": self.key_fingerprint(),
            "payload_sha256": payload_sha256,
            "signature_b64": base64.b64encode(signature).decode("ascii"),
            "public_key_pem": self.public_key_pem(),
            "digest": digest_payload,
        }

    def verify_digest(
        self,
        digest_payload: Dict[str, Any],
        signature_b64: str,
        public_key_pem: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Verify an RSA-PSS signature over a digest payload."""
        try:
            pub_key = (
                serialization.load_pem_public_key(public_key_pem.encode("utf-8"))
                if public_key_pem
                else self._private_key.public_key()
            )
            raw = canonical_json_bytes(digest_payload)
            sig = base64.b64decode(signature_b64)
            pub_key.verify(
                sig,
                raw,
                padding.PSS(
                    mgf=padding.MGF1(hashes.SHA256()),
                    salt_length=padding.PSS.MAX_LENGTH,
                ),
                hashes.SHA256(),
            )
            return {
                "valid": True,
                "payload_sha256": hashlib.sha256(raw).hexdigest(),
                "message": "RSA-2048-PSS signature verified — digest is authentic and untampered.",
            }
        except InvalidSignature:
            return {
                "valid": False,
                "message": "Invalid RSA signature — digest may have been modified.",
            }
        except Exception as exc:
            return {"valid": False, "message": f"Verification error: {exc}"}
