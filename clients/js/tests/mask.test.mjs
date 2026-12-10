// The mask prompts and their decoder: the exact request a generative model is given, and the
// objects its flat-colour answer turns into.
//
// The prompt strings are checked character for character, because the Python, Java and JavaScript
// clients must ask a model the same question; the palette is checked as the 31-triplet lattice it
// is defined to be, not as whatever the implementation happened to build. Decoding is checked on
// synthetic pixels, except the Node path, which runs a real PNG through `sharp` and is skipped
// where that devDependency is not installed.

import assert from "node:assert/strict";
import {test} from "node:test";

import {decode_mask, mask_prompt} from "../global-wheat.js";
import * as web from "../global-wheat.web.js";

// The lattice written out, so the computed list is compared against the definition rather than
// against itself: every i, j, k in 0..3 whose sum is even, black excluded, in (i, j, k) order.
const LATTICE = [
  [0, 0, 170],
  [0, 85, 85],
  [0, 85, 255],
  [0, 170, 0],
  [0, 170, 170],
  [0, 255, 85],
  [0, 255, 255],
  [85, 0, 85],
  [85, 0, 255],
  [85, 85, 0],
  [85, 85, 170],
  [85, 170, 85],
  [85, 170, 255],
  [85, 255, 0],
  [85, 255, 170],
  [170, 0, 0],
  [170, 0, 170],
  [170, 85, 85],
  [170, 85, 255],
  [170, 170, 0],
  [170, 170, 170],
  [170, 255, 85],
  [170, 255, 255],
  [255, 0, 85],
  [255, 0, 255],
  [255, 85, 0],
  [255, 85, 170],
  [255, 170, 85],
  [255, 170, 255],
  [255, 255, 0],
  [255, 255, 170],
];

/**
 * Build a pixel frame from a paint function.
 *
 * @param {number} width
 * @param {number} height
 * @param {Function} paint `(x, y) => [r, g, b]`; black where it returns nothing.
 * @param {number} [channels] 3 or 4; an alpha byte is opaque.
 * @returns {{data: Uint8Array, width: number, height: number}}
 */
function pixels(width, height, paint, channels = 3) {
  const data = new Uint8Array(width * height * channels);
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const rgb = paint(x, y) ?? [0, 0, 0];
      const at = (y * width + x) * channels;
      data[at] = rgb[0];
      data[at + 1] = rgb[1];
      data[at + 2] = rgb[2];
      if (channels === 4) data[at + 3] = 255;
    }
  }
  return {data, width, height};
}

/** The mask pixels of one object, in reading order. */
function marked(object) {
  const cells = [];
  for (let y = 0; y < object.mask.height; y += 1) {
    for (let x = 0; x < object.mask.width; x += 1) {
      if (object.mask.data[y * object.mask.width + x]) cells.push([x, y]);
    }
  }
  return cells;
}

// -- mask_prompt ---------------------------------------------------------------------------

test("a semantic prompt names one class in the GWHS canonical colour", () => {
  const spec = mask_prompt("green wheat spikelet");
  assert.equal(spec.task, "semantic");
  assert.equal(
    spec.prompt,
    "Generate a pixel-aligned semantic segmentation map of the input image. Fill every green " +
      "wheat spikelet pixel with flat solid RGB(0, 170, 0). Fill all other pixels with flat solid " +
      "RGB(0, 0, 0). Use exact flat RGB values only, with no shading, no gradients, no " +
      "anti-aliasing, and no text.",
  );
  assert.deepEqual(spec.palette, [{category: "green wheat spikelet", rgb: [0, 170, 0]}]);
});

test("two semantic classes are joined with 'and'", () => {
  const spec = mask_prompt(["green wheat spikelet", "brown wheat spikelet"]);
  assert.equal(
    spec.prompt,
    "Generate a pixel-aligned semantic segmentation map of the input image. Fill every green " +
      "wheat spikelet pixel with flat solid RGB(0, 170, 0) and every brown wheat spikelet pixel " +
      "with flat solid RGB(0, 170, 170). Fill all other pixels with flat solid RGB(0, 0, 0). Use " +
      "exact flat RGB values only, with no shading, no gradients, no anti-aliasing, and no text.",
  );
  assert.deepEqual(spec.palette, [
    {category: "green wheat spikelet", rgb: [0, 170, 0]},
    {category: "brown wheat spikelet", rgb: [0, 170, 170]},
  ]);
});

