from pathlib import Path
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

target = Path(__file__).resolve().parent
public_target = target.parent / "packaging"
private = Ed25519PrivateKey.generate()
(target / "update_private_key.pem").write_bytes(private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
(public_target / "update_public_key.pem").write_bytes(private.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
print("Update signing keys generated. Keep update_private_key.pem outside the repository.")
