// Global Wheat API client: one import, then datasets, models, and masks.
//
// The API is eight HTTP routes; this file is those eight routes as functions, plus the decoders a
// result needs before it is usable: a mask, a counting field, and a backbone's feature grid. It carries **no response models**: every answer is the API's
// own JSON, so this file cannot disagree with the server about a field it does not restate. Only
// the routes are named here, and `clients/routes.json` beside this file is what keeps them honest
// against the gateway's OpenAPI document.
//
// Three things are done for the caller rather than by the caller:
//
//   * an address, not a URL — `image("gwhd", 0)` resolves `(dataset, row)` for you;
//   * the cursor — `iter_images` walks every page so a loop does not have to;
//   * the geometry — every object comes back with `mask` already decoded, so nothing has to know
//     what COCO's compressed RLE is.
//
// Uploading a photograph is `predict_file`, and loading a row's image is `image_bytes`:
//
//   import {Client} from "https://docs.global-wheat.com/clients/global-wheat.web.js";
//   const client = new Client();                 // the key comes from GLOBAL_WHEAT_API_KEY, or pass it
//   const row = await client.image("gwhd", 0);
//   ctx.putImageData(new ImageData(rgba(row.objects[0].mask), row.width), 0, 0);
//
// This file is the core: the routes, the parameters, and the decoders, and no image code at all.
// A photograph is resized before it is sent by the entry that knows how to resize one —
// `global-wheat.web.js` (a canvas) or `global-wheat.node.js` (`sharp`) — and each of those is a
// subclass that supplies the `resizer` this file asks for. Without one, `predict_file` sends the
// original bytes.
//
// The file has no dependencies, and it is usable three ways: as an ES module, as a CommonJS
// require in Node, and as a plain <script> that leaves the same four names on `globalThis`.

const DEFAULT_BASE = "https://api.global-wheat.com";
const BASE_ENV = "GLOBAL_WHEAT_API";
const KEY_ENV = "GLOBAL_WHEAT_API_KEY";
const API_KEY_HEADER = "X-API-Key";
const DEFAULT_TIMEOUT = 60; // seconds; a predict route answers 504 long before this
const GENERATE_TIMEOUT = 180; // seconds; the gateway caps a declared image budget at three minutes
const DEFAULT_PAGE_SIZE = 100; // the API's own default; its ceiling is 1000

/** One refusal, in the API's own terms. */
class ApiError extends Error {
  /**
   * @param {number} status The HTTP status the API answered with.
   * @param {string} code The machine-readable code from the error body.
   * @param {string} message The human-readable sentence the API wrote.
   */
  constructor(status, code, message) {
    super(`${status} ${code}: ${message}`);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.message = message;
  }
}

/** One participant's connection to the API. */
class Client {
  /**
   * @param {object} [options]
   * @param {string} [options.key] The participant token. Defaults to `GLOBAL_WHEAT_API_KEY`.
   * @param {string} [options.base] The API's origin. Defaults to `GLOBAL_WHEAT_API`, then the public host.
   * @param {number} [options.timeout] Seconds to wait for an answer.
   * @param {Function} [options.fetch] A transport to send through, where one is already wrapped.
   * @param {Function} [options.resizer] How an upload is made smaller, as
   *   `(image, side) => Promise<Blob|Uint8Array|null>`: the image at most `side` pixels on its long
   *   edge, or `null` where it already fits and needs no re-encode. The browser and Node entries
   *   each supply one; this file does not, so an upload goes out untouched.
   * @param {Function} [options.framer] How a picture answer is cut back to the frame of the picture
   *   it edits, as `(bytes, mediaType, frame) => Promise<Uint8Array>`. The browser and Node entries
   *   each supply one; without it the bytes are the model's own file and `frame` stays on the body
   *   for the caller to apply.
   */
  constructor({
    key,
    base,
    timeout = DEFAULT_TIMEOUT,
    fetch: transport,
    resizer = null,
    framer = null,
  } = {}) {
    const environment = globalThis.process?.env ?? {};
    this.key = key ?? environment[KEY_ENV] ?? "";
    if (!this.key) {
      throw new Error(`no API key: pass key or set ${KEY_ENV} in the environment`);
    }
    this.base = (base ?? environment[BASE_ENV] ?? DEFAULT_BASE).replace(/\/+$/, "");
    this.timeout = timeout;
    this.resizer = resizer;
    this.framer = framer;
    this._fetch = transport ?? globalThis.fetch;
    this._descriptions = new Map();
    this._declarations = new Map();
  }

