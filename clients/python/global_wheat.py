"""Global Wheat API client: one import, then datasets, models, and masks.

The API is eight HTTP routes; this file is those eight routes as functions, plus the two decoders a
result needs before it is usable. It carries **no response models**: every answer is the API's own
JSON, so this file cannot disagree with the server about a field it does not restate. Only the
routes are named here, and ``clients/routes.json`` beside this file is what keeps them honest
against the gateway's OpenAPI document.

Four things are done for the caller rather than by the caller:

* an address, not a URL — ``image("gwhd", 0)`` resolves ``(dataset, row)`` for you;
* the cursor — ``iter_images`` walks every page so a loop does not have to;
* the geometry — every object comes back with ``mask`` already decoded, a ``(height, width)``
  boolean array, so nothing has to know what COCO's compressed RLE is;
* the flat colours — ``mask_prompt`` writes the segmentation prompt a hosted model needs, and
  ``decode_mask`` reads the picture it answers with back into objects.

Every answer also keeps the raw ``rle`` entry it came from, which is what makes the decoded mask
checkable: its pixel count equals ``area``.

The file is written to be downloaded and imported, not installed::

    import global_wheat

    client = global_wheat.Client()    # the key comes from GLOBAL_WHEAT_API_KEY
    row = client.image("gwhd", 0)     # a page instead: client.images("gwhd", split="train")
    for obj in row["objects"]:
        print(obj["category"], obj["mask"].sum())

Dependencies are ``requests``, ``numpy`` and ``pillow``, and nothing else.
"""

from __future__ import annotations

import base64
import io
import json
import os
from collections.abc import Iterator, Mapping, Sequence
from math import ceil, floor
from pathlib import Path
from typing import Any, cast
from urllib.parse import quote

import numpy as np
import requests
from PIL import Image, ImageFilter, ImageOps, UnidentifiedImageError

__all__ = [
    "API_KEY_HEADER",
    "BASE_ENV",
    "DEFAULT_BASE",
    "DEFAULT_PAGE_SIZE",
    "DEFAULT_TIMEOUT",
    "GENERATE_TIMEOUT",
    "KEY_ENV",
    "UPLOAD_QUALITY",
    "ApiError",
    "Client",
    "decode_features",
    "decode_mask",
    "label_masks",
    "mask_prompt",
    "rle_decode",
]

DEFAULT_BASE = "https://api.global-wheat.com"
"""The public gateway. Overridden by the ``base`` argument or by ``GLOBAL_WHEAT_API``."""

BASE_ENV = "GLOBAL_WHEAT_API"
"""The environment variable a host override is read from, so a notebook needs no argument."""

KEY_ENV = "GLOBAL_WHEAT_API_KEY"
"""The environment variable the participant token is read from."""

API_KEY_HEADER = "X-API-Key"
"""Where the token travels. It is sent to the API's own origin and to nothing else."""

DEFAULT_TIMEOUT = 60.0
"""Seconds to wait for an answer, on both sides of a call.

A predict route gives up on a backend after ten seconds and answers ``504``, so this is slack rather
than a budget: an upload from a phone on a slow link is the case it is sized for.
"""

GENERATE_TIMEOUT = 180.0
"""Seconds a generation may take, whatever the client's default timeout is.

A picture is not a segmentation: the gateway gives an image model the budget it declared (up to
three minutes), and one 1K call measured 15 s. A client that gave up at the default sixty would
blame the network for a model that is still working, so this route gets its own floor.
"""

DEFAULT_PAGE_SIZE = 100
"""Rows per page. The API's own default, and its ceiling is 1000."""

UPLOAD_QUALITY = 90
"""The JPEG quality a resized upload is encoded at.

High enough that the resize, not the encoder, is what the model sees; the image is about to be
shrunk again by the model's own preprocessing, and a lower setting buys kilobytes nobody would miss
while adding artifacts to the boundaries a head count depends on.
"""


class ApiError(Exception):
    """One refusal, in the API's own terms.

    Attributes
    ----------
    status : int
        The HTTP status the API answered with.
    code : str
        The machine-readable code from the error body — ``invalid_key``, ``quota_exceeded``,
        ``unavailable``, ``upstream_timeout`` and the rest. A body that is not the contract's shape
        falls back to a code chosen by the status's class.
    message : str
        The human-readable sentence the API wrote. It is safe to print.
    """

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message


