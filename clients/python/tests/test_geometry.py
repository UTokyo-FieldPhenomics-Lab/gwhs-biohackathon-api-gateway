"""The decoders: a round trip through the counts string, the palette split, and generated masks."""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from rle_fixture import encode

from global_wheat import (
    _MASK_PALETTE_31,
    decode_mask,
    label_masks,
    mask_prompt,
    rle_decode,
)

EXAMPLE = Path(__file__).resolve().parents[3] / "clients/fixtures/example-prediction.json"
"""A recorded call: eighteen objects of a 512x512 prediction, each with its area and its RLE."""

CLASSES = [
    {"id": 0, "name": "background", "color": "#000000"},
    {"id": 1, "name": "head", "color": "#32ff84"},
    {"id": 2, "name": "stem", "color": "#3284ff"},
]

A1_PROMPT = (
    "Generate a pixel-aligned semantic segmentation map of the input image. Fill every wheat head "
    "pixel with flat solid RGB(0, 0, 170), every wheat leaf pixel with flat solid RGB(0, 85, 85), "
    "and every wheat stem pixel with flat solid RGB(0, 85, 255). Fill all other pixels with flat "
    "solid RGB(0, 0, 0). Use exact flat RGB values only, with no shading, no gradients, no "
    "anti-aliasing, and no text."
)
"""The prompt recorded for the A1 call: every clause is a class, a colour and nothing else."""

B2_PROMPT = (
    "Generate a pixel-aligned instance segmentation map of every visible wheat spikelet in "
    "the input image. Fill all background pixels with flat solid RGB(0, 0, 0). Assign each "
    "distinct wheat spikelet instance a different flat solid color chosen strictly from "
    "this RGB list: RGB(0, 0, 170), RGB(0, 85, 85), RGB(0, 85, 255), RGB(0, 170, 0), RGB(0, "
    "170, 170), RGB(0, 255, 85), RGB(0, 255, 255), RGB(85, 0, 85), RGB(85, 0, 255), RGB(85, "
    "85, 0), RGB(85, 85, 170), RGB(85, 170, 85), RGB(85, 170, 255), RGB(85, 255, 0), "
    "RGB(85, 255, 170), RGB(170, 0, 0), RGB(170, 0, 170), RGB(170, 85, 85), RGB(170, 85, "
    "255), RGB(170, 170, 0), RGB(170, 170, 170), RGB(170, 255, 85), RGB(170, 255, 255), "
    "RGB(255, 0, 85), RGB(255, 0, 255), RGB(255, 85, 0), RGB(255, 85, 170), RGB(255, 170, "
    "85), RGB(255, 170, 255), RGB(255, 255, 0), RGB(255, 255, 170). Use exact flat RGB "
    "values only, with no shading, no gradients, no anti-aliasing, and no text. Adjacent or "
    "touching wheat spikelet instances must use different RGB values from the list and be "
    "separated cleanly without color blending; preserve exact object silhouettes and "
    "positions."
)
"""The B2 instance prompt: one target, the whole lattice, and the boundary rule."""


def test_round_trip_on_a_mask_with_the_awkward_cases() -> None:
    """Every pixel position, including a first pixel that is set and a last that is not."""
    height, width = 7, 5
    flat = np.zeros(height * width, dtype=bool)
    flat[[0, 1, 2, 8, 9, 30, 34]] = True
    mask = rle_decode(encode(flat), (height, width))
    assert mask.shape == (height, width)
    assert np.array_equal(mask.reshape(-1, order="F"), flat)


def test_a_recorded_answer_decodes_to_its_own_area() -> None:
    """The published example is the fixture: each mask's pixel count is the ``area`` beside it."""
    prediction = json.loads(EXAMPLE.read_text(encoding="utf-8"))["response"]
    for obj in prediction["objects"]:
        mask = rle_decode(obj["rle"]["counts"], obj["rle"]["size"])
        assert int(mask.sum()) == int(obj["area"])


def test_counts_that_do_not_fit_their_size_are_refused() -> None:
    """A truncated string is a wrong question, not an empty mask."""
    with pytest.raises(ValueError, match="describe"):
        rle_decode(encode([True, False, True, False]), (3, 3))


def test_label_masks_splits_by_palette() -> None:
    """One boolean array per class, in palette order, from one pass over the pixels."""
    pixels = np.zeros((2, 3, 3), dtype=np.uint8)
    pixels[0, 0] = (0x32, 0xFF, 0x84)  # head
    pixels[1, 2] = (0x32, 0x84, 0xFF)  # stem
    masks = label_masks(pixels, CLASSES)
    assert masks["head"].sum() == 1 and masks["head"][0, 0]
    assert masks["stem"].sum() == 1 and masks["stem"][1, 2]
    assert masks["background"].sum() == 4