test("three semantic classes take a serial comma before 'and'", () => {
  const spec = mask_prompt("a, b, c");
  assert.equal(
    spec.prompt,
    "Generate a pixel-aligned semantic segmentation map of the input image. Fill every a pixel " +
      "with flat solid RGB(0, 0, 170), every b pixel with flat solid RGB(0, 85, 85), and every c " +
      "pixel with flat solid RGB(0, 85, 255). Fill all other pixels with flat solid RGB(0, 0, 0). " +
      "Use exact flat RGB values only, with no shading, no gradients, no anti-aliasing, and no text.",
  );
  assert.deepEqual(
    spec.palette.map((entry) => entry.rgb),
    [LATTICE[0], LATTICE[1], LATTICE[2]],
  );
});

test("an instance prompt carries all 31 colours in lattice order", () => {
  const spec = mask_prompt("wheat head", "instance");
  const rgbList = LATTICE.map(([red, green, blue]) => `RGB(${red}, ${green}, ${blue})`).join(", ");
  assert.equal(spec.task, "instance");
  assert.equal(
    spec.prompt,
    "Generate a pixel-aligned instance segmentation map of every visible wheat head in the input " +
      "image. Fill all background pixels with flat solid RGB(0, 0, 0). Assign each distinct wheat " +
      "head instance a different flat solid color chosen strictly from this RGB list: " +
      `${rgbList}. Use exact flat RGB values only, with no shading, no gradients, no ` +
      "anti-aliasing, and no text. Adjacent or touching wheat head instances must use different " +
      "RGB values from the list and be separated cleanly without color blending; preserve exact " +
      "object silhouettes and positions.",
  );
  assert.deepEqual(
    spec.palette,
    LATTICE.map((rgb) => ({category: "wheat head", rgb})),
  );
});

test("the lattice is the even-sum rule and nothing else", () => {
  assert.equal(LATTICE.length, 31);
  const seen = new Set();
  for (const [red, green, blue] of LATTICE) {
    assert.ok([red, green, blue].every((value) => value % 85 === 0 && value >= 0 && value <= 255));
    assert.equal((red / 85 + green / 85 + blue / 85) % 2, 0);
    assert.ok(red + green + blue > 0);
    const key = `${red},${green},${blue}`;
    assert.ok(!seen.has(key), `${key} appears twice`);
    seen.add(key);
  }
  // Lexicographic in (i, j, k) is also numeric on these channel levels, so a sort must be a no-op.
  assert.deepEqual(
    [...LATTICE].sort((left, right) => left[0] - right[0] || left[1] - right[1] || left[2] - right[2]),
    LATTICE,
  );
  assert.deepEqual(
    mask_prompt("head", "instance").palette.map((entry) => entry.rgb),
    LATTICE,
  );
});

test("the GWHS five keep their canonical colours in the requested order", () => {
  const spec = mask_prompt(["GREEN WHEAT SPIKELET", "blackened wheat spikelet", "Bleached Wheat Spikelet"]);
  assert.deepEqual(spec.palette, [
    {category: "GREEN WHEAT SPIKELET", rgb: [0, 170, 0]},
    {category: "blackened wheat spikelet", rgb: [0, 0, 170]},
    {category: "Bleached Wheat Spikelet", rgb: [0, 255, 255]},
  ]);
});

test("one class outside the GWHS five sends the whole request to the lattice", () => {
  const spec = mask_prompt(["green wheat spikelet", "head"]);
  assert.deepEqual(
    spec.palette.map((entry) => entry.rgb),
    [LATTICE[0], LATTICE[1]],
    "a subset must be all five, not a mix of canonical and lattice",
  );
});

test("a semantic request trims names and rejects an empty, repeated or oversized list", () => {
  assert.deepEqual(mask_prompt("  green wheat spikelet  ").palette[0], {
    category: "green wheat spikelet",
    rgb: [0, 170, 0],
  });
  assert.throws(() => mask_prompt(""), /empty/);
  assert.throws(() => mask_prompt("head, , symptom"), /empty/);
  assert.throws(() => mask_prompt(["head", " HEAD "]), /duplicate/);
  assert.throws(() => mask_prompt(["1", "2", "3", "4", "5", "6", "7", "8", "9", "10"]), /9/);
});

