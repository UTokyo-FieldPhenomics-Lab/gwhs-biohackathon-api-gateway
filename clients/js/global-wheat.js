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

/**
 * The 31 flat colours a generated instance map may use.
 *
 * Each channel takes one of four levels a third of a byte apart, and the entries whose channel
 * indices sum to an even number are kept, background black excluded. Computed from the rule rather
 * than written out, so the list and its definition cannot drift.
 * @type {number[][]}
 */
const MASK_PALETTE_31 = [];
for (let red = 0; red < 4; red += 1) {
  for (let green = 0; green < 4; green += 1) {
    for (let blue = 0; blue < 4; blue += 1) {
      if ((red + green + blue) % 2 || red + green + blue === 0) continue;
      MASK_PALETTE_31.push([85 * red, 85 * green, 85 * blue]);
    }
  }
}

/**
 * The colours a GWHS symptom model was trained to paint, by lowercased class name.
 * @type {Map<string, number[]>}
 */
const GWHS_SEMANTIC_RGB = new Map([
  ["green wheat spikelet", [0, 170, 0]],
  ["bleached wheat spikelet", [0, 255, 255]],
  ["black spotted wheat spikelet", [85, 0, 85]],
  ["brown wheat spikelet", [0, 170, 170]],
  ["blackened wheat spikelet", [0, 0, 170]],
]);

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
   * `features.data` stay either way. A classification answer keeps its `label`, `confidence` and
   * `scores`, with `objects` the empty list every non-geometric answer carries.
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
 * Build the prompt that asks a generative model for a flat-colour mask, and the palette to decode it.
 *
 * The prompt spells every colour out as an exact triplet because a generative model may otherwise
 * shade it. A semantic mask names each class and paints it with a colour the model can reproduce:
 * the GWHS canonical five where the request is a subset of them, and the 31-colour lattice
 * otherwise. An instance mask gets one target and the whole lattice, since every instance is a
 * different colour. The returned `palette` is what `decode_mask` matches the answer against.
 * @param {string|string[]} classes For `semantic`, a comma-separated string or an array of names,
 *   at most nine, unique ignoring case. For `instance`, one target name or a one-element array.
 * @param {string} [task] `"semantic"` or `"instance"`.
 * @returns {{task: string, prompt: string, palette: {category: string, rgb: number[]}[]}}
 * @throws {Error} On an unknown task, an empty or duplicated class, a list where an instance target
 *   belongs, or more than nine semantic classes.
 * @example
 * mask_prompt(["green wheat spikelet", "brown wheat spikelet"]);
 * // {task: "semantic", prompt: "Generate a pixel-aligned …", palette: [{category: …, rgb: …}]}
 */
function mask_prompt(classes, task = "semantic") {
  if (task !== "semantic" && task !== "instance") {
    throw new Error(`task must be "semantic" or "instance", not ${task}`);
  }
  if (task === "instance") {
    const target = instance_target(classes);
    const palette = MASK_PALETTE_31.map((rgb) => ({category: target, rgb: [...rgb]}));
    const rgbList = MASK_PALETTE_31.map(([red, green, blue]) => `RGB(${red}, ${green}, ${blue})`).join(
      ", ",
    );
    const prompt =
      `Generate a pixel-aligned instance segmentation map of every visible ${target} in the input image. ` +
      `Fill all background pixels with flat solid RGB(0, 0, 0). Assign each distinct ${target} instance ` +
      `a different flat solid color chosen strictly from this RGB list: ${rgbList}. Use exact flat RGB ` +
      `values only, with no shading, no gradients, no anti-aliasing, and no text. Adjacent or touching ` +
      `${target} instances must use different RGB values from the list and be separated cleanly without ` +
      `color blending; preserve exact object silhouettes and positions.`;
    return {task, prompt, palette};
  }

  const names = semantic_names(classes);
  const lowered = names.map((name) => name.toLowerCase());
  const canonical = lowered.every((name) => GWHS_SEMANTIC_RGB.has(name));
  const palette = names.map((category, index) => ({
    category,
    rgb: canonical ? [...GWHS_SEMANTIC_RGB.get(lowered[index])] : [...MASK_PALETTE_31[index]],
  }));
  const clauses = palette.map(
    ({category, rgb}) =>
      `every ${category} pixel with flat solid RGB(${rgb[0]}, ${rgb[1]}, ${rgb[2]})`,
  );
  const prompt =
    "Generate a pixel-aligned semantic segmentation map of the input image. " +
    `Fill ${join_clauses(clauses)}. Fill all other pixels with flat solid RGB(0, 0, 0). ` +
    "Use exact flat RGB values only, with no shading, no gradients, no anti-aliasing, and no text.";
  return {task, prompt, palette};
}