def test_label_masks_accepts_rgba() -> None:
    """A PNG may decode as RGBA, and the alpha channel is not part of the palette."""
    pixels = np.zeros((1, 1, 4), dtype=np.uint8)
    pixels[0, 0] = (0x32, 0xFF, 0x84, 255)
    assert label_masks(pixels, CLASSES)["head"][0, 0]


def test_a_colour_outside_the_palette_is_refused() -> None:
    """Silently dropping the pixel would hide a mask from a dataset that is not this one."""
    pixels = np.zeros((1, 1, 3), dtype=np.uint8)
    pixels[0, 0] = (1, 2, 3)
    with pytest.raises(ValueError, match="not in the palette"):
        label_masks(pixels, CLASSES)


def test_the_mask_palette_is_the_31_colour_lattice() -> None:
    """Every channel is a multiple of 85, the parity rule holds, and black is left out."""
    assert len(_MASK_PALETTE_31) == 31
    assert len(set(_MASK_PALETTE_31)) == 31
    expected = [
        (85 * red, 85 * green, 85 * blue)
        for red in range(4)
        for green in range(4)
        for blue in range(4)
        if (red + green + blue) % 2 == 0 and (red, green, blue) != (0, 0, 0)
    ]
    assert list(_MASK_PALETTE_31) == expected
    assert _MASK_PALETTE_31[0] == (0, 0, 170)
    assert _MASK_PALETTE_31[-1] == (255, 255, 170)


def test_a_semantic_prompt_is_the_recorded_a1_call() -> None:
    """Three classes outside GWHS take the first three lattice colours, and the text is exact."""
    spec = mask_prompt("wheat head, wheat leaf, wheat stem")
    assert spec["task"] == "semantic"
    assert spec["prompt"] == A1_PROMPT
    assert spec["palette"] == [
        {"category": "wheat head", "rgb": [0, 0, 170]},
        {"category": "wheat leaf", "rgb": [0, 85, 85]},
        {"category": "wheat stem", "rgb": [0, 85, 255]},
    ]


def test_an_instance_prompt_is_the_shared_b2_call() -> None:
    """One target is named everywhere, and the whole lattice is listed as the exact RGB list."""
    spec = mask_prompt(["wheat spikelet"], "instance")
    assert spec["task"] == "instance"
    assert spec["prompt"] == B2_PROMPT
    assert len(spec["palette"]) == 31
    assert {entry["category"] for entry in spec["palette"]} == {"wheat spikelet"}
    assert [entry["rgb"] for entry in spec["palette"]] == [list(rgb) for rgb in _MASK_PALETTE_31]


def test_a_gwhs_class_keeps_the_datasets_own_colour() -> None:
    """The five GWHS classes are matched casefolded and keep the colour a dataset mask uses."""
    spec = mask_prompt(["Green Wheat Spikelet", "blackened wheat spikelet"])
    assert spec["palette"] == [
        {"category": "Green Wheat Spikelet", "rgb": [0, 170, 0]},
        {"category": "blackened wheat spikelet", "rgb": [0, 0, 170]},
    ]
    assert (
        "Fill every Green Wheat Spikelet pixel with flat solid RGB(0, 170, 0) and every "
        "blackened wheat spikelet pixel with flat solid RGB(0, 0, 170). Fill all other"
    ) in spec["prompt"]


def test_a_class_outside_gwhs_moves_the_whole_list_to_the_lattice() -> None:
    """The binding is all or nothing: one foreign name means no class keeps a dataset colour."""
    spec = mask_prompt(["head", "green wheat spikelet"])
    assert spec["palette"] == [
        {"category": "head", "rgb": [0, 0, 170]},
        {"category": "green wheat spikelet", "rgb": [0, 85, 85]},
    ]


def test_semantic_clauses_are_joined_as_a_list() -> None:
    """One clause stands alone, two take ``and``, and three take commas and a final ``, and``."""
    one = mask_prompt("head")["prompt"]
    two = mask_prompt(["head", "leaf"])["prompt"]
    three = mask_prompt("head, leaf, stem")["prompt"]
    assert "Fill every head pixel with flat solid RGB(0, 0, 170). Fill all other" in one
    assert "RGB(0, 0, 170) and every leaf pixel with flat solid RGB(0, 85, 85). Fill all" in two
    assert (
        "RGB(0, 0, 170), every leaf pixel with flat solid RGB(0, 85, 85), and every stem" in three
    )


