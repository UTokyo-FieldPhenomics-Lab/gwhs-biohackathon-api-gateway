"""CloudFront signed URLs for the one dataset prefix that is not public.

`gwhs` is released to the event's participants rather than to the internet, so the distribution
serves that prefix only to a caller holding a signature. Every other dataset keeps a public `data.*`
URL: signing is a property of the id the host names, not of image objects in general, and a
participant's client is never handed a URL whose query string depends on which dataset it came from.

The grant is a **canned policy** — one exact URL and one expiry — rather than a custom one. It is
the whole permission a caller needs, CloudFront checks it before its cache is consulted, and the
signed and unsigned copies of an object still share one cached entry.

`Expires` is rounded up to a whole number of lifetimes. The signed URL is therefore byte-identical
for as long as that window lasts, which matters twice: a list of a thousand rows produces one URL
per row rather than one per request, and a participant who pages back and forth keeps hitting the
same cache entry. Nothing is served past the expiry, because the window still ends at least one
lifetime from the request that produced it.

The private key is read once at startup and never leaves this process. A host that names a signed
dataset without a key pair id or a readable key is refused at construction rather than answering
unsigned URLs — a silent `403` for every participant would be the worst failure mode available here.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import time
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

logger = logging.getLogger(__name__)

SIGNED_DATASETS_ENV = "BIOHACK_CF_SIGNED_DATASETS"
"""The comma-separated dataset ids whose `data.*` URLs are served only under a signature.

Unset or empty switches signing off entirely, which is the state of a gateway whose datasets are all
public and of every test that does not ask for one.
"""

KEY_PAIR_ID_ENV = "BIOHACK_CF_KEY_PAIR_ID"
"""The CloudFront public key's id — the `K...` value an uploaded public key is given. Not a
secret."""

PRIVATE_KEY_PATH_ENV = "BIOHACK_CF_PRIVATE_KEY_PATH"
"""The PEM private key the public key above was cut from. Read once, never logged."""

LIFETIME_ENV = "BIOHACK_CF_URL_LIFETIME_SECONDS"
"""How long one signed URL stays valid. Unset uses :data:`DEFAULT_URL_LIFETIME_SECONDS`."""

DEFAULT_URL_LIFETIME_SECONDS = 900
"""Fifteen minutes: long enough for a slow download on a phone, short enough to be a grant and not a
publication. A participant's link stops working a quarter of an hour after it was handed out."""

_URL_SAFE = str.maketrans({"+": "-", "=": "_", "/": "~"})
"""CloudFront's own alphabet, which is not RFC 4648's: `+` becomes `-`, `=` becomes `_`, `/` becomes
`~`. A signature that used the standard alphabet is refused as malformed."""


class SignerError(RuntimeError):
    """A host asked for signed URLs and cannot produce them.

    Raised while the application is built, so the process refuses to start. Its message names the
    setting or the file, never the key material.
    """