test("an instance request takes one target and refuses a list", () => {
  assert.equal(mask_prompt([" wheat head "], "instance").palette.length, 31);
  assert.equal(mask_prompt(" wheat head ", "instance").prompt.includes("every visible wheat head"), true);
  assert.throws(() => mask_prompt("head, symptom", "instance"), /one target/);
  assert.throws(() => mask_prompt(["head", "symptom"], "instance"), /exactly one/);
  assert.throws(() => mask_prompt([], "instance"), /exactly one/);
  assert.throws(() => mask_prompt("", "instance"), /empty/);
  assert.throws(() => mask_prompt(42, "instance"), /string/);
});

test("an unknown task is refused", () => {
  assert.throws(() => mask_prompt("head", "panoptic"), /task/);
});

// -- core decode_mask ----------------------------------------------------------------------

const GREEN = mask_prompt("green wheat spikelet");
const BROWN = mask_prompt(["green wheat spikelet", "brown wheat spikelet"]);

test("a semantic map decodes one object per class, in RGB and RGBA alike", () => {
  const paint = (x) => (x < 2 ? [0, 170, 0] : [0, 170, 170]);
  const rgb = decode_mask(pixels(4, 2, paint), BROWN);
  const rgba = decode_mask(pixels(4, 2, paint, 4), BROWN);
  assert.deepEqual(rgb, rgba);

  assert.deepEqual(rgb.map((object) => object.category), [
    "green wheat spikelet",
    "brown wheat spikelet",
  ]);
  assert.equal(rgb[0].area, 4);
  assert.deepEqual(rgb[0].bbox, [0, 0, 2, 2]);
  assert.equal(rgb[0].score, 1);
  assert.equal(rgb[0].mask.width, 4);
  assert.equal(rgb[0].mask.height, 2);
  assert.ok(rgb[0].mask.data instanceof Uint8Array);
  assert.deepEqual(marked(rgb[0]), [
    [0, 0],
    [1, 0],
    [0, 1],
    [1, 1],
  ]);
  assert.deepEqual(rgb[1].bbox, [2, 0, 2, 2]);
  assert.equal(rgb[1].area, 4);
});

test("a near colour scores by its distance, and one past the threshold is background", () => {
  const paint = (x) => [0, [170, 198, 226, 227][x], 0];
  const objects = decode_mask(pixels(4, 1, paint), GREEN);
  assert.equal(objects.length, 1);
  assert.equal(objects[0].area, 3, "distance 56 is inside, 57 is outside");
  assert.deepEqual(objects[0].bbox, [0, 0, 3, 1]);
  assert.equal(objects[0].score, 0.5, "(1 + 0.5 + 0) / 3");
});

test("threshold zero accepts only the exact palette colours", () => {
  const paint = (x) => (x === 0 ? [0, 170, 0] : [0, 171, 0]);
  const exact = decode_mask(pixels(2, 1, paint), GREEN, {threshold: 0});
  assert.equal(exact.length, 1);
  assert.equal(exact[0].area, 1);
  assert.equal(exact[0].score, 1);
  const forgiving = decode_mask(pixels(2, 1, paint), GREEN);
  assert.equal(forgiving[0].area, 2);
});

test("two disconnected blocks of one colour are two objects", () => {
  const head = mask_prompt("wheat head", "instance");
  const colour = head.palette[0].rgb;
  const left = new Set(["0,0", "1,0", "0,1", "1,1"]);
  const right = new Set(["5,0", "6,0", "5,1", "6,1"]);
  const paint = (x, y) => {
    const key = `${x},${y}`;
    return left.has(key) || right.has(key) ? colour : undefined;
  };
  const objects = decode_mask(pixels(8, 3, paint), head, {min_pixels: 1});
  assert.equal(objects.length, 2, "a gap is a second object, not a second part of one");
  for (const object of objects) {
    assert.equal(object.category, "wheat head");
    assert.equal(object.area, 4);
    assert.equal(object.score, 1);
  }
  assert.deepEqual(objects[0].bbox, [0, 0, 2, 2]);
  assert.deepEqual(marked(objects[0]), [
    [0, 0],
    [1, 0],
    [0, 1],
    [1, 1],
  ]);
  assert.deepEqual(objects[1].bbox, [5, 0, 2, 2]);
  assert.deepEqual(marked(objects[1]), [
    [5, 0],
    [6, 0],
    [5, 1],
    [6, 1],
  ]);
});