@pytest.mark.parametrize(
    ("classes", "task", "message"),
    [
        ("head", "panoptic", "task"),
        ("", "semantic", "empty"),
        ("head,,leaf", "semantic", "empty"),
        ("head,", "semantic", "empty"),
        (["head", " "], "semantic", "empty"),
        (["head", "HEAD"], "semantic", "distinct"),
        ([f"class {index}" for index in range(10)], "semantic", "at most"),
        ([], "semantic", "empty"),
        ("head, leaf", "instance", "one category"),
        (["head", "leaf"], "instance", "exactly one"),
        ([], "instance", "exactly one"),
        ("  ", "instance", "needs one"),
    ],
)
def test_bad_prompts_are_refused(classes: str | list[str], task: str, message: str) -> None:
    """A prompt that cannot be read back is refused here, not by the model or the decoder."""
    with pytest.raises(ValueError, match=message):
        mask_prompt(classes, task)


def test_a_semantic_answer_is_one_object_per_nonempty_class() -> None:
    """Each class the picture holds becomes one object, in palette order, with its own geometry."""
    pixels = np.zeros((6, 5, 3), dtype=np.uint8)
    pixels[1:3, 1:3] = (0, 0, 170)
    pixels[4, 3] = (0, 85, 85)

    objects = decode_mask(pixels, mask_prompt(["wheat head", "wheat leaf", "wheat stem"]))

    assert [obj["category"] for obj in objects] == ["wheat head", "wheat leaf"]
    head, leaf = objects
    assert head["bbox"] == [1.0, 1.0, 2.0, 2.0]
    assert head["area"] == 4
    assert head["score"] == 1.0
    assert head["mask"].dtype == bool
    assert head["mask"].shape == (6, 5)
    assert head["mask"][1:3, 1:3].all()
    assert int(head["mask"].sum()) == 4
    assert leaf["bbox"] == [3.0, 4.0, 1.0, 1.0]


def test_a_gwhs_semantic_answer_is_read_by_the_dataset_colours() -> None:
    """The decoder reads the same five colours the prompt bound, not the lattice."""
    pixels = np.zeros((1, 2, 3), dtype=np.uint8)
    pixels[0, 0] = (0, 170, 0)
    pixels[0, 1] = (0, 255, 255)
    spec = mask_prompt(["green wheat spikelet", "bleached wheat spikelet"])
    objects = decode_mask(pixels, spec)
    assert [obj["category"] for obj in objects] == [
        "green wheat spikelet",
        "bleached wheat spikelet",
    ]
    assert [obj["area"] for obj in objects] == [1, 1]


def test_a_near_colour_keeps_its_distance_as_its_score() -> None:
    """A pixel five away from its palette colour counts, with confidence below one."""
    pixels = np.zeros((2, 2, 3), dtype=np.uint8)
    pixels[0, 0] = (0, 0, 175)

    objects = decode_mask(pixels, mask_prompt("head"))

    assert len(objects) == 1
    assert objects[0]["area"] == 1
    assert objects[0]["score"] == pytest.approx(1.0 - 5.0 / 56.0)


def test_threshold_zero_accepts_only_exact_pixels() -> None:
    """The switch is a distance, so zero means the flat colour and nothing near it."""
    pixels = np.zeros((2, 2, 3), dtype=np.uint8)
    pixels[0, 0] = (0, 0, 170)
    pixels[1, 1] = (0, 0, 175)

    objects = decode_mask(pixels, mask_prompt("head"), threshold=0)

    assert len(objects) == 1
    assert objects[0]["area"] == 1
    assert objects[0]["score"] == 1.0


def test_a_pixel_farther_than_the_threshold_is_background() -> None:
    """White is 85 away from the nearest lattice colour, so a 56 ceiling drops it."""
    pixels = np.full((2, 2, 3), 255, dtype=np.uint8)
    assert decode_mask(pixels, mask_prompt("head")) == []