class Signer:
    """Hand out CloudFront signed URLs for the datasets whose prefix is restricted.

    Attributes
    ----------
    datasets : frozenset of str
        The dataset ids whose addresses are signed. Every other id is left alone.
    key_pair_id : str
        The CloudFront public key id the signature names.
    lifetime : int
        Seconds one signature stays valid for, before rounding.
    """

    def __init__(
        self,
        datasets: frozenset[str],
        key_pair_id: str,
        private_key_path: Path,
        lifetime: int = DEFAULT_URL_LIFETIME_SECONDS,
    ) -> None:
        """Load the signing key and hold the ids it protects.

        Parameters
        ----------
        datasets : frozenset of str
            The dataset ids to sign. An empty set is refused: a signer that protects nothing is a
            configuration error the host meant to be different.
        key_pair_id : str
            The CloudFront public key id.
        private_key_path : Path
            The PEM private key matching that public key.
        lifetime : int, optional
            Seconds a signature stays valid for.

        Raises
        ------
        SignerError
            The set is empty, the lifetime is not positive, or the key cannot be read or parsed as
            an RSA private key.
        """
        if not datasets:
            raise SignerError(f"{SIGNED_DATASETS_ENV} names no dataset to sign")
        if lifetime <= 0:
            raise SignerError(f"{LIFETIME_ENV} must be a positive number of seconds")
        try:
            material = private_key_path.read_bytes()
        except OSError as error:
            raise SignerError(
                f"cannot read the signing key at {private_key_path}: {error}"
            ) from error
        try:
            key = serialization.load_pem_private_key(material, password=None)
        except (ValueError, TypeError) as error:
            raise SignerError(f"cannot parse the signing key at {private_key_path}") from error
        if not isinstance(key, rsa.RSAPrivateKey):
            raise SignerError(f"the signing key at {private_key_path} is not an RSA private key")
        self._key = key
        self.datasets = datasets
        self.key_pair_id = key_pair_id
        self.lifetime = lifetime
        self._expires = 0
        self._signed: dict[str, tuple[int, str]] = {}

    @classmethod
    def from_env(cls) -> Signer | None:
        """Build the signer the host configured, or `None` where it configured none.

        Returns
        -------
        Signer or None
            `None` when :data:`SIGNED_DATASETS_ENV` names nothing, which is a gateway whose
            datasets are all public.

        Raises
        ------
        SignerError
            A dataset is named but the key pair id, the key path or the key itself is missing or
            unusable. The gateway refuses to start rather than serve unsigned addresses.
        """
        datasets = frozenset(
            part.strip()
            for part in os.environ.get(SIGNED_DATASETS_ENV, "").split(",")
            if part.strip()
        )
        if not datasets:
            return None
        key_pair_id = os.environ.get(KEY_PAIR_ID_ENV, "").strip()
        path = os.environ.get(PRIVATE_KEY_PATH_ENV, "").strip()
        missing = [
            name
            for name, value in ((KEY_PAIR_ID_ENV, key_pair_id), (PRIVATE_KEY_PATH_ENV, path))
            if not value
        ]
        if missing:
            named = " and ".join(missing)
            raise SignerError(
                f"{SIGNED_DATASETS_ENV} names {sorted(datasets)}, but {named} is unset"
            )
        return cls(datasets, key_pair_id, Path(path), _lifetime())

    def sign(self, dataset: str, url: str) -> str:
        """Return `url`, signed where the dataset is one this signer protects.

        Parameters
        ----------
        dataset : str
            The dataset id the object belongs to.
        url : str
            The object's public `data.*` URL, with no query string.

        Returns
        -------
        str
            The same URL where the dataset is not protected, otherwise the URL with `Expires`,
            `Signature` and `Key-Pair-Id` appended.
        """
        if dataset not in self.datasets:
            return url
        expires = self._window()
        held = self._signed.get(url)
        if held is not None and held[0] == expires:
            return held[1]
        policy = json.dumps(
            {
                "Statement": [
                    {
                        "Resource": url,
                        "Condition": {"DateLessThan": {"AWS:EpochTime": expires}},
                    }
                ]
            },
            separators=(",", ":"),
        )
        raw = self._key.sign(policy.encode("utf-8"), padding.PKCS1v15(), hashes.SHA1())
        signature = base64.b64encode(raw).decode("ascii").translate(_URL_SAFE)
        separator = "&" if "?" in url else "?"
        signed = (
            f"{url}{separator}Expires={expires}"
            f"&Signature={signature}&Key-Pair-Id={self.key_pair_id}"
        )
        self._signed[url] = (expires, signed)
        return signed

    def _window(self) -> int:
        """Return the expiry to sign at, dropping the previous window's signatures when it changes.

        Returns
        -------
        int
            Seconds since the epoch, at least `lifetime` away and less than twice that, and the same
            value for every call inside one window.
        """
        expires = (int(time.time()) // self.lifetime + 2) * self.lifetime
        if expires != self._expires:
            self._expires = expires
            self._signed.clear()
        return expires


def _lifetime() -> int:
    """Read the configured lifetime, falling back to the default on anything unusable.

    Returns
    -------
    int
        The number of seconds one signature stays valid for.
    """
    raw = os.environ.get(LIFETIME_ENV, "").strip()
    if not raw:
        return DEFAULT_URL_LIFETIME_SECONDS
    try:
        value = int(raw)
    except ValueError:
        logger.warning(
            "%s is not a number (%r); using %d", LIFETIME_ENV, raw, DEFAULT_URL_LIFETIME_SECONDS
        )
        return DEFAULT_URL_LIFETIME_SECONDS
    if value <= 0:
        logger.warning(
            "%s is not positive (%d); using %d", LIFETIME_ENV, value, DEFAULT_URL_LIFETIME_SECONDS
        )
        return DEFAULT_URL_LIFETIME_SECONDS
    return value