/**
 * Decode a generated flat-colour segmentation map into object masks.
 *
 * The answer's pixels are matched to the palette's exact colours by Euclidean RGB distance; a pixel
 * within `threshold` of a colour that is not background belongs to it, and its confidence falls
 * linearly from a perfect match. A semantic mask yields one object per non-empty class, and an
 * instance mask yields one object per 8-connected component of at least `min_pixels` pixels, so two
 * regions of one colour that do not touch are two objects.
 * Masks are row-major `Uint8Array`s of 0 and 1 in the shape `rle_decode` returns.
 * @param {{data: Uint8Array|Uint8ClampedArray, width: number, height: number}} pixels RGB or RGBA
 *   pixels, row-major; a fourth channel is ignored.
 * @param {{task: string, palette: {category: string, rgb: number[]}[]}} spec The answer of
 *   `mask_prompt` for the request this map answers.
 * @param {object} [options]
 * @param {number} [options.threshold] The largest RGB distance still counted as a palette colour.
 * @param {number} [options.min_pixels] The smallest component an instance mask keeps.
 * @param {number} [options.median] `0`, or an odd side of at least 3 for a median filter applied to
 *   each channel before matching.
 * @param {number[]|{width: number, height: number}} [options.size] Resample the answer to this size
 *   by nearest neighbour; the answer's own size otherwise.
 * @returns {{category: string, bbox: number[], score: number, area: number,
 *   mask: {data: Uint8Array, width: number, height: number}}[]} One object per class, or one per
 *   surviving component in palette order and then reading order.
 * @throws {Error} On malformed pixels, a spec that is not from `mask_prompt`, or an invalid option.
 */
function decode_mask(pixels, spec, options = {}) {
  const {threshold, min_pixels, median, size} = mask_options(options);
  const {channels, width, height} = pixel_frame(pixels);
  const palette = mask_palette(spec);
  const colors = [[0, 0, 0], ...palette.map((entry) => entry.rgb)];
  const source =
    median >= 3 ? median_filter(pixels.data, width, height, channels, median) : pixels.data;
  const stride = median >= 3 ? 3 : channels;
  const labels = new Uint8Array(width * height);
  const confidence = new Float32Array(width * height);

  for (let index = 0; index < labels.length; index += 1) {
    const at = index * stride;
    const nearest = nearest_color(source[at], source[at + 1], source[at + 2], colors);
    if (nearest.index === 0 || nearest.distance > threshold) continue;
    labels[index] = nearest.index;
    confidence[index] =
      threshold === 0 ? 1 : Math.max(0, Math.min(1, 1 - nearest.distance / threshold));
  }

  const [out_width, out_height] = size ?? [width, height];
  const objects =
    spec.task === "instance"
      ? mask_instances(labels, confidence, width, height, palette, min_pixels, out_width, out_height)
      : mask_semantics(labels, confidence, width, height, palette, out_width, out_height);
  return objects;
}

/**
 * One object per non-empty semantic class, at the requested size.
 * @param {Uint8Array} labels Class index per pixel, 0 for background.
 * @param {Float32Array} confidence Match confidence per pixel.
 * @param {number} width
 * @param {number} height
 * @param {{category: string, rgb: number[]}[]} palette
 * @param {number} out_width
 * @param {number} out_height
 * @returns {object[]}
 */
function mask_semantics(labels, confidence, width, height, palette, out_width, out_height) {
  const scaled = out_width === width && out_height === height;
  const out_labels = scaled ? labels : resize_plane(labels, width, height, out_width, out_height);
  const out_confidence = scaled
    ? confidence
    : resize_plane(confidence, width, height, out_width, out_height);
  const objects = [];
  for (let category = 1; category <= palette.length; category += 1) {
    const data = new Uint8Array(out_width * out_height);
    let area = 0;
    let score = 0;
    for (let index = 0; index < data.length; index += 1) {
      if (out_labels[index] !== category) continue;
      data[index] = 1;
      area += 1;
      score += out_confidence[index];
    }
    if (!area) continue;
    objects.push({
      category: palette[category - 1].category,
      ...mask_geometry(data, out_width, out_height),
      score: score / area,
      area,
      mask: {data, width: out_width, height: out_height},
    });
  }
  return objects;
}