  // -- the dataset surface ---------------------------------------------------

  /** List the datasets this API serves. @returns {Promise<object[]>} */
  async datasets() {
    return (await this.#call("GET", "/datasets")).datasets;
  }

  /**
   * Describe one dataset: provenance, splits, palette, and filter keys.
   * The answer is remembered, because the palette is what `label_masks` needs on every call.
   * @param {string} dataset
   * @returns {Promise<object>}
   */
  async describe(dataset) {
    if (!this._descriptions.has(dataset)) {
      this._descriptions.set(dataset, await this.#call("GET", `/datasets/${segment(dataset)}`));
    }
    return this._descriptions.get(dataset);
  }

  /**
   * Return one page of rows a filter selects.
   *
   * Any pair the dataset offers is a filter — `split: "train"` — and `image_id` is accepted beside
   * them as an exact match of the upstream's own file name even though the description omits it
   * from `filters`, because it takes one value per image rather than a shared facet. Repeating a
   * filter key narrows rather than widens, and an array is sent as repeated pairs.
   * @param {string} dataset
   * @param {object} [options] `limit`, `cursor`, and any filter pair such as `split: "train"` or
   *   `image_id: "Arvalis_ARVALIS_ (1).png"`.
   * @returns {Promise<{dataset: string, count: number, next_cursor: ?string, images: object[]}>}
   */
  async images(dataset, {limit = DEFAULT_PAGE_SIZE, cursor, ...filters} = {}) {
    const params = {limit, ...defined(filters)};
    if (cursor) params.cursor = cursor;
    return this.#call("GET", `/datasets/${segment(dataset)}/images`, {params});
  }

  /**
   * Walk every row a filter selects, page by page.
   * @param {string} dataset
   * @param {object} [options] The same as `images`.
   * @returns {AsyncGenerator<object>} One row summary at a time, in row order.
   */
  async *iter_images(dataset, options = {}) {
    let cursor;
    for (;;) {
      const page = await this.images(dataset, {...options, cursor});
      yield* page.images;
      cursor = page.next_cursor;
      if (!cursor) return;
    }
  }

  /**
   * Return one row's whole annotation.
   * @param {string} dataset
   * @param {number} row The absolute row of the pinned upstream revision.
   * @param {object} [options] `decode: false` leaves the answer exactly as the API wrote it.
   * @returns {Promise<object>}
   */
  async image(dataset, row, {decode = true} = {}) {
    const body = await this.#call("GET", `/datasets/${segment(dataset)}/images/${row}`);
    if (decode) decode_objects(body);
    return body;
  }

  /** @returns {Promise<Uint8Array>} The image file, from the public `data.*` plane. */
  async image_bytes(dataset, row) {
    const detail = await this.image(dataset, row, {decode: false});
    return this.fetch(detail.image_url);
  }

  /**
   * The row's mask image, where the dataset ships one.
   * @returns {Promise<Uint8Array>}
   */
  async mask_bytes(dataset, row) {
    const detail = await this.image(dataset, row, {decode: false});
    if (!detail.mask_url) throw new Error(`${dataset} row ${row} publishes no mask`);
    return this.fetch(detail.mask_url);
  }

  /**
   * Fetch a public object by the URL a response carried.
   * Deliberately a plain request with no key: `data.*` is a public distribution, and sending the
   * participant token to a second host is how a token leaks into a CDN's logs.
   * @param {string} url An `image_url` or `mask_url` from a response.
   * @returns {Promise<Uint8Array>}
   */
  async fetch(url) {
    const response = await this._fetch(url, {signal: timeout_signal(this.timeout)});
    if (!response.ok) throw new ApiError(response.status, "not_found", `no object at ${url}`);
    return new Uint8Array(await response.arrayBuffer());
  }

  // -- the model surface -----------------------------------------------------

  /** List the models this API serves. @returns {Promise<object[]>} */
  async models() {
    return (await this.#call("GET", "/models")).models;
  }

  /** @returns {Promise<object>} One model, freshly: its side, its machines, its parameters. */
  async model(model) {
    return this.#call("GET", `/models/${segment(model)}`);
  }

  /**
   * Run one model on one published row.
   *
   * The answer is what the API wrote, with decoded layers added in place: each object's `mask`, a
   * counting answer's `density.grid` as an array of rows, and a backbone's `features.grid` as one
   * flat `Float32Array` of `rows * columns * dim` values. The raw `rle`, `density.values` and
   * `features.data` stay either way.
   * @param {string} model The model id.
   * @param {string} dataset
   * @param {number} row The absolute row of the pinned revision; the gateway resolves the address.
   * @param {object} [options] `decode`, plus the model's own parameters —
   *   `{prompt: "wheat head", confidence_threshold: 0.5}`. `model(id).parameters` lists them. A
   *   geometry parameter is one value: `{boxes: [[480, 290, 110, 360, 1]]}` goes out as one JSON
   *   array in one parameter, never as five repeated names.
   * @returns {Promise<object>}
   */
  async predict(model, dataset, row, {decode = true, ...params} = {}) {
    const body = await this.#call("POST", `/models/${segment(model)}/predict`, {
      params: modelParams(params),
      json: {dataset, row},
    });
    if (decode) {
      decode_objects(body);
      decode_density(body);
      decode_body_features(body);
      await decode_body_image(body, this.framer);
    }
    return body;
  }

  /**
   * Make a picture from a prompt, with no image of your own.
   *
   * The request is the query string alone: there is no body and no published address. `prompt` is
   * required by every model that declares this route; the API refuses a request without one. The
   * query is capped at 2 KB, which is roughly 200 Chinese characters once percent-encoded.
   * @param {string} model The model id.
   * @param {object} [options] `decode`, plus the model's own parameters — `prompt`,
   *   `aspect_ratio`, `image_size`. `model(id).parameters` lists them with their bounds.
   * @returns {Promise<object>} The answer, with `objects` empty and the picture in `image`.
   */
  async generate(model, {decode = true, ...params} = {}) {
    const body = await this.#call("POST", `/models/${segment(model)}/generate`, {
      params: modelParams(params),
      timeout: Math.max(this.timeout, GENERATE_TIMEOUT),
    });
    if (decode) await decode_body_image(body, this.framer);
    return body;
  }

  /**
   * Run one model on your own photograph.
   *
   * When the client has a `resizer` — which the browser and Node entries supply — the photograph is
   * shrunk to the side the model will actually run at before it is sent, so a 12 MP phone photo
   * crosses the network as a couple of hundred kilobytes. An image already that small is sent
   * byte-for-byte, with no re-encode.
   * @param {string} model The model id.
   * @param {Blob|File|Uint8Array|ArrayBuffer} image JPEG, PNG, WebP, TIFF or GIF, at most 15 MB;
   *   the API decides the type from the bytes rather than from a declared one.
   * @param {object} [options] `decode`, `resizeBeforeSubmit`, plus the model's own parameters,
   *   encoded as in `predict`. `resizeBeforeSubmit: false` sends the original bytes untouched. It
   *   is the client's own switch and is never forwarded as a model parameter.
   * @returns {Promise<object>}
   */
  async predict_file(model, image, {decode = true, resizeBeforeSubmit = true, ...params} = {}) {
    const upload = resizeBeforeSubmit ? await this.#prepared(model, image, params) : image;
    const form = new FormData();
    const name = image.name ?? "upload.jpg";
    form.append("file", upload instanceof Blob ? upload : new Blob([upload]), name);
    const body = await this.#call("POST", `/models/${segment(model)}/predict/upload`, {
      params: modelParams(params),
      form,
    });
    if (decode) {
      decode_objects(body);
      decode_density(body);
      decode_body_features(body);
      await decode_body_image(body, this.framer);
    }
    return body;
  }

  /**
   * The bytes to upload: the resizer's answer, or the original where it declined.
   * @param {string} model
   * @param {Blob|File|Uint8Array|ArrayBuffer} image
   * @param {object} params The model's parameters, read for its frame-size parameter (`imgsz` or
   *   `side`).
   * @returns {Promise<Blob|File|Uint8Array|ArrayBuffer>}
   */
  async #prepared(model, image, params) {
    if (!this.resizer) return image;
    const side = await this.#target_side(model, params);
    if (!side) return image;
    try {
      return (await this.resizer(image, side)) ?? image;
    } catch {
      // A format this platform cannot decode is still a file the API may accept: send it whole and
      // let the API answer with its own 400. The browser has no TIFF decoder and `sharp` refuses
      // what it does not know, and neither is a reason to fail a call the API would have served.
      return image;
    }
  }

  /**
   * The side the model will actually run at, derived from its own declaration rather than invented.
   *
   * It is `min(value, the model's ceiling)` when the caller passes `imgsz` or `side` and the model
   * declares that parameter, and the model's published `resolution` otherwise — 1008 for
   * `sam3.1-meta`, 512 for `gwfss-segformer-b4`, which offers no frame-size parameter at all.
   * `null` where the declaration could not be read or publishes no side: the caller then sends the
   * original and lets the predict call report the error in the API's own words.
   * @param {string} model
   * @param {object} params
   * @returns {Promise<?number>}
   */
  async #target_side(model, params) {
    const detail = await this.#declaration(model);
    const resolution = Number(detail?.resolution);
    if (!(resolution > 0)) return null;
    for (const name of ["imgsz", "side"]) {
      const given = Number(params[name]);
      if (params[name] == null || !(given > 0)) continue;
      const declared = (detail.parameters ?? []).find((parameter) => parameter.name === name);
      if (!declared) continue;
      const ceiling = declaration_ceiling(declared);
      return ceiling ? Math.min(given, ceiling) : given;
    }
    return resolution;
  }

  /**
   * One model's declaration, fetched at most once per client.
   *
   * A failed fetch is remembered as `null` rather than retried: the predict call about to run will
   * report the same failure with the API's own words, and a declaration this client cannot read
   * should not cost a second round trip on every upload.
   * @param {string} model
   * @returns {Promise<?object>}
   */
  async #declaration(model) {
    if (!this._declarations.has(model)) {
      try {
        this._declarations.set(model, await this.model(model));
      } catch {
        this._declarations.set(model, null);
      }
    }
    return this._declarations.get(model);
  }

  // -- geometry --------------------------------------------------------------

  /**
   * Split a palette mask into one mask per class, using the dataset's own palette.
   * @param {Uint8ClampedArray|Uint8Array} pixels RGBA or RGB pixels, as a canvas hands them back.
   * @param {number} width
   * @param {number} height
   * @param {string} dataset The dataset whose palette applies; fetched once and reused.
   * @returns {Promise<Object<string, Uint8Array>>} One mask per class, row-major.
   */
  async label_masks(pixels, width, height, dataset) {
    const classes = (await this.describe(dataset)).classes;
    if (!classes || !classes.length) throw new Error(`${dataset} publishes no palette`);
    return label_masks(pixels, width, height, classes);
  }

  // -- transport -------------------------------------------------------------

  async #call(method, path, {params, json, form, timeout} = {}) {
    const url = new URL(this.base + path);
    for (const [name, value] of Object.entries(params ?? {})) {
      for (const item of Array.isArray(value) ? value : [value]) {
        url.searchParams.append(name, String(item));
      }
    }
    const headers = {[API_KEY_HEADER]: this.key};
    let body;
    if (json !== undefined) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(json);
    } else if (form !== undefined) {
      body = form; // the browser writes the multipart boundary; never set Content-Type by hand
    }
    const response = await this._fetch(url.toString(), {
      method,
      headers,
      body,
      signal: timeout_signal(timeout ?? this.timeout),
    });
    if (!response.ok) throw await error(response);
    return response.json();
  }
}

