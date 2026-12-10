"""The live HTTP surface: health, the error contract, and key authentication.

These tests pin what a participant — or the deploy script's smoke test, or a stranger who found the
host — sees. The three are one subject on purpose: the same middleware decides who gets in, and the
same helper builds every answer that says no.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from importlib.metadata import version as installed_version
from pathlib import Path
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from biohack_gateway.app import (
    API_KEY_HEADER,
    API_KEY_SCHEME,
    DOCS_PARENT_ORIGIN,
    SWAGGER_UI_BUNDLE_PATH,
    SWAGGER_UI_CSS_PATH,
    SWAGGER_UI_LICENSE_PATH,
    create_app,
)
from biohack_gateway.play import PLAY_PATH
from biohack_gateway.tokens import TokenPool

TEAM = "gw-01"
TOKEN = "zR3fTqk8Wm2Nv5Yc7Bd9Lh1Jp4Xs6Ag0Eu"
KEY = {"X-API-Key": TOKEN}


def _pool(path: Path) -> Path:
    """Write a pool holding one team's token, and return the path.

    Parameters
    ----------
    path : Path
        Where to write the pool.

    Returns
    -------
    Path
        The same path, so a caller can hand it to the app.
    """
    TokenPool({TEAM: TOKEN}).save(path)
    return path


@pytest.fixture
def pool_path(tmp_path: Path) -> Path:
    """Write a pool holding one team's token, and give its path."""
    return _pool(tmp_path / "tokens.json")


@pytest.fixture
def client(pool_path: Path, tmp_path: Path) -> Iterator[TestClient]:
    """Give a client for an app reading that pool, which answers errors instead of raising them.

    The index directory is a throwaway that does not exist: these tests are about the gate, and
    reading the host's real index would couple them to whatever has been published on this machine.
    """
    with TestClient(
        create_app(tokens_path=pool_path, index_dir=tmp_path / "index"),
        raise_server_exceptions=False,
    ) as test_client:
        yield test_client


@pytest.fixture
def routes(client: TestClient) -> Iterator[FastAPI]:
    """Give the app behind :func:`client`, with any route a test adds removed afterwards."""
    app = cast(FastAPI, client.app)
    before = len(app.router.routes)
    yield app
    del app.router.routes[before:]


def test_health_answers_without_a_key(client: TestClient) -> None:
    """Liveness is nobody's secret: a monitor and the deploy smoke test may both ask it."""
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": installed_version("biohack-gateway")}


@pytest.mark.parametrize("path", ["/docs", "/play", "/openapi.json"])
def test_the_contract_pages_answer_without_a_key(client: TestClient, path: str) -> None:
    """The page that lists the endpoints cannot send itself a header, and the contract is public."""
    assert client.get(path).status_code == 200


def test_the_reference_page_answers_with_its_own_files_without_a_key(client: TestClient) -> None:
    """A page cannot send a header for the files it loads, and they are public source anyway."""
    for path in (SWAGGER_UI_BUNDLE_PATH, SWAGGER_UI_CSS_PATH, SWAGGER_UI_LICENSE_PATH):
        response = client.get(path)

        assert response.status_code == 200, path
        assert response.content, path


def test_the_second_reference_ui_is_not_served(client: TestClient) -> None:
    """`/redoc` duplicated `/docs` and loaded its bundle from a floating CDN tag.

    Both pages would sit on the origin a participant's key is stored under, so the one nobody uses
    is one fewer way for a third party's script to reach it. A path that does not exist is refused
    like any other, rather than being a page that answers.
    """
    assert client.get("/redoc").status_code == 401


def test_anything_else_without_a_key_is_refused(client: TestClient) -> None:
    """Fail closed, including paths that do not exist, so the open surface cannot be enumerated."""
    response = client.get("/")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_key"


def test_a_key_nobody_issued_is_refused(client: TestClient) -> None:
    """An unknown key is refused, and is never echoed back into the answer."""
    presented = "a-guess-at-a-token"
    response = client.get("/", headers={"X-API-Key": presented})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_key"
    assert presented not in response.text


def test_a_valid_key_reaches_the_router(client: TestClient) -> None:
    """The gate opens for a key the pool holds, and what happens next is the router's business."""
    response = client.get("/", headers=KEY)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_a_method_that_does_not_exist_keeps_the_shape(client: TestClient) -> None:
    """``405`` is a rejection like any other, so it carries the one error body."""
    response = client.post("/health")

    assert response.status_code == 405
    assert response.json()["error"]["code"] == "invalid_request"


def test_invalid_input_is_400_not_422(client: TestClient, routes: FastAPI) -> None:
    """The contract has one bad-parameter answer, and FastAPI's default 422 is not part of it."""

    @routes.get("/probe")
    def probe(limit: int) -> dict[str, int]:
        return {"limit": limit}

    response = client.get("/probe", params={"limit": "many"}, headers=KEY)

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request"


def test_a_route_added_later_is_protected_by_default(client: TestClient, routes: FastAPI) -> None:
    """The gate is the default an endpoint inherits, not a decorator somebody has to remember."""

    @routes.get("/later")
    def later() -> dict[str, bool]:
        return {"reached": True}

    assert client.get("/later").status_code == 401
    assert client.get("/later", headers=KEY).status_code == 200


def test_an_unhandled_error_keeps_the_shape(client: TestClient, routes: FastAPI) -> None:
    """A crash is still the contract, and it says nothing about what broke or what it contained."""

    @routes.get("/boom")
    def boom() -> None:
        raise RuntimeError("a secret that must not reach the caller")

    response = client.get("/boom", headers=KEY)

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert "secret" not in response.text


def test_a_missing_pool_closes_the_gate(tmp_path: Path) -> None:
    """Before the first token is issued nobody gets in, which is the safe direction to fail in."""
    with TestClient(
        create_app(tokens_path=tmp_path / "absent.json", index_dir=tmp_path / "index"),
        raise_server_exceptions=False,
    ) as client:
        assert client.get("/", headers=KEY).status_code == 401
        assert client.get("/health").status_code == 200


def test_an_unreadable_pool_is_unavailable_and_heals(tmp_path: Path) -> None:
    """A pool that does not parse is the operator's problem: say so, keep serving, and recover."""
    path = tmp_path / "tokens.json"
    path.write_text("{]. not json", encoding="utf-8")

    with TestClient(
        create_app(tokens_path=path, index_dir=tmp_path / "index"), raise_server_exceptions=False
    ) as client:
        response = client.get("/", headers=KEY)

        assert response.status_code == 503
        assert response.json()["error"]["code"] == "unavailable"
        assert client.get("/health").status_code == 200

        _pool(path)
        assert client.get("/", headers=KEY).status_code == 404