def test_an_instance_answer_gives_each_component_its_own_object() -> None:
    """Two bodies of one colour are two objects, in top-left order; a speck is nothing."""
    pixels = np.zeros((8, 8, 3), dtype=np.uint8)
    pixels[0:2, 0:3] = (0, 0, 170)
    pixels[5:7, 5:8] = (0, 0, 170)
    pixels[3, 7] = (0, 85, 85)
    pixels[2, 4:6] = (0, 85, 255)
    spec = mask_prompt("head", "instance")

    objects = decode_mask(pixels, spec)

    assert len(objects) == 2
    assert [obj["category"] for obj in objects] == ["head", "head"]
    assert [obj["area"] for obj in objects] == [6, 6]
    assert [obj["bbox"] for obj in objects] == [[0.0, 0.0, 3.0, 2.0], [5.0, 5.0, 3.0, 2.0]]
    assert objects[0]["mask"][0:2, 0:3].all()
    assert not objects[0]["mask"][5:7, 5:8].any()
    assert objects[1]["mask"][5:7, 5:8].all()
    assert not objects[1]["mask"][0:2, 0:3].any()

    loose = decode_mask(pixels, spec, min_pixels=1)
    assert [obj["area"] for obj in loose] == [6, 6, 1, 2]


def test_instance_order_is_palette_order_before_top_left() -> None:
    """A later palette colour above an earlier one still comes out after it."""
    pixels = np.zeros((4, 4, 3), dtype=np.uint8)
    pixels[0:2, 0:2] = (0, 85, 85)
    pixels[2:4, 2:4] = (0, 0, 170)

    objects = decode_mask(pixels, mask_prompt("head", "instance"), min_pixels=4)

    assert [obj["bbox"] for obj in objects] == [[2.0, 2.0, 2.0, 2.0], [0.0, 0.0, 2.0, 2.0]]


def test_an_instance_answer_is_not_capped_at_the_palette_size() -> None:
    """Thirty-two bodies of one colour are thirty-two objects, not one object per colour."""
    pixels = np.zeros((1, 64, 3), dtype=np.uint8)
    pixels[0, ::2] = (0, 0, 170)

    objects = decode_mask(pixels, mask_prompt("head", "instance"), min_pixels=1)

    assert len(objects) == 32
    assert {obj["area"] for obj in objects} == {1}


def test_instance_components_are_eight_connected() -> None:
    """Two pixels meeting at a corner are one body, which is what a drawn outline looks like."""
    pixels = np.zeros((3, 3, 3), dtype=np.uint8)
    pixels[0, 0] = (0, 0, 170)
    pixels[1, 1] = (0, 0, 170)

    objects = decode_mask(pixels, mask_prompt("head", "instance"), min_pixels=2)

    assert len(objects) == 1
    assert objects[0]["area"] == 2
    assert objects[0]["bbox"] == [0.0, 0.0, 2.0, 2.0]


def test_an_instance_resize_keeps_components_apart_and_drops_vanished_ones() -> None:
    """Nearest sampling keeps each component its own object and drops one it never samples."""
    picture = Image.new("RGB", (8, 8), (0, 0, 0))
    picture.putpixel((0, 0), (0, 0, 170))
    picture.putpixel((1, 3), (0, 0, 170))
    picture.paste((0, 0, 170), (4, 4, 6, 6))
    answer = {"image": {"picture": picture}, "frame": {"width": 4, "height": 4}}

    objects = decode_mask(answer, mask_prompt("head", "instance"), min_pixels=1)

    assert len(objects) == 2
    assert [obj["mask"].shape for obj in objects] == [(4, 4), (4, 4)]
    assert [obj["area"] for obj in objects] == [1, 1]
    assert [obj["bbox"] for obj in objects] == [[0.0, 0.0, 1.0, 1.0], [2.0, 2.0, 1.0, 1.0]]


def test_a_median_window_reads_through_a_speckle() -> None:
    """A one-pixel colour the model never meant is smoothed away before classification."""
    pixels = np.zeros((7, 7, 3), dtype=np.uint8)
    pixels[:, :] = (0, 0, 170)
    pixels[3, 3] = (0, 85, 85)
    spec = mask_prompt("head", "instance")

    assert len(decode_mask(pixels, spec, min_pixels=1)) == 2

    smoothed = decode_mask(pixels, spec, min_pixels=1, median=3)
    assert len(smoothed) == 1
    assert smoothed[0]["area"] == 49


def test_a_frame_crops_the_picture_and_sets_the_reporting_size() -> None:
    """The answer is cut to the box the caller's picture occupies, and reported in frame pixels."""
    picture = Image.new("RGB", (8, 4), (0, 0, 0))
    picture.paste((0, 0, 170), (0, 0, 4, 4))
    picture.paste((0, 85, 85), (4, 0, 8, 4))
    buffer = io.BytesIO()
    picture.save(buffer, format="PNG")
    answer = {
        "image": {
            "media_type": "image/png",
            "width": 8,
            "height": 4,
            "data": base64.b64encode(buffer.getvalue()).decode("ascii"),
        },
        "frame": {"width": 4, "height": 4, "content": [0.5, 0.0, 1.0, 1.0]},
    }

    objects = decode_mask(answer, mask_prompt(["head", "leaf"]))

    assert [obj["category"] for obj in objects] == ["leaf"]
    assert objects[0]["mask"].shape == (4, 4)
    assert objects[0]["area"] == 16


