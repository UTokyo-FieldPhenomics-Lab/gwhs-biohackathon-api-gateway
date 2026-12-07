"""CloudFront signing: which addresses change, and that the grant is the one CloudFront checks.

The private key here is generated per test, so nothing in the suite depends on the host's key and
nothing can accidentally sign with it. Verification is done the way CloudFront does it — rebuild the
canned policy from the URL and the `Expires` the answer carried, then check the signature with the
public half — rather than by comparing against a recorded string, which would pass while the policy
shape was wrong.
"""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient

from biohack_gateway.app import create_app
from biohack_gateway.dataset_index import load_datasets
from biohack_gateway.models import _resolved
from biohack_gateway.signing import (
    DEFAULT_URL_LIFETIME_SECONDS,
    KEY_PAIR_ID_ENV,
    PRIVATE_KEY_PATH_ENV,
    SIGNED_DATASETS_ENV,
    Signer,
    SignerError,
)
from biohack_gateway.tokens import TokenPool

TEAM = "gw-01"
TOKEN = "zR3fTqk8Wm2Nv5Yc7Bd9Lh1Jp4Xs6Ag0Eu"
KEY = {"X-API-Key": TOKEN}
BASE = "https://data.example"
KEY_PAIR_ID = "K3N0W3314Y522S"
_UNSAFE = str.maketrans({"-": "+", "_": "=", "~": "/"})