def test_an_authenticated_request_is_attributed_to_its_team(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """The team id in the log is what replaces a counted quota, and the token is never in it."""
    with caplog.at_level(logging.INFO, logger="biohack_gateway.app"):
        client.get("/", headers=KEY)

    assert f"team={TEAM}" in caplog.text
    assert TOKEN not in caplog.text


def test_the_contract_declares_the_key_the_gate_demands(client: TestClient) -> None:
    """The reference cannot send a header it was never told about: the scheme is what tells it."""
    scheme = client.get("/openapi.json").json()["components"]["securitySchemes"][API_KEY_SCHEME]

    assert scheme == {"type": "apiKey", "in": "header", "name": API_KEY_HEADER}


def test_every_operation_but_liveness_is_declared_to_need_the_key(client: TestClient) -> None:
    """Declare the key operation by operation.

    Swagger UI attaches a credential per operation, so the requirement is written on each one rather
    than left to be inherited — an operation without it is tried without a key.
    """
    operations = {
        (method, path): operation.get("security")
        for path, item in client.get("/openapi.json").json()["paths"].items()
        for method, operation in item.items()
    }

    assert operations, "the document has no operations to check"
    assert {
        where: needed for where, needed in operations.items() if needed != [{API_KEY_SCHEME: []}]
    } == {("get", "/health"): []}


def test_the_document_root_declares_the_requirement_too(client: TestClient) -> None:
    """Someone reading the raw document should not have to infer the key from the description."""
    assert client.get("/openapi.json").json()["security"] == [{API_KEY_SCHEME: []}]


def test_the_reference_opens_on_the_call_that_needs_no_key(client: TestClient) -> None:
    """The first group a reader meets is liveness, and it is first because of where it is declared.

    Swagger UI orders its groups by the order of `paths` in this document — its tag sorter keeps
    what it is given — so this test pins the reader's first impression, not a formatting preference.
    """
    paths = client.get("/openapi.json").json()["paths"]

    assert next(iter(paths)) == "/health"
    assert paths["/health"]["get"]["tags"] == ["liveness"]


def test_the_reference_does_not_read_its_padlocks_backwards(client: TestClient) -> None:
    """Swagger marks an authorized call with a closed padlock, which on this page says the opposite.

    This page is where a key is entered, so a closed padlock belongs on the call that still needs
    one. The two glyphs are exchanged in the page's stylesheet and the button's label is written to
    match, so what the icon shows and what a screen reader hears are the same thing.
    """
    page = client.get("/docs").text
    locked = re.search(r'svg\.locked path \{ d: path\("([^"]+)"\)', page)
    unlocked = re.search(r'svg\.unlocked path \{ d: path\("([^"]+)"\)', page)

    assert locked and unlocked, "the page does not exchange the two padlocks"
    assert "6 5.6V6h2v-.801" in locked.group(1)  # the open shackle belongs to the authorized state
    assert "M12 8H8V5.199" in unlocked.group(1)  # the closed one to the state that needs a key
    assert "this call sends your key" in page and "this call needs your key" in page


def test_the_reference_page_carries_a_key_field(client: TestClient) -> None:
    """The reference page carries its own field for the key.

    The frame cannot show Swagger UI's own dialog where the reader is looking — the dialog centres
    on a frame that is as tall as the page — so a field at the top is how a key gets in.
    """
    page = client.get("/docs").text

    assert 'id="key-bar"' in page
    assert f'"{API_KEY_SCHEME}"' in page
    assert "preauthorizeApiKey" in page
    assert page.count('<div id="swagger-ui">') == 1  # the field is inserted before it, not over it


def test_the_reference_page_leaves_remembering_to_the_shared_store(client: TestClient) -> None:
    """Swagger UI is asked *not* to persist the key; the store the model page shares does that.

    Deliberately the opposite of what this page asked for until now. Two remembered copies of a
    secret cannot be cleared together, and the copy Swagger keeps is one the model page cannot
    clear — so the store is the only place a key is written, and both pages clear that one.
    """
    page = client.get("/docs").text

    assert '"persistAuthorization": false' in page
    assert "biohack-gateway/api-key" in page
    assert "apiKeyStore" in page


def test_both_framed_pages_share_one_store_for_the_key(client: TestClient) -> None:
    """One key, one place: set it on either page and the other uses it; clear it, both lose it."""
    reference = client.get("/docs").text
    play = client.get(PLAY_PATH).text

    for page in (reference, play):
        assert "biohack-gateway/api-key" in page
        assert "apiKeyStore.get()" in page
    # The model page offers the same two actions the reference does, because they act on one
    # key: one to use it, one to forget it everywhere.
    assert ">Use key<" in reference and ">Use key<" in play
    assert ">Forget<" in reference and ">Forget<" in play
    assert "apiKeyStore.clear()" in play


def test_the_reference_page_may_only_be_framed_by_the_site(client: TestClient) -> None:
    """A field for a secret belongs in a page that only one site may frame."""
    response = client.get("/docs")

    assert f"frame-ancestors {DOCS_PARENT_ORIGIN}" in response.headers["content-security-policy"]
    assert f'"{DOCS_PARENT_ORIGIN}"' in response.text


def test_the_reference_page_runs_only_scripts_from_this_host(client: TestClient) -> None:
    """The page a key is typed into must not execute a file somebody else can change.

    It loaded Swagger UI from a floating `@5` on jsdelivr and its icon from the framework's own
    site; both are this host's files now, and the policy says so.
    """
    response = client.get("/docs")
    control = response.headers["content-security-policy"]
    script_src = control.split("script-src ", 1)[1].split(";", 1)[0]

    assert "cdn.jsdelivr.net" not in response.text
    assert "fastapi.tiangolo.com" not in response.text
    assert "'self'" in script_src
    assert "'unsafe-inline'" not in script_src
    assert "'unsafe-eval'" not in script_src
    assert "http" not in script_src


def test_every_inline_script_carries_the_nonce_the_policy_names(client: TestClient) -> None:
    """`'unsafe-inline'` would admit an injected block as readily as ours; a nonce admits one."""
    response = client.get("/docs")
    nonce = re.search(r'<script nonce="([^"]+)"', response.text)

    assert nonce is not None
    assert f"'nonce-{nonce.group(1)}'" in response.headers["content-security-policy"]
    for tag in re.findall(r"<script[^>]*>", response.text):
        assert "nonce=" in tag or " src=" in tag, tag


def test_the_reference_assets_are_served_as_what_they_are(client: TestClient) -> None:
    """A browser decides from the content type before it runs or applies a file."""
    bundle = client.get(SWAGGER_UI_BUNDLE_PATH)
    stylesheet = client.get(SWAGGER_UI_CSS_PATH)

    assert "javascript" in bundle.headers["content-type"]
    assert "css" in stylesheet.headers["content-type"]
    assert "max-age" in bundle.headers["cache-control"]


def test_the_parent_origin_is_a_setting(tmp_path: Path) -> None:
    """The header and the reporter name one origin, so a harness can frame what it develops."""
    parent = "http://127.0.0.1:8080"
    with TestClient(
        create_app(
            tokens_path=_pool(tmp_path / "tokens.json"),
            index_dir=tmp_path / "index",
            docs_parent_origin=parent,
        )
    ) as client:
        response = client.get("/docs")

    assert f"frame-ancestors {parent}" in response.headers["content-security-policy"]
    assert f'"{parent}"' in response.text


def test_the_model_page_answers_without_a_key(client: TestClient) -> None:
    """The page is where a key is entered, so it cannot itself need a header to be reachable."""
    assert client.get(PLAY_PATH).status_code == 200


def test_the_model_page_is_not_in_the_contract(client: TestClient) -> None:
    """It is a page for a browser, not an operation: the reference must not list it."""
    assert PLAY_PATH not in client.get("/openapi.json").json()["paths"]


def test_the_model_page_loads_the_site_own_client(client: TestClient) -> None:
    """One decoder, and it is the published one.

    The page draws a mask with the documentation site's `clients/global-wheat.js` — the same file
    the Clients page hands a participant to download — loaded by URL. A copy beside this module
    would be a second decoder to keep in step with the one the site promises is correct.

    It is loaded as a **module**: the file is an ES module, and a classic `<script>` cannot parse
    its `export` — the tag is what failed, silently, before this test named it.
    """
    page = client.get(PLAY_PATH).text

    assert f'type="module" src="{DOCS_PARENT_ORIGIN}/clients/global-wheat.js"' in page
    assert "GlobalWheat.rle_decode" in page
    assert "function rle_decode" not in page  # the decoder is loaded, never copied


def test_the_curl_quotes_a_form_path_for_curls_own_parser(client: TestClient) -> None:
    """A `;` in a file name is curl's option separator, not part of the path.

    The shell quoting is one layer; curl reads the form value again after the shell has handed it
    over. `formFile` is the second layer, and it has to stay on the `-F` line rather than beside it.
    The browser behaviour — a `;` name uploading as one file — is checked by hand; this is the part
    a unit test can hold.
    """
    page = client.get(PLAY_PATH).text

    assert "const formFile = " in page
    assert 'file=@"' in page
    assert "shell(formFile(" in page


def test_the_page_says_what_the_javascript_file_variable_is(client: TestClient) -> None:
    """The JavaScript upload takes a File or Blob, so its snippet cannot name a path.

    The note is shown only for that tab and an upload, but the page without it leaves the reader a
    free variable: this test is why removing the explanation is a failing test rather than a quiet
    return of the confusion the release check found.
    """
    page = client.get(PLAY_PATH).text

    assert 'id="request-file-note"' in page
    assert "await readFile" in page
    assert "File</code> or <code>Blob" in page


def test_the_model_page_names_no_model_and_no_parameter_outside_its_presets(
    client: TestClient,
) -> None:
    """The page is built from `GET /models`, so supporting a new model needs no change to it.

    This is the invariant the page exists to hold: a model it cannot render is an incomplete
    declaration rather than a page that is not clever enough. One exception is deliberate and
    bounded: the preset table at the top names a model to choose what is *shown* first and to offer
    the calls known to work, and it never decides what is sent. The test holds the exception to that
    block — an id or a parameter name anywhere else is the invariant broken, and it would be broken
    quietly.
    """
    page = client.get(PLAY_PATH).text
    # The preset table is the bounded exception: an id or a parameter name anywhere outside it is
    # the invariant broken.
    start = page.index("const MODEL_PRESETS")
    end = page.index("let view = {...VIEW_BASE};")
    presets, rest = page[start:end], page[:start] + page[end:]

    named = (
        "sam3.1-meta",
        "gwfss-segformer-b4",
        "internvl-u",
        "dinov3-vitl16",
        "dinov3-vith16plus",
    )
    for name in named:
        assert name in presets, f"{name} left the preset area, so this test is stale"
        assert name not in rest, f"{name} appears outside the preset area"
    # A parameter is named only as an example writes it: a key. Decode mask calls the client's
    # `mask_prompt` and `decode_mask`, and those names are not a model's parameter — the page still
    # takes the class list and writes the instruction into whichever declared field it found.
    for name in ("prompt", "confidence_threshold", "imgsz"):
        assert f"{name}:" in presets, f"{name} left the preset area, so this test is stale"
        assert f"{name}:" not in rest, f"{name} appears outside the preset area"
    assert "/models/" in page and "/datasets/" in page  # it asks the surface instead


def test_the_page_shows_a_classification_answer_as_a_label_and_its_scores(
    client: TestClient,
) -> None:
    """A class answer has its own reading, and it does not borrow the prose or count slots.

    The label is the answer and the scores are the evidence; both sit above the picture so a
    reader sees them before the photograph, and the block is hidden for every other answer shape.
    """
    page = client.get(PLAY_PATH).text

    assert 'id="classification"' in page
    assert 'id="classification-label"' in page
    assert 'id="classification-scores"' in page
    assert "showClassification" in page
    assert "gwhs-head-view-cls" in page


def test_a_checkpoint_family_is_chosen_in_two_steps(client: TestClient) -> None:
    """The family names the row once; the checkpoint is the id that is actually called.

    A family is a presentation label, not a third id. The first dropdown carries a `family:` value,
    the second carries an id from `GET /models`, and every path that calls a model reads the pair
    through `selectedModel` — so a future family needs no change to the request.
    """
    page = client.get(PLAY_PATH).text

    assert 'id="variant" hidden' in page
    assert 'aria-label="checkpoint"' in page
    # The page groups by what `GET /models` says, not by a table of its own: a member added to the
    # host's model list appears under its family with no change to this file, and a family string
    # written here would be a second place to keep true.
    assert "entry.family" in page
    assert 'family: "' not in page
    assert "encodeURIComponent(selectedModel())" in page
    assert "encodeURIComponent(model.value)" not in page


def test_changing_the_model_takes_the_previous_answer_off(client: TestClient) -> None:
    """An answer belongs to the model that produced it, not to the picture it was drawn on.

    A previous answer used to survive a model change and read as the new model's. The model path now
    clears the answer while keeping the photograph, and a run that outlives the change is discarded
    rather than drawn under the id the reader chose afterwards.
    """
    page = client.get(PLAY_PATH).text
    start = page.index("const loadChosen = ")
    listener = page.index('model.addEventListener("change"', start)
    assert "clearAnswer();" in page[start:listener]
    assert "clearAnswer();" in page[page.index("const preview = ") :]
    assert "if (epoch !== modelEpoch)" in page


def test_the_model_page_has_one_view_toggle_per_layer(client: TestClient) -> None:
    """Each layer the picture can show has its own eye.

    The photograph, masks, the model's pixel layer, geometry (the reader's boxes and points and the
    model's boxes), legend and the machine watermark. The state is `aria-pressed` on the button, and
    the defaults are the table at the top of the script — the one place the page names a model, and
    only to choose what is shown first. The photograph comes first because it is what every other
    layer is drawn over; `results` is off by default because only a model that produces pixels
    answers one.
    """
    page = client.get(PLAY_PATH).text

    for layer in ("image", "masks", "results", "geometry", "legend", "watermark"):
        assert f'data-view="{layer}"' in page
    assert (
        "const VIEW_BASE = "
        "{image: true, masks: true, results: false, geometry: true, legend: false, "
        "watermark: true};" in page
    )
    # The landing model keeps its preset, and carries the example that is still answerable from the
    # cache when no backend is running — the one call a first-time reader presses.
    assert '"gwfss-segformer-b4": {' in page
    assert "landing: true" in page
    assert '{label: "gwfss organs", dataset: "gwfss", row: 4}' in page


def test_the_boxes_switch_sits_beside_the_list_it_switches(client: TestClient) -> None:
    """Editing the picture's boxes is part of the boxes control, not a row of the form.

    The switch is written once in the markup and moved into the `boxes` parameter's own cell, so the
    row reads label → the list → the mode, and the list and the switch together take the whole
    control column. A model that declares no `boxes` keeps it out of the document.
    """
    page = client.get(PLAY_PATH).text

    assert page.count('id="boxes-mode"') == 1
    assert 'cell.classList.add("geometry");' in page
    assert "cell.append(boxesMode);" in page
    assert '#play #parameters > label > .control.geometry > input[type="text"]' in page
    # The switch is no longer a grid item of its own.
    assert "#play #boxes-mode {\n  grid-column: 2;" not in page


def test_a_points_list_is_drawn_where_its_numbers_say(client: TestClient) -> None:
    """A geometry value typed into the field is the picture's other view, for points as for boxes.

    The marker carries the entry's own label rather than a vocabulary of its own: `1` and `0` are
    what this contract publishes, and a wider one would need no second renderer. The overlay is
    read-only for now — the gesture lands with the editor that shares one mode between the lists.
    """
    page = client.get(PLAY_PATH).text

    assert 'id="points" aria-hidden="true"' in page
    assert 'input.addEventListener("input", syncPoints)' in page
    assert "element.textContent = String(label)" in page
    assert "point-mark" in page
    assert 'parseGeometry(pointInput.value, "points", last && last.image)' in page
    # The picture's own size is the bound nothing below the page can apply.
    assert "params.${type} coordinates must be inside the picture" in page


def test_a_press_on_a_point_does_what_the_mode_group_says(client: TestClient) -> None:
    """One group decides what a press does: write 1, write 0, or remove.

    It replaced a selector for the next point beside a set of actions for the selected one — two
    groups with the same two answers sitting next to each other in the row. Nothing is selected now:
    the pressed mode is the whole state, so several negative points are one press each and a press
    on a point is never ambiguous.
    """
    page = client.get(PLAY_PATH).text

    assert 'pointModes.setAttribute("aria-label", "what a press does to a point")' in page
    assert 'let pointMode = "1";' in page
    assert "paintPoint(element, index, Number(pointMode))" in page
    assert "[[Math.round(at.x), Math.round(at.y), Number(pointMode)]]" in page
    assert "cell.append(pointModes, pointsMode)" in page


def test_the_boxes_switch_drops_its_words_before_it_leaves_the_line(client: TestClient) -> None:
    """A narrow row keeps the switch beside the list: the icons stay, the words go.

    Two states shown as an icon and a word are wider than a phone's control column. Rather than
    moving to a line of its own — which reads as another form row — the switch keeps its two icons
    and drops the words, while each button keeps a name for a screen reader and a title for a
    pointer.
    """
    page = client.get(PLAY_PATH).text

    assert page.count('class="mode-label"') == 2
    assert 'aria-label="edit"' in page and 'aria-label="locked"' in page
    assert "@container (max-width: 26rem)" in page
    assert "#play .mode-switch .mode-label {\n    display: none;" in page


def test_one_geometry_list_is_edited_at_a_time(client: TestClient) -> None:
    """The two lists share the picture, so only one of them answers the pointer.

    Asking to edit one locks the other: a press that starts a box must not also drop a point, and
    the switch states are what tells a reader which list is live. The points switch is a copy of the
    boxes one, so the two cannot drift apart in shape or in wording.
    """
    page = client.get(PLAY_PATH).text

    assert "const pointsMode = boxesMode.cloneNode(true)" in page
    assert "editor = available ? type : null" in page
    assert 'if (editor === "boxes" && !boxInput) editor = null' in page
    assert 'if (editor === "points" && !pointInput) editor = null' in page
    assert 'stage.classList.toggle("drawing", Boolean(editor))' in page


def test_a_point_takes_the_gestures_the_row_cannot(client: TestClient) -> None:
    """Add, carry, drop and relabel: one gesture each, and none of them needs a right button alone.

    The second button deletes on both geometry layers, and adding, carrying and relabelling are the
    left button plus the pressed mode — so a touch reader can do everything a mouse can and nothing
    depends on a right button alone.
    """
    page = client.get(PLAY_PATH).text

    # The stage's cancel of a box being drawn, then one per geometry layer.
    assert page.count('addEventListener("contextmenu"') == 3
    assert "const dragPoint = (element, index, event) =>" in page
    assert 'if (pointMode === "drop")' in page
    assert "points.splice(index, 1)" in page
    assert 'id="points" aria-hidden="true"' in page


def test_the_model_page_offers_an_examples_chip_per_known_call(client: TestClient) -> None:
    """A preset may carry calls known to work, and the page checks each before it offers one.

    The chip writes the address and the parameters the call was measured with, so a reader never
    types a prompt there is no reason to trust. What makes that safe is the filter: an example whose
    dataset left the directory, whose row left the dataset, or whose parameters the model no longer
    declares disappears rather than becoming a button that refuses.
    """
    page = client.get(PLAY_PATH).text

    assert 'id="examples-row"' in page and 'id="examples"' in page
    assert 'label: "18 heads"' in page  # the documented known-good call, as a chip
    assert 'label: "one box, 22 heads"' in page  # the same model with one example box
    assert 'label: "describe this picture"' in page
    assert 'label: "3 exemplars"' in page  # the counting model's call needs its boxes, not a prompt
    assert "datasetRows.has(example.dataset)" in page
    assert "declared.has(name)" in page


def test_a_picture_model_can_answer_its_masks_as_objects(client: TestClient) -> None:
    """Decode mask is the one picture answer that carries geometry, and the client decodes it.

    Nano Banana draws masks into the picture it returns; the client's `mask_prompt` builds an
    instruction whose palette is exact, and `decode_mask` reads those colours back into the same
    `objects` a segmentation model answers — on the reader's machine, at the size of the picture
    they sent. The mode is a checkbox beside the declared free-text field, and it writes the
    instruction into that field, so the request, the curl and the client snippets carry no mode of
    the page's own: `prompt`, `aspect_ratio` and `image_size` are still the whole query.
    """
    page = client.get(PLAY_PATH).text

    for id in ("nano-banana-3", "nano-banana-2.1", "nano-banana-2", "nano-banana-pro"):
        start = page.index(f'"{id}": {{')
        assert "maskMode: true" in page[start : start + 400], f"{id} lost its mask-mode flag"
    assert 'typeof GlobalWheat?.mask_prompt === "function"' in page
    assert 'typeof GlobalWheat?.decode_mask === "function"' in page
    assert 'check.type = "checkbox";' in page
    assert "Decode mask" in page
    # The instruction is the declared field's value, not a parameter beside it.
    assert 'text.value = problem ? "" : spec.prompt;' in page
    assert "mask_mode" not in page
    assert "search.set(field.name, value)" in page
    # The answer's picture is cropped to the reader's frame, read back, and decoded at the size of
    # the photograph on the page — never at the frame, whose side the model scaled: a 592×2509 row
    # arrives as a 483×2048 frame, and a mask decoded there lands 0.82 of the way across the row.
    assert "const pixels = picturePixels(result)" in page
    assert "const options = {size};" in page
    assert "GlobalWheat.decode_mask(pixels, spec, options)" in page
    assert "frame.width" in page and "image.naturalWidth" in page
    # The decoded answer opens masks, geometry and the legend; the raw picture is one press away.
    assert (
        "view = {...view, image: true, masks: true, geometry: true, legend: true, results: false};"
        in page
    )
    assert "const decoded = Boolean(maskControls && maskControls.on);" in page


def test_mask_mode_replaces_the_prompt_with_a_class_list_the_client_validates(
    client: TestClient,
) -> None:
    """A generated prompt must not be typed: the words and the palette are one decision.

    Checking the box hides the free-text field and shows a task and a class list, so a reader can
    never edit the 1,000-character RGB instruction and leave the decoder looking for a palette the
    model was not asked for. `mask_prompt` is the validator — its refusal is the field's title and
    `aria-invalid`, exactly as a geometry list says why it is not one — and turning the box off puts
    the reader's own phrase back.
    """
    page = client.get(PLAY_PATH).text

    assert 'check.setAttribute("aria-label", "Decode mask");' in page
    assert 'words.textContent = "Decode mask";' in page
    assert "the parameter's own label would focus the hidden field instead" in page
    assert 'segmented({name: "task", default: "semantic"}, ["semantic", "instance"])' in page
    assert 'panel.append(caption("task"), tasks, classesCaption, classes)' in page
    assert "text.hidden = state.on;" in page
    assert 'classes.setAttribute("aria-invalid", String(Boolean(problem)));' in page
    assert "classes.title = problem || wording.title;" in page
    assert "spec = GlobalWheat.mask_prompt(list, task);" in page
    assert 'classes.value = MASK_START[tasks.value || "semantic"];' in page
    # The class list is marked rather than silently emptied, and nothing stale is left to send.
    assert 'if (problem) text.dataset.untouched = "1";' in page
    assert "text.value = state.phrase;" in page


def test_the_class_field_names_and_suggests_what_the_task_takes(
    client: TestClient,
) -> None:
    """A semantic answer names several classes and an instance answer exactly one.

    The caption, the screen-reader name and the hint follow the task rather than naming one word for
    both, and switching the task replaces the other task's suggestion — the semantic sentence would
    otherwise be refused as a comma-separated instance list. A list the reader typed is kept, so the
    refusal they then see is about what they typed.
    """
    page = client.get(PLAY_PATH).text

    for label, name, title in (
        ("classes", "classes, comma-separated", "the classes to ask for, separated by commas"),
        ("class", "target class", "one category to separate into instances"),
    ):
        assert f'label: "{label}"' in page
        assert f'name: "{name}"' in page
        assert f'title: "{title}"' in page
    # One caption is kept, and `sync` rewrites it with the task's word.
    assert "const classesCaption = caption(WORDS.semantic.label);" in page
    assert "classesCaption.textContent = wording.label;" in page
    assert 'classes.setAttribute("aria-label", wording.name);' in page
    # A suggestion is replaced when the task changes; a list the reader typed is left to the
    # validator, which is where its refusal comes from.
    assert 'const other = task === "instance" ? MASK_START.semantic : MASK_START.instance;' in page
    assert "if (!classes.value.trim() || classes.value.trim() === other) {" in page
    assert "classes.value = MASK_START[task];" in page


def test_run_refuses_a_class_list_the_client_cannot_decode(client: TestClient) -> None:
    """A request with no instruction is refused here, not by the server as a missing prompt.

    `mask_prompt` is the validator, and an invalid list leaves the declared field empty by design —
    so without a guard the server would answer `prompt is required`, which is true of the field and
    silent about the comma an instance list must not carry. The refusal is said beside Run, in the
    validator's words, before the handler's first network call.
    """
    page = client.get(PLAY_PATH).text

    start = page.index('$("run").addEventListener("click"')
    handler = page[start:]
    guard = handler.index("if (maskControls && maskControls.on && maskControls.problem) {")
    first_call = handler.index("await call(")
    assert guard < first_call
    refusal = handler[guard:first_call]
    assert "return;" in refusal
    assert '"Decode mask needs a valid class list: " + maskControls.problem' in refusal


def test_the_two_mask_chips_are_the_calls_their_cache_entries_hold(client: TestClient) -> None:
    """A mask chip sets a mode as well as a call, and the mode is the one its warm entry used.

    `demo: true` claims the answer is already in the gateway's cache, and the cache key is the exact
    query: the chip writes the same class list, which builds the same instruction. A chip without a
    `maskMode` turns the mode off, so one model's examples never leave the previous one's mode on.
    """
    page = client.get(PLAY_PATH).text

    assert 'label: "organ masks"' in page
    assert 'maskMode: {task: "semantic", classes: "wheat head, wheat leaf, wheat stem"}' in page
    assert 'params: {image_size: "1K"}' in page
    assert 'label: "spikelet masks"' in page
    assert 'maskMode: {task: "instance", classes: "wheat spikelet"}' in page
    assert "if (maskControls) maskControls.apply(example.maskMode || null);" in page
    assert "if (example.maskMode)" in page
    # A mask chip is offered only where the controls it writes exist.
    assert "(!example.maskMode || Boolean(maskControls))" in page


def test_a_mask_layer_draws_a_decoded_mask_or_a_prediction_rle(client: TestClient) -> None:
    """One renderer for the two shapes an object's pixels arrive in.

    A prediction carries COCO `rle` and the page decodes it; Decode mask's client returns `mask`
    already decoded. Both are row-major 0/1 planes, so the same compositor paints them — and an
    object with neither is skipped rather than throwing the rest of the answer away.
    """
    page = client.get(PLAY_PATH).text

    assert "const maskPlane = (object) =>" in page
    assert "if (object.mask && object.mask.data" in page
    assert "GlobalWheat.rle_decode(object.rle.counts, height, width)" in page
    assert "const drawn = overlayFor(object, colours[order].colour);" in page
    assert "if (!drawn) return;" in page
    # A mask prompt's own palette colours a semantic answer, so the overlay matches the picture.
    assert "const maskPalette = (spec) =>" in page
    assert "masks ? maskPalette(spec) : palette" in page


def test_a_mask_is_decoded_in_the_photographs_own_pixels(client: TestClient) -> None:
    """A box and a mask must share one coordinate system, and it is the photograph's.

    `place` puts every box at `(x / image.naturalWidth) * 100` of the stage, which is the fitted
    photograph. A mask decoded into the answer's `frame` — the 2048-side picture the model was
    given, 483×2048 for a 592×2509 row — would take the frame's aspect instead: a head in the left
    third of the row lands a fifth of the way across it once the frame fills the pane, and every box
    past the first few is drawn off its object. The frame names the picture the answer was made for,
    never a size the page draws in, and a cached answer carries it too — so the photograph wins
    whenever there is one, and the frame is only the fallback.
    """
    page = client.get(PLAY_PATH).text

    start = page.index("const maskSize = (answer, image) => {")
    end = page.index("\n  };", start)
    body = page[start:end]
    assert "return [image.naturalWidth, image.naturalHeight];" in body
    assert body.index("image.naturalWidth") < body.index("frame.width")
    assert "frame.width" in body, "the fallback survives for a caller with no picture"


def test_an_instance_mask_drops_the_specks_jpeg_edges_leave(client: TestClient) -> None:
    """A compressed answer bleeds colour along an object's edge, and the decoder keeps it.

    The picture the model answers is JPEG, so the boundary between a mask colour and straw leaves a
    few pixels that survive the palette threshold as their own 8-connected component. One part in
    ten thousand of the picture — clamped to 25..80 px, so 43 px at 318×1344 and 80 px at 1K —
    drops flecks without discarding slender disconnected parts on larger frames. A semantic answer
    keeps the client's own default instead of paying for a threshold it does not need.
    """
    page = client.get(PLAY_PATH).text

    assert 'if (spec.task === "instance") {' in page
    assert "Math.min(\n              80," in page
    assert "Math.max(25, Math.round(pixels.width * pixels.height * 0.0001))," in page
    assert "const options = {size};" in page, "semantic keeps the client's default options"
    assert "const instanceColour = (object, pixels, spec) => {" in page
    assert 'masks && spec.task === "instance" && instanceColour(object, maskPixels, spec)' in page


def test_the_picture_zooms_and_pans_inside_its_pane(client: TestClient) -> None:
    """A 592×2509 row fitted whole is a strip a few hundred pixels wide; a reader must get closer.

    The pane keeps its fixed 32rem and clips the stage rather than scrolling it — this page reports
    its own height to the frame that holds it, so a scrollbar inside the picture would be a second
    viewport and the row a reader came to see would still be a strip. The wheel is bound to the pane
    so it answers on the letterbox band too, the stage carries the transform, and every label,
    border and handle divides its own size by the zoom through `--zoom-inv` so a mark stays readable
    instead of becoming a block.
    """
    page = client.get(PLAY_PATH).text

    assert 'id="zoom-controls"' in page
    for control in ("zoom-in", "zoom-out", "zoom-reset"):
        assert f'id="{control}"' in page
    assert page.index('id="zoom-controls"') > page.index('id="full"'), "it sits with the view eyes"
    start = page.index("#play #pane {")
    pane = page[start : page.index("}", start)]
    assert "height: 32rem;" in pane, "the pane keeps its fixed height"
    assert "overflow: hidden;" in pane, "the zoomed stage is clipped, never scrolled"
    assert "overflow-y" not in pane
    assert "scrollTop" not in page and "overflow-y: auto" not in page
    assert "transform-origin: 0 0;" in page
    assert "touch-action: none;" in page
    assert "const MIN_ZOOM = 1;" in page and "const MAX_ZOOM = 8;" in page
    assert 'stage.style.setProperty("--zoom-inv", String(1 / zoom));' in page
    assert 'pane.addEventListener("wheel", (event) => {' in page
    assert "}, {passive: false});" in page
    assert "Math.exp(-event.deltaY * 0.0015)" in page
    # The picture under the pointer stays under it, so the offset is solved around that point.
    assert "const localX = (anchorX - rect.left) / zoom;" in page
    assert "x: anchorX - originX - localX * zoom," in page
    # No picture hides the controls; a bound disables the button rather than doing nothing, and the
    # middle button is both the readout and the reset.
    assert "controls.hidden = !fitted;" in page
    assert '$("zoom-in").disabled = zoom >= MAX_ZOOM;' in page
    assert '$("zoom-reset").textContent = Math.round(zoom * 100) + "%";' in page
    # Marks are the page's size, never the photograph's.
    assert "border-width: calc(1.5px * var(--zoom-inv));" in page
    assert "border-width: calc(2px * var(--zoom-inv));" in page


def test_zoom_starts_over_with_the_picture_and_not_with_a_layer(client: TestClient) -> None:
    """The zoom belongs to a picture, not to a mask: a layer toggle must not lose the reader's view.

    A new photograph, a dropped answer and an exited viewer return to 100%; pressing an eye redraws
    the same photograph and keeps the scale. A double-click returns to the whole picture too, and a
    press with space held pans the view instead of drawing on the box or point under it.
    """
    page = client.get(PLAY_PATH).text

    start = page.index("const paint = async (url")
    assert "resetZoom()" in page[start : page.index("// What to try when an answer is empty")]
    start = page.index("const clearAnswer = () => {")
    assert "resetZoom()" in page[start : page.index("/** Empty the viewer", start)]
    start = page.index("const clearViewer = () => {")
    assert "resetZoom()" in page[start : page.index("// What computed the answer", start)]
    start = page.index("const render = () => {")
    assert "resetZoom" not in page[start : page.index("// A counting answer's field", start)]
    assert 'pane.addEventListener("dblclick", (event) => {' in page
    # Space is the pan modifier, so a press while it is held never starts a box or a point.
    assert "let spaceDown = false;" in page
    assert (
        'if (editor !== "boxes" || !boxInput || !last || spaceDown || event.button !== 0) return;'
        in page
    )
    assert (
        'if (editor !== "points" || !pointInput || !last || spaceDown || '
        "event.button !== 0) return;" in page
    )
    assert 'window.addEventListener("blur"' in page


def test_a_point_marker_is_centred_by_its_margin_and_scaled_about_it(client: TestClient) -> None:
    """The marker's centre is the percentage position it carries, and the inverse scale keeps it.

    It is centred with a negative half-size margin, not with ``translate(-50%, -50%)``: adding that
    transform would shift every marker up and left by half its box on top of the margin. Scaling
    about its own centre leaves the point where `place` put it at any zoom.
    """
    page = client.get(PLAY_PATH).text

    start = page.index("#play .point-mark {")
    rule = page[start : page.index("}", start)]
    assert "margin: -9px 0 0 -9px;" in rule
    assert "transform: scale(var(--zoom-inv));" in rule
    assert "translate(-50%" not in rule


def test_the_model_page_puts_a_prose_answer_above_the_picture(client: TestClient) -> None:
    """A model that answers in words has its answer above the picture, not under it.

    A prose model's result is the sentence, and the photograph beneath it is what the model read;
    under a fixed 32rem pane it also fell past the reader's first screen, because this page reports
    its whole height to the frame that holds it. So the disclosure is the caption's second row, and
    its summary is the length of the answer — the bar is what says there is one before anything is
    opened. A disclosure rather than a paragraph in the caption: a reasoning-guided answer runs to
    several hundred words, and the text scrolls inside the bar.
    """
    page = client.get(PLAY_PATH).text

    assert 'id="answer"' in page and 'id="answer-text"' in page
    assert page.index('id="answer"') < page.index('id="pane"'), "the answer sits above the picture"
    assert "#play #answer p" in page, "the bar is styled where the rest of the page is"
    assert '$("answer").open = true' in page, "a new answer is shown rather than hidden"
    assert '$("answer-summary").textContent' in page, "the bar names what it holds"
    assert page.count('"text answer · "') == 1, "the length is said once, not by the caption too"


def test_the_model_page_takes_a_class_colour_from_the_dataset(client: TestClient) -> None:
    """A class's colour is the dataset's to declare, and the page asks it rather than knowing it.

    `GET /datasets/<id>` publishes the palette the dataset's own mask images use, and the page tints
    a class with that colour so the demo and the dataset page agree. A class name or a colour
    written into the page would be a second answer to what a class looks like, and the two would go
    stale apart — the same invariant that keeps model ids out of the page.
    """
    page = client.get(PLAY_PATH).text

    assert "description.classes" in page
    for name in ("background", "head", "stem", "leaf"):
        assert f'"{name}"' not in page


def test_the_model_page_reads_the_image_without_cors(client: TestClient) -> None:
    """`data.global-wheat.com` sends no `access-control-allow-origin`, so the image must not ask.

    An `<img>` carrying `crossorigin` would not load there at all, and the canvas it is drawn on is
    tainted — which is why the page composites the mask through an offscreen canvas and never reads
    the photograph back. Decode mask reads the one picture it may: the answer's own `data:` file,
    on a canvas of its own, to find the colours the client was asked to put there.
    """
    page = client.get(PLAY_PATH).text

    assert "crossorigin=" not in page and "crossOrigin" not in page
    assert page.count("getImageData") == 1
    assert "picturePixels(result)" in page
    assert "putImageData" in page


def test_the_model_page_may_only_be_framed_by_the_site(client: TestClient) -> None:
    """The key is typed into this page, so only the documentation site may embed it."""
    response = client.get(PLAY_PATH)

    assert f"frame-ancestors {DOCS_PARENT_ORIGIN}" in response.headers["content-security-policy"]
    assert f'"{DOCS_PARENT_ORIGIN}"' in response.text


def test_the_model_page_may_run_its_decoder_and_draw_a_published_image(client: TestClient) -> None:
    """Two origins beyond this host, each for one named thing, and no wildcard anywhere.

    The decoder is the documentation site's, loaded from there so one file stays one file; a
    published row's picture comes from the public distribution; an upload's preview is a `blob:`
    URL the page makes itself.
    """
    control = client.get(PLAY_PATH).headers["content-security-policy"]
    script_src = control.split("script-src ", 1)[1].split(";", 1)[0]

    assert f" {DOCS_PARENT_ORIGIN}" in script_src
    assert "img-src 'self' data: blob: https://data.global-wheat.com" in control
    assert "*" not in control


def test_the_model_page_reports_its_height_to_the_same_site(tmp_path: Path) -> None:
    """Both framed pages share one reporter, and it names the origin the app was given."""
    parent = "http://127.0.0.1:8080"
    with TestClient(
        create_app(
            tokens_path=_pool(tmp_path / "tokens.json"),
            index_dir=tmp_path / "index",
            docs_parent_origin=parent,
        )
    ) as client:
        page = client.get(PLAY_PATH)

    assert f"frame-ancestors {parent}" in page.headers["content-security-policy"]
    assert f'"{parent}"' in page.text
    assert 'type="module" src="' + parent + '/clients/global-wheat.js"' in page.text
    assert 'SITE_ORIGIN = "' + parent + '"' in page.text


def test_the_model_page_copies_the_mask_into_canvas_order(client: TestClient) -> None:
    """The client decodes row-major, which is `ImageData`'s own order, so nothing is mapped here.

    COCO flattens column-major and the canvas is row-major; the transpose belongs to the decoder
    rather than to every page that draws a mask — which is why it is the client's, and why a page
    that maps an index again is now the bug rather than the fix.
    """
    page = client.get(PLAY_PATH).text

    assert "const at = index * 4;" in page
    assert "index % height" not in page
    # And the box is placed in the image's own fractions, so it stays on its object at any size the
    # pane gives the image. Nothing maps a scroll any more: the pane shows the whole photograph.
    assert "(x / image.naturalWidth) * 100" in page
    assert "scrollTop" not in page and "overflow-y: auto" not in page


def test_the_model_page_labels_each_box_with_its_score(client: TestClient) -> None:
    """The score is text over the raster, to two decimals, and never pixels inside it.

    The pane draws a photograph at whatever size fits in it — a 592×2509 row is a narrow strip — so
    a score painted into the bitmap would be a smudge there and a billboard on a wide crop. As an
    element it is the same size in both, and it is text a reader can select. Two decimals, because
    that is what a model's score is worth reading to.
    """
    page = client.get(PLAY_PATH).text

    assert "object.score.toFixed(2)" in page
    assert 'className = "mark"' in page
    # The box is a border on that element rather than a stroke in the bitmap.
    assert "strokeRect" not in page


def test_the_model_page_shows_the_same_call_as_a_command(client: TestClient) -> None:
    """What the controls send can be taken to a shell, and the key cannot be: it stays `$KEY`.

    The command is built from the controls rather than written down, so there is no second
    description
    of the surface to keep true; its origin is the page's own, which is the API's; and the one thing
    it must not carry is the key — a screenshot of this page, or a command line pasted into a chat,
    would otherwise carry a team's token.
    """
    page = client.get(PLAY_PATH).text

    assert "X-API-Key: $KEY" in page
    assert "location.origin + " in page
    assert "file=@" in page and "photo.jpg" in page
    # The command follows the controls, however many the model declares.
    assert 'parameters.addEventListener("input", refreshRequest)' in page


def test_the_model_page_says_how_new_the_count_is(client: TestClient) -> None:
    """A count is a probe's verdict, and the page shows its age rather than implying it is live.

    The gateway asks its backends on an interval, so the page must not present a verdict as if it
    were now: it prints how long ago the directory was read, grows that number by the second, asks
    again while it is on screen — and asks the *directory* only, because re-reading a declaration
    would rebuild the parameter controls under the reader's hands.
    """
    page = client.get(PLAY_PATH).text

    assert "checked_seconds_ago" in page
    assert '" · checked "' in page
    assert "setInterval(renderFacts, 1000)" in page
    assert "setInterval(poll, POLL_SECONDS * 1000)" in page
    assert 'call("/models")' in page
    assert "directory.models.find(" in page
    # One reading decides both the line and the button, so they cannot disagree.
    assert "running || !entry.backends_up" in page


def test_the_model_page_watermarks_what_computed_the_answer(client: TestClient) -> None:
    """Which machine ran the pass is part of the result, so it is written on the picture.

    A mask's boundary depends on the kernels that ran, so two machines can disagree on one call; the
    name, the card, the CUDA build and the torch version make that difference readable instead of
    mysterious. The chip carries whatever the backend reported — every field is optional, because a
    container that has not been rebuilt still answers — and it goes away when nothing was reported.
    """
    page = client.get(PLAY_PATH).text

    assert "computed_by" in page
    assert 'id="watermark"' in page
    assert '"CUDA " + computed.cuda' in page and '"torch " + computed.torch' in page
    assert "showMachine(answer)" in page  # a run names its machine
    assert "showMachine(null)" in page  # a preview and a cleared viewer name none


def test_the_model_page_shows_the_photograph_the_reader_chose(client: TestClient) -> None:
    """An upload is a picture like any other: choosing one draws it, none clears the box.

    The page previewed only published rows, so switching to "your own photograph" left the last
    row on screen — under a caption naming that row — until Run replaced it. A file is local, so
    it can be previewed the way a row is, and a source naming no picture yet shows no picture.
    """
    page = client.get(PLAY_PATH).text

    assert '$("file").addEventListener("change", preview)' in page
    assert "your photograph" in page
    assert "if (upload && !file)" in page
    assert "clearViewer()" in page
    # A replaced file is released rather than kept for the life of the page.
    assert "URL.revokeObjectURL" in page


def test_the_model_page_puts_the_image_before_the_model(client: TestClient) -> None:
    """The image is upstream of the model: a published row is a static object and needs no model.

    So the image row comes first — the page can fetch and preview that row before it knows which
    model will look at it — then the model and the knobs it declares, and Run closes that last row.
    The order is the causal one, which is also the order a reader works in.
    """
    page = client.get(PLAY_PATH).text

    assert (
        page.index('id="source"')
        < page.index('id="model"')
        < page.index('id="examples"')
        < page.index('id="parameters"')
        < page.index('id="run"')
    )


def test_the_model_page_lines_every_control_up_on_one_column(client: TestClient) -> None:
    """One label column and one control edge, from the key to Run.

    A row is a grouping for the markup and the reader, not a box: `display: contents` is what lets a
    row's label and its control group be the form grid's own children, so a model declaring three
    parameters and one declaring none look like the same page. The parameter rows reuse the same
    tracks through `subgrid`, which is why they are not a block of their own.
    """
    page = client.get(PLAY_PATH).text

    assert "grid-template-columns: max-content minmax(0, 1fr);" in page
    assert "#play #form > .row," in page and "display: contents;" in page
    assert "grid-template-columns: subgrid;" in page
    # `display: contents` outranks the user agent's `[hidden]`, so a hidden row keeps showing its
    # label with nothing beside it unless the hidden state is stated where the display is. A model
    # that declares no parameters and carries no example is the case that finds this.
    assert "#play #form > .row[hidden]," in page


def test_a_bounded_parameter_shows_the_number_it_is_set_to(client: TestClient) -> None:
    """A slider a reader cannot read is a slider they cannot set deliberately.

    The declaration carries the bounds and the default but no step, so the page picks one and shows
    the value with as many decimals as that step has places — `0.5` reads as `0.50` — and it names
    no parameter to do it.
    """
    page = client.get(PLAY_PATH).text

    assert 'createElement("output")' in page
    assert "toFixed(decimals)" in page
    assert 'input.type === "range"' in page


def test_the_model_page_does_not_restate_the_side_the_model_runs_at(
    client: TestClient,
) -> None:
    """The size is a control, and the fact after a run is `resolution_used`; prose would be a third.

    The same removal as the count beside the Run button: once the side became a declared parameter,
    the model row's "runs at 1008 px" contradicted the select one row below it, and a reader had two
    places to reconcile. The row is the pool's state — machines answering, requests they hold, how
    old that verdict is — and nothing else.
    """
    page = client.get(PLAY_PATH).text

    assert "entry.resolution" not in page
    assert '"runs at "' not in page, "the row does not print the side the model runs at"


def test_the_model_page_says_what_came_back_once(client: TestClient) -> None:
    """The count and the Σ check are one line in the figure's caption, and that is the only one.

    It used to be two: a count beside the Run button, with the resolution repeated from the model
    row. The reader needs one place to look after pressing Run, and it is the caption of the
    picture the answer is drawn on.
    """
    page = client.get(PLAY_PATH).text

    assert 'tally + " · Σ mask area = "' in page
    assert 'say(state, "")' in page  # nothing is left beside the button once the run has answered


def test_an_empty_answer_names_the_levers_the_model_declares(client: TestClient) -> None:
    """Zero objects with no warning is the one moment the page owes the reader a next step.

    An empty answer reads as a threshold set too high, so a reader lowers it, gets nothing again,
    and concludes the model cannot see the picture — measured on `sam3.1-meta`, where the phrase was
    the problem and the threshold was not. The hint is built from the declaration, so a model that
    declares neither a prompt nor boxes is told nothing rather than something false, and a counting
    answer keeps its blank because its count is the answer.
    """
    page = client.get(PLAY_PATH).text

    assert "try another phrase, or draw an example " in page
    assert 'typeof last.count === "number" ? "" : emptyHint()' in page


def test_the_reference_and_the_model_page_share_one_reporter(client: TestClient) -> None:
    """A second copy of a messaging contract is a second thing to keep true."""
    reference = client.get("/docs").text
    play = client.get(PLAY_PATH).text

    for page in (reference, play):
        assert page.count("const SITE_ORIGIN = ") == 1
    assert "docsHeight" in reference and "docsHeight" in play
    # Each page tells the reporter which box is the page, and the reference counts its key field.
    assert 'CONTAINER = "#swagger-ui"' in reference and 'EXTRA = "#key-bar"' in reference
    assert 'CONTAINER = "#play"' in play


def test_the_retired_example_photograph_routes_are_closed(client: TestClient) -> None:
    """No ``/play/example/*`` path is a route any more, and each is closed like every other path.

    The page's examples are published rows now, so this host no longer relays an object under the
    data distribution's ``dev/`` prefix. The three names it used to serve are checked by name: a
    retired path that still answered would be a fetcher this host did not intend to keep.
    """
    for name in ("carrot.jpg", "broccoli.jpg", "potted-plant.jpg"):
        assert client.get(f"/play/example/{name}").status_code == 401
        assert client.get(f"/play/example/{name}", headers=KEY).status_code == 404


def test_a_picture_answer_is_cut_back_to_the_frame_it_edits(client: TestClient) -> None:
    """A padded canvas is recorded, and the page crops the result to the photograph's own frame.

    The crop applies the same `frame` record the three clients apply, so the picture on screen is
    the one mapped to the photograph rather than the canvas the model generated.
    """
    page = client.get(PLAY_PATH).text

    assert "const cutToFrame = async (picture, frame)" in page
    assert "await cutToFrame(" in page
    assert 'canvas.toDataURL("image/png")' in page