/**
 * Decode a COCO compressed RLE into the mask it describes.
 * COCO flattens a mask column-major; the result here is row-major, so `data[y * width + x]` is the
 * pixel at `(x, y)` and the array goes straight into an `ImageData`.
 * @param {string} counts The `rle.counts` string, verbatim.
 * @param {number} height
 * @param {number} width
 * @returns {{data: Uint8Array, width: number, height: number}}
 */
function rle_decode(counts, height, width) {
  const runs = [];
  let value = 0;
  let shift = 0;
  for (let i = 0; i < counts.length; i++) {
    const chunk = counts.charCodeAt(i) - 48;
    value |= (chunk & 0x1f) << shift;
    shift += 5;
    if (chunk & 0x20) continue;
    if (chunk & 0x10) value |= -1 << shift; // the last chunk of a negative number is sign-extended
    runs.push(value + (runs.length > 2 ? runs[runs.length - 2] : 0));
    value = 0;
    shift = 0;
  }
  const pixels = height * width;
  const total = runs.reduce((sum, run) => sum + run, 0);
  if (total !== pixels) throw new Error(`the counts describe ${total} pixels, not ${pixels}`);

  // Column-major first, because that is the order the runs are written in, then one transpose.
  const column = new Uint8Array(pixels);
  let position = 0;
  for (let index = 0; index < runs.length; index++) {
    if (index % 2) column.fill(1, position, position + runs[index]);
    position += runs[index];
  }
  const data = new Uint8Array(pixels);
  for (let x = 0; x < width; x++) {
    for (let y = 0; y < height; y++) data[y * width + x] = column[x * height + y];
  }
  return {data, width, height};
}