/**
 * One object per 8-connected component that survives `min_pixels`.
 *
 * Components are found before any resize, because a resize can join or split a silhouette, and each
 * surviving one is its own instance: two regions of a colour that do not touch are two objects, as
 * they are in every other client. Each instance is written into one integer plane and that plane is
 * resampled once, so nearest-neighbour resampling cannot leave two emitted masks sharing a pixel.
 * The score is the mean confidence over the pixels that survived, and the bbox and area describe the
 * emitted (possibly resampled) mask, so `area` stays equal to the mask's own pixel count.
 * @param {Uint8Array} labels Colour index per pixel, 0 for background.
 * @param {Float32Array} confidence
 * @param {number} width
 * @param {number} height
 * @param {{category: string, rgb: number[]}[]} palette
 * @param {number} min_pixels
 * @param {number} out_width
 * @param {number} out_height
 * @returns {object[]}
 */
function mask_instances(
  labels,
  confidence,
  width,
  height,
  palette,
  min_pixels,
  out_width,
  out_height,
) {
  const visited = new Uint8Array(width * height);
  const instances = new Int32Array(width * height);
  const owners = [];
  for (let category = 1; category <= palette.length; category += 1) {
    for (let start = 0; start < labels.length; start += 1) {
      if (labels[start] !== category || visited[start]) continue;
      const queue = [start];
      visited[start] = 1;
      let head = 0;
      const component = [];
      while (head < queue.length) {
        const index = queue[head];
        head += 1;
        component.push(index);
        const x = index % width;
        const y = (index - x) / width;
        for (let shift_y = -1; shift_y <= 1; shift_y += 1) {
          const next_y = y + shift_y;
          if (next_y < 0 || next_y >= height) continue;
          for (let shift_x = -1; shift_x <= 1; shift_x += 1) {
            const next_x = x + shift_x;
            if ((!shift_x && !shift_y) || next_x < 0 || next_x >= width) continue;
            const next = next_y * width + next_x;
            if (labels[next] !== category || visited[next]) continue;
            visited[next] = 1;
            queue.push(next);
          }
        }
      }
      if (component.length < min_pixels) continue;
      const instance = owners.push(category);
      for (const index of component) {
        instances[index] = instance;
      }
    }
  }
  if (!owners.length) return [];

  const scaled = out_width === width && out_height === height;
  const out_instances = scaled
    ? instances
    : resize_plane(instances, width, height, out_width, out_height);
  const out_confidence = scaled
    ? confidence
    : resize_plane(confidence, width, height, out_width, out_height);
  const buckets = owners.map(() => []);
  for (let index = 0; index < out_instances.length; index += 1) {
    const instance = out_instances[index];
    if (instance) buckets[instance - 1].push(index);
  }

  const objects = [];
  const length = out_width * out_height;
  for (let instance = 1; instance <= owners.length; instance += 1) {
    const cells = buckets[instance - 1];
    if (!cells.length) continue; // a downscale can sample between the only surviving pixels
    const data = new Uint8Array(length);
    let left = out_width;
    let top = out_height;
    let right = -1;
    let bottom = -1;
    let score = 0;
    for (const index of cells) {
      data[index] = 1;
      score += out_confidence[index];
      const x = index % out_width;
      const y = (index - x) / out_width;
      if (x < left) left = x;
      if (x > right) right = x;
      if (y < top) top = y;
      if (y > bottom) bottom = y;
    }
    objects.push({
      category: palette[owners[instance - 1] - 1].category,
      bbox: [left, top, right - left + 1, bottom - top + 1],
      score: score / cells.length,
      area: cells.length,
      mask: {data, width: out_width, height: out_height},
    });
  }
  return objects;
}

/**
 * The bbox and area of a row-major binary mask.
 * @param {Uint8Array} data 0 or 1 per pixel.
 * @param {number} width
 * @param {number} height
 * @returns {{bbox: number[], area: number}} `[left, top, width, height]`, and the pixel count.
 */
function mask_geometry(data, width, height) {
  let left = width;
  let top = height;
  let right = -1;
  let bottom = -1;
  let area = 0;
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      if (!data[y * width + x]) continue;
      area += 1;
      if (x < left) left = x;
      if (x > right) right = x;
      if (y < top) top = y;
      if (y > bottom) bottom = y;
    }
  }
  return {bbox: [left, top, right - left + 1, bottom - top + 1], area};
}