test("a diagonal chain of one colour is one 8-connected object", () => {
  const head = mask_prompt("wheat head", "instance");
  const colour = head.palette[0].rgb;
  const paint = (x, y) => (x === y ? colour : undefined);
  const objects = decode_mask(pixels(4, 4, paint), head, {min_pixels: 1});
  assert.equal(objects.length, 1, "pixels meeting at a corner touch");
  assert.equal(objects[0].area, 4);
  assert.deepEqual(objects[0].bbox, [0, 0, 4, 4]);
  assert.deepEqual(marked(objects[0]), [
    [0, 0],
    [1, 1],
    [2, 2],
    [3, 3],
  ]);
});

test("a component below min_pixels drops without taking its colour with it", () => {
  const head = mask_prompt("wheat head", "instance");
  const colour = head.palette[0].rgb;
  const paint = (x, y) => {
    const speck = x === 0 && y === 0;
    const block = x >= 3 && x <= 5 && y >= 1 && y <= 2;
    return speck || block ? colour : undefined;
  };
  const objects = decode_mask(pixels(6, 3, paint), head, {min_pixels: 2});
  assert.equal(objects.length, 1);
  assert.equal(objects[0].area, 6);
  assert.deepEqual(objects[0].bbox, [3, 1, 3, 2]);
  assert.equal(decode_mask(pixels(6, 3, paint), head, {min_pixels: 1}).length, 2);
});

test("instance ids follow palette order, then reading order", () => {
  const head = mask_prompt("wheat head", "instance");
  const first = head.palette[0].rgb;
  const second = head.palette[1].rgb;
  // Two blocks of each colour, all one pixel each and far apart.
  const cells = new Map([
    ["0,0", second],
    ["2,0", first],
    ["4,0", first],
    ["6,0", second],
  ]);
  const objects = decode_mask(pixels(8, 1, (x, y) => cells.get(`${x},${y}`)), head, {
    min_pixels: 1,
  });
  assert.deepEqual(
    objects.map((object) => object.bbox[0]),
    [2, 4, 0, 6],
    "the first colour's two objects come before the second colour's",
  );
  assert.deepEqual(
    objects.map((object) => object.area),
    [1, 1, 1, 1],
  );
});

test("an instance answer resamples every object from one id plane", () => {
  const head = mask_prompt("wheat head", "instance");
  const colour = head.palette[0].rgb;
  const paint = (x, y) => {
    if (x <= 1 || x >= 6) return colour; // two blocks, one at each edge
    return y === 1 && x === 3 ? colour : undefined; // one pixel no output column samples
  };
  const objects = decode_mask(pixels(8, 2, paint), head, {min_pixels: 1, size: [4, 2]});
  assert.equal(objects.length, 2, "the single pixel no output column samples disappears");
  assert.deepEqual(objects[0].bbox, [0, 0, 1, 2]);
  assert.equal(objects[0].area, 2);
  assert.deepEqual(objects[1].bbox, [3, 0, 1, 2]);
  assert.equal(objects[1].area, 2);
  const cells = objects.flatMap(marked);
  assert.equal(new Set(cells.map(([x, y]) => `${x},${y}`)).size, 4, "no pixel is in two masks");
  for (const object of objects) {
    assert.equal(object.mask.width, 4);
    assert.equal(object.mask.height, 2);
    assert.equal(object.score, 1);
  }
});


test("two instances of different colours stay separate objects", () => {
  const head = mask_prompt("wheat head", "instance");
  const paint = (x, y) =>
    y < 2 ? head.palette[0].rgb : x >= 2 ? head.palette[1].rgb : undefined;
  const objects = decode_mask(pixels(4, 4, paint), head, {min_pixels: 1});
  assert.equal(objects.length, 2);
  assert.deepEqual(objects[0].bbox, [0, 0, 4, 2]);
  assert.deepEqual(objects[1].bbox, [2, 2, 2, 2]);
});

test("median 3 removes a single-pixel noise mark and keeps a block", () => {
  const head = mask_prompt("head", "instance");
  const colour = head.palette[0].rgb;
  const speck = pixels(5, 5, (x, y) => (x === 2 && y === 2 ? colour : undefined));
  assert.equal(decode_mask(speck, head, {min_pixels: 1}).length, 1);
  assert.equal(decode_mask(speck, head, {min_pixels: 1, median: 3}).length, 0);

  const block = pixels(5, 5, (x, y) => {
    const inside = x >= 1 && x <= 3 && y >= 1 && y <= 3;
    return inside ? colour : undefined;
  });
  const filtered = decode_mask(block, head, {min_pixels: 1, median: 3});
  assert.equal(filtered.length, 1);
  assert.equal(filtered[0].mask.data[2 * 5 + 2], 1, "the centre survives");
});