/**
 * Split a palette mask into one mask per class.
 * @param {Uint8ClampedArray|Uint8Array} pixels RGB or RGBA pixels; a 4th channel is ignored.
 * @param {number} width
 * @param {number} height
 * @param {object[]} classes Palette entries with `name` and `color` (`#rrggbb`), exactly as a
 *   dataset's description publishes its `classes`.
 * @returns {Object<string, Uint8Array>} One mask per class, row-major.
 */
function label_masks(pixels, width, height, classes) {
  const channels = pixels.length === width * height * 3 ? 3 : 4;
  const masks = {};
  const known = new Uint8Array(width * height);
  for (const entry of classes) {
    const hex = entry.color.replace("#", "");
    const red = parseInt(hex.slice(0, 2), 16);
    const green = parseInt(hex.slice(2, 4), 16);
    const blue = parseInt(hex.slice(4, 6), 16);
    const mask = new Uint8Array(width * height);
    for (let i = 0; i < mask.length; i++) {
      if (
        pixels[i * channels] === red &&
        pixels[i * channels + 1] === green &&
        pixels[i * channels + 2] === blue
      ) {
        mask[i] = 1;
        known[i] = 1;
      }
    }
    masks[entry.name] = mask;
  }
  if (known.includes(0)) throw new Error("the mask holds a colour that is not in the palette");
  return masks;
}