/**
 * Read the palette out of a `mask_prompt` answer.
 * @param {object} spec
 * @returns {{category: string, rgb: number[]}[]}
 */
function mask_palette(spec) {
  if (!spec || typeof spec !== "object") throw new TypeError("spec must be {task, palette}");
  if (spec.task !== "semantic" && spec.task !== "instance") {
    throw new Error(`spec.task must be "semantic" or "instance", not ${spec.task}`);
  }
  if (!Array.isArray(spec.palette) || !spec.palette.length) {
    throw new Error("spec.palette must be a non-empty array");
  }
  return spec.palette.map((entry) => {
    const rgb = entry?.rgb;
    if (
      !Array.isArray(rgb) ||
      rgb.length !== 3 ||
      !rgb.every((value) => Number.isInteger(value) && value >= 0 && value <= 255)
    ) {
      throw new Error(`every palette entry needs three RGB bytes, not ${JSON.stringify(rgb)}`);
    }
    return {category: String(entry.category ?? ""), rgb: [...rgb]};
  });
}

/**
 * Validate the decoder's options and normalise a size pair.
 * @param {object} options
 * @returns {{threshold: number, min_pixels: number, median: number, size: ?number[]}}
 */
function mask_options({threshold = 56, min_pixels = 5, median = 0, size = null} = {}) {
  if (typeof threshold !== "number" || !Number.isFinite(threshold) || threshold < 0) {
    throw new Error("threshold must be a number of at least 0");
  }
  if (typeof min_pixels !== "number" || !Number.isFinite(min_pixels) || min_pixels < 1) {
    throw new Error("min_pixels must be a number of at least 1");
  }
  if (!(median === 0 || (Number.isInteger(median) && median >= 3 && median % 2 === 1))) {
    throw new Error("median must be 0 or an odd integer of at least 3");
  }
  if (size == null) return {threshold, min_pixels, median, size: null};
  const pair = Array.isArray(size) ? size : [size.width, size.height];
  if (pair.length !== 2) throw new Error("size must be [width, height] or {width, height}");
  const [width, height] = pair.map(Number);
  if (!(Number.isInteger(width) && width > 0 && Number.isInteger(height) && height > 0)) {
    throw new Error(`size must be two positive integers, not ${JSON.stringify(size)}`);
  }
  return {threshold, min_pixels, median, size: [width, height]};
}

/**
 * Check a pixel frame and say how many channels it carries.
 * @param {{data: Uint8Array|Uint8ClampedArray, width: number, height: number}} pixels
 * @returns {{channels: number, width: number, height: number}}
 */
function pixel_frame(pixels) {
  if (!pixels || typeof pixels !== "object") {
    throw new TypeError("pixels must be {data, width, height}");
  }
  const {data, width, height} = pixels;
  if (!(data instanceof Uint8Array || data instanceof Uint8ClampedArray)) {
    throw new TypeError("pixels.data must be a Uint8Array or Uint8ClampedArray");
  }
  if (!(Number.isInteger(width) && width > 0 && Number.isInteger(height) && height > 0)) {
    throw new Error(`pixels must have a positive width and height, not ${width}x${height}`);
  }
  const count = width * height;
  const channels = data.length === count * 3 ? 3 : data.length === count * 4 ? 4 : 0;
  if (!channels) {
    throw new Error(`pixels.data carries ${data.length} bytes for ${width}x${height} RGB or RGBA`);
  }
  return {channels, width, height};
}

/**
 * The palette entry closest to one RGB pixel.
 * @param {number} red
 * @param {number} green
 * @param {number} blue
 * @param {number[][]} colors Background first, then the palette.
 * @returns {{index: number, distance: number}}
 */
function nearest_color(red, green, blue, colors) {
  let index = 0;
  let squared = Infinity;
  for (let candidate = 0; candidate < colors.length; candidate += 1) {
    const [r, g, b] = colors[candidate];
    const distance = (red - r) ** 2 + (green - g) ** 2 + (blue - b) ** 2;
    if (distance < squared) {
      squared = distance;
      index = candidate;
    }
  }
  return {index, distance: Math.sqrt(squared)};
}

/**
 * Apply a median filter to each RGB channel, clamping at the border.
 * @param {Uint8Array|Uint8ClampedArray} data RGB or RGBA pixels.
 * @param {number} width
 * @param {number} height
 * @param {number} channels
 * @param {number} side An odd side of at least 3.
 * @returns {Uint8Array} Three channels, row-major.
 */