test("a semantic answer resamples to the requested size by nearest neighbour", () => {
  const paint = (_x, y) => (y === 0 ? [0, 170, 0] : [0, 170, 170]);
  const objects = decode_mask(pixels(2, 2, paint), BROWN, {size: [4, 4]});
  assert.equal(objects.length, 2);
  assert.deepEqual(objects[0].bbox, [0, 0, 4, 2]);
  assert.equal(objects[0].area, 8);
  assert.equal(objects[0].mask.width, 4);
  assert.equal(objects[0].mask.height, 4);
  assert.deepEqual(objects[1].bbox, [0, 2, 4, 2]);
  assert.equal(objects[1].area, 8);
});

test("an instance answer resamples its mask and reports the emitted area", () => {
  const head = mask_prompt("head", "instance");
  const colour = head.palette[0].rgb;
  const paint = (x, y) => (x >= 1 && x <= 2 && y >= 1 && y <= 2 ? colour : undefined);
  const objects = decode_mask(pixels(4, 4, paint), head, {min_pixels: 1, size: {width: 2, height: 2}});
  assert.equal(objects.length, 1);
  assert.equal(objects[0].mask.width, 2);
  assert.equal(objects[0].mask.height, 2);
  assert.deepEqual(objects[0].bbox, [1, 1, 1, 1]);
  assert.equal(objects[0].area, 1);
});

test("a malformed option is refused before any pixel is read", () => {
  const frame = pixels(1, 1, () => [0, 170, 0]);
  assert.throws(() => decode_mask(frame, GREEN, {threshold: -1}), /threshold/);
  assert.throws(() => decode_mask(frame, GREEN, {min_pixels: 0}), /min_pixels/);
  assert.throws(() => decode_mask(frame, GREEN, {median: 2}), /median/);
  assert.throws(() => decode_mask(frame, GREEN, {median: 4}), /median/);
  assert.throws(() => decode_mask(frame, GREEN, {size: [0, 2]}), /size/);
  assert.throws(() => decode_mask(frame, GREEN, {size: {width: 1.5, height: 2}}), /size/);
});

test("pixels and a spec that are not the decoder's are refused", () => {
  const frame = pixels(1, 1, () => [0, 170, 0]);
  assert.throws(() => decode_mask({...frame, data: new Uint8Array(2)}, GREEN), /bytes/);
  assert.throws(() => decode_mask({width: 1, height: 1, data: "pixels"}, GREEN), /Uint8Array/);
  assert.throws(() => decode_mask(frame, {task: "panoptic", palette: GREEN.palette}), /task/);
  assert.throws(() => decode_mask(frame, {task: "semantic", palette: []}), /palette/);
  assert.throws(
    () => decode_mask(frame, {task: "semantic", palette: [{category: "a", rgb: [0, 0]}]}),
    /three RGB/,
  );
});

// -- browser entry -------------------------------------------------------------------------

test("the browser entry exports both names, on the module and on globalThis", () => {
  assert.equal(web.mask_prompt, mask_prompt);
  assert.equal(typeof web.decode_mask, "function");
  assert.equal(web.default.mask_prompt, mask_prompt);
  assert.equal(web.default.decode_mask, web.decode_mask);
  assert.equal(globalThis.GlobalWheat.decode_mask, web.decode_mask);
  assert.equal(globalThis.GlobalWheat.mask_prompt, web.mask_prompt);
});

test("the browser decoder reads an answer's picture and defaults to the frame's size", async (t) => {
  const real = {createImageBitmap: globalThis.createImageBitmap, OffscreenCanvas: globalThis.OffscreenCanvas};
  const seen = {canvases: [], closed: false};
  const source = pixels(4, 4, (x) => (x < 2 ? [0, 170, 0] : [0, 170, 170]), 4);
  const rgba = new Uint8ClampedArray(source.data);
  globalThis.createImageBitmap = async (blob) => {
    assert.ok(blob instanceof Blob);
    return {
      width: 4,
      height: 4,
      close() {
        seen.closed = true;
      },
    };
  };
  globalThis.OffscreenCanvas = class {
    constructor(width, height) {
      seen.canvases.push([width, height]);
    }
    getContext() {
      return {
        drawImage() {},
        getImageData() {
          return {data: rgba};
        },
      };
    }
  };
  t.after(() => {
    globalThis.createImageBitmap = real.createImageBitmap;
    globalThis.OffscreenCanvas = real.OffscreenCanvas;
  });

  const answer = {
    image: {media_type: "image/png", width: 4, height: 4, data: Buffer.from([1, 2, 3]).toString("base64")},
    frame: {width: 2, height: 2, content: [0, 0, 1, 1]},
  };
  const objects = await web.decode_mask(answer, BROWN);
  assert.deepEqual(seen.canvases, [[4, 4]]);
  assert.equal(seen.closed, true);
  assert.equal(objects.length, 2);
  assert.equal(objects[0].mask.width, 2);
  assert.equal(objects[0].mask.height, 2);
  assert.equal(objects[0].area, 2);
});