/**
 * Attach each object's decoded `mask`, in place.
 * @param {object} body A prediction or an image detail, either of which may carry `objects`.
 */
/**
 * Attach a counting answer's field as an array of rows, in place.
 *
 * The wire carries `size` and a flat row-major `values`; `grid` is that reshaped, which is the same
 * move as attaching a decoded `mask`, and the raw cells stay so they can still be added up.
 * @param {object} body A prediction; one without `density` is left alone.
 */
function decode_density(body) {
  const density = body.density;
  if (!density || !Array.isArray(density.values) || !Array.isArray(density.size)) return;
  const [rows, columns] = density.size;
  if (rows * columns !== density.values.length) {
    throw new Error(`density says ${rows}x${columns} but carries ${density.values.length} values`);
  }
  density.grid = [];
  for (let row = 0; row < rows; row += 1) {
    density.grid.push(density.values.slice(row * columns, (row + 1) * columns));
  }
}

/**
 * Decode a backbone's `features` object into one flat array of float32 values.
 *
 * The wire carries the grid row-major and channels-last as base64 of little-endian float16, so one
 * cell is `(row * columns + column) * dim` in the result. The array is flat rather than an array of
 * rows because a 32x32x1024 grid would be 1024 small arrays; `features.size` and `features.dim` are
 * beside it and say how to index it.
 * @param {object} field The `features` object, verbatim.
 * @returns {Float32Array} `rows * columns * dim` values, row-major and channels-last.
 */