def test_a_frame_smaller_than_the_picture_is_reported_at_the_frames_size() -> None:
    """The model's canvas is not the caller's picture: the objects are reported in frame pixels."""
    picture = Image.new("RGB", (8, 6), (0, 0, 0))
    picture.paste((0, 0, 170), (2, 1, 6, 4))
    answer = {
        "image": {"picture": picture},
        "frame": {"width": 4, "height": 3, "content": [0.0, 0.0, 1.0, 1.0]},
    }

    objects = decode_mask(answer, mask_prompt("head"))

    assert len(objects) == 1
    assert objects[0]["mask"].shape == (3, 4)
    assert objects[0]["area"] == 2
    assert objects[0]["bbox"] == [1.0, 1.0, 2.0, 1.0]


def test_a_resize_takes_the_source_pixel_at_the_target_index() -> None:
    """Corner-aligned nearest, as the JavaScript and Java clients do: 6 → 3 samples 0, 2 and 4."""
    picture = Image.new("RGB", (6, 1), (0, 0, 0))
    picture.putpixel((1, 0), (0, 0, 170))
    answer = {"image": {"picture": picture}, "frame": {"width": 3, "height": 1}}

    objects = decode_mask(answer, mask_prompt("head"))

    assert objects == []


def test_an_explicit_size_wins_over_the_frame() -> None:
    """A caller comparing with their own picture says the size rather than inheriting one."""
    picture = Image.new("RGB", (8, 6), (0, 0, 0))
    picture.paste((0, 0, 170), (2, 1, 6, 4))
    answer = {
        "image": {"picture": picture},
        "frame": {"width": 4, "height": 3, "content": [0.0, 0.0, 1.0, 1.0]},
    }

    objects = decode_mask(answer, mask_prompt("head"), size=(8, 6))

    assert objects[0]["mask"].shape == (6, 8)
    assert objects[0]["area"] == 12


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"threshold": -1.0}, "threshold"),
        ({"min_pixels": 0}, "min_pixels"),
        ({"median": 2}, "median"),
        ({"median": 4}, "median"),
        ({"size": (0, 4)}, "size"),
    ],
)
def test_bad_decode_arguments_are_refused(kwargs: dict[str, object], message: str) -> None:
    """Each bound is checked before the picture is read, so a caller learns what to change."""
    with pytest.raises(ValueError, match=message):
        decode_mask(np.zeros((2, 2, 3), dtype=np.uint8), mask_prompt("head"), **kwargs)


@pytest.mark.parametrize(
    ("spec", "message"),
    [
        ({"palette": [{"category": "head", "rgb": [0, 0, 170]}]}, "task"),
        ({"task": "panoptic", "palette": [{"category": "head", "rgb": [0, 0, 170]}]}, "task"),
        ({"task": "semantic", "palette": []}, "palette"),
        ({"task": "semantic"}, "palette"),
        ({"task": "semantic", "palette": [{"category": "head", "rgb": [0, 0]}]}, "rgb"),
        ({"task": "semantic", "palette": [{"category": "head", "rgb": [0, 0, None]}]}, "integers"),
    ],
)
def test_a_spec_the_decoder_cannot_read_is_refused(spec: dict[str, object], message: str) -> None:
    """A palette that does not name colours is a wrong question, not an empty answer."""
    with pytest.raises(ValueError, match=message):
        decode_mask(np.zeros((2, 2, 3), dtype=np.uint8), spec)


def test_an_array_answer_must_be_rgb_uint8() -> None:
    """A float or two-dimensional array is not a picture this decoder reads."""
    spec = mask_prompt("head")
    with pytest.raises(ValueError, match="uint8"):
        decode_mask(np.zeros((2, 2), dtype=np.uint8), spec)
    with pytest.raises(ValueError, match="uint8"):
        decode_mask(np.zeros((2, 2, 3), dtype=np.float32), spec)


def test_an_answer_without_a_picture_is_refused() -> None:
    """A mapping with no image object names no picture to read."""
    with pytest.raises(ValueError, match="no image"):
        decode_mask({"objects": []}, mask_prompt("head"))