@pytest.fixture
def pair(tmp_path: Path) -> Iterator[tuple[Path, rsa.RSAPrivateKey]]:
    """Give a fresh RSA key pair, written where a host would keep the private half."""
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    path = tmp_path / "cf-signing.pem"
    path.write_bytes(
        private.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    yield path, private


def _signer(path: Path, datasets: frozenset[str] = frozenset({"gwhs-temp"})) -> Signer:
    """Build a signer over one key, protecting `datasets`."""
    return Signer(datasets, KEY_PAIR_ID, path)


def _policy(url: str, expires: int) -> str:
    """Spell the canned policy CloudFront rebuilds from a signed request."""
    return json.dumps(
        {
            "Statement": [
                {"Resource": url, "Condition": {"DateLessThan": {"AWS:EpochTime": expires}}}
            ]
        },
        separators=(",", ":"),
    )


def _query(url: str) -> dict[str, str]:
    """Read a signed URL's parameters."""
    return dict(parse_qsl(urlsplit(url).query))


def _verify(signed: str, plain: str, public: rsa.RSAPublicKey) -> int:
    """Check a signed URL the way CloudFront does, and return the expiry it carried."""
    parameters = _query(signed)
    expires = int(parameters["Expires"])
    raw = parameters["Signature"].translate(_UNSAFE)
    public.verify(
        base64.b64decode(raw), _policy(plain, expires).encode(), padding.PKCS1v15(), hashes.SHA1()
    )
    assert parameters["Key-Pair-Id"] == KEY_PAIR_ID
    return expires


def test_a_dataset_the_signer_does_not_name_keeps_its_address(
    pair: tuple[Path, rsa.RSAPrivateKey],
) -> None:
    """Signing is a property of the id, not of image objects: a public dataset is untouched."""
    path, _ = pair
    url = f"{BASE}/gwfss/images/00000000.png"

    assert _signer(path).sign("gwfss", url) == url


def test_a_restricted_address_is_signed_with_nothing_unsafe_in_it(
    pair: tuple[Path, rsa.RSAPrivateKey],
) -> None:
    """The three parameters are appended, in CloudFront's own alphabet."""
    path, _ = pair
    plain = f"{BASE}/gwhs/images/00000000.jpg"

    signed = _signer(path).sign("gwhs-temp", plain)

    assert signed.startswith(f"{plain}?Expires=")
    assert not set("+/=") & set(_query(signed)["Signature"])


def test_the_signature_verifies_over_the_canned_policy(
    pair: tuple[Path, rsa.RSAPrivateKey],
) -> None:
    """A signature that does not check out against the public key is a URL that answers 403."""
    path, private = pair
    plain = f"{BASE}/gwhs/images/00000000.jpg"

    _verify(_signer(path).sign("gwhs-temp", plain), plain, private.public_key())


def test_one_window_answers_the_same_string(pair: tuple[Path, rsa.RSAPrivateKey]) -> None:
    """A list of a thousand rows must not produce a thousand distinct cache entries per request."""
    path, _ = pair
    signer = _signer(path)
    plain = f"{BASE}/gwhs/images/00000000.jpg"

    assert signer.sign("gwhs-temp", plain) == signer.sign("gwhs-temp", plain)


def test_the_expiry_is_one_lifetime_away_and_never_aligned_to_now(
    pair: tuple[Path, rsa.RSAPrivateKey],
) -> None:
    """Rounding up buys a stable window without ever shortening the grant below one lifetime."""
    path, _ = pair
    lifetime = 600
    signer = Signer(frozenset({"gwhs-temp"}), KEY_PAIR_ID, path, lifetime)
    before = int(time.time())

    expires = int(_query(signer.sign("gwhs-temp", f"{BASE}/gwhs/images/00000000.jpg"))["Expires"])

    assert before + lifetime <= expires <= before + 2 * lifetime
    assert expires % lifetime == 0


def test_a_key_that_is_not_a_private_key_is_refused(tmp_path: Path) -> None:
    """A host that names a dataset and supplies rubbish is refused at startup.

    Signing is configured before the first request, so a broken key must not become a runtime
    `403` for everyone.
    """
    path = tmp_path / "not-a-key.pem"
    path.write_text("-----BEGIN PRIVATE KEY-----\nnope\n-----END PRIVATE KEY-----\n")

    with pytest.raises(SignerError):
        _signer(path)


def test_the_environment_is_off_when_no_dataset_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    """An ordinary host, and every test that does not ask for one, signs nothing."""
    monkeypatch.delenv(SIGNED_DATASETS_ENV, raising=False)

    assert Signer.from_env() is None


def test_the_environment_refuses_a_dataset_without_a_key_pair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Half a configuration would answer every URL unsigned, a `403` for every participant."""
    monkeypatch.setenv(SIGNED_DATASETS_ENV, "gwhs")
    monkeypatch.delenv(KEY_PAIR_ID_ENV, raising=False)
    monkeypatch.delenv(PRIVATE_KEY_PATH_ENV, raising=False)

    with pytest.raises(SignerError):
        Signer.from_env()


@pytest.fixture
def signed_client(
    tmp_path: Path, index_dir: Path, pair: tuple[Path, rsa.RSAPrivateKey]
) -> Iterator[TestClient]:
    """Give a client whose `gwhs-temp` addresses are signed and whose others are not."""
    path, _ = pair
    pool = tmp_path / "tokens.json"
    TokenPool({TEAM: TOKEN}).save(pool)
    app = create_app(
        tokens_path=pool,
        index_dir=index_dir,
        data_base_url=BASE,
        signer=_signer(path),
    )
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


def test_a_row_detail_signs_the_restricted_dataset_only(signed_client: TestClient) -> None:
    """Both surfaces address a row through one function, so the signed answer is the row's own."""
    restricted = signed_client.get("/datasets/gwhs-temp/images/0", headers=KEY).json()
    public = signed_client.get("/datasets/gwhd/images/0", headers=KEY).json()

    assert "Signature=" in restricted["image_url"]
    assert public["image_url"] == f"{BASE}/gwhd/images/00000000.jpg"


def test_a_list_signs_every_row_it_returns(signed_client: TestClient) -> None:
    """A page is many addresses, and each one has to be usable on its own."""
    body = signed_client.get("/datasets/gwhs-temp/images", headers=KEY).json()

    assert body["images"]
    assert all("Signature=" in entry["image_url"] for entry in body["images"])


def test_a_predict_address_is_signed_for_the_backend(
    index_dir: Path, pair: tuple[Path, rsa.RSAPrivateKey]
) -> None:
    """The container fetches the URL it is handed, so that URL has to pass the distribution."""
    path, private = pair
    plain = f"{BASE}/gwhs-temp/images/00000000.jpg"

    url, revision = _resolved(load_datasets(index_dir), "gwhs-temp", 0, BASE, _signer(path))

    assert revision
    _verify(url, plain, private.public_key())


def test_the_default_lifetime_is_the_published_one() -> None:
    """The constant is part of the host's contract, and a silent change to it is a longer grant."""
    assert DEFAULT_URL_LIFETIME_SECONDS == 900
