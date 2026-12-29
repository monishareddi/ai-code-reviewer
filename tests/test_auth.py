import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.github.auth import InstallationTokenProvider, make_app_jwt


def make_keypair():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    return key, pem


def test_jwt_is_signed_and_short_lived():
    key, pem = make_keypair()
    claims = jwt.decode(make_app_jwt("123", pem), key.public_key(), algorithms=["RS256"])
    assert claims["iss"] == "123"
    assert claims["exp"] - claims["iat"] <= 10 * 60


def test_installation_token_is_cached(tmp_path):
    _, pem = make_keypair()
    key_file = tmp_path / "app.pem"
    key_file.write_text(pem)

    calls = []

    def handler(request: httpx.Request):
        calls.append(request.url.path)
        assert request.headers["Authorization"].startswith("Bearer ")
        return httpx.Response(201, json={"token": "ghs_test"})

    http = httpx.Client(base_url="https://api.github.com", transport=httpx.MockTransport(handler))
    provider = InstallationTokenProvider("123", str(key_file), http=http)

    assert provider.get_token(99) == "ghs_test"
    assert provider.get_token(99) == "ghs_test"
    assert calls == ["/app/installations/99/access_tokens"]


def test_private_key_can_come_from_a_setting():
    key, pem = make_keypair()
    provider = InstallationTokenProvider("123", "does-not-exist.pem", private_key=pem.replace("\n", "\\n"))
    claims = jwt.decode(make_app_jwt("123", provider._key()), key.public_key(), algorithms=["RS256"])
    assert claims["iss"] == "123"