function median_filter(data, width, height, channels, side) {
  const radius = (side - 1) / 2;
  const output = new Uint8Array(width * height * 3);
  const window = new Uint8Array(side * side);
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const at = (y * width + x) * 3;
      for (let channel = 0; channel < 3; channel += 1) {
        let count = 0;
        for (let shift_y = -radius; shift_y <= radius; shift_y += 1) {
          const source_y = Math.max(0, Math.min(height - 1, y + shift_y));
          for (let shift_x = -radius; shift_x <= radius; shift_x += 1) {
            const source_x = Math.max(0, Math.min(width - 1, x + shift_x));
            window[count] = data[(source_y * width + source_x) * channels + channel];
            count += 1;
          }
        }
        output[at + channel] = window.slice(0, count).sort()[count >> 1];
      }
    }
  }
  return output;
}

/**
 * Resample one plane by nearest neighbour.
 *
 * Output pixel `x` reads source pixel `floor(x * source / output)`, clamped at the last one, so an
 * integer scale reproduces exact blocks and the mapping is the same in every language.
 * @param {Uint8Array|Float32Array|Int32Array} plane Row-major values.
 * @param {number} width
 * @param {number} height
 * @param {number} out_width
 * @param {number} out_height
 * @returns {Uint8Array|Float32Array|Int32Array} A new plane of the same kind of values.
 */
function resize_plane(plane, width, height, out_width, out_height) {
  const output = new plane.constructor(out_width * out_height);
  for (let y = 0; y < out_height; y += 1) {
    const source_y = Math.min(height - 1, Math.floor((y * height) / out_height));
    for (let x = 0; x < out_width; x += 1) {
      const source_x = Math.min(width - 1, Math.floor((x * width) / out_width));
      output[y * out_width + x] = plane[source_y * width + source_x];
    }
  }
  return output;
}

/**
 * One semantic class name per entry, trimmed and unique.
 * @param {string|string[]} classes
 * @returns {string[]}
 */
function semantic_names(classes) {
  const list = typeof classes === "string" ? classes.split(",") : classes;
  if (!Array.isArray(list)) {
    throw new TypeError("classes must be a comma-separated string or an array of strings");
  }
  if (!list.length) throw new Error("at least one semantic class is required");
  const names = list.map((entry) => {
    if (typeof entry !== "string") throw new TypeError("each semantic class must be a string");
    const name = entry.trim();
    if (!name) throw new Error("a semantic class name cannot be empty");
    return name;
  });
  if (names.length > 9) {
    throw new Error(`at most 9 semantic classes are supported, not ${names.length}`);
  }
  const seen = new Set();
  for (const name of names) {
    const key = name.toLowerCase();
    if (seen.has(key)) throw new Error(`duplicate semantic class ${name}`);
    seen.add(key);
  }
  return names;
}

/**
 * The one target an instance prompt names.
 * @param {string|string[]} classes
 * @returns {string}
 */
function instance_target(classes) {
  let target = classes;
  if (Array.isArray(classes)) {
    if (classes.length !== 1) throw new Error("instance segmentation takes exactly one target");
    [target] = classes;
  }
  if (typeof target !== "string") throw new TypeError("the instance target must be a string");
  target = target.trim();
  if (!target) throw new Error("the instance target cannot be empty");
  if (target.includes(",")) {
    throw new Error("instance segmentation takes one target, not a comma-separated list");
  }
  return target;
}

/**
 * Join clauses as an English list: one, `a and b`, or `a, b, and c`.
 * @param {string[]} clauses
 * @returns {string}
 */
function join_clauses(clauses) {
  if (clauses.length === 1) return clauses[0];
  if (clauses.length === 2) return `${clauses[0]} and ${clauses[1]}`;
  return `${clauses.slice(0, -1).join(", ")}, and ${clauses[clauses.length - 1]}`;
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

const api = {
  ApiError,
  Client,
  decode_features,
  decode_image,
  decode_mask,
  label_masks,
  mask_prompt,
  rle_decode,
};

export {
  ApiError,
  Client,
  decode_features,
  decode_image,
  decode_mask,
  label_masks,
  mask_prompt,
  rle_decode,
};
export default api;

// A plain <script> has no import, so the same names are left where the pages that use one decoder
// can find them. Loading this file as a module leaves the same object.
globalThis.GlobalWheat = api;