class Client:
    """One participant's connection to the API.

    Parameters
    ----------
    key : str or None, optional
        The participant token. ``None`` reads ``GLOBAL_WHEAT_API_KEY``; a client with neither is
        refused here rather than by a ``401`` on the first call.
    base : str or None, optional
        The API's origin. ``None`` reads ``GLOBAL_WHEAT_API``, and then the public host.
    timeout : float, optional
        Seconds to wait for an answer.
    session : requests.Session or None, optional
        A session to send through, where one is already configured. ``None`` makes its own.

    Examples
    --------
    >>> client = Client(key="...")                            # doctest: +SKIP
    >>> client.datasets()[0]["dataset"]                       # doctest: +SKIP
    'gwhd'
    """

    def __init__(
        self,
        key: str | None = None,
        base: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        session: requests.Session | None = None,
    ) -> None:
        self.key = key or os.environ.get(KEY_ENV, "")
        if not self.key:
            raise ValueError(f"no API key: pass key= or set {KEY_ENV} in the environment")
        self.base = (base or os.environ.get(BASE_ENV) or DEFAULT_BASE).rstrip("/")
        self.timeout = timeout
        self._session = session or requests.Session()
        self._session.headers[API_KEY_HEADER] = self.key
        self._descriptions: dict[str, dict[str, Any]] = {}
        self._declarations: dict[str, dict[str, Any] | None] = {}

    def __enter__(self) -> Client:
        """Use the client as a context manager.

        Returns
        -------
        Client
            This client.
        """
        return self

    def __exit__(self, *_: object) -> None:
        """Close the session on the way out."""
        self.close()

    def close(self) -> None:
        """Close the underlying session."""
        self._session.close()

    # -- the dataset surface -------------------------------------------------

    def datasets(self) -> list[dict[str, Any]]:
        """List the datasets this API serves.

        Returns
        -------
        list of dict
            One entry per dataset: its id, row count, splits, and the shape of its annotation.
        """
        body: dict[str, Any] = self._call("GET", "/datasets")
        return cast("list[dict[str, Any]]", body["datasets"])

    def describe(self, dataset: str) -> dict[str, Any]:
        """Describe one dataset: provenance, splits, palette, and filter keys.

        The answer is remembered for the life of the client, because it is a session-level fact and
        the palette is what ``label_masks`` needs on every call.

        Parameters
        ----------
        dataset : str
            The dataset id.

        Returns
        -------
        dict
            The description, with ``classes`` where the dataset has a palette.
        """
        if dataset not in self._descriptions:
            self._descriptions[dataset] = self._call("GET", f"/datasets/{_segment(dataset)}")
        return self._descriptions[dataset]

    def images(
        self,
        dataset: str,
        *,
        limit: int = DEFAULT_PAGE_SIZE,
        cursor: str | None = None,
        **filters: object,
    ) -> dict[str, Any]:
        """Return one page of rows a filter selects.

        Parameters
        ----------
        dataset : str
            The dataset id.
        limit : int, optional
            The page's ceiling, at most 1000.
        cursor : str or None, optional
            The position a previous page handed on. ``None`` starts at the first.
        **filters
            Filter pairs, as ``GET /datasets/{dataset}`` publishes the keys — ``split="train"``,
            ``country="Germany"``. ``image_id`` is also accepted on every dataset as an exact match
            of the upstream's own file name, although the description leaves it out of ``filters``
            because it takes one value per image rather than a shared facet. Repeating a key
            narrows the result rather than widening it, and a list is sent as repeated pairs. A key
            the dataset does not offer selects nothing.

        Returns
        -------
        dict
            ``{"dataset", "count", "next_cursor", "images"}`` — rows and statistics, never the
            annotation itself.
        """
        sent = {name: value for name, value in filters.items() if value is not None}
        params: dict[str, Any] = {"limit": limit, **sent}
        if cursor is not None:
            params["cursor"] = cursor
        body: dict[str, Any] = self._call(
            "GET", f"/datasets/{_segment(dataset)}/images", params=params
        )
        return body

    def iter_images(
        self, dataset: str, *, limit: int = DEFAULT_PAGE_SIZE, **filters: object
    ) -> Iterator[dict[str, Any]]:
        """Walk every row a filter selects, page by page.

        Parameters
        ----------
        dataset : str
            The dataset id.
        limit : int, optional
            Rows per request, which is all this controls: the total is the dataset's own.
        **filters
            The same filter pairs ``images`` takes.

        Yields
        ------
        dict
            One row summary at a time, in row order.

        Examples
        --------
        >>> for row in client.iter_images("gwhd", split="train", limit=200):   # doctest: +SKIP
        ...     print(row["row"], row["statistics"]["objects"])
        """
        cursor: str | None = None
        while True:
            page = self.images(dataset, limit=limit, cursor=cursor, **filters)
            yield from cast("list[dict[str, Any]]", page["images"])
            cursor = cast("str | None", page.get("next_cursor"))
            if not cursor:
                return

    def image(self, dataset: str, row: int, *, decode: bool = True) -> dict[str, Any]:
        """Return one row's whole annotation.

        Parameters
        ----------
        dataset : str
            The dataset id.
        row : int
            The absolute row of the pinned upstream revision.
        decode : bool, optional
            Attach each object's geometry as ``mask``, decoded. ``False`` leaves the answer exactly
            as the API wrote it, which is what a large row with dozens of objects wants.

        Returns
        -------
        dict
            The row, its metadata, and its objects where the dataset carries geometry.

        Raises
        ------
        ApiError
            No dataset has that id, or the dataset has no such row.
        """
        body: dict[str, Any] = self._call("GET", f"/datasets/{_segment(dataset)}/images/{row}")
        if decode:
            _decode_objects(body)
        return body

    def image_bytes(self, dataset: str, row: int) -> bytes:
        """Return the image itself, fetched from the public ``data.*`` plane.

        Parameters
        ----------
        dataset : str
            The dataset id.
        row : int
            The absolute row of the pinned revision.

        Returns
        -------
        bytes
            The image file, exactly as published — JPEG, PNG or TIFF.
        """
        detail = self.image(dataset, row, decode=False)
        return self.fetch(cast("str", detail["image_url"]))

    def mask_bytes(self, dataset: str, row: int) -> bytes:
        """Return the row's mask image, where the dataset ships one.

        Parameters
        ----------
        dataset : str
            The dataset id.
        row : int
            The absolute row of the pinned revision.

        Returns
        -------
        bytes
            The mask file — a palette image for a semantic dataset.

        Raises
        ------
        ValueError
            The dataset publishes no mask for this row.
        """
        detail = self.image(dataset, row, decode=False)
        url = detail.get("mask_url")
        if not url:
            raise ValueError(f"{dataset} row {row} publishes no mask")
        return self.fetch(cast("str", url))

    def fetch(self, url: str) -> bytes:
        """Fetch a public object by the URL a response carried.

        Deliberately a plain request with no key: ``data.*`` is a public distribution, and sending
        the participant token to a second host is how a token leaks into a CDN's logs.

        Parameters
        ----------
        url : str
            An ``image_url`` or ``mask_url`` from a response.

        Returns
        -------
        bytes
            The object.
        """
        response = requests.get(url, timeout=self.timeout)
        if response.status_code >= 400:
            raise ApiError(response.status_code, "not_found", f"no object at {url}")
        return response.content

    # -- the model surface ---------------------------------------------------

    def models(self) -> list[dict[str, Any]]:
        """List the models this API serves.

        Returns
        -------
        list of dict
            One entry per model: the side it runs at, how many machines answered, and the control
            parameters it declares.
        """
        body: dict[str, Any] = self._call("GET", "/models")
        return cast("list[dict[str, Any]]", body["models"])

    def model(self, model: str) -> dict[str, Any]:
        """Describe one model, freshly.

        Parameters
        ----------
        model : str
            The model id.

        Returns
        -------
        dict
            The same entry the directory carries.
        """
        body: dict[str, Any] = self._call("GET", f"/models/{_segment(model)}")
        return body

    def predict(
        self,
        model: str,
        dataset: str,
        row: int,
        *,
        decode: bool = True,
        **params: object,
    ) -> dict[str, Any]:
        """Run one model on one published row.

        Parameters
        ----------
        model : str
            The model id.
        dataset : str
            The dataset id.
        row : int
            The absolute row of the pinned revision. The gateway resolves the address, so no URL is
            ever sent.
        decode : bool, optional
            Attach each object's ``mask``, a counting answer's ``density.grid`` and a backbone's
            ``features.grid``, decoded.
        **params
            The model's own control parameters — ``prompt="wheat head"``,
            ``confidence_threshold=0.5``. ``client.model(id)["parameters"]`` lists them with their
            defaults and bounds; omitting one uses the model's default. A geometry parameter is one
            value: ``boxes=[[480, 290, 110, 360, 1]]`` goes out as one JSON array in one parameter,
            never as five repeated names.

        Returns
        -------
        dict
            The answer as the API wrote it: ``model``, ``objects``, ``resolution_used`` and
            ``computed_by`` always, plus what this model answered with — ``count`` and ``density``
            for a counting model, ``embedding`` and ``features`` for a backbone, ``answer`` and
            ``image`` for a model that answers in prose or pixels, ``label``, ``confidence`` and
            ``scores`` for a classification model, ``warnings`` where it reported one. ``mask`` is
            on every object, ``density["grid"]`` is the field shaped to its ``size``,
            ``features["grid"]`` is the patch grid shaped to its ``size`` and
            ``image["picture"]`` is the picture opened and cut back to the frame of the picture it
            edits, all when ``decode`` is true; a counting, backbone, classification or picture
            answer has no objects, so only the field is added.

        Raises
        ------
        ApiError
            ``400`` for a request the model refused, ``503`` when no machine is answering, ``504``
            when the model took too long. The first is not worth retrying; the last two are.
        """
        body: dict[str, Any] = self._call(
            "POST",
            f"/models/{_segment(model)}/predict",
            params=_model_params(params),
            json={"dataset": dataset, "row": row},
        )
        if decode:
            _decode_objects(body)
            _decode_density(body)
            _decode_features(body)
            _decode_image(body)
        return body

    def generate(
        self,
        model: str,
        *,
        decode: bool = True,
        **params: object,
    ) -> dict[str, Any]:
        """Make a picture from a prompt, with no image of your own.

        Parameters
        ----------
        model : str
            The model id.
        decode : bool, optional
            Attach ``image["picture"]``, the picture opened, when the answer carries one.
        **params
            The model's own control parameters — ``prompt="..."``, ``aspect_ratio="16:9"``,
            ``image_size="1K"``. ``prompt`` is required by every model that declares this route;
            the API refuses a request without one rather than inventing a default. The query string
            is capped at 2 KB, which is roughly 200 Chinese characters or 600 Latin ones once
            percent-encoded.

        Returns
        -------
        dict
            The answer as the API wrote it: ``model``, ``objects`` (empty), ``image``,
            ``resolution_used``, ``computed_by``, and ``answer`` where the model said something
            alongside the picture. ``image["picture"]`` is the picture opened when ``decode`` is
            true.

        Raises
        ------
        ApiError
            ``400`` for a parameter the model refused, ``429`` when your team is at its image quota
            or the model is at capacity, ``503`` when no backend is answering, ``504`` when it took
            too long.

        Notes
        -----
        The route has no body and no cache: a generation is a paid sample rather than a fact about a
        published row, so asking twice can produce two different pictures and two charges.
        """
        body: dict[str, Any] = self._call(
            "POST",
            f"/models/{_segment(model)}/generate",
            params=_model_params(params),
            timeout=max(self.timeout, GENERATE_TIMEOUT),
        )
        if decode:
            _decode_image(body)
        return body

    def predict_file(
        self,
        model: str,
        image: str | Path | bytes,
        *,
        resize_before_submit: bool = True,
        decode: bool = True,
        **params: object,
    ) -> dict[str, Any]:
        """Run one model on your own photograph.

        The image is resized to the side the model runs at before it is sent, because the model
        resizes every input it receives anyway: a larger upload buys no resolution, only time on the
        wire. The target is the model's own — ``imgsz`` or ``side`` where you pass it and the model
        declares it, capped by that parameter's ceiling, otherwise the ``resolution`` the model
        publishes — so the pixels the network sees are the ones it would have produced from the full
        image.

        Parameters
        ----------
        model : str
            The model id.
        image : str or pathlib.Path or bytes
            The file to send, as a path or already in memory. JPEG, PNG, WebP, TIFF or GIF, at most
            15 MB and 50 megapixels; the API decides by the bytes rather than by a declared type. A
            ``bytes`` value must be an encoded image file: save a Pillow image to a buffer, and turn
            a NumPy array into one with ``PIL.Image.fromarray`` first — ``ndarray.tobytes()`` is raw
            pixels, not a file.
        resize_before_submit : bool, optional
            Resize before sending. ``False`` sends the file untouched, which is the documented
            opt-out for a caller who wants the original bytes on the wire.
        decode : bool, optional
            Attach each object's ``mask``, a counting answer's ``density.grid`` and a backbone's
            ``features.grid``, decoded.
        **params
            The model's own control parameters, encoded as in :meth:`predict` — a geometry value is
            one JSON array in one parameter. ``resize_before_submit`` is this client's own option,
            and is never sent as a parameter.

        Returns
        -------
        dict
            The same body ``predict`` answers, including a classification model's ``label``,
            ``confidence`` and ``scores``.

        Raises
        ------
        ApiError
            ``400`` when the bytes are not an image the API reads, ``413`` over the limit, ``503``
            when no machine is answering, ``504`` on a timeout.
        """
        name, payload, media_type = _upload(image)
        if resize_before_submit:
            target = self._target_side(model, params)
            if target is not None:
                prepared = _prepare_upload(payload, target)
                if prepared is not payload:
                    # The prepared bytes are a JPEG whatever the source was, and a multipart part
                    # that declares something it is not is a lie the API happens to forgive.
                    name, payload, media_type = f"{Path(name).stem}.jpg", prepared, "image/jpeg"
        body: dict[str, Any] = self._call(
            "POST",
            f"/models/{_segment(model)}/predict/upload",
            params=_model_params(params),
            files={"file": (name, payload, media_type)},
        )
        if decode:
            _decode_objects(body)
            _decode_density(body)
            _decode_features(body)
            _decode_image(body)
        return body

    def _declaration(self, model: str) -> dict[str, Any] | None:
        """Return what a model published about itself, fetching it at most once.

        Parameters
        ----------
        model : str
            The model id.

        Returns
        -------
        dict or None
            The ``GET /models/{id}`` body, or ``None`` where the fetch failed. A failure is cached
            like an answer: the side this client resizes to is a convenience, and asking again on
            every upload would turn one missing declaration into one request per image.

        Notes
        -----
        A failed fetch does not raise. The caller then sends the original bytes, and the predict
        call is what reports the failure — with the status and code the API actually meant.
        """
        if model not in self._declarations:
            try:
                self._declarations[model] = self.model(model)
            except (ApiError, requests.RequestException):
                self._declarations[model] = None
        return self._declarations[model]

    def _target_side(self, model: str, params: Mapping[str, Any]) -> int | None:
        """Work out the side this model would resize the image to anyway.

        Parameters
        ----------
        model : str
            The model id.
        params : mapping
            The parameters the caller passed, which may carry ``imgsz`` or ``side``.

        Returns
        -------
        int or None
            The side to resize to, or ``None`` where the model declared nothing to derive it from
            and the original bytes should travel.

        Notes
        -----
        The number is derived, never invented: a caller's ``imgsz`` or ``side`` is capped by the
        ceiling the model declared for that parameter, because a larger value would be clamped by
        the model and resizing to it would send pixels nobody uses. Without either, the model's
        published ``resolution`` is the answer, since that is the side its own preprocessing picks.
        """
        declared = self._declaration(model)
        if declared is None:
            return None
        for name in ("imgsz", "side"):
            requested = _as_side(params.get(name))
            if requested is None or requested <= 0:
                continue
            ceiling = _declared_ceiling(declared, name)
            if ceiling is not None:
                return min(requested, ceiling)
        resolution = declared.get("resolution")
        if isinstance(resolution, int) and resolution > 0:
            return resolution
        return None

    # -- geometry ------------------------------------------------------------

    def label_masks(self, pixels: np.ndarray, dataset: str) -> dict[str, np.ndarray]:
        """Split a palette mask into one boolean mask per class.

        Parameters
        ----------
        pixels : numpy.ndarray
            The mask image as ``(height, width, 3)`` — or ``(height, width, 4)`` as Pillow hands
            back an RGBA image. Read it from the dataset's own mask, which
            ``mask_bytes(dataset, row)`` returns.
        dataset : str
            The dataset whose palette applies. Its description is fetched once and reused.

        Returns
        -------
        dict of str to numpy.ndarray
            One ``(height, width)`` boolean array per class, in palette order.

        Raises
        ------
        ValueError
            The dataset publishes no palette, or a pixel holds a colour outside it.
        """
        classes = self.describe(dataset).get("classes")
        if not classes:
            raise ValueError(f"{dataset} publishes no palette")
        return label_masks(pixels, cast("list[Mapping[str, Any]]", classes))

    # -- transport -----------------------------------------------------------

    def _call(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json: Any = None,
        files: Mapping[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        """Send one request and decode its answer.

        Parameters
        ----------
        method : str
            The HTTP method.
        path : str
            The path from the API's origin, already quoted.
        params : mapping or None, optional
            The query string.
        json : any, optional
            A JSON body.
        files : mapping or None, optional
            A multipart body.
        timeout : float or None, optional
            Seconds to wait, where this call has its own budget. `None` uses the client's.

        Returns
        -------
        any
            The decoded JSON body.

        Raises
        ------
        ApiError
            The API refused the request.
        """
        response = self._session.request(
            method,
            f"{self.base}{path}",
            params=params,
            json=json,
            files=files,
            timeout=self.timeout if timeout is None else timeout,
        )
        if response.status_code >= 400:
            raise _error(response)
        return response.json()


def _model_params(params: Mapping[str, Any]) -> dict[str, Any]:
    """Encode a model's own parameters for the query string.

    Parameters
    ----------
    params : mapping
        The `**params` a caller passed to :meth:`Client.predict` or
        :meth:`Client.predict_file`.

    Returns
    -------
    dict
        The same names with values ready for the transport. A scalar is passed through — the
        transport knows how to write a number — while a list or a mapping becomes **one JSON value**
        in **one** parameter, which is the shape a geometry parameter declares: ``boxes`` is
        ``[[x, y, w, h, label], …]``, not five ``boxes`` parameters. A boolean becomes ``true`` or
        ``false``, because ``True`` is not what the API reads.

    Notes
    -----
    This is only for the model routes. The dataset filters keep the opposite convention on purpose:
    ``?split=train&split=val`` narrows a listing, and that repetition is a different contract with a
    different meaning, so it is not something a client may generalise.
    """
    encoded: dict[str, Any] = {}
    for name, value in params.items():
        if value is None:
            continue
        if isinstance(value, bool):
            encoded[name] = "true" if value else "false"
        elif isinstance(value, (list, tuple, dict)):
            encoded[name] = json.dumps(value, separators=(",", ":"))
        else:
            encoded[name] = value
    return encoded


def rle_decode(counts: str, size: Sequence[int]) -> np.ndarray:
    """Decode a COCO compressed RLE into the mask it describes.

    Parameters
    ----------
    counts : str
        The ``rle.counts`` string, verbatim.
    size : sequence of int
        ``(height, width)``, exactly as ``rle.size`` publishes it.

    Returns
    -------
    numpy.ndarray
        A ``(height, width)`` boolean array; ``True`` is the object.

    Raises
    ------
    ValueError
        The counts do not describe a mask of that size.

    Examples
    --------
    >>> mask = rle_decode(obj["rle"]["counts"], obj["rle"]["size"])   # doctest: +SKIP
    >>> int(mask.sum()) == obj["area"]                                # doctest: +SKIP
    True
    """
    runs = _runs(counts)
    height, width = int(size[0]), int(size[1])
    if int(runs.sum()) != height * width:
        raise ValueError(f"the counts describe {int(runs.sum())} pixels, not {height * width}")
    # Only the run boundaries are written and the parity of the boundaries before a pixel is the
    # pixel: one cumulative sum rather than one slice assignment per run.
    boundary = np.zeros(height * width + 1, dtype=np.int8)
    boundary[np.cumsum(runs)] = 1
    flat = np.cumsum(boundary[: height * width]) % 2 == 1
    # COCO flattens column-major, so the flat result is the mask read column by column.
    return cast("np.ndarray", flat.reshape(height, width, order="F"))


def _runs(counts: str) -> np.ndarray:
    """Read a compressed counts string's run lengths.

    Parameters
    ----------
    counts : str
        The string, verbatim.

    Returns
    -------
    numpy.ndarray
        One run length per entry, with COCO's delta encoding applied from the fourth on.
    """
    values: list[int] = []
    value = 0
    shift = 0
    for character in counts:
        chunk = ord(character) - 48
        value |= (chunk & 0x1F) << shift
        shift += 5
        if chunk & 0x20:
            continue
        if chunk & 0x10:  # the last chunk of a negative number is sign-extended
            value |= -1 << shift
        values.append(value + (values[-2] if len(values) > 2 else 0))
        value = 0
        shift = 0
    return np.asarray(values, dtype=np.int64)


def label_masks(image: np.ndarray, classes: Sequence[Mapping[str, Any]]) -> dict[str, np.ndarray]:
    """Split a palette mask into one boolean array per class.

    Parameters
    ----------
    image : numpy.ndarray
        ``(height, width, 3)`` or ``(height, width, 4)``, as an image decoder hands it back.
    classes : sequence of mapping
        Palette entries with ``name`` and ``color`` (``#rrggbb``) keys, exactly as a dataset's
        description publishes its ``classes``.

    Returns
    -------
    dict of str to numpy.ndarray
        One ``(height, width)`` boolean array per class, in palette order.

    Raises
    ------
    ValueError
        A pixel holds a colour the palette does not declare. Reading a mask the dataset never
        declared is a question about the dataset, and ignoring the pixel would hide it.
    """
    channels = image[..., :3].astype(np.uint32)
    keys = (channels[..., 0] << 16) | (channels[..., 1] << 8) | channels[..., 2]
    palette = np.array([_packed(entry["color"]) for entry in classes], dtype=np.uint32)
    order = np.argsort(palette)
    nearest = np.searchsorted(palette[order], keys)
    np.clip(nearest, 0, len(palette) - 1, out=nearest)  # a key past the end still has to compare
    if not np.array_equal(palette[order][nearest], keys):
        raise ValueError("the mask holds a colour that is not in the palette")
    labels = order[nearest]
    return {str(entry["name"]): labels == index for index, entry in enumerate(classes)}


def _packed(color: str) -> int:
    """Pack one ``#rrggbb`` colour into an integer, so a pixel can be compared with ``==``.

    Parameters
    ----------
    color : str
        The colour, as a description publishes it.

    Returns
    -------
    int
        Red in the top eight bits, blue in the bottom.

    Raises
    ------
    ValueError
        The colour is not six hexadecimal digits.
    """
    text = color.removeprefix("#")
    if len(text) != 6:
        raise ValueError(f"a colour must be #rrggbb, got {color!r}")
    red, green, blue = int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)
    return (red << 16) | (green << 8) | blue


# -- generated masks ---------------------------------------------------------

_MASK_PALETTE_31: tuple[tuple[int, int, int], ...] = tuple(
    (85 * red, 85 * green, 85 * blue)
    for red in range(4)
    for green in range(4)
    for blue in range(4)
    if (red + green + blue) % 2 == 0 and (red, green, blue) != (0, 0, 0)
)
"""The 31 flat colours an instance answer may use, in ascending lattice order.

Every channel is a multiple of 85, so two neighbouring colours are at least 85 apart in one channel
and further apart in Euclidean RGB; a picture that drifts a little stays nearer its own colour than
any other. Black is not here: it is the background, and it is what a caller's answer is classified
against besides these.
"""

_GWHS_SEMANTIC_RGB: dict[str, tuple[int, int, int]] = {
    "green wheat spikelet": (0, 170, 0),
    "bleached wheat spikelet": (0, 255, 255),
    "black spotted wheat spikelet": (85, 0, 85),
    "brown wheat spikelet": (0, 170, 170),
    "blackened wheat spikelet": (0, 0, 170),
}
"""The GWHS annotation's own five classes, by casefolded name, with the colour each one has.

A prompt naming only these classes keeps the dataset's colours, because an answer is worth
comparing with a published mask only when a class is the same colour in both.
"""

_MASK_MAX_CLASSES = 9
"""The most semantic classes one prompt asks for.

Past a handful of colours a generated picture blends or drops classes rather than drawing them, and
a palette longer than this stops being readable at a glance.
"""


def mask_prompt(classes: str | Sequence[str], task: str = "semantic") -> dict[str, Any]:
    """Write the segmentation prompt a hosted image model needs.

    Parameters
    ----------
    classes : str or sequence of str
        The categories to draw. A semantic request takes one comma-separated string —
        ``"wheat head, wheat leaf, wheat stem"`` — or a sequence of up to nine distinct names. An
        instance request takes one category only, because one prompt asks for every instance of one
        thing.
    task : str, optional
        ``"semantic"`` paints one flat colour per class; ``"instance"`` paints one flat colour per
        object. Any other value is refused.

    Returns
    -------
    dict
        ``task``, the ``prompt`` to send as the model's ``prompt`` parameter, and the ``palette``
        the answer is read with: one ``{"category", "rgb"}`` entry per class in the order asked, or
        the whole 31-colour lattice for an instance request.

    Raises
    ------
    ValueError
        The task is neither name, a class name is empty or repeated, a semantic request asks for
        more than nine classes, or an instance request is given more than one category.

    Notes
    -----
    Each class is bound to one fixed colour so the answer can be read back without guessing: the
    five GWHS classes keep the dataset's own colours, and any other list is bound to the first
    colours of the lattice an instance answer uses. The prompt asks for exact flat values with no
    shading, no gradients and no anti-aliasing, because the answer is read by colour.

    The prompt and the palette are written together, so the model and :func:`decode_mask` cannot
    disagree about which colour means which class.
    """
    if task not in {"semantic", "instance"}:
        raise ValueError(f"task must be 'semantic' or 'instance', not {task!r}")
    bindings = _semantic_bindings(classes) if task == "semantic" else _instance_bindings(classes)
    if task == "semantic":
        clauses = [
            f"every {name} pixel with flat solid RGB({red}, {green}, {blue})"
            for name, (red, green, blue) in bindings
        ]
        prompt = (
            "Generate a pixel-aligned semantic segmentation map of the input image. "
            f"Fill {_joined_clauses(clauses)}. Fill all other pixels with flat solid RGB(0, 0, 0). "
            "Use exact flat RGB values only, with no shading, no gradients, no anti-aliasing, "
            "and no text."
        )
    else:
        target = bindings[0][0]
        rgb_list = ", ".join(
            f"RGB({red}, {green}, {blue})" for red, green, blue in _MASK_PALETTE_31
        )
        prompt = (
            f"Generate a pixel-aligned instance segmentation map of every visible {target} in the "
            "input image. Fill all background pixels with flat solid RGB(0, 0, 0). Assign each "
            f"distinct {target} instance a different flat solid color chosen strictly from this "
            f"RGB list: {rgb_list}. Use exact flat RGB values only, with no shading, no gradients, "
            f"no anti-aliasing, and no text. Adjacent or touching {target} instances must use "
            "different RGB values from the list and be separated cleanly without color blending; "
            "preserve exact object silhouettes and positions."
        )
    return {
        "task": task,
        "prompt": prompt,
        "palette": [
            {"category": name, "rgb": [red, green, blue]} for name, (red, green, blue) in bindings
        ],
    }


def _semantic_bindings(classes: str | Sequence[str]) -> list[tuple[str, tuple[int, int, int]]]:
    """Bind each semantic class to the flat colour the prompt asks for it.

    Parameters
    ----------
    classes : str or sequence of str
        The classes to draw, as the caller wrote them.

    Returns
    -------
    list of (str, (int, int, int))
        One ``(name, rgb)`` pair per class, in the order asked.

    Raises
    ------
    ValueError
        A name is empty or repeated, or there are more than nine of them.
    """
    if isinstance(classes, str):
        names = [name.strip() for name in classes.split(",")]
    else:
        names = [name.strip() for name in classes]
    if not names or any(not name for name in names):
        raise ValueError("a semantic class name must not be empty")
    if len(names) > _MASK_MAX_CLASSES:
        raise ValueError(f"semantic takes at most {_MASK_MAX_CLASSES} classes, got {len(names)}")
    folded = [name.casefold() for name in names]
    if len(set(folded)) != len(folded):
        raise ValueError("semantic classes must be distinct")
    if all(name in _GWHS_SEMANTIC_RGB for name in folded):
        return [(name, _GWHS_SEMANTIC_RGB[name.casefold()]) for name in names]
    return [(name, _MASK_PALETTE_31[index]) for index, name in enumerate(names)]


def _instance_bindings(classes: str | Sequence[str]) -> list[tuple[str, tuple[int, int, int]]]:
    """Bind an instance request's one category to the whole lattice.

    Parameters
    ----------
    classes : str or sequence of str
        The category to draw every instance of.

    Returns
    -------
    list of (str, (int, int, int))
        The category repeated once per lattice colour, so the palette the answer is read with is
        the same 31 entries the prompt lists.

    Raises
    ------
    ValueError
        The value is not one category: a comma-separated string, an empty name, or a sequence that
        holds anything but exactly one name.
    """
    if isinstance(classes, str):
        target = classes.strip()
    else:
        names = list(classes)
        if len(names) != 1:
            raise ValueError(f"instance takes exactly one category, got {len(names)}")
        target = names[0].strip()
    if "," in target:
        raise ValueError("instance takes one category, not a comma-separated list")
    if not target:
        raise ValueError("instance needs one category")
    return [(target, colour) for colour in _MASK_PALETTE_31]


def _joined_clauses(clauses: Sequence[str]) -> str:
    """Join clauses the way an English sentence carries a list.

    Parameters
    ----------
    clauses : sequence of str
        One clause per class, in the order asked.

    Returns
    -------
    str
        The clause alone, two clauses joined by ``and``, or more joined with commas and a final
        ``, and``.
    """
    if len(clauses) == 1:
        return clauses[0]
    if len(clauses) == 2:
        return f"{clauses[0]} and {clauses[1]}"
    return f"{', '.join(clauses[:-1])}, and {clauses[-1]}"


def decode_mask(
    answer: Mapping[str, Any] | Image.Image | np.ndarray,
    spec: Mapping[str, Any],
    *,
    threshold: float = 56.0,
    min_pixels: int = 5,
    median: int = 0,
    size: tuple[int, int] | None = None,
) -> list[dict[str, Any]]:
    """Read a flat-colour segmentation picture back into objects.

    Parameters
    ----------
    answer : mapping or PIL.Image.Image or numpy.ndarray
        A prediction whose ``image`` carries the picture, or the picture itself as a Pillow image
        or an ``(height, width, 3)`` uint8 array. A mapping's ``image.picture`` is used when it is
        there, so an answer this client already decoded is not decoded twice.
    spec : mapping
        What :func:`mask_prompt` returned: the ``task`` and the ``palette`` naming each colour.
    threshold : float, optional
        How far a pixel may sit from a palette colour, in Euclidean RGB distance, and still count.
        The default of 56 is a third of the distance between neighbouring lattice colours: a
        generated picture is close to the flat colour it was asked for, not exact. Zero accepts
        only an exact match.
    min_pixels : int, optional
        The smallest connected component an instance answer keeps, in pixels at the picture's own
        size.
    median : int, optional
        An odd window of 3 or more, applied per channel before classification, for a picture whose
        colours are noisy at the edges. ``0`` reads the picture as it arrived.
    size : tuple of int or None, optional
        ``(width, height)`` to report the objects in. ``None`` takes it from the answer's ``frame``
        where that records the picture the model was given, and otherwise uses the picture's own
        size.

    Returns
    -------
    list of dict
        One object per nonempty class, or one per surviving component of an instance answer, in
        palette order and then in component order, each with the same ``category``, ``bbox``,
        ``score``, ``area`` and ``mask`` an object of this API carries: ``mask`` is a
        ``(height, width)`` boolean array, ``bbox`` is ``[x, y, width, height]``, and ``score`` is
        the mean colour confidence over the object's pixels.

    Raises
    ------
    ValueError
        A parameter is outside its range, the spec names no task or no palette, or the answer is
        not a picture this function can read.

    Notes
    -----
    The picture is classified by nearest-colour distance against black and the spec's palette, so
    nothing here knows how the model drew it. A semantic answer keeps one label per class; an
    instance answer takes every 8-connected component of at least ``min_pixels`` as its own object,
    in palette order and then in the row-major order of each component's first pixel. Separate
    components of one colour are never merged: a generated picture reuses a palette colour for
    bodies it places apart, and merging them would stretch one box across the picture. The
    components are found without a dependency: this client is numpy, requests and Pillow, and stays
    that way.
    """
    if threshold < 0:
        raise ValueError(f"threshold must be zero or positive, got {threshold}")
    if min_pixels < 1:
        raise ValueError(f"min_pixels must be at least 1, got {min_pixels}")
    if median != 0 and (median < 3 or median % 2 == 0):
        raise ValueError(f"median must be 0 or an odd number from 3, got {median}")
    task = spec.get("task")
    if task not in {"semantic", "instance"}:
        raise ValueError(f"spec.task must be 'semantic' or 'instance', not {task!r}")
    categories, colours = _mask_palette(spec)

    pixels = _mask_pixels(answer, median)
    frame = answer.get("frame") if isinstance(answer, Mapping) else None
    width, height = _mask_target(size, frame, (pixels.shape[1], pixels.shape[0]))
    labels, confidence = _nearest_colour(pixels, colours, threshold)
    if task == "semantic":
        return _semantic_objects(labels, confidence, categories, width, height)
    return _instance_objects(labels, confidence, categories, width, height, min_pixels)


def _mask_palette(spec: Mapping[str, Any]) -> tuple[list[str], list[tuple[int, int, int]]]:
    """Read the palette a spec carries, with black in front as the background.

    Parameters
    ----------
    spec : mapping
        A :func:`mask_prompt` answer.

    Returns
    -------
    tuple of (list of str, list of (int, int, int))
        The category of each palette entry in order, and the colours to classify against — black
        first, so a palette entry's label is its position in this list.

    Raises
    ------
    ValueError
        The spec carries no palette, or an entry is not a mapping with three integer channels.
    """
    entries = spec.get("palette")
    if not isinstance(entries, (list, tuple)) or not entries:
        raise ValueError("spec.palette must list at least one category")
    categories: list[str] = []
    colours: list[tuple[int, int, int]] = [(0, 0, 0)]
    for entry in entries:
        if not isinstance(entry, Mapping):
            raise ValueError(f"a palette entry must be a mapping, not {entry!r}")
        rgb = entry.get("rgb")
        if not isinstance(rgb, (list, tuple)) or len(rgb) != 3:
            raise ValueError(f"a palette entry needs an rgb triple, not {rgb!r}")
        try:
            colour = (int(rgb[0]), int(rgb[1]), int(rgb[2]))
        except (TypeError, ValueError):
            raise ValueError(f"a palette entry needs three integers, not {rgb!r}") from None
        categories.append(str(entry.get("category", "")))
        colours.append(colour)
    return categories, colours


def _mask_pixels(answer: Mapping[str, Any] | Image.Image | np.ndarray, median: int) -> np.ndarray:
    """Read an answer as a ``(height, width, 3)`` uint8 array, smoothing it where asked.

    Parameters
    ----------
    answer : mapping or PIL.Image.Image or numpy.ndarray
        The answer :func:`decode_mask` was given.
    median : int
        The window of the median filter, or ``0`` for none.

    Returns
    -------
    numpy.ndarray
        RGB pixels, row-major.

    Raises
    ------
    ValueError
        The answer carries no readable picture, or an array answer is not
        ``(height, width, 3)`` or ``(height, width, 4)`` uint8.
    """
    if isinstance(answer, Image.Image):
        pixels = np.array(answer.convert("RGB"), dtype=np.uint8)
    elif isinstance(answer, np.ndarray):
        if answer.dtype != np.uint8 or answer.ndim != 3 or answer.shape[2] not in (3, 4):
            raise ValueError(
                "an array answer must be (height, width, 3) or (height, width, 4) uint8, "
                f"not {answer.dtype} {answer.shape}"
            )
        pixels = np.ascontiguousarray(answer[..., :3])
    elif isinstance(answer, Mapping):
        image = answer.get("image")
        if not isinstance(image, Mapping):
            raise ValueError("answer carries no image object to decode")
        picture = image.get("picture")
        if not isinstance(picture, Image.Image):
            picture = decode_image(image, answer.get("frame"))
        pixels = np.array(picture.convert("RGB"), dtype=np.uint8)
    else:
        raise ValueError(
            f"an answer must be a mapping, a Pillow image or an array, not {type(answer).__name__}"
        )
    if median >= 3:
        pixels = np.array(
            Image.fromarray(pixels).filter(ImageFilter.MedianFilter(size=median)), dtype=np.uint8
        )
    return pixels


def _mask_target(
    size: tuple[int, int] | None, frame: object, picture: tuple[int, int]
) -> tuple[int, int]:
    """Work out the ``(width, height)`` the objects are reported in.

    Parameters
    ----------
    size : tuple of int or None
        The caller's own target, which wins over everything else.
    frame : object
        The answer's ``frame`` record, where it has one.
    picture : tuple of int
        The picture's own ``(width, height)``.

    Returns
    -------
    tuple of int
        The width and height to report in.

    Raises
    ------
    ValueError
        The caller's own size is not two positive integers.
    """
    if size is not None:
        width, height = int(size[0]), int(size[1])
        if width <= 0 or height <= 0:
            raise ValueError(f"size must be two positive integers, got {size!r}")
        return width, height
    if isinstance(frame, Mapping):
        frame_width, frame_height = frame.get("width"), frame.get("height")
        if (
            isinstance(frame_width, int)
            and not isinstance(frame_width, bool)
            and frame_width > 0
            and isinstance(frame_height, int)
            and not isinstance(frame_height, bool)
            and frame_height > 0
        ):
            return frame_width, frame_height
    return picture


def _nearest_colour(
    pixels: np.ndarray, colours: Sequence[tuple[int, int, int]], threshold: float
) -> tuple[np.ndarray, np.ndarray]:
    """Classify every pixel as the nearest palette colour, or as background.

    Parameters
    ----------
    pixels : numpy.ndarray
        ``(height, width, 3)`` uint8 RGB.
    colours : sequence of (int, int, int)
        Black first, then one entry per class, in palette order.
    threshold : float
        The largest Euclidean distance that still counts as that colour.

    Returns
    -------
    tuple of numpy.ndarray
        The ``(height, width)`` int32 label map — ``0`` is background and ``k`` is ``colours[k]`` —
        and the ``(height, width)`` float32 confidence map, ``1.0`` at an exact colour and ``0.0``
        outside the threshold.

    Notes
    -----
    One palette row at a time, so no ``pixels × palette`` distance array is ever built. The squared
    distance is an integer, which is exact; only the final root and the confidence are floating.
    """
    height, width = pixels.shape[:2]
    flat = pixels.reshape(-1, 3).astype(np.int16)
    best = np.full(flat.shape[0], 3 * 255 * 255 + 1, dtype=np.int32)
    nearest = np.zeros(flat.shape[0], dtype=np.int32)
    for index, (red, green, blue) in enumerate(colours):
        delta = flat - np.array([red, green, blue], dtype=np.int16)
        squared = delta[:, 0].astype(np.int32) ** 2
        squared += delta[:, 1].astype(np.int32) ** 2
        squared += delta[:, 2].astype(np.int32) ** 2
        closer = squared < best
        best[closer] = squared[closer]
        nearest[closer] = index
    distance = np.sqrt(best.astype(np.float64))
    labels = np.where((nearest > 0) & (distance <= threshold), nearest, 0).astype(np.int32)
    if threshold > 0.0:
        confidence = np.clip(1.0 - distance / threshold, 0.0, 1.0)
    else:
        confidence = np.ones_like(distance)
    confidence[labels == 0] = 0.0
    return labels.reshape(height, width), confidence.astype(np.float32).reshape(height, width)


def _resize_nearest(values: np.ndarray, width: int, height: int) -> np.ndarray:
    """Resize a label or confidence map without inventing a value between its entries.

    Parameters
    ----------
    values : numpy.ndarray
        A two-dimensional integer or floating map.
    width : int
        The target width.
    height : int
        The target height.

    Returns
    -------
    numpy.ndarray
        The same map at the target size, sampled nearest, or ``values`` itself where it already has
        that size.

    Notes
    -----
    The source pixel of target index ``i`` is ``i * source // target``, which is the mapping the
    JavaScript and Java clients use. Pillow's own ``NEAREST`` is centre-aligned and would pick
    different pixels, so two clients reading one answer would report different areas.
    """
    if values.shape[:2] == (height, width):
        return values
    source_height, source_width = values.shape[:2]
    rows = np.arange(height) * source_height // height
    columns = np.arange(width) * source_width // width
    return values[np.ix_(rows, columns)]


def _semantic_objects(
    labels: np.ndarray,
    confidence: np.ndarray,
    categories: Sequence[str],
    width: int,
    height: int,
) -> list[dict[str, Any]]:
    """Turn a classified picture into one object per nonempty class.

    Parameters
    ----------
    labels : numpy.ndarray
        The label map, at the picture's own size.
    confidence : numpy.ndarray
        The confidence map, at the same size.
    categories : sequence of str
        One name per palette entry, in label order.
    width : int
        The width to report in.
    height : int
        The height to report in.

    Returns
    -------
    list of dict
        The objects, in palette order.
    """
    labels = _resize_nearest(labels, width, height)
    confidence = _resize_nearest(confidence, width, height)
    objects: list[dict[str, Any]] = []
    for index, category in enumerate(categories, start=1):
        mask = labels == index
        if mask.any():
            objects.append(_mask_object(category, mask, confidence))
    return objects


def _instance_objects(
    labels: np.ndarray,
    confidence: np.ndarray,
    categories: Sequence[str],
    width: int,
    height: int,
    min_pixels: int,
) -> list[dict[str, Any]]:
    """Turn a classified picture into one object per surviving 8-connected component.

    Parameters
    ----------
    labels : numpy.ndarray
        The label map, at the picture's own size.
    confidence : numpy.ndarray
        The confidence map, at the same size.
    categories : sequence of str
        One category per palette entry, in label order.
    width : int
        The width to report in.
    height : int
        The height to report in.
    min_pixels : int
        The smallest component to keep, at the picture's own size.

    Returns
    -------
    list of dict
        The objects, in palette order and then in the row-major order of each component's first
        pixel. A component smaller than ``min_pixels``, and one that vanishes when the picture is
        scaled to the reporting size, contributes nothing.

    Notes
    -----
    Components are labelled before any resize, so a small body is measured at the resolution the
    model actually drew it at. Every surviving component keeps its own identifier: two components
    of one colour are two objects, because a generated picture may reuse a colour for bodies it
    places apart.
    """
    instances = np.zeros(labels.shape, dtype=np.int32)
    names: list[str] = []
    identifier = 0
    for index, category in enumerate(categories, start=1):
        colour = labels == index
        if not colour.any():
            continue
        components, count = _components(colour)
        sizes = np.bincount(components.ravel(), minlength=count + 1)
        keeps = sizes >= min_pixels
        keeps[0] = False
        surviving = np.flatnonzero(keeps)
        if not surviving.size:
            continue
        remap = np.zeros(count + 1, dtype=np.int32)
        remap[surviving] = np.arange(
            identifier + 1, identifier + 1 + surviving.size, dtype=np.int32
        )
        instances[colour] = remap[components[colour]]
        identifier += int(surviving.size)
        names.extend([category] * int(surviving.size))
    if not identifier:
        return []
    instances = _resize_nearest(instances, width, height)
    confidence = _resize_nearest(confidence, width, height)
    objects: list[dict[str, Any]] = []
    for instance, category in enumerate(names, start=1):
        mask = instances == instance
        if mask.any():
            objects.append(_mask_object(category, mask, confidence))
    return objects


def _components(mask: np.ndarray) -> tuple[np.ndarray, int]:
    """Label the 8-connected components of a boolean mask.

    Parameters
    ----------
    mask : numpy.ndarray
        A two-dimensional boolean array.

    Returns
    -------
    tuple of (numpy.ndarray, int)
        An int32 array of the same shape, ``0`` where the mask is false and ``1..count`` per
        component, and how many components there are. Components are numbered in row-major order
        of their first pixel, so a caller reading ``1..count`` reads them top-left first.

    Notes
    -----
    An iterative flood fill over the mask's own foreground pixels, so the cost follows the pixels
    set rather than the picture's area and no dependency is needed for it. Eight-connectivity is
    what a segformer's diagonal edge needs: two pixels meeting at a corner are one body, not two.
    """
    height, width = mask.shape
    inside = mask.tobytes()
    labels = [0] * (height * width)
    count = 0
    for start in np.flatnonzero(mask).tolist():
        if labels[start]:
            continue
        count += 1
        labels[start] = count
        stack = [start]
        while stack:
            position = stack.pop()
            row, column = divmod(position, width)
            for neighbour_row in range(max(0, row - 1), min(height, row + 2)):
                for neighbour_column in range(max(0, column - 1), min(width, column + 2)):
                    neighbour = neighbour_row * width + neighbour_column
                    if inside[neighbour] and not labels[neighbour]:
                        labels[neighbour] = count
                        stack.append(neighbour)
    return np.asarray(labels, dtype=np.int32).reshape(height, width), count


def _mask_object(category: str, mask: np.ndarray, confidence: np.ndarray) -> dict[str, Any]:
    """Describe one mask in the shape every object in this API has.

    Parameters
    ----------
    category : str
        The class or instance name.
    mask : numpy.ndarray
        A ``(height, width)`` boolean array holding at least one pixel.
    confidence : numpy.ndarray
        The confidence map, at the mask's size.

    Returns
    -------
    dict
        ``category``, ``bbox`` as ``[x, y, width, height]`` floats, ``score`` as the mean
        confidence over the mask, ``area`` in pixels, and the boolean ``mask`` itself.
    """
    rows = np.flatnonzero(mask.any(axis=1))
    columns = np.flatnonzero(mask.any(axis=0))
    top, bottom = int(rows[0]), int(rows[-1])
    left, right = int(columns[0]), int(columns[-1])
    return {
        "category": category,
        "bbox": [float(left), float(top), float(right - left + 1), float(bottom - top + 1)],
        "score": float(confidence[mask].mean()),
        "area": int(mask.sum()),
        "mask": mask,
    }


def decode_features(field: Mapping[str, Any]) -> np.ndarray:
    """Decode a backbone's ``features`` object into a three-dimensional array.

    Parameters
    ----------
    field : mapping
        The ``features`` object as the API publishes it: ``size``, ``dim``, ``dtype`` and ``data``.

    Returns
    -------
    numpy.ndarray
        ``(rows, columns, dim)`` float32, row-major and channels last. Cell ``[r, c]`` is the patch
        at row ``r`` and column ``c`` of the frame the network ran at.

    Raises
    ------
    ValueError
        The object carries a dtype this client does not read, a size that is not two positive
        integers, or a payload whose byte count disagrees with ``rows × columns × dim × 2``. Each
        is a body the contract does not describe, and guessing would publish a grid with the wrong
        shape.

    Notes
    -----
    The wire is base64 of little-endian float16, so the decoder is three calls: base64, a typed
    ``frombuffer``, and a reshape. The result is converted to float32 because half precision is
    what the model ran in, not what a caller's matrix multiplication wants; the raw ``data`` stays
    on the object beside the decoded ``grid``, so the encoding is still checkable.

    Examples
    --------
    >>> grid = decode_features(answer["features"])       # doctest: +SKIP
    >>> grid.shape                                       # doctest: +SKIP
    (32, 32, 1024)
    """
    if field.get("dtype") != "float16":
        raise ValueError(f"unsupported features dtype {field.get('dtype')!r}")
    size = field.get("size")
    if not isinstance(size, Sequence) or len(size) != 2:
        raise ValueError("features.size must be [rows, columns]")
    rows, columns = int(size[0]), int(size[1])
    dim = int(field.get("dim", 0))
    if rows <= 0 or columns <= 0 or dim <= 0:
        raise ValueError(f"features carries no grid: {rows}×{columns}×{dim}")
    payload = base64.b64decode(cast(str, field["data"]), validate=True)
    expected = rows * columns * dim * 2
    if len(payload) != expected:
        raise ValueError(
            f"features carries {len(payload)} bytes for a {rows}×{columns}×{dim} grid "
            f"of float16, expected {expected}"
        )
    grid = np.frombuffer(payload, dtype="<f2").astype(np.float32)
    return cast("np.ndarray", grid.reshape(rows, columns, dim))


def _crop_to_frame(picture: Image.Image, frame: Mapping[str, Any] | None) -> Image.Image:
    """Cut one answer picture back to the frame of the picture it edits.

    Parameters
    ----------
    picture : PIL.Image.Image
        The picture the model returned, at whatever frame the service generated.
    frame : mapping or None
        The answer's ``frame`` record: ``width``, ``height`` and a four-float ``content`` box.
        `None` leaves the picture alone.

    Returns
    -------
    PIL.Image.Image
        The picture, cropped where the record says the caller's own picture sits in it. A box
        covering the whole frame, or a record this function cannot read, returns the picture as it
        arrived rather than failing a decode that already succeeded.

    Notes
    -----
    This is a crop, not a resize: the answer keeps the model's own resolution. A caller laying it
    over the picture they sent scales once by ``frame["width"] / picture.width``.
    """
    if not isinstance(frame, Mapping):
        return picture
    content = frame.get("content")
    if not isinstance(content, (list, tuple)) or len(content) != 4:
        return picture
    try:
        left, top, right, bottom = (float(value) for value in content)
    except (TypeError, ValueError):
        return picture
    if left <= 0.0 and top <= 0.0 and right >= 1.0 and bottom >= 1.0:
        return picture
    box = (
        max(0, floor(left * picture.width)),
        max(0, floor(top * picture.height)),
        min(picture.width, ceil(right * picture.width)),
        min(picture.height, ceil(bottom * picture.height)),
    )
    if box[2] <= box[0] or box[3] <= box[1]:
        return picture
    return picture.crop(box)


def decode_image(field: Mapping[str, Any], frame: Mapping[str, Any] | None = None) -> Image.Image:
    """Decode a model's ``image`` object into a Pillow image.

    Parameters
    ----------
    field : mapping
        The ``image`` object as the API publishes it: ``media_type``, ``width``, ``height`` and
        ``data``.
    frame : mapping or None, optional
        The answer's ``frame`` record, where the service had to give the model a canvas. The
        picture is cropped to the box it names, so it has the shape of the picture that was edited.

    Returns
    -------
    PIL.Image.Image
        The picture the model produced, opened from the encoded file the answer carried, and cut
        back to the caller's frame where the answer records one.

    Raises
    ------
    ValueError
        The object carries no content type, a type that is not an image, or a payload Pillow cannot
        read. Each is a body the contract does not describe, and guessing would publish a picture
        whose format nobody declared.

    Notes
    -----
    The wire is base64 of the encoded file and nothing is re-encoded here: a decode and a re-encode
    would change the answer's bytes, and the bytes are the model's output. ``media_type`` is checked
    rather than sniffed, because the container is where a picture's format is decided.
    """
    media_type = field.get("media_type")
    if not isinstance(media_type, str) or not media_type.startswith("image/"):
        raise ValueError(f"image.media_type must be an image type, not {media_type!r}")
    payload = base64.b64decode(cast(str, field["data"]), validate=True)
    try:
        picture = Image.open(io.BytesIO(payload))
        picture.load()
    except (UnidentifiedImageError, OSError) as error:
        raise ValueError(
            f"image carries {len(payload)} bytes that are not a picture: {error}"
        ) from None
    return _crop_to_frame(picture, frame)


def _decode_image(body: dict[str, Any]) -> None:
    """Attach a model's decoded ``image.picture``, in place.

    Parameters
    ----------
    body : dict
        A prediction. A model that answers in geometry, a count or prose carries no ``image`` and is
        left alone.

    Raises
    ------
    ValueError
        When the object's header and payload disagree, which a correct backend cannot send.
    """
    image = body.get("image")
    if isinstance(image, dict):
        image["picture"] = decode_image(image, body.get("frame"))


def _decode_objects(body: dict[str, Any]) -> None:
    """Attach each object's decoded ``mask``, in place.

    Parameters
    ----------
    body : dict
        A prediction or an image detail, either of which carries ``objects`` where it has geometry.
    """
    for obj in cast("list[dict[str, Any]] | None", body.get("objects")) or []:
        rle = obj.get("rle")
        if isinstance(rle, dict):
            obj["mask"] = rle_decode(cast("str", rle["counts"]), cast("Sequence[int]", rle["size"]))


def _decode_density(body: dict[str, Any]) -> None:
    """Attach a counting answer's field as a two-dimensional ``grid``, in place.

    Parameters
    ----------
    body : dict
        A prediction. A mask answer carries no ``density`` and is left alone.

    Raises
    ------
    ValueError
        When the body's ``size`` and ``values`` disagree, which a correct backend cannot send.

    Notes
    -----
    The wire carries ``size`` and a flat row-major ``values``; adding ``grid`` is the same move as
    adding ``mask`` to an object, and the raw fields stay so a caller can still add the cells up.
    """
    density = body.get("density")
    if not isinstance(density, dict):
        return
    values = density.get("values")
    size = density.get("size")
    if not isinstance(values, list) or not isinstance(size, list) or len(size) != 2:
        return
    rows, columns = int(size[0]), int(size[1])
    if len(values) != rows * columns:
        raise ValueError(f"density says {rows}×{columns} but carries {len(values)} values")
    density["grid"] = np.asarray(values, dtype=float).reshape(rows, columns)


def _decode_features(body: dict[str, Any]) -> None:
    """Attach a backbone's decoded ``features.grid``, in place.

    Parameters
    ----------
    body : dict
        A prediction. A task model carries no ``features`` and is left alone.

    Raises
    ------
    ValueError
        When the object's header and payload disagree, which a correct backend cannot send.
    """
    features = body.get("features")
    if not isinstance(features, dict):
        return
    features["grid"] = decode_features(features)


def _declared_ceiling(declared: Mapping[str, Any], name: str) -> int | None:
    """Read the largest value a model declared for one side-like parameter.

    Parameters
    ----------
    declared : mapping
        A ``GET /models/{id}`` body.
    name : str
        The parameter to read, ``imgsz`` or ``side``.

    Returns
    -------
    int or None
        The ceiling of that parameter, or ``None`` where the model does not declare it — a model
        that resizes to one fixed side publishes that side as ``resolution`` instead, and has no
        knob to cap.
    """
    parameters = declared.get("parameters")
    if not isinstance(parameters, list):
        return None
    for parameter in parameters:
        if not isinstance(parameter, dict) or parameter.get("name") != name:
            continue
        # `imgsz` publishes the sides it was actually run at, as a list, rather than a range; `side`
        # publishes a range with `maximum`. Either way the largest accepted value is the ceiling,
        # and a value above it is clamped by the model anyway.
        values = parameter.get("values")
        if isinstance(values, list) and values:
            return int(values[-1])
        maximum = parameter.get("maximum")
        if isinstance(maximum, (int, float)):
            return int(maximum)
    return None


def _as_side(value: object) -> int | None:
    """Read a caller's ``imgsz`` value as a side, where it is one.

    Parameters
    ----------
    value : any
        The value the caller passed for ``imgsz``.

    Returns
    -------
    int or None
        The side, or ``None`` where the value is not a number. A value the client cannot read is
        left for the model to refuse: guessing here would resize to a side nobody asked for.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _prepare_upload(image: str | Path | bytes, target_side: int) -> bytes:
    """Prepare one photograph for upload, at the side the model will resize it to.

    Parameters
    ----------
    image : str or pathlib.Path or bytes
        The photograph, as a path or already read.
    target_side : int
        The longest side the result may have, in pixels.

    Returns
    -------
    bytes
        A JPEG of at most ``target_side`` pixels on its longest side, upright, with no EXIF left.
        **The caller's own object** where the image already fits: an image at or under the target
        keeps its bytes, its quality and its metadata. Bytes Pillow cannot read are also returned
        untouched — the API is the authority on what it decodes, and refusing here would replace
        its ``400`` with this client's opinion.

    Notes
    -----
    ``Image.draft`` is what makes this cheap for JPEGs: it tells the decoder to hand back a
    one-quarter or one-eighth scale, so a 12 MP photo is never fully decoded. Pillow only applies it
    to JPEG, which is the format an upload almost always is; a PNG is decoded at full size because
    its decoder has no shortcut.

    The EXIF transpose comes before the resize because the orientation tag is about the photograph
    as a whole, and a rotation after a non-square resize would have to resize twice to fit again.
    """
    if target_side <= 0:
        raise ValueError(f"target_side must be positive, got {target_side}")
    payload = image if isinstance(image, bytes) else Path(image).read_bytes()
    try:
        opened = Image.open(io.BytesIO(payload))
    except (UnidentifiedImageError, OSError):
        return payload
    with opened:
        if max(opened.size) <= target_side:
            # The header says it already fits: no decode, no re-encode, the file goes as it is.
            return payload
        if opened.format == "JPEG":
            # Before the first pixel is decoded; a no-op for anything that is not a JPEG.
            opened.draft("RGB", (target_side, target_side))
        upright = ImageOps.exif_transpose(opened).convert("RGB")
        # Pillow's own rule: fit inside the square, keep the aspect ratio, never enlarge. Anything
        # already smaller is left alone, which is also why the header check above can return early.
        upright.thumbnail((target_side, target_side), Image.Resampling.LANCZOS)
        encoded = io.BytesIO()
        upright.save(encoded, format="JPEG", quality=UPLOAD_QUALITY)
    return encoded.getvalue()


def _upload(image: str | Path | bytes) -> tuple[str, bytes, str]:
    """Read an upload into the three things a multipart part needs.

    Parameters
    ----------
    image : str or pathlib.Path or bytes
        The photograph, as a path or already read.

    Returns
    -------
    tuple of (str, bytes, str)
        A file name, the bytes, and a media type. The API decides the real type from the bytes, so
        the name and type here are only what multipart requires.
    """
    if isinstance(image, bytes):
        return "upload.jpg", image, "application/octet-stream"
    path = Path(image)
    suffix = path.suffix.lower()
    media_type = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".tif": "image/tiff",
        ".tiff": "image/tiff",
        ".gif": "image/gif",
    }.get(suffix, "application/octet-stream")
    return path.name, path.read_bytes(), media_type


def _segment(value: str) -> str:
    """Quote one path segment, so an id can never add a path of its own.

    Parameters
    ----------
    value : str
        A dataset or model id.

    Returns
    -------
    str
        The value, quoted.
    """
    return quote(str(value), safe="")


def _error(response: requests.Response) -> ApiError:
    """Turn a refusal into an :class:`ApiError`.

    Parameters
    ----------
    response : requests.Response
        The answer, whose status is at least 400.

    Returns
    -------
    ApiError
        The API's own code and message where the body carries them, and a code by status class
        where it does not.
    """
    try:
        detail = response.json().get("error", {})
    except ValueError:
        detail = {}
    failure = "internal_error" if response.status_code >= 500 else "invalid_request"
    code = detail.get("code") or failure
    message = detail.get("message") or response.text.strip() or response.reason
    return ApiError(response.status_code, str(code), str(message))