function decode_features(field) {
  if (!field || typeof field !== "object") throw new TypeError("features must be an object");
  if (field.dtype !== "float16") throw new Error(`unsupported features dtype ${field.dtype}`);
  const [rows, columns] = Array.isArray(field.size) ? field.size.map(Number) : [];
  const dim = Number(field.dim);
  if (!(rows > 0 && columns > 0 && dim > 0)) throw new Error("features carries no size or dim");
  const binary =
    typeof atob === "function"
      ? atob(String(field.data ?? ""))
      : Buffer.from(String(field.data ?? ""), "base64").toString("binary");
  const expected = rows * columns * dim * 2;
  if (binary.length !== expected) {
    throw new Error(
      `features carries ${binary.length} bytes for a ${rows}x${columns}x${dim} grid, expected ${expected}`,
    );
  }
  const table = half_table();
  const grid = new Float32Array(rows * columns * dim);
  for (let index = 0, at = 0; index < grid.length; index += 1, at += 2) {
    grid[index] = table[binary.charCodeAt(at) | (binary.charCodeAt(at + 1) << 8)];
  }
  return grid;
}

/** Attach a backbone's decoded `features.grid`, in place. */
function decode_body_features(body) {
  if (body.features && typeof body.features === "object") {
    body.features.grid = decode_features(body.features);
  }
}

/**
 * Decode a model's `image` object into the bytes of the file it published.
 *
 * Bytes rather than a rendered image: a browser turns them into a `Blob` and an object URL, and Node
 * writes them to a file, and neither of those belongs in a decoder shared by both. Nothing is
 * re-encoded, so what a caller saves is what the model produced.
 * @param {object} field The `image` object, verbatim.
 * @returns {Uint8Array} The encoded file, exactly as the answer carried it.
 */
function decode_image(field) {
  if (!field || typeof field !== "object") throw new TypeError("image must be an object");
  const mediaType = field.media_type;
  if (typeof mediaType !== "string" || !mediaType.startsWith("image/")) {
    throw new Error(`image.media_type must be an image type, not ${mediaType}`);
  }
  const base64 = String(field.data ?? "");
  if (typeof atob === "function") {
    const binary = atob(base64);
    const bytes = new Uint8Array(binary.length);
    for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
    return bytes;
  }
  return new Uint8Array(Buffer.from(base64, "base64"));
}

/**
 * Attach a model's decoded `image.picture`, in place, cut back to the frame it edits.
 *
 * A service that had to give the model a canvas — because the model only generates at its own
 * ratios — records the box the caller's picture occupies in `frame`. The entry's `framer` applies
 * it; without one the picture stays the model's own file and the record is still on the body.
 * @param {object} body A prediction.
 * @param {Function} [framer] `(bytes, mediaType, frame) => Promise<Uint8Array>`.
 * @returns {Promise<void>}
 */