test("the browser decoder passes a pixel frame straight to the core", async () => {
  const frame = pixels(2, 1, (x) => (x ? [0, 170, 170] : [0, 170, 0]));
  assert.deepEqual(await web.decode_mask(frame, BROWN), decode_mask(frame, BROWN));
});

// -- Node entry ----------------------------------------------------------------------------

let node = null;
try {
  node = await import("../global-wheat.node.js");
} catch {
  node = null;
}
const needs_sharp = node ? false : "sharp is not installed";

/**
 * A real PNG, painted from the same function the synthetic frames use.
 *
 * @param {number} width
 * @param {number} height
 * @param {Function} paint `(x, y) => [r, g, b]`.
 * @returns {Promise<Buffer>}
 */
async function png(width, height, paint) {
  const sharp = (await import("sharp")).default;
  const source = pixels(width, height, paint);
  return sharp(source.data, {raw: {width, height, channels: 3}}).png().toBuffer();
}

test("the node entry exports both names and the core's prompts", {skip: needs_sharp}, () => {
  assert.equal(node.mask_prompt, mask_prompt);
  assert.equal(typeof node.decode_mask, "function");
  assert.equal(node.default.mask_prompt, mask_prompt);
  assert.equal(node.default.decode_mask, node.decode_mask);
});

test("the node decoder reads a real PNG answer at the frame's size", {skip: needs_sharp}, async () => {
  const bytes = await png(4, 4, (x) => (x < 2 ? [0, 170, 0] : [0, 170, 170]));
  const answer = {
    image: {media_type: "image/png", width: 4, height: 4, data: bytes.toString("base64")},
    frame: {width: 2, height: 2, content: [0, 0, 1, 1]},
  };
  const objects = await node.decode_mask(answer, BROWN);
  assert.equal(objects.length, 2);
  assert.deepEqual(objects.map((object) => object.category), [
    "green wheat spikelet",
    "brown wheat spikelet",
  ]);
  assert.equal(objects[0].mask.width, 2);
  assert.equal(objects[0].mask.height, 2);
  assert.equal(objects[0].area, 2);
  assert.equal(objects[0].score, 1);
});

test("the node decoder crops with the frame before it matches", {skip: needs_sharp}, async () => {
  const bytes = await png(8, 4, (x) => (x < 4 ? [0, 170, 0] : [0, 170, 170]));
  const answer = {
    image: {media_type: "image/png", width: 8, height: 4, data: bytes.toString("base64")},
    frame: {width: 4, height: 4, content: [0, 0, 0.5, 1]},
  };
  const objects = await node.decode_mask(answer, GREEN);
  assert.equal(objects.length, 1);
  assert.deepEqual(objects[0].bbox, [0, 0, 4, 4]);
  assert.equal(objects[0].area, 16);
});

test("the node decoder uses an already cropped picture and honours an explicit size", {skip: needs_sharp}, async () => {
  const bytes = await png(4, 4, () => [0, 170, 0]);
  const answer = {
    image: {media_type: "image/png", width: 4, height: 4, data: bytes.toString("base64"), picture: bytes},
    frame: {width: 4, height: 4, content: [0, 0, 1, 1]},
  };
  const objects = await node.decode_mask(answer, GREEN, {size: [2, 2]});
  assert.equal(objects.length, 1);
  assert.equal(objects[0].mask.width, 2);
  assert.equal(objects[0].area, 4);
});

test("the node decoder passes a pixel frame straight to the core", {skip: needs_sharp}, async () => {
  const frame = pixels(2, 1, (x) => (x ? [0, 170, 170] : [0, 170, 0]));
  assert.deepEqual(await node.decode_mask(frame, BROWN), decode_mask(frame, BROWN));
});
