// Global Wheat API client, Node entry: the core plus `sharp`.
//
//   import {Client} from "./global-wheat.node.js";
//   import {readFile} from "node:fs/promises";
//   const client = new Client();                 // the key comes from GLOBAL_WHEAT_API_KEY, or pass it
//   const photo = await readFile("photo.jpg");   // a Buffer is a Uint8Array, which is what it takes
//   const answer = await client.predict_file("sam3.1-meta", photo, {prompt: "wheat head"});
//
// `global-wheat.js` beside this file is the core — the routes, the parameters, the decoders, and no
// image code. This file adds the one thing Node can do that the core cannot: shrink the photograph
// to the side the model runs at, upright, as JPEG, with `sharp` (`npm i sharp`). An image already
// at or under that side is not touched at all. Node ships `FormData` and `Blob` from v18, so
// nothing else is needed.

import sharp from "sharp";

import {
  ApiError,
  Client as Core,
  decode_features,
  decode_image,
  decode_mask as decode_mask_core,
  label_masks,
  mask_prompt,
  rle_decode,
} from "./global-wheat.js";

const QUALITY = 90;

/**
 * Shrink a photograph to at most `side` pixels on its long edge, upright, as JPEG.
 *
 * `.rotate()` with no argument applies the EXIF orientation, so a phone photo arrives the way it
 * was taken rather than sideways. `metadata` reads the header only, which is what makes the
 * already-small case cheap.
 * @param {Blob|File|Uint8Array|ArrayBuffer} image
 * @param {number} side The long edge, in pixels.
 * @returns {Promise<?Uint8Array>} The JPEG, or `null` where the image already fits and must not be
 *   re-encoded.
 */
async function resize(image, side) {
  const bytes = image instanceof Blob ? Buffer.from(await image.arrayBuffer()) : Buffer.from(image);
  const {width, height} = await sharp(bytes).metadata();
  // A rotated image has its stored sides swapped, but its long edge is the same either way.
  if (!(width > 0 && height > 0) || Math.max(width, height) <= side) return null;
  return sharp(bytes)
    .rotate()
    .resize({width: side, height: side, fit: "inside", withoutEnlargement: true})
    .jpeg({quality: QUALITY})
    .toBuffer();
}

/**
 * Cut a picture answer back to the frame of the picture it edits.
 *
 * The service pads the picture it sends when the model has no ratio that matches, and records where
 * the caller's picture sits as `frame.content`. This applies that record with `sharp`: a crop at the
 * answer's own resolution, not a resize. A box covering the whole frame keeps the bytes untouched.
 * @param {Uint8Array} bytes The picture the model returned.
 * @param {string} mediaType Its type, as the answer declared it; `sharp` reads the bytes.
 * @param {object} frame `{width, height, content: [left, top, right, bottom]}`, in fractions.
 * @returns {Promise<Uint8Array>}
 */
async function crop(bytes, mediaType, frame) {
  const [left, top, right, bottom] = frame.content;
  if (left <= 0 && top <= 0 && right >= 1 && bottom >= 1) return bytes;
  const image = sharp(Buffer.from(bytes));
  const {width, height} = await image.metadata();
  if (!(width > 0 && height > 0)) return bytes;
  const x = Math.max(0, Math.floor(left * width));
  const y = Math.max(0, Math.floor(top * height));
  return image
    .extract({
      left: x,
      top: y,
      width: Math.max(1, Math.min(width, Math.ceil(right * width)) - x),
      height: Math.max(1, Math.min(height, Math.ceil(bottom * height)) - y),
    })
    .png()
    .toBuffer();
}

/**
 * Read a picture answer's pixels through `sharp`, as three channels.
 *
 * `.toColourspace("srgb")` gives a grayscale answer the three channels the mask matcher expects,
 * and `.removeAlpha()` drops a fourth, so a PNG with transparency and a palette PNG take the same
 * path.
 * @param {Uint8Array} bytes The encoded picture.
 * @returns {Promise<{data: Buffer, width: number, height: number}>}
 */
async function image_pixels(bytes) {
  const {data, info} = await sharp(Buffer.from(bytes))
    .toColourspace("srgb")
    .removeAlpha()
    .raw()
    .toBuffer({resolveWithObject: true});
  return {data, width: info.width, height: info.height};
}

/**
 * Decode a generated mask from raw pixels or from the answer that carries its picture.
 *
 * Pixels pass straight through to the core. An answer is decoded first: its picture if the client
 * already cropped one, otherwise the decoded file cut back to `frame`. The mask then defaults to
 * the frame's size, so a decoded instance mask lines up with the picture the model was given
 * rather than with the canvas it returned.
 * @param {{data: Uint8Array|Uint8ClampedArray, width: number, height: number}|object} source
 *   Pixels, or a prediction answer with `image` and optionally `frame`.
 * @param {{task: string, palette: object[]}} spec The answer of `mask_prompt`.
 * @param {object} [options] The core's `threshold`, `min_pixels`, `median` and `size`.
 * @returns {Promise<object[]>} One object per class or instance, as the core returns them.
 */
async function decode_mask(source, spec, options = {}) {
  if (is_pixels(source)) return decode_mask_core(source, spec, options);
  const image = source?.image;
  if (!image || typeof image !== "object") {
    throw new TypeError("source must be pixels or an answer with image");
  }
  let bytes;
  if (image.picture instanceof Uint8Array) {
    bytes = image.picture;
  } else {
    bytes = decode_image(image);
    if (source.frame) bytes = await crop(bytes, image.media_type, source.frame);
  }
  const pixels = await image_pixels(bytes);
  const size = options.size ?? (source.frame ? [source.frame.width, source.frame.height] : null);
  return decode_mask_core(pixels, spec, {...options, size});
}

/**
 * Whether a value is already a pixel frame rather than an answer.
 * @param {*} source
 * @returns {boolean}
 */
function is_pixels(source) {
  return (
    source != null &&
    (source.data instanceof Uint8Array || source.data instanceof Uint8ClampedArray) &&
    Number.isInteger(source.width) &&
    Number.isInteger(source.height)
  );
}

/** A client that resizes an upload and crops a picture answer, with `sharp`. */
class Client extends Core {
  /**
   * @param {object} [options] The core's options. `resizer` and `framer` default to the `sharp`
   *   implementations above.
   */
  constructor(options = {}) {
    super({...options, resizer: options.resizer ?? resize, framer: options.framer ?? crop});
  }
}

const api = {
  ApiError,
  Client,
  crop,
  decode_features,
  decode_image,
  decode_mask,
  label_masks,
  mask_prompt,
  resize,
  rle_decode,
};

export {
  ApiError,
  Client,
  crop,
  decode_features,
  decode_image,
  decode_mask,
  label_masks,
  mask_prompt,
  resize,
  rle_decode,
};
export default api;