async function decode_body_image(body, framer = null) {
  if (body.image && typeof body.image === "object") {
    let bytes = decode_image(body.image);
    if (typeof framer === "function" && body.frame) {
      bytes = await framer(bytes, body.image.media_type, body.frame);
    }
    body.image.picture = bytes;
  }
}

/** One table for every half-precision bit pattern, built on the first decode and reused. */
let HALF_TABLE;
function half_table() {
  if (HALF_TABLE) return HALF_TABLE;
  HALF_TABLE = new Float32Array(65536);
  for (let bits = 0; bits < 65536; bits += 1) {
    const sign = bits & 0x8000 ? -1 : 1;
    const exponent = (bits >> 10) & 0x1f;
    const fraction = bits & 0x03ff;
    let value;
    if (exponent === 0) value = (fraction / 1024) * 2 ** -14;
    else if (exponent === 31) value = fraction ? NaN : Infinity;
    else value = (1 + fraction / 1024) * 2 ** (exponent - 15);
    HALF_TABLE[bits] = sign * value;
  }
  return HALF_TABLE;
}

function decode_objects(body) {
  for (const object of body.objects ?? []) {
    if (object.rle) object.mask = rle_decode(object.rle.counts, ...object.rle.size);
  }
}

/** Quote one path segment, so an id can never add a path of its own. */
function segment(value) {
  return encodeURIComponent(String(value));
}

/** Drop the options a caller left unset, so no empty parameter is sent. */
function defined(options) {
  return Object.fromEntries(Object.entries(options).filter(([, value]) => value != null));
}

/**
 * The largest side a model's frame-size parameter accepts.
 *
 * A model publishes the sides it was run at, and a value above the largest runs at it rather than
 * being refused, so the list is the ceiling. `maximum` is the fallback for a declaration that
 * carries no list — a backbone's `side` publishes a range that way; `null` leaves the caller's own
 * value to stand.
 * @param {object} parameter The `imgsz` or `side` entry of a model's `parameters`.
 * @returns {?number}
 */
function declaration_ceiling(parameter) {
  const sides = (parameter.values ?? []).map(Number).filter((side) => side > 0);
  if (sides.length) return Math.max(...sides);
  const maximum = Number(parameter.maximum);
  return maximum > 0 ? maximum : null;
}

/**
 * Encode a model's own parameters for the query string.
 *
 * A scalar is written as it is; an array or object becomes **one JSON value in one parameter**, which
 * is the shape a geometry parameter declares — `boxes` is `[[x, y, w, h, label], …]`, not five
 * `boxes` parameters. This is the model routes only: on the dataset routes a repeated name is the
 * contract (`?split=train&split=val` narrows a listing), and that is a different meaning.
 * @param {object} params
 * @returns {object} The same names, with values ready for the transport.
 */
function modelParams(params) {
  const encoded = {};
  for (const [name, value] of Object.entries(defined(params))) {
    encoded[name] = typeof value === "object" ? JSON.stringify(value) : String(value);
  }
  return encoded;
}

/** Abort a request that outlives the client's budget. */
function timeout_signal(seconds) {
  return AbortSignal.timeout(seconds * 1000);
}

/** Turn a refusal into an ApiError, keeping the API's own code and words. */
async function error(response) {
  const text = await response.text();
  let detail = {};
  try {
    detail = JSON.parse(text).error ?? {};
  } catch {
    detail = {};
  }
  const fallback = response.status >= 500 ? "internal_error" : "invalid_request";
  return new ApiError(response.status, detail.code ?? fallback, detail.message ?? text.trim());
}

const api = {ApiError, Client, decode_features, decode_image, label_masks, rle_decode};

export {ApiError, Client, decode_features, decode_image, label_masks, rle_decode};
export default api;

// A plain <script> has no import, so the same names are left where the pages that use one decoder
// can find them. Loading this file as a module leaves the same object.
globalThis.GlobalWheat = api;
