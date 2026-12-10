// Global Wheat API client: one file, then datasets, models, and masks.
//
// The API is eight HTTP routes; this file is those eight routes as methods, plus the decoders a
// result needs before it is usable: a mask, a counting field, a backbone's feature grid, and the
// prompt/decode pair for a hosted model that answers a segmentation in pixels. It carries **no
// response models**: every answer is the API's own JSON, parsed into a `Map`/`List` tree, so this
// file cannot disagree with the server about a field it does not restate. Only the routes are
// named here, and `clients/routes.json` beside this file is what keeps them honest against the
// gateway's OpenAPI document.
//
// Three things are done for the caller rather than by the caller:
//
//   * an address, not a URL — `image("gwhd", 0)` resolves `(dataset, row)` for you;
//   * the cursor — `iter_images` walks every page so a loop does not have to;
//   * the geometry — every object comes back with `mask` already decoded, so nothing has to know
//     what COCO's compressed RLE is.
//
// It is one file with no dependencies: `HttpURLConnection` for transport and a small JSON reader
// here, because a client that needs a build file is a client a participant has to integrate before
// their first call. That is also what makes it work unchanged on Android — declare the `INTERNET`
// permission and call it off the main thread, which is where the network belongs anyway:
//
//   GlobalWheat.Client client = new GlobalWheat.Client();      // key from GLOBAL_WHEAT_API_KEY
//   Map<String, Object> row = client.image("gwhd", 0);
//   for (Object object : (List<Object>) row.get("objects")) {
//       GlobalWheat.Mask mask = (GlobalWheat.Mask) ((Map<?, ?>) object).get("mask");
//       System.out.println(mask.width() + "x" + mask.height());
//   }

import java.awt.Color;
import java.awt.Graphics2D;
import java.awt.RenderingHints;
import java.awt.geom.AffineTransform;
import java.awt.image.BufferedImage;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.io.UncheckedIOException;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.HashSet;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.NoSuchElementException;
import java.util.Set;
import javax.imageio.IIOImage;
import javax.imageio.ImageIO;
import javax.imageio.ImageReader;
import javax.imageio.ImageWriteParam;
import javax.imageio.ImageWriter;
import javax.imageio.plugins.jpeg.JPEGImageWriteParam;
import javax.imageio.stream.ImageInputStream;
import javax.imageio.stream.MemoryCacheImageOutputStream;

public final class GlobalWheat {

    public static final String DEFAULT_BASE = "https://api.global-wheat.com";
    /** The public gateway. Overridden by the constructor or by {@code GLOBAL_WHEAT_API}. */
    public static final String BASE_ENV = "GLOBAL_WHEAT_API";
    /** The environment variable a host override is read from, so a run needs no argument. */
    public static final String KEY_ENV = "GLOBAL_WHEAT_API_KEY";
    /** The environment variable the participant token is read from. */
    public static final String API_KEY_HEADER = "X-API-Key";
    /** Where the token travels. It is sent to the API's own origin and to nothing else. */
    public static final double DEFAULT_TIMEOUT_SECONDS = 60.0;
    /** Seconds to wait for an answer. A predict route gives up on a backend long before this. */
    public static final double GENERATE_TIMEOUT_SECONDS = 180.0;
    /** Seconds a generation may take, whatever the client's default timeout is. */
    public static final int DEFAULT_PAGE_SIZE = 100;
    /** Rows per page. The API's own default, and its ceiling is 1000. */

    private GlobalWheat() {
        // The client is a nested class; this type is the file it lives in.
    }

    /** One refusal, in the API's own terms. */
    public static final class ApiError extends RuntimeException {
        private static final long serialVersionUID = 1L;

        /** The HTTP status the API answered with. */
        public final int status;
        /** The machine-readable code from the error body, or one chosen by the status's class. */
        public final String code;
        /** The human-readable sentence the API wrote. It is safe to print. */
        public final String message;

        ApiError(int status, String code, String message) {
            super(status + " " + code + ": " + message);
            this.status = status;
            this.code = code;
            this.message = message;
        }
    }

    /** One decoded mask: row-major pixels, so {@code data[y * width + x]} is the pixel at (x, y). */
    public static final class Mask {
        /** The mask's width in pixels. */
        public final int width;
        /** The mask's height in pixels. */
        public final int height;
        /** The pixels, row-major; {@code true} is the object. */
        public final boolean[] data;

        Mask(int width, int height, boolean[] data) {
            this.width = width;
            this.height = height;
            this.data = data;
        }

        /** How many pixels the mask covers, which is the {@code area} beside it in an answer. */
        public int count() {
            int total = 0;
            for (boolean pixel : data) {
                if (pixel) {
                    total++;
                }
            }
            return total;
        }
    }

    /** One decoded backbone grid: row-major patches, each a vector of the checkpoint's width. */
    public static final class Features {
        /** The patch grid's rows. */
        public final int rows;
        /** The patch grid's columns. */
        public final int columns;
        /** Dimensions per patch vector. */
        public final int dim;
        /** The vectors, row-major: {@code grid[row][column][dimension]}. */
        public final float[][][] grid;

        Features(int rows, int columns, int dim, float[][][] grid) {
            this.rows = rows;
            this.columns = columns;
            this.dim = dim;
            this.grid = grid;
        }
    }

    /** One participant's connection to the API. */
    public static final class Client {
        private final String key;
        private final String base;
        private final double timeoutSeconds;
        private final Map<String, Map<String, Object>> descriptions = new LinkedHashMap<>();
        // What each model published about itself, and which ones were asked and did not answer.
        // Asked once per client: a missing declaration is not worth a request per photograph.
        private final Map<String, Map<String, Object>> declarations = new LinkedHashMap<>();
        private final Set<String> undeclared = new HashSet<>();

        /**
         * Build a client from the environment: {@code GLOBAL_WHEAT_API_KEY} and, where it is set,
         * {@code GLOBAL_WHEAT_API}.
         *
         * @throws IllegalStateException where no key is in the environment
         */
        public Client() {
            this(System.getenv(KEY_ENV), System.getenv(BASE_ENV), DEFAULT_TIMEOUT_SECONDS);
        }

        /**
         * Build a client for one token, against the public gateway.
         *
         * @param key the participant token
         */
        public Client(String key) {
            this(key, null, DEFAULT_TIMEOUT_SECONDS);
        }

        /**
         * Build a client.
         *
         * @param key the participant token; {@code null} reads the environment
         * @param base the API's origin; {@code null} reads the environment, then the public host
         * @param timeoutSeconds seconds to wait for an answer
         * @throws IllegalStateException where no key can be found
         */
        public Client(String key, String base, double timeoutSeconds) {
            String found = key != null ? key : System.getenv(KEY_ENV);
            if (found == null || found.isEmpty()) {
                throw new IllegalStateException(
                        "no API key: pass one or set " + KEY_ENV + " in the environment");
            }
            String origin = base != null ? base : System.getenv(BASE_ENV);
            if (origin == null || origin.isEmpty()) {
                origin = DEFAULT_BASE;
            }
            this.key = found;
            this.base = origin.replaceAll("/+$", "");
            this.timeoutSeconds = timeoutSeconds;
        }

        // -- the dataset surface ---------------------------------------------

        /**
         * List the datasets this API serves.
         *
         * @return one entry per dataset: its id, row count, splits, and the shape of its annotation
         */
        public List<Map<String, Object>> datasets() {
            return array(call("GET", "/datasets", null, null, null).get("datasets"));
        }

        /**
         * Describe one dataset: provenance, splits, palette, and filter keys. Remembered for the
         * life of the client, because the palette is what {@code label_masks} needs every call.
         *
         * @param dataset the dataset id
         * @return the description, with {@code classes} where the dataset has a palette
         */
        public Map<String, Object> describe(String dataset) {
            return descriptions.computeIfAbsent(
                    dataset, id -> call("GET", "/datasets/" + segment(id), null, null, null));
        }

        /**
         * Return one page of rows a filter selects.
         *
         * <p>The description's {@code filters} block lists the dataset's facet keys, and {@code
         * image_id} is accepted beside them as an exact match of the upstream's own file name; it
         * is absent from that block because it takes one value per image rather than a shared
         * facet.
         *
         * @param dataset the dataset id
         * @param limit the page's ceiling, at most 1000
         * @param cursor the position a previous page handed on, or {@code null} for the first
         * @param filters filter pairs such as {@code split=train} or
         *     {@code image_id=Arvalis_ARVALIS_ (1).png}; repeating a key narrows the result rather
         *     than widening it
         * @return {@code dataset}, {@code count}, {@code next_cursor}, and {@code images}
         */
        public Map<String, Object> images(
                String dataset, int limit, String cursor, Map<String, ?> filters) {
            Map<String, Object> query = new LinkedHashMap<>();
            query.put("limit", limit);
            if (filters != null) {
                query.putAll(filters);
            }
            if (cursor != null && !cursor.isEmpty()) {
                query.put("cursor", cursor);
            }
            return call("GET", "/datasets/" + segment(dataset) + "/images", query, null, null);
        }

        /**
         * Walk every row a filter selects, page by page.
         *
         * @param dataset the dataset id
         * @param limit rows per request, which is all this controls
         * @param filters the same filter pairs {@code images} takes
         * @return an iterable of row summaries, fetched one page at a time
         */
        public Iterable<Map<String, Object>> iter_images(
                String dataset, int limit, Map<String, ?> filters) {
            return () ->
                    new Iterator<Map<String, Object>>() {
                        private final List<Map<String, Object>> buffer = new ArrayList<>();
                        private String cursor;
                        private boolean exhausted;

                        @Override
                        public boolean hasNext() {
                            fill();
                            return !buffer.isEmpty();
                        }

                        @Override
                        public Map<String, Object> next() {
                            fill();
                            if (buffer.isEmpty()) {
                                throw new NoSuchElementException();
                            }
                            return buffer.remove(0);
                        }

                        private void fill() {
                            if (!buffer.isEmpty() || exhausted) {
                                return;
                            }
                            Map<String, Object> page = images(dataset, limit, cursor, filters);
                            buffer.addAll(array(page.get("images")));
                            //noinspection unchecked
                            cursor = (String) page.get("next_cursor");
                            exhausted = cursor == null || cursor.isEmpty();
                        }
                    };
        }

        /** Return one row's whole annotation, with each object's {@code mask} decoded. */
        public Map<String, Object> image(String dataset, int row) {
            return image(dataset, row, true);
        }

        /**
         * Return one row's whole annotation.
         *
         * @param dataset the dataset id
         * @param row the absolute row of the pinned upstream revision
         * @param decode attach each object's {@code mask}, decoded
         * @return the row, its metadata, and its objects where the dataset carries geometry
         */
        public Map<String, Object> image(String dataset, int row, boolean decode) {
            Map<String, Object> body =
                    call("GET", "/datasets/" + segment(dataset) + "/images/" + row, null, null, null);
            if (decode) {
                decodeObjects(body);
            }
            return body;
        }

        /** The image itself, fetched from the public {@code data.*} plane. */
        public byte[] image_bytes(String dataset, int row) {
            //noinspection unchecked
            return fetch((String) image(dataset, row, false).get("image_url"));
        }

        /** The row's mask image, where the dataset ships one. */
        public byte[] mask_bytes(String dataset, int row) {
            Object url = image(dataset, row, false).get("mask_url");
            if (url == null) {
                throw new IllegalArgumentException(dataset + " row " + row + " publishes no mask");
            }
            return fetch((String) url);
        }

        /**
         * Fetch a public object by the URL a response carried. Deliberately a plain request with no
         * key: {@code data.*} is a public distribution, and sending the participant token to a
         * second host is how a token leaks into a CDN's logs.
         */
        public byte[] fetch(String url) {
            HttpURLConnection connection = null;
            try {
                connection = (HttpURLConnection) java.net.URI.create(url).toURL().openConnection();
                connection.setConnectTimeout((int) (timeoutSeconds * 1000));
                connection.setReadTimeout((int) (timeoutSeconds * 1000));
                connection.setRequestProperty("Accept-Encoding", "identity");
                int status = connection.getResponseCode();
                if (status >= 400) {
                    throw new ApiError(status, "not_found", "no object at " + url);
                }
                try (InputStream body = connection.getInputStream()) {
                    return read(body);
                }
            } catch (IOException failure) {
                throw new ApiError(0, "unavailable", failure.getMessage());
            } finally {
                if (connection != null) {
                    connection.disconnect();
                }
            }
        }

        // -- the model surface -----------------------------------------------

        /** List the models this API serves. */
        public List<Map<String, Object>> models() {
            return array(call("GET", "/models", null, null, null).get("models"));
        }

        /** Describe one model, freshly: its side, its machines, and its parameters. */
        public Map<String, Object> model(String model) {
            return call("GET", "/models/" + segment(model), null, null, null);
        }

        /** Run one model on one published row, with the model's own default parameters. */
        public Map<String, Object> predict(String model, String dataset, int row) {
            return predict(model, dataset, row, null);
        }

        /**
         * Run one model on one published row.
         *
         * @param model the model id
         * @param dataset the dataset id
         * @param row the absolute row; the gateway resolves the address, so no URL is ever sent
         * @param params the model's own parameters, under their own names. A geometry parameter is
         *     one value: {@code Map.of("boxes", List.of(List.of(480, 290, 110, 360, 1)))} goes out
         *     as one JSON array in one parameter, never as five repeated names
         * @return the answer as the API wrote it: {@code model}, {@code objects},
         *     {@code resolution_used} and {@code computed_by} always, plus what this model answered
         *     with — {@code count} and {@code density} for a counting model, {@code label},
         *     {@code confidence} and {@code scores} for a classification model, {@code warnings}
         *     where it reported one. Each object's {@code mask} and a counting answer's
         *     {@code density.grid} are added in place
         */
        public Map<String, Object> predict(
                String model, String dataset, int row, Map<String, ?> params) {
            Map<String, Object> body = new LinkedHashMap<>();
            body.put("dataset", dataset);
            body.put("row", row);
            Map<String, Object> answer =
                    call("POST", "/models/" + segment(model) + "/predict", modelQuery(params), body, null);
            decodeObjects(answer);
            decodeDensity(answer);
            decodeFeatures(answer);
            decodeImage(answer);
            return answer;
        }

        /**
         * Make a picture from a prompt, with no image of your own.
         *
         * <p>The request is the query string alone: there is no body and no published address.
         * {@code prompt} is required by every model that declares this route; the API refuses a
         * request without one. The query is capped at 2 KB, which is roughly 200 Chinese characters
         * once percent-encoded.
         *
         * @param model the model id
         * @param params the model's own parameters — {@code prompt}, {@code aspect_ratio},
         *     {@code image_size}; {@code model(id).get("parameters")} lists them
         * @return the answer, with {@code objects} empty and the picture in {@code image}
         */
        public Map<String, Object> generate(String model, Map<String, ?> params) {
            Map<String, Object> answer =
                    call(
                            "POST",
                            "/models/" + segment(model) + "/generate",
                            modelQuery(params),
                            null,
                            null,
                            Math.max(timeoutSeconds, GENERATE_TIMEOUT_SECONDS));
            decodeImage(answer);
            return answer;
        }

        /** Run one model on your own photograph, read from a file. */
        public Map<String, Object> predict_file(String model, File image, Map<String, ?> params) {
            return predict_file(model, image, params, true);
        }

        /**
         * Run one model on your own photograph, read from a file.
         *
         * @param model the model id
         * @param image the file
         * @param params the model's own parameters
         * @param resizeBeforeSubmit resize to the side the model runs at before sending; {@code
         *     false} sends the file untouched
         * @return the same body {@code predict} answers
         */
        public Map<String, Object> predict_file(
                String model, File image, Map<String, ?> params, boolean resizeBeforeSubmit) {
            try (InputStream stream = new java.io.FileInputStream(image)) {
                return predict_file(
                        model, read(stream), image.getName(), params, resizeBeforeSubmit);
            } catch (IOException failure) {
                throw new IllegalArgumentException("cannot read " + image, failure);
            }
        }

        /**
         * Run one model on your own photograph.
         *
         * <p>The image is resized to the side the model runs at before it is sent, because the
         * model resizes every input it receives anyway: a larger upload buys no resolution, only
         * time on the wire. The target is the model's own — {@code imgsz} or {@code side} where you
         * pass it and the model declares it, capped by that parameter's ceiling, otherwise the
         * {@code resolution} the model publishes.
         *
         * @param model the model id
         * @param image the bytes: JPEG, PNG, WebP, TIFF or GIF, at most 15 MB; the API decides the
         *     type from the bytes rather than from a declared one
         * @param filename the name multipart requires, never trusted by the API
         * @param params the model's own parameters
         * @return the same body {@code predict} answers
         */
        public Map<String, Object> predict_file(
                String model, byte[] image, String filename, Map<String, ?> params) {
            return predict_file(model, image, filename, params, true);
        }

        /**
         * Run one model on your own photograph.
         *
         * @param model the model id
         * @param image the bytes
         * @param filename the name multipart requires, never trusted by the API
         * @param params the model's own parameters
         * @param resizeBeforeSubmit resize to the side the model runs at before sending; {@code
         *     false} sends the original bytes untouched, and asks the model nothing first
         * @return the same body {@code predict} answers
         */
        public Map<String, Object> predict_file(
                String model,
                byte[] image,
                String filename,
                Map<String, ?> params,
                boolean resizeBeforeSubmit) {
            byte[] payload = image;
            String name = filename;
            if (resizeBeforeSubmit) {
                int side = targetSide(model, params);
                if (side > 0) {
                    byte[] prepared = prepareUpload(image, side);
                    if (prepared != image) {
                        // The prepared bytes are a JPEG whatever the source was, and a multipart
                        // part that declares something it is not is a lie the API happens to
                        // forgive.
                        payload = prepared;
                        int dot = filename.lastIndexOf('.');
                        name = (dot > 0 ? filename.substring(0, dot) : filename) + ".jpg";
                    }
                }
            }
            Map<String, Object> answer =
                    call(
                            "POST",
                            "/models/" + segment(model) + "/predict/upload",
                            modelQuery(params),
                            null,
                            payload);
            decodeObjects(answer);
            decodeDensity(answer);
            decodeFeatures(answer);
            decodeImage(answer);
            return answer;
        }

        /**
         * Read what a model published about itself, once per client.
         *
         * @param model the model id
         * @return the {@code GET /models/{id}} body, or {@code null} where the fetch failed
         */
        private Map<String, Object> declaration(String model) {
            if (declarations.containsKey(model)) {
                return declarations.get(model);
            }
            if (undeclared.contains(model)) {
                return null;
            }
            try {
                Map<String, Object> found = model(model);
                declarations.put(model, found);
                return found;
            } catch (RuntimeException failure) {
                // Not an error of its own: the caller sends the original bytes and lets the
                // predict call report what the API actually meant.
                undeclared.add(model);
                return null;
            }
        }

        /**
         * Work out the side this model would resize the image to anyway.
         *
         * @param model the model id
         * @param params the caller's parameters, which may carry {@code imgsz} or {@code side}
         * @return the side to resize to, or {@code 0} where the model declared nothing to derive
         *     it from and the original bytes should travel
         */
        private int targetSide(String model, Map<String, ?> params) {
            Map<String, Object> declared = declaration(model);
            if (declared == null) {
                return 0;
            }
            for (String name : List.of("imgsz", "side")) {
                Object requested = params == null ? null : params.get(name);
                if (!(requested instanceof Number number) || number.intValue() <= 0) {
                    continue;
                }
                int ceiling = declaredCeiling(declared, name);
                if (ceiling > 0) {
                    // A caller's value is capped by the ceiling the model declared: a larger value
                    // would be clamped by the model, and resizing to it would send pixels nobody uses.
                    return Math.min(number.intValue(), ceiling);
                }
            }
            if (declared.get("resolution") instanceof Number resolution
                    && resolution.intValue() > 0) {
                return resolution.intValue();
            }
            return 0;
        }

        /**
         * Read the largest value a model declared for one side-like parameter.
         *
         * @param declared a {@code GET /models/{id}} body
         * @param name the parameter to read, {@code imgsz} or {@code side}
         * @return its ceiling, or {@code 0} where the model does not declare that parameter
         */
        private static int declaredCeiling(Map<String, Object> declared, String name) {
            Object parameters = declared.get("parameters");
            if (!(parameters instanceof List<?> entries)) {
                return 0;
            }
            for (Object entry : entries) {
                if (!(entry instanceof Map<?, ?> parameter)
                        || !name.equals(parameter.get("name"))) {
                    continue;
                }
                // `imgsz` publishes the sides it was actually run at as a list; `side` publishes a
                // range with `maximum`. Either way the largest accepted value is the ceiling.
                if (parameter.get("values") instanceof List<?> values && !values.isEmpty()) {
                    Object last = values.get(values.size() - 1);
                    if (last instanceof Number number) {
                        return number.intValue();
                    }
                }
                if (parameter.get("maximum") instanceof Number maximum) {
                    return maximum.intValue();
                }
            }
            return 0;
        }

        // -- geometry ---------------------------------------------------------

        /**
         * Split a palette mask into one mask per class, using the dataset's own palette.
         *
         * @param pixels pixels as a canvas or an image gives them back: ARGB, or RGB where the image
         *     has no alpha channel
         * @param width the image's width
         * @param height the image's height
         * @param dataset the dataset whose palette applies
         * @return one mask per class, in palette order
         */
        public Map<String, Mask> label_masks(int[] pixels, int width, int height, String dataset) {
            List<Map<String, Object>> classes = array(describe(dataset).get("classes"));
            if (classes.isEmpty()) {
                throw new IllegalArgumentException(dataset + " publishes no palette");
            }
            return GlobalWheat.label_masks(pixels, width, height, classes);
        }

        // -- transport --------------------------------------------------------

        private Map<String, Object> call(
                String method,
                String path,
                Map<String, ?> query,
                Map<String, ?> json,
                byte[] upload) {
            return call(method, path, query, json, upload, timeoutSeconds);
        }

        private Map<String, Object> call(
                String method,
                String path,
                Map<String, ?> query,
                Map<String, ?> json,
                byte[] upload,
                double timeout) {
            HttpURLConnection connection = null;
            try {
                connection =
                        (HttpURLConnection)
                                java.net.URI.create(base + path + queryString(query))
                                        .toURL()
                                        .openConnection();
                connection.setRequestMethod(method);
                connection.setConnectTimeout((int) (timeoutSeconds * 1000));
                connection.setReadTimeout((int) (timeout * 1000));
                connection.setRequestProperty(API_KEY_HEADER, key);
                connection.setRequestProperty("Accept", "application/json");
                connection.setRequestProperty("Accept-Encoding", "identity");

                if (json != null) {
                    byte[] body = Json.write(json).getBytes(StandardCharsets.UTF_8);
                    connection.setDoOutput(true);
                    connection.setRequestProperty("Content-Type", "application/json");
                    connection.setFixedLengthStreamingMode(body.length);
                    try (OutputStream out = connection.getOutputStream()) {
                        out.write(body);
                    }
                } else if (upload != null) {
                    byte[] body = multipart(upload);
                    connection.setDoOutput(true);
                    connection.setRequestProperty("Content-Type", "multipart/form-data; boundary=" + BOUNDARY);
                    connection.setFixedLengthStreamingMode(body.length);
                    try (OutputStream out = connection.getOutputStream()) {
                        out.write(body);
                    }
                }

                int status = connection.getResponseCode();
                InputStream stream = status >= 400 ? connection.getErrorStream() : connection.getInputStream();
                String text = stream == null ? "" : new String(read(stream), StandardCharsets.UTF_8);
                if (status >= 400) {
                    throw refusal(status, text);
                }
                return object(Json.parse(text));
            } catch (IOException failure) {
                throw new ApiError(0, "unavailable", String.valueOf(failure.getMessage()));
            } finally {
                if (connection != null) {
                    connection.disconnect();
                }
            }
        }

        /** Read a refusal in the contract's one error shape, falling back by status class. */
        private static ApiError refusal(int status, String text) {
            String code = status >= 500 ? "internal_error" : "invalid_request";
            String message = text.trim();
            try {
                Object error = object(Json.parse(text)).get("error");
                if (error instanceof Map<?, ?> detail) {
                    if (detail.get("code") instanceof String found) {
                        code = found;
                    }
                    if (detail.get("message") instanceof String found) {
                        message = found;
                    }
                }
            } catch (RuntimeException ignored) {
                // A proxy's HTML page is not a reason to lose the status.
            }
            return new ApiError(status, code, message);
        }

        private static final String BOUNDARY = "----GlobalWheatBoundary";

        /** Build the one multipart part the upload route takes. */
        private static byte[] multipart(byte[] image) throws IOException {
            ByteArrayOutputStream body = new ByteArrayOutputStream();
            body.write(
                    ("--" + BOUNDARY + "\r\n"
                                    + "Content-Disposition: form-data; name=\"file\"; filename=\"upload.jpg\"\r\n"
                                    + "Content-Type: application/octet-stream\r\n\r\n")
                            .getBytes(StandardCharsets.UTF_8));
            body.write(image);
            body.write(("\r\n--" + BOUNDARY + "--\r\n").getBytes(StandardCharsets.UTF_8));
            return body.toByteArray();
        }

        /**
         * Encode a model's own parameters: one value per name, a list or map as one JSON value.
         *
         * <p>A geometry parameter is an array of entries — {@code boxes} is {@code [[x, y, w, h,
         * label], …]} — so it travels as one JSON value in one parameter. Repeating the name instead
         * is what the dataset filters do, and it means something else there.
         *
         * @param params the caller's map, which may be null
         * @return the same names with values ready for {@link #queryString}, or null when there is
         *     nothing to send
         */
        private static Map<String, Object> modelQuery(Map<String, ?> params) {
            if (params == null || params.isEmpty()) {
                return null;
            }
            Map<String, Object> query = new LinkedHashMap<>();
            for (Map.Entry<String, ?> entry : params.entrySet()) {
                Object value = entry.getValue();
                if (value == null) {
                    continue;
                }
                boolean scalar =
                        value instanceof String
                                || value instanceof Number
                                || value instanceof Boolean;
                query.put(entry.getKey(), scalar ? String.valueOf(value) : Json.write(value));
            }
            return query.isEmpty() ? null : query;
        }

        /** Encode query pairs, repeating a key for every value of a list. */
        private static String queryString(Map<String, ?> query) {
            if (query == null || query.isEmpty()) {
                return "";
            }
            StringBuilder text = new StringBuilder("?");
            for (Map.Entry<String, ?> entry : query.entrySet()) {
                Object value = entry.getValue();
                List<?> values =
                        value instanceof List<?> list
                                ? list
                                : java.util.Collections.singletonList(value);
                for (Object item : values) {
                    if (item == null) {
                        continue;
                    }
                    if (text.length() > 1) {
                        text.append('&');
                    }
                    text.append(URLEncoder.encode(entry.getKey(), StandardCharsets.UTF_8))
                            .append('=')
                            .append(URLEncoder.encode(String.valueOf(item), StandardCharsets.UTF_8));
                }
            }
            return text.length() > 1 ? text.toString() : "";
        }

        private static byte[] read(InputStream stream) throws IOException {
            ByteArrayOutputStream collected = new ByteArrayOutputStream();
            byte[] buffer = new byte[8192];
            int count;
            while ((count = stream.read(buffer)) > 0) {
                collected.write(buffer, 0, count);
            }
            return collected.toByteArray();
        }
    }

    /**
     * Prepare one photograph for upload, at the side the model will resize it to.
     *
     * <p>Decoded with {@code ImageIO}, turned upright from its EXIF orientation tag, scaled to fit
     * inside a square of {@code targetSide}, and encoded as a JPEG at quality 0.9. The image itself
     * is returned where it already fits or where {@code ImageIO} has no reader for it: an upload at
     * or under the target keeps its bytes and its metadata, and the API, not this client, is the
     * authority on which formats it decodes.
     *
     * <p>The EXIF read is hand-written because the JDK has no EXIF parser and {@code ImageIO} drops
     * the tag when it writes: without it a portrait phone photograph would reach the model
     * sideways, which is worse than a large one.
     *
     * @param image the file's bytes
     * @param targetSide the longest side the result may have, in pixels
     * @return the JPEG to send, or the same array that was given
     */
    static byte[] prepareUpload(byte[] image, int targetSide) {
        if (targetSide <= 0) {
            throw new IllegalArgumentException("target side must be positive, got " + targetSide);
        }
        BufferedImage decoded = decodeIfLarger(image, targetSide);
        if (decoded == null) {
            return image;
        }
        return encodeJpeg(scale(orient(decoded, exifOrientation(image)), targetSide));
    }

    /**
     * Decode an image only if its header says it is larger than the target.
     *
     * <p>The header alone carries the size, so an image that already fits is never decoded, and one
     * whose format this JDK cannot read is never decoded either: both come back as {@code null},
     * which means "send the original bytes".
     *
     * @param image the file's bytes
     * @param targetSide the longest side the result may have
     * @return the decoded image, or {@code null} where the original should travel
     */
    private static BufferedImage decodeIfLarger(byte[] image, int targetSide) {
        ImageInputStream input = null;
        ImageReader reader = null;
        try {
            input = ImageIO.createImageInputStream(new ByteArrayInputStream(image));
            if (input == null) {
                return null;
            }
            Iterator<ImageReader> readers = ImageIO.getImageReaders(input);
            if (!readers.hasNext()) {
                return null;   // a format with no reader here — TIFF, WebP — goes on untouched
            }
            reader = readers.next();
            reader.setInput(input, false, true);
            if (Math.max(reader.getWidth(0), reader.getHeight(0)) <= targetSide) {
                return null;
            }
            return reader.read(0);
        } catch (IOException | RuntimeException failure) {
            return null;   // not an image this JDK reads: let the API answer with its own 400
        } finally {
            if (reader != null) {
                reader.dispose();
            }
            if (input != null) {
                try {
                    input.close();
                } catch (IOException ignored) {
                    // closing a memory stream cannot fail in a way that matters here
                }
            }
        }
    }

    /** Scale an image down to fit inside a square, keeping its aspect ratio; never enlarge. */
    private static BufferedImage scale(BufferedImage image, int targetSide) {
        int width = image.getWidth();
        int height = image.getHeight();
        int longest = Math.max(width, height);
        if (longest <= targetSide) {
            return image;
        }
        double factor = (double) targetSide / longest;
        int scaledWidth = Math.max(1, (int) Math.round(width * factor));
        int scaledHeight = Math.max(1, (int) Math.round(height * factor));
        BufferedImage scaled =
                new BufferedImage(scaledWidth, scaledHeight, BufferedImage.TYPE_INT_RGB);
        Graphics2D graphics = scaled.createGraphics();
        try {
            graphics.setRenderingHint(
                    RenderingHints.KEY_INTERPOLATION,
                    RenderingHints.VALUE_INTERPOLATION_BICUBIC);
            graphics.setRenderingHint(
                    RenderingHints.KEY_RENDERING, RenderingHints.VALUE_RENDER_QUALITY);
            // JPEG has no alpha channel. A transparent pixel composites onto white, which is what a
            // viewer would show, rather than onto the black an unfilled canvas starts with.
            graphics.setColor(Color.WHITE);
            graphics.fillRect(0, 0, scaledWidth, scaledHeight);
            graphics.drawImage(image, 0, 0, scaledWidth, scaledHeight, null);
        } finally {
            graphics.dispose();
        }
        return scaled;
    }

    /**
     * Apply an EXIF orientation to the pixels themselves.
     *
     * @param image the decoded image, in its stored orientation
     * @param orientation the tag 0x0112 value
     * @return the upright image, or the same image for orientation 1 or an unknown value
     */
    private static BufferedImage orient(BufferedImage image, int orientation) {
        if (orientation <= 1 || orientation > 8) {
            return image;
        }
        int width = image.getWidth();
        int height = image.getHeight();
        boolean swaps = orientation >= 5;
        int targetWidth = swaps ? height : width;
        int targetHeight = swaps ? width : height;
        BufferedImage upright =
                new BufferedImage(targetWidth, targetHeight, BufferedImage.TYPE_INT_RGB);
        Graphics2D graphics = upright.createGraphics();
        try {
            graphics.drawImage(image, affine(orientation, width, height), null);
        } finally {
            graphics.dispose();
        }
        return upright;
    }

    /**
     * The transform that turns a stored image into the one the orientation describes.
     *
     * @param orientation the tag 0x0112 value, from 2 to 8
     * @param width the stored width
     * @param height the stored height
     * @return the affine transform, written as its six matrix entries so each case is readable
     */
    private static AffineTransform affine(int orientation, int width, int height) {
        return switch (orientation) {
            case 2 -> new AffineTransform(-1, 0, 0, 1, width, 0);      // mirror horizontally
            case 3 -> new AffineTransform(-1, 0, 0, -1, width, height); // rotate 180
            case 4 -> new AffineTransform(1, 0, 0, -1, 0, height);      // mirror vertically
            case 5 -> new AffineTransform(0, 1, 1, 0, 0, 0);            // transpose
            case 6 -> new AffineTransform(0, 1, -1, 0, height, 0);      // rotate 90 clockwise
            case 7 -> new AffineTransform(0, -1, -1, 0, height, width); // transverse
            default -> new AffineTransform(0, -1, 1, 0, 0, width);      // 8: rotate 90 anticlockwise
        };
    }

    /**
     * Read the EXIF orientation tag from a JPEG's APP1 segment.
     *
     * <p>Enough of the container to find the tag and nothing else: walk the marker segments after
     * the start-of-image until the APP1 that starts with {@code Exif}, then read IFD0's one entry.
     *
     * @param image the file's bytes
     * @return the tag 0x0112 value, or 1 — "as stored" — where there is no tag
     */
    static int exifOrientation(byte[] image) {
        if (image.length < 4 || (image[0] & 0xff) != 0xff || (image[1] & 0xff) != 0xd8) {
            return 1;
        }
        int at = 2;
        while (at + 4 <= image.length) {
            if ((image[at] & 0xff) != 0xff) {
                return 1;   // not a marker: the file is malformed, and 1 changes nothing
            }
            int marker = image[at + 1] & 0xff;
            if (marker == 0xff) {
                at++;       // a fill byte, not a segment
                continue;
            }
            if (marker == 0xd8 || marker == 0x01 || (marker >= 0xd0 && marker <= 0xd7)) {
                at += 2;    // a marker with no payload
                continue;
            }
            if (marker == 0xda || marker == 0xd9) {
                return 1;   // the scan data starts here; metadata is behind us
            }
            int length = ((image[at + 2] & 0xff) << 8) | (image[at + 3] & 0xff);
            if (length < 2 || at + 2 + length > image.length) {
                return 1;
            }
            if (marker == 0xe1 && length >= 8 && isExif(image, at + 4, at + 2 + length)) {
                return orientationInTiff(image, at + 10, at + 2 + length);
            }
            at += 2 + length;
        }
        return 1;
    }

    /** Whether an APP1 segment's payload starts with the six bytes of {@code Exif\0\0}. */
    private static boolean isExif(byte[] image, int at, int end) {
        if (at + 6 > end) {
            return false;
        }
        return image[at] == 'E' && image[at + 1] == 'x' && image[at + 2] == 'i'
                && image[at + 3] == 'f' && image[at + 4] == 0 && image[at + 5] == 0;
    }

    /**
     * Read the orientation tag out of IFD0 of a TIFF header.
     *
     * @param image the file's bytes
     * @param start where the TIFF header begins, after {@code Exif\0\0}
     * @param end where the segment ends, so a truncated file is not read past its bytes
     * @return the tag's value, or 1 where it is absent
     */
    private static int orientationInTiff(byte[] image, int start, int end) {
        if (start + 8 > end) {
            return 1;
        }
        boolean little;
        if (image[start] == 'I' && image[start + 1] == 'I') {
            little = true;
        } else if (image[start] == 'M' && image[start + 1] == 'M') {
            little = false;
        } else {
            return 1;
        }
        long offset = unsigned32(image, start + 4, little);
        if (offset < 8 || start + offset + 2 > end) {
            return 1;
        }
        int ifd = start + (int) offset;
        int count = unsigned16(image, ifd, little);
        for (int index = 0; index < count; index++) {
            int entry = ifd + 2 + index * 12;
            if (entry + 12 > end) {
                return 1;
            }
            if (unsigned16(image, entry, little) == 0x0112) {
                return unsigned16(image, entry + 8, little);
            }
        }
        return 1;
    }

    /** Read two bytes as an unsigned number, in the TIFF header's own byte order. */
    private static int unsigned16(byte[] data, int at, boolean little) {
        int first = data[at] & 0xff;
        int second = data[at + 1] & 0xff;
        return little ? (second << 8) | first : (first << 8) | second;
    }

    /** Read four bytes as an unsigned number, in the TIFF header's own byte order. */
    private static long unsigned32(byte[] data, int at, boolean little) {
        long first = unsigned16(data, at, little);
        long second = unsigned16(data, at + 2, little);
        return little ? (second << 16) | first : (first << 16) | second;
    }

    /** Encode an image as a JPEG at quality 0.9, the one quality this client writes. */
    private static byte[] encodeJpeg(BufferedImage image) {
        ImageWriter writer = ImageIO.getImageWritersByFormatName("jpeg").next();
        ByteArrayOutputStream encoded = new ByteArrayOutputStream();
        try (MemoryCacheImageOutputStream stream = new MemoryCacheImageOutputStream(encoded)) {
            writer.setOutput(stream);
            JPEGImageWriteParam parameters = new JPEGImageWriteParam(Locale.ROOT);
            parameters.setCompressionMode(ImageWriteParam.MODE_EXPLICIT);
            parameters.setCompressionQuality(0.9f);
            writer.write(null, new IIOImage(image, null, null), parameters);
            stream.flush();
        } catch (IOException failure) {
            throw new UncheckedIOException("cannot encode the upload as JPEG", failure);
        } finally {
            writer.dispose();
        }
        return encoded.toByteArray();
    }

    /**
     * Decode a COCO compressed RLE into the mask it describes.
     *
     * @param counts the {@code rle.counts} string, verbatim
     * @param height the mask's height, as {@code rle.size} publishes it
     * @param width the mask's width
     * @return the mask, row-major
     */
    public static Mask rle_decode(String counts, int height, int width) {
        List<Integer> runs = new ArrayList<>();
        int value = 0;
        int shift = 0;
        for (int i = 0; i < counts.length(); i++) {
            int chunk = counts.charAt(i) - 48;
            value |= (chunk & 0x1f) << shift;
            shift += 5;
            if ((chunk & 0x20) != 0) {
                continue;
            }
            if ((chunk & 0x10) != 0) {
                value |= -1 << shift;   // the last chunk of a negative number is sign-extended
            }
            runs.add(value + (runs.size() > 2 ? runs.get(runs.size() - 2) : 0));
            value = 0;
            shift = 0;
        }

        int pixels = height * width;
        long total = 0;
        for (int run : runs) {
            total += run;
        }
        if (total != pixels) {
            throw new IllegalArgumentException(
                    "the counts describe " + total + " pixels, not " + pixels);
        }

        // Column-major first, because that is the order the runs are written in, then one transpose.
        boolean[] column = new boolean[pixels];
        int position = 0;
        for (int index = 0; index < runs.size(); index++) {
            if (index % 2 == 1) {
                java.util.Arrays.fill(column, position, position + runs.get(index), true);
            }
            position += runs.get(index);
        }
        boolean[] data = new boolean[pixels];
        for (int x = 0; x < width; x++) {
            for (int y = 0; y < height; y++) {
                data[y * width + x] = column[x * height + y];
            }
        }
        return new Mask(width, height, data);
    }

    /**
     * Split a palette mask into one mask per class.
     *
     * @param pixels ARGB pixels, or RGB where the image has no alpha channel
     * @param width the image's width
     * @param height the image's height
     * @param classes palette entries with {@code name} and {@code color} ({@code #rrggbb}), exactly
     *     as a dataset's description publishes its {@code classes}
     * @return one mask per class, in palette order
     */
    public static Map<String, Mask> label_masks(
            int[] pixels, int width, int height, List<Map<String, Object>> classes) {
        Map<String, Mask> masks = new LinkedHashMap<>();
        boolean[] known = new boolean[width * height];
        for (Map<String, Object> entry : classes) {
            int packed = pack(String.valueOf(entry.get("color")));
            boolean[] data = new boolean[width * height];
            for (int i = 0; i < data.length; i++) {
                if ((pixels[i] & 0xffffff) == packed) {
                    data[i] = true;
                    known[i] = true;
                }
            }
            masks.put(String.valueOf(entry.get("name")), new Mask(width, height, data));
        }
        for (boolean pixel : known) {
            if (!pixel) {
                throw new IllegalArgumentException(
                        "the mask holds a colour that is not in the palette");
            }
        }
        return masks;
    }

    /** Pack one {@code #rrggbb} colour into an integer, so a pixel can be compared with {@code ==}. */
    private static int pack(String colour) {
        String text = colour.startsWith("#") ? colour.substring(1) : colour;
        if (text.length() != 6) {
            throw new IllegalArgumentException("a colour must be #rrggbb, got " + colour);
        }
        return Integer.parseInt(text, 16);
    }

    // -- masks asked for in words -----------------------------------------

    /** The 31 foreground colours a prompt may name: {@code 85 * (i, j, k)}, even sum, no black. */
    private static final int[][] LATTICE = lattice();

    /**
     * The GWHS annotation's own five semantic colours, keyed by lowercased class name.
     *
     * <p>None of them is on the lattice, and they are the colours the released annotation already
     * uses, so a semantic prompt naming only these classes publishes them as its palette. A prompt
     * with any other class falls back to the lattice, whose order is the published palette's own
     * colour ids.
     */
    private static final Map<String, int[]> GWHS_COLOURS = canonicalColours();

    /**
     * Build the prompt that asks a hosted model for a semantic segmentation map.
     *
     * @param classes the categories, comma-separated
     * @return {@code task}, {@code prompt} and the {@code palette} their colours decode against
     */
    public static Map<String, Object> mask_prompt(String classes) {
        return mask_prompt(classes, "semantic");
    }

    /**
     * Build the prompt that asks a hosted model for one mask answer.
     *
     * <p>A semantic prompt names several classes and asks for each one's colour; an instance
     * prompt names the one category whose instances are wanted, and the model picks a distinct
     * colour from the lattice for each instance it finds.
     *
     * @param classes the categories: a comma-separated string, or one category for {@code instance}
     * @param task {@code semantic} or {@code instance}
     * @return {@code task}, {@code prompt} and the {@code palette} beside it
     * @throws IllegalArgumentException if the task, a category or the count is not one this
     *     contract can name
     */
    public static Map<String, Object> mask_prompt(String classes, String task) {
        boolean instance = instanceTask(task);
        if (classes == null) {
            throw new IllegalArgumentException(
                    "classes must name " + (instance ? "one category" : "at least one category"));
        }
        if (instance) {
            if (classes.indexOf(',') >= 0) {
                throw new IllegalArgumentException(
                        "an instance prompt names one category, not a list: " + classes);
            }
            return mask_prompt(List.of(classes.trim()), task);
        }
        List<String> names = new ArrayList<>();
        for (String name : classes.split(",", -1)) {
            names.add(name.trim());
        }
        return mask_prompt(names, task);
    }

    /**
     * Build the prompt that asks a hosted model for one mask answer.
     *
     * @param classes the categories, one entry each
     * @param task {@code semantic} or {@code instance}
     * @return {@code task}, {@code prompt} and the {@code palette} beside it
     * @throws IllegalArgumentException if the task is neither of the two, a category is empty or
     *     repeated, a semantic prompt names more than nine classes, or an instance prompt does not
     *     name exactly one
     */
    public static Map<String, Object> mask_prompt(List<String> classes, String task) {
        boolean instance = instanceTask(task);
        if (classes == null || classes.isEmpty()) {
            throw new IllegalArgumentException(
                    instance
                            ? "an instance prompt names exactly one category"
                            : "a semantic prompt names at least one category");
        }
        List<String> names = new ArrayList<>(classes.size());
        for (String entry : classes) {
            String name = entry == null ? "" : entry.trim();
            if (name.isEmpty()) {
                throw new IllegalArgumentException("a category must not be empty");
            }
            if (instance && name.indexOf(',') >= 0) {
                throw new IllegalArgumentException(
                        "an instance prompt names one category, not a list: " + name);
            }
            names.add(name);
        }
        if (instance) {
            if (names.size() != 1) {
                throw new IllegalArgumentException(
                        "an instance prompt names exactly one category, got " + names.size());
            }
            return instancePrompt(names.get(0));
        }
        if (names.size() > 9) {
            throw new IllegalArgumentException(
                    "a semantic prompt names at most 9 categories, got " + names.size());
        }
        Set<String> folded = new HashSet<>();
        for (String name : names) {
            if (!folded.add(name.toLowerCase(Locale.ROOT))) {
                throw new IllegalArgumentException("the category " + name + " is named twice");
            }
        }
        return semanticPrompt(names);
    }

    /**
     * Read the task, which is one of the two masks this contract names.
     *
     * @param task {@code semantic} or {@code instance}
     * @return whether the task is the instance one
     * @throws IllegalArgumentException for any other task
     */
    private static boolean instanceTask(String task) {
        if ("instance".equals(task)) {
            return true;
        }
        if ("semantic".equals(task)) {
            return false;
        }
        throw new IllegalArgumentException("task must be semantic or instance, not " + task);
    }

    /**
     * Write the semantic prompt and the palette its colours decode against.
     *
     * @param names the categories, in the order the caller asked for them
     * @return the prompt and palette
     */
    private static Map<String, Object> semanticPrompt(List<String> names) {
        boolean canonical = true;
        for (String name : names) {
            canonical &= GWHS_COLOURS.containsKey(name.toLowerCase(Locale.ROOT));
        }
        List<String> clauses = new ArrayList<>(names.size());
        List<Map<String, Object>> palette = new ArrayList<>(names.size());
        for (int index = 0; index < names.size(); index++) {
            String name = names.get(index);
            int[] colour =
                    canonical ? GWHS_COLOURS.get(name.toLowerCase(Locale.ROOT)) : LATTICE[index];
            clauses.add(
                    "every "
                            + name
                            + " pixel with flat solid RGB("
                            + colour[0]
                            + ", "
                            + colour[1]
                            + ", "
                            + colour[2]
                            + ")");
            palette.add(colourEntry(name, colour));
        }
        String prompt =
                "Generate a pixel-aligned semantic segmentation map of the input image. Fill "
                        + join(clauses)
                        + ". Fill all other pixels with flat solid RGB(0, 0, 0). Use exact flat RGB"
                        + " values only, with no shading, no gradients, no anti-aliasing, and no text.";
        return promptAnswer("semantic", prompt, palette);
    }

    /**
     * Write the instance prompt, whose palette is the whole lattice.
     *
     * <p>One category and 31 colours: the model assigns a colour per instance, and the decoder
     * reads each surviving 8-connected component as one object. The palette names them all the
     * same category because an instance answer's categories are not distinct classes.
     *
     * @param target the one category to segment
     * @return the prompt and palette
     */
    private static Map<String, Object> instancePrompt(String target) {
        List<Map<String, Object>> palette = new ArrayList<>(LATTICE.length);
        StringBuilder rgbList = new StringBuilder();
        for (int[] colour : LATTICE) {
            if (rgbList.length() > 0) {
                rgbList.append(", ");
            }
            rgbList.append("RGB(")
                    .append(colour[0])
                    .append(", ")
                    .append(colour[1])
                    .append(", ")
                    .append(colour[2])
                    .append(')');
            palette.add(colourEntry(target, colour));
        }
        String prompt =
                "Generate a pixel-aligned instance segmentation map of every visible "
                        + target
                        + " in the input image. Fill all background pixels with flat solid RGB(0, 0,"
                        + " 0). Assign each distinct "
                        + target
                        + " instance a different flat solid color chosen strictly from this RGB"
                        + " list: "
                        + rgbList
                        + ". Use exact flat RGB values only, with no shading, no gradients, no"
                        + " anti-aliasing, and no text. Adjacent or touching "
                        + target
                        + " instances must use different RGB values from the list and be separated"
                        + " cleanly without color blending; preserve exact object silhouettes and"
                        + " positions.";
        return promptAnswer("instance", prompt, palette);
    }

    /**
     * Join a prompt's clauses the way a reader would say them.
     *
     * @param clauses one clause per category, at least one
     * @return the clauses as one phrase
     */
    private static String join(List<String> clauses) {
        if (clauses.size() == 1) {
            return clauses.get(0);
        }
        if (clauses.size() == 2) {
            return clauses.get(0) + " and " + clauses.get(1);
        }
        return String.join(", ", clauses.subList(0, clauses.size() - 1))
                + ", and "
                + clauses.get(clauses.size() - 1);
    }

    /** One palette entry: the category a colour belongs to, and the colour itself. */
    private static Map<String, Object> colourEntry(String category, int[] colour) {
        Map<String, Object> entry = new LinkedHashMap<>();
        entry.put("category", category);
        entry.put("rgb", List.of(colour[0], colour[1], colour[2]));
        return entry;
    }

    /** The one shape a prompt answer has: its task, its prompt, and the palette to decode. */
    private static Map<String, Object> promptAnswer(
            String task, String prompt, List<Map<String, Object>> palette) {
        Map<String, Object> spec = new LinkedHashMap<>();
        spec.put("task", task);
        spec.put("prompt", prompt);
        spec.put("palette", palette);
        return spec;
    }

    /**
     * Build the lattice: {@code 85 * (i, j, k)} for an even index sum, black excepted.
     *
     * @return the 31 triplets, in lexicographic {@code (i, j, k)} order
     */
    private static int[][] lattice() {
        List<int[]> colours = new ArrayList<>(31);
        for (int i = 0; i < 4; i++) {
            for (int j = 0; j < 4; j++) {
                for (int k = 0; k < 4; k++) {
                    if ((i + j + k) % 2 != 0 || (i == 0 && j == 0 && k == 0)) {
                        continue;
                    }
                    colours.add(new int[] {85 * i, 85 * j, 85 * k});
                }
            }
        }
        return colours.toArray(new int[0][]);
    }

    /**
     * The GWHS annotation's five semantic colours, by lowercased class name.
     *
     * @return the name-to-triplet map, in the annotation's own class order
     */
    private static Map<String, int[]> canonicalColours() {
        Map<String, int[]> colours = new LinkedHashMap<>();
        colours.put("green wheat spikelet", new int[] {0, 170, 0});
        colours.put("bleached wheat spikelet", new int[] {0, 255, 255});
        colours.put("black spotted wheat spikelet", new int[] {85, 0, 85});
        colours.put("brown wheat spikelet", new int[] {0, 170, 170});
        colours.put("blackened wheat spikelet", new int[] {0, 0, 170});
        return colours;
    }

    /**
     * Decode a picture answer into one object per class, or per component of an instance answer.
     *
     * @param answer the model's answer, with its {@code image} and, where it edited one, its
     *     {@code frame}
     * @param spec the {@link #mask_prompt} that asked for it
     * @return one {@code category}, {@code bbox}, {@code score}, {@code area} and decoded {@code
     *     mask} per class a semantic answer kept, in palette order, or per surviving 8-connected
     *     component of an instance answer, in palette then row-major order
     * @throws IllegalArgumentException if the answer carries no picture this JDK reads, or the
     *     spec names no palette
     */
    public static List<Map<String, Object>> decode_mask(
            Map<String, Object> answer, Map<String, Object> spec) {
        return decode_mask(answer, spec, 56.0, 5, 0);
    }

    /**
     * Decode a picture answer into one object per class or instance.
     *
     * @param answer the model's answer
     * @param spec the {@link #mask_prompt} that asked for it
     * @param threshold the largest Euclidean RGB distance at which a pixel still belongs to the
     *     palette colour nearest to it
     * @param min_pixels the smallest pixel count a component may have; a smaller one is a speck
     *     rather than an object
     * @param median the side of the square median filter, or {@code 0} for none
     * @return one entry per class or component found
     */
    public static List<Map<String, Object>> decode_mask(
            Map<String, Object> answer,
            Map<String, Object> spec,
            double threshold,
            int min_pixels,
            int median) {
        return decode_mask(answer, spec, threshold, min_pixels, median, null);
    }

    /**
     * Decode a picture answer into one object per class or instance, at a size of the caller's
     * choosing.
     *
     * <p>The picture is the model's own, on a canvas of a ratio it could draw; {@code frame} says
     * where the caller's picture sits on it, and that frame's pixel size is the size the masks come
     * back at unless {@code size} says otherwise. Labels are resampled nearest, because an averaged
     * class is a class that was never there.
     *
     * @param answer the model's answer
     * @param spec the {@link #mask_prompt} that asked for it
     * @param threshold the largest Euclidean RGB distance at which a pixel still belongs to the
     *     palette colour nearest to it
     * @param min_pixels the smallest pixel count a component may have
     * @param median the side of the square median filter, or {@code 0} for none
     * @param size {@code {width, height}} to answer at, or {@code null} for the frame's own
     * @return one entry per class or component found
     * @throws IllegalArgumentException if a parameter, the task, the palette or the picture is not
     *     one this decoder can use
     */
    public static List<Map<String, Object>> decode_mask(
            Map<String, Object> answer,
            Map<String, Object> spec,
            double threshold,
            int min_pixels,
            int median,
            int[] size) {
        if (!(threshold >= 0)) {
            throw new IllegalArgumentException("threshold must be at or above 0, got " + threshold);
        }
        if (min_pixels < 1) {
            throw new IllegalArgumentException("min_pixels must be at least 1, got " + min_pixels);
        }
        if (median != 0 && (median < 3 || median % 2 == 0)) {
            throw new IllegalArgumentException(
                    "median must be 0 or an odd side of at least 3, got " + median);
        }
        if (size != null && (size.length != 2 || size[0] <= 0 || size[1] <= 0)) {
            throw new IllegalArgumentException(
                    "size must be two positive sides, got "
                            + (size.length == 2 ? size[0] + "x" + size[1] : size.length + " entries"));
        }
        Object task = spec == null ? null : spec.get("task");
        if (!"semantic".equals(task) && !"instance".equals(task)) {
            throw new IllegalArgumentException(
                    "spec.task must be semantic or instance, not " + task);
        }

        List<Map<String, Object>> palette = paletteOf(spec);
        int[][] colours = coloursOf(palette);
        BufferedImage picture = pictureImage(answer);
        int width = picture.getWidth();
        int height = picture.getHeight();
        Rgb pixels = Rgb.of(picture);
        if (median >= 3) {
            pixels = pixels.median(median);
        }
        int[] labels = new int[width * height];
        double[] confidence = new double[width * height];
        match(pixels, colours, threshold, labels, confidence);

        int[] target = size != null ? size : frameSize(answer);
        int outWidth = target != null ? target[0] : width;
        int outHeight = target != null ? target[1] : height;

        if ("instance".equals(task)) {
            // Components are found at the model's own resolution: resizing first would let a
            // nearest resample join two components that were separate pixels apart.
            List<Object> categories = new ArrayList<>();
            int[] plane = instances(labels, width, height, min_pixels, palette, categories);
            return emit(
                    resizeLabels(plane, width, height, outWidth, outHeight),
                    resizeValues(confidence, width, height, outWidth, outHeight),
                    outWidth,
                    outHeight,
                    categories);
        }
        return emit(
                resizeLabels(labels, width, height, outWidth, outHeight),
                resizeValues(confidence, width, height, outWidth, outHeight),
                outWidth,
                outHeight,
                categoriesOf(palette));
    }

    /**
     * Read the answer's picture at the resolution the model produced.
     *
     * @param answer the model's answer
     * @return the decoded picture, cut back to the frame it edits where one was recorded
     * @throws IllegalArgumentException if the answer carries no image, or bytes this JDK cannot
     *     read
     */
    @SuppressWarnings("unchecked")
    private static BufferedImage pictureImage(Map<String, Object> answer) {
        Object image = answer == null ? null : answer.get("image");
        if (!(image instanceof Map<?, ?>)) {
            throw new IllegalArgumentException("the answer carries no image to decode");
        }
        Map<String, Object> field = (Map<String, Object>) image;
        byte[] bytes;
        if (field.get("picture") instanceof byte[] picture) {
            bytes = picture;
        } else {
            bytes = decode_image(field);
            if (answer.get("frame") instanceof Map<?, ?> frame) {
                bytes = crop_to_frame(bytes, (Map<String, Object>) frame);
            }
        }
        try {
            BufferedImage decoded = ImageIO.read(new ByteArrayInputStream(bytes));
            if (decoded == null) {
                throw new IllegalArgumentException(
                        "the answer's picture is not a format this JDK reads");
            }
            return decoded;
        } catch (IOException failure) {
            throw new UncheckedIOException("cannot read the answer's picture", failure);
        }
    }

    /**
     * The pixel size an answer's frame names, which is the size of the picture it edited.
     *
     * @param answer the model's answer
     * @return {@code {width, height}}, or {@code null} where there is no frame or its size is not
     *     positive
     */
    private static int[] frameSize(Map<String, Object> answer) {
        if (answer == null || !(answer.get("frame") instanceof Map<?, ?> frame)) {
            return null;
        }
        if (!(frame.get("width") instanceof Number width)
                || !(frame.get("height") instanceof Number height)) {
            return null;
        }
        int frameWidth = width.intValue();
        int frameHeight = height.intValue();
        return frameWidth > 0 && frameHeight > 0 ? new int[] {frameWidth, frameHeight} : null;
    }

    /**
     * Read the palette a prompt published.
     *
     * @param spec the {@code mask_prompt} answer
     * @return its entries, each with a {@code category} and an {@code rgb} triplet
     * @throws IllegalArgumentException where there is no palette or an entry is not one
     */
    private static List<Map<String, Object>> paletteOf(Map<String, Object> spec) {
        Object palette = spec == null ? null : spec.get("palette");
        if (!(palette instanceof List<?> entries) || entries.isEmpty()) {
            throw new IllegalArgumentException("spec.palette must name at least one colour");
        }
        List<Map<String, Object>> found = new ArrayList<>(entries.size());
        for (Object entry : entries) {
            if (!(entry instanceof Map<?, ?>)) {
                throw new IllegalArgumentException("a palette entry must be an object");
            }
            Map<String, Object> colour = object(entry);
            if (!(colour.get("rgb") instanceof List<?> rgb) || rgb.size() != 3) {
                throw new IllegalArgumentException("a palette entry needs an rgb triplet");
            }
            found.add(colour);
        }
        return found;
    }

    /**
     * Read a palette's triplets as integers, so a pixel can be compared by value.
     *
     * @param palette the {@code mask_prompt} palette
     * @return one {@code {red, green, blue}} per entry, in palette order
     */
    private static int[][] coloursOf(List<Map<String, Object>> palette) {
        int[][] colours = new int[palette.size()][];
        for (int index = 0; index < palette.size(); index++) {
            List<Object> rgb = items(palette.get(index).get("rgb"));
            colours[index] =
                    new int[] {
                        ((Number) rgb.get(0)).intValue(),
                        ((Number) rgb.get(1)).intValue(),
                        ((Number) rgb.get(2)).intValue()
                    };
        }
        return colours;
    }

    /**
     * Give every pixel the palette colour nearest to it.
     *
     * <p>Black is a candidate like any other, so a pixel nearest to black is background, and a
     * pixel nearest to a colour but further than {@code threshold} is background too. Confidence
     * is how close it landed: a pixel exactly on the palette is 1, and one at the edge of the
     * threshold is 0.
     *
     * @param picture the picture's channels
     * @param colours the palette's triplets
     * @param threshold the largest distance at which a colour is still that class
     * @param labels filled with {@code 0} for background and {@code k} for palette entry {@code
     *     k - 1}
     * @param confidence filled with each pixel's confidence
     */
    private static void match(
            Rgb picture, int[][] colours, double threshold, int[] labels, double[] confidence) {
        for (int pixel = 0; pixel < labels.length; pixel++) {
            int red = picture.red[pixel] & 0xff;
            int green = picture.green[pixel] & 0xff;
            int blue = picture.blue[pixel] & 0xff;
            int nearest = 0;
            double best = square(red, green, blue, 0, 0, 0);
            for (int index = 0; index < colours.length; index++) {
                int[] colour = colours[index];
                double distance = square(red, green, blue, colour[0], colour[1], colour[2]);
                if (distance < best) {
                    best = distance;
                    nearest = index + 1;
                }
            }
            if (nearest == 0) {
                continue;
            }
            double distance = Math.sqrt(best);
            if (distance > threshold) {
                continue;
            }
            labels[pixel] = nearest;
            confidence[pixel] =
                    threshold == 0
                            ? 1.0
                            : Math.min(1.0, Math.max(0.0, 1.0 - distance / threshold));
        }
    }

    /** The squared Euclidean distance between two RGB colours. */
    private static double square(
            int red, int green, int blue, int otherRed, int otherGreen, int otherBlue) {
        double dr = red - otherRed;
        double dg = green - otherGreen;
        double db = blue - otherBlue;
        return dr * dr + dg * dg + db * db;
    }

    /**
     * Give each surviving 8-connected component its own instance id.
     *
     * <p>A model draws specks where two colour regions meet, and a component below {@code
     * minPixels} is one of those rather than an object. Every surviving component is its own
     * instance, in palette then row-major order, so two regions of one colour that do not touch
     * stay two objects: a colour says which class a pixel is, not that every pixel of it is one
     * body.
     *
     * @param labels one label per pixel, {@code 0} for background
     * @param width the label grid's width
     * @param height its height
     * @param minPixels the smallest pixel count an instance may have
     * @param palette the {@code mask_prompt} palette
     * @param categories filled with the category of each instance id, in id order
     * @return one instance id per pixel, {@code 0} for background
     */
    private static int[] instances(
            int[] labels,
            int width,
            int height,
            int minPixels,
            List<Map<String, Object>> palette,
            List<Object> categories) {
        int[] plane = new int[labels.length];
        boolean[] visited = new boolean[labels.length];
        int[] component = new int[labels.length];
        for (int colour = 1; colour <= palette.size(); colour++) {
            for (int start = 0; start < labels.length; start++) {
                if (labels[start] != colour || visited[start]) {
                    continue;
                }
                int head = 0;
                int tail = 0;
                component[tail++] = start;
                visited[start] = true;
                while (head < tail) {
                    int pixel = component[head++];
                    int x = pixel % width;
                    int y = pixel / width;
                    for (int row = -1; row <= 1; row++) {
                        int nextY = y + row;
                        if (nextY < 0 || nextY >= height) {
                            continue;
                        }
                        for (int column = -1; column <= 1; column++) {
                            int nextX = x + column;
                            if (nextX < 0 || nextX >= width) {
                                continue;
                            }
                            int neighbour = nextY * width + nextX;
                            if (visited[neighbour] || labels[neighbour] != colour) {
                                continue;
                            }
                            visited[neighbour] = true;
                            component[tail++] = neighbour;
                        }
                    }
                }
                if (tail < minPixels) {
                    continue;
                }
                categories.add(categoryOf(palette.get(colour - 1)));
                for (int index = 0; index < tail; index++) {
                    plane[component[index]] = categories.size();
                }
            }
        }
        return plane;
    }

    /**
     * Read a palette's categories, in palette order.
     *
     * @param palette the {@code mask_prompt} palette
     * @return one category per entry
     */
    private static List<Object> categoriesOf(List<Map<String, Object>> palette) {
        List<Object> categories = new ArrayList<>(palette.size());
        for (Map<String, Object> entry : palette) {
            categories.add(categoryOf(entry));
        }
        return categories;
    }

    /**
     * Read one palette entry's category, defaulting to an empty one.
     *
     * @param entry a verified palette entry
     * @return the category as a string
     */
    private static String categoryOf(Map<String, Object> entry) {
        Object category = entry.get("category");
        return category == null ? "" : String.valueOf(category);
    }

    /**
     * Read one answer's label plane back as this contract's mask entries.
     *
     * @param plane one id per pixel, {@code 0} for background and {@code 1..n} for an object
     * @param confidence the confidence of each pixel's label
     * @param width the plane's width
     * @param height its height
     * @param categories the category of every id, in id order
     * @return one entry per id present, in id order
     */
    private static List<Map<String, Object>> emit(
            int[] plane,
            double[] confidence,
            int width,
            int height,
            List<Object> categories) {
        List<Map<String, Object>> found = new ArrayList<>();
        for (int id = 1; id <= categories.size(); id++) {
            boolean[] data = new boolean[plane.length];
            int left = width;
            int top = height;
            int right = -1;
            int bottom = -1;
            double total = 0;
            int area = 0;
            for (int pixel = 0; pixel < plane.length; pixel++) {
                if (plane[pixel] != id) {
                    continue;
                }
                data[pixel] = true;
                int x = pixel % width;
                int y = pixel / width;
                left = Math.min(left, x);
                top = Math.min(top, y);
                right = Math.max(right, x);
                bottom = Math.max(bottom, y);
                total += confidence[pixel];
                area++;
            }
            if (area == 0) {
                continue;
            }
            Map<String, Object> entry = new LinkedHashMap<>();
            entry.put("category", categories.get(id - 1));
            entry.put(
                    "bbox",
                    List.of(
                            (double) left,
                            (double) top,
                            (double) (right - left + 1),
                            (double) (bottom - top + 1)));
            entry.put("score", total / area);
            entry.put("area", area);
            entry.put("mask", new Mask(width, height, data));
            found.add(entry);
        }
        return found;
    }

    /**
     * Resample a label or instance grid to another size, nearest neighbour.
     *
     * <p>Nearest is the only honest resampling of a label: an averaged class is a class that was
     * never there.
     *
     * @param labels one label per pixel
     * @param width the grid's width
     * @param height its height
     * @param targetWidth the width to answer at
     * @param targetHeight the height to answer at
     * @return the resampled grid, or the same array where the size already matches
     */
    private static int[] resizeLabels(
            int[] labels, int width, int height, int targetWidth, int targetHeight) {
        if (width == targetWidth && height == targetHeight) {
            return labels;
        }
        int[] columns = nearest(width, targetWidth);
        int[] rows = nearest(height, targetHeight);
        int[] resized = new int[targetWidth * targetHeight];
        for (int y = 0; y < targetHeight; y++) {
            int source = rows[y] * width;
            int target = y * targetWidth;
            for (int x = 0; x < targetWidth; x++) {
                resized[target + x] = labels[source + columns[x]];
            }
        }
        return resized;
    }

    /**
     * Resample a per-pixel value grid to another size, nearest neighbour.
     *
     * @param values one value per pixel
     * @param width the grid's width
     * @param height its height
     * @param targetWidth the width to answer at
     * @param targetHeight the height to answer at
     * @return the resampled grid, or the same array where the size already matches
     */
    private static double[] resizeValues(
            double[] values, int width, int height, int targetWidth, int targetHeight) {
        if (width == targetWidth && height == targetHeight) {
            return values;
        }
        int[] columns = nearest(width, targetWidth);
        int[] rows = nearest(height, targetHeight);
        double[] resized = new double[targetWidth * targetHeight];
        for (int y = 0; y < targetHeight; y++) {
            int source = rows[y] * width;
            int target = y * targetWidth;
            for (int x = 0; x < targetWidth; x++) {
                resized[target + x] = values[source + columns[x]];
            }
        }
        return resized;
    }

    /**
     * The source index of every target position, nearest neighbour, clamped at the last pixel.
     *
     * @param source the source length
     * @param target the target length
     * @return one source index per target position
     */
    private static int[] nearest(int source, int target) {
        int[] mapping = new int[target];
        for (int index = 0; index < target; index++) {
            mapping[index] = Math.min(source - 1, (int) ((long) index * source / target));
        }
        return mapping;
    }

    /** One picture's three channels, one byte per pixel, row-major. */
    private static final class Rgb {
        private final int width;
        private final int height;
        private final byte[] red;
        private final byte[] green;
        private final byte[] blue;

        private Rgb(int width, int height, byte[] red, byte[] green, byte[] blue) {
            this.width = width;
            this.height = height;
            this.red = red;
            this.green = green;
            this.blue = blue;
        }

        /**
         * Split a decoded picture into its three channels.
         *
         * @param image the picture
         * @return its channels, at the picture's own size
         */
        private static Rgb of(BufferedImage image) {
            int width = image.getWidth();
            int height = image.getHeight();
            int[] argb = image.getRGB(0, 0, width, height, null, 0, width);
            byte[] red = new byte[argb.length];
            byte[] green = new byte[argb.length];
            byte[] blue = new byte[argb.length];
            for (int pixel = 0; pixel < argb.length; pixel++) {
                red[pixel] = (byte) (argb[pixel] >> 16);
                green[pixel] = (byte) (argb[pixel] >> 8);
                blue[pixel] = (byte) argb[pixel];
            }
            return new Rgb(width, height, red, green, blue);
        }

        /**
         * Median-filter each channel over a square window, clamping at the edges.
         *
         * <p>Clamping repeats the edge pixel, so the window is always the full square; a side of
         * 3 removes the isolated single pixels a model draws where one colour meets another
         * without moving the boundary between two large regions.
         *
         * @param side the square's side, odd and at least 3
         * @return the filtered channels
         */
        private Rgb median(int side) {
            int radius = side / 2;
            int cells = side * side;
            int middle = cells / 2;
            int[] reds = new int[cells];
            int[] greens = new int[cells];
            int[] blues = new int[cells];
            byte[] filteredRed = new byte[width * height];
            byte[] filteredGreen = new byte[width * height];
            byte[] filteredBlue = new byte[width * height];
            for (int y = 0; y < height; y++) {
                for (int x = 0; x < width; x++) {
                    int at = 0;
                    for (int row = -radius; row <= radius; row++) {
                        int sourceY = Math.min(height - 1, Math.max(0, y + row));
                        for (int column = -radius; column <= radius; column++) {
                            int sourceX = Math.min(width - 1, Math.max(0, x + column));
                            int pixel = sourceY * width + sourceX;
                            reds[at] = red[pixel] & 0xff;
                            greens[at] = green[pixel] & 0xff;
                            blues[at] = blue[pixel] & 0xff;
                            at++;
                        }
                    }
                    Arrays.sort(reds);
                    Arrays.sort(greens);
                    Arrays.sort(blues);
                    int pixel = y * width + x;
                    filteredRed[pixel] = (byte) reds[middle];
                    filteredGreen[pixel] = (byte) greens[middle];
                    filteredBlue[pixel] = (byte) blues[middle];
                }
            }
            return new Rgb(width, height, filteredRed, filteredGreen, filteredBlue);
        }
    }

    /**
     * Attach a counting answer's field as rows of cells, in place.
     *
     * <p>The wire carries {@code size} and a flat row-major {@code values}; {@code grid} is that
     * reshaped, the same move as attaching a decoded {@code mask}, and the raw cells stay so they
     * can still be added up.
     */
    @SuppressWarnings("unchecked")
    private static void decodeDensity(Map<String, Object> body) {
        if (!(body.get("density") instanceof Map<?, ?>)) {
            return;
        }
        Map<String, Object> density = (Map<String, Object>) body.get("density");
        if (!(density.get("size") instanceof List<?> size)
                || !(density.get("values") instanceof List<?> values)
                || size.size() != 2) {
            return;
        }
        int rows = ((Number) size.get(0)).intValue();
        int columns = ((Number) size.get(1)).intValue();
        if (rows * columns != values.size()) {
            throw new IllegalArgumentException(
                    "density says " + rows + "x" + columns + " but carries " + values.size() + " values");
        }
        double[][] grid = new double[rows][columns];
        for (int index = 0; index < values.size(); index++) {
            grid[index / columns][index % columns] = ((Number) values.get(index)).doubleValue();
        }
        density.put("grid", grid);
    }

    /** Attach a backbone's decoded {@code features.grid}, in place. */
    @SuppressWarnings("unchecked")
    private static void decodeFeatures(Map<String, Object> body) {
        if (body.get("features") instanceof Map<?, ?>) {
            Map<String, Object> features = (Map<String, Object>) body.get("features");
            features.put("grid", decode_features(features));
        }
    }

    /**
     * Decode a backbone's {@code features} object into a three-dimensional array.
     *
     * <p>The wire is base64 of little-endian float16, row-major and channels-last: {@code
     * grid[row][column][dimension]} is the vector at that patch. The array is float although the
     * wire is half, because half is what the model ran in, not what a caller's arithmetic wants;
     * the raw {@code data} stays beside the grid.
     *
     * @param field the {@code features} object, verbatim
     * @return the decoded grid
     * @throws IllegalArgumentException if the dtype, the header or the payload is not the one the
     *     contract describes
     */
    @SuppressWarnings("unchecked")
    public static Features decode_features(Map<String, Object> field) {
        if (!"float16".equals(field.get("dtype"))) {
            throw new IllegalArgumentException("unsupported features dtype " + field.get("dtype"));
        }
        if (!(field.get("size") instanceof List<?> size) || size.size() != 2) {
            throw new IllegalArgumentException("features.size must be [rows, columns]");
        }
        int rows = ((Number) size.get(0)).intValue();
        int columns = ((Number) size.get(1)).intValue();
        int dim = ((Number) field.get("dim")).intValue();
        if (rows <= 0 || columns <= 0 || dim <= 0) {
            throw new IllegalArgumentException(
                    "features carries no grid: " + rows + "x" + columns + "x" + dim);
        }
        byte[] bytes = Base64.getDecoder().decode((String) field.get("data"));
        int expected = rows * columns * dim * 2;
        if (bytes.length != expected) {
            throw new IllegalArgumentException(
                    "features carries "
                            + bytes.length
                            + " bytes for a "
                            + rows
                            + "x"
                            + columns
                            + "x"
                            + dim
                            + " grid, expected "
                            + expected);
        }
        float[][][] grid = new float[rows][columns][dim];
        int at = 0;
        for (int row = 0; row < rows; row++) {
            for (int column = 0; column < columns; column++) {
                for (int dimension = 0; dimension < dim; dimension++) {
                    int bits = (bytes[at] & 0xff) | ((bytes[at + 1] & 0xff) << 8);
                    grid[row][column][dimension] = HALF[bits];
                    at += 2;
                }
            }
        }
        return new Features(rows, columns, dim, grid);
    }

    /**
     * Decode a model's {@code image} object into the bytes of the file it published.
     *
     * <p>Bytes rather than a rendered image: a caller opens them with {@code ImageIO}, writes them
     * to disk, or hands them to a viewer, and none of that belongs in a decoder. Nothing is
     * re-encoded, so what is saved is what the model produced.
     *
     * @param field the {@code image} object, verbatim
     * @return the encoded file, exactly as the answer carried it
     */
    public static byte[] decode_image(Map<String, Object> field) {
        Object mediaType = field.get("media_type");
        if (!(mediaType instanceof String type) || !type.startsWith("image/")) {
            throw new IllegalArgumentException("image.media_type must be an image type, not " + mediaType);
        }
        Object data = field.get("data");
        if (!(data instanceof String encoded)) {
            throw new IllegalArgumentException("image carries no data");
        }
        return Base64.getDecoder().decode(encoded);
    }

    /**
     * Cut one answer picture back to the frame of the picture it edits.
     *
     * <p>The service pads the picture it sends when the model has no ratio that matches, and
     * records where the caller's picture sits as {@code frame.content}. This applies that record: a
     * crop at the answer's own resolution, re-encoded as PNG. A box covering the whole frame, or a
     * payload {@code ImageIO} cannot read, returns the bytes untouched.
     *
     * @param encoded the picture the model returned
     * @param frame the answer's {@code frame} record
     * @return the cropped picture
     */
    @SuppressWarnings("unchecked")
    static byte[] crop_to_frame(byte[] encoded, Map<String, Object> frame) {
        Object content = frame.get("content");
        if (!(content instanceof List<?> box) || box.size() != 4) return encoded;
        double left = ((Number) box.get(0)).doubleValue();
        double top = ((Number) box.get(1)).doubleValue();
        double right = ((Number) box.get(2)).doubleValue();
        double bottom = ((Number) box.get(3)).doubleValue();
        if (left <= 0 && top <= 0 && right >= 1 && bottom >= 1) return encoded;
        try {
            BufferedImage image = ImageIO.read(new ByteArrayInputStream(encoded));
            if (image == null) return encoded;
            int x = (int) Math.max(0, Math.floor(left * image.getWidth()));
            int y = (int) Math.max(0, Math.floor(top * image.getHeight()));
            int width =
                    (int)
                            Math.max(
                                    1,
                                    Math.min(image.getWidth(), Math.ceil(right * image.getWidth()))
                                            - x);
            int height =
                    (int)
                            Math.max(
                                    1,
                                    Math.min(image.getHeight(), Math.ceil(bottom * image.getHeight()))
                                            - y);
            BufferedImage cut = image.getSubimage(x, y, width, height);
            ByteArrayOutputStream output = new ByteArrayOutputStream();
            ImageIO.write(cut, "png", output);
            return output.toByteArray();
        } catch (IOException failure) {
            return encoded;
        }
    }

    /** Attach a model's decoded {@code image.picture}, in place, cut back to the frame it edits. */
    @SuppressWarnings("unchecked")
    private static void decodeImage(Map<String, Object> body) {
        if (body.get("image") instanceof Map<?, ?>) {
            Map<String, Object> image = (Map<String, Object>) body.get("image");
            byte[] bytes = decode_image(image);
            if (body.get("frame") instanceof Map<?, ?> frame) {
                bytes = crop_to_frame(bytes, (Map<String, Object>) frame);
            }
            image.put("picture", bytes);
        }
    }

    /**
     * The float value of every half-precision bit pattern, built once.
     *
     * <p>Java's {@code Float.float16ToFloat} arrived in a recent release and this file runs on the
     * JDK a participant already has, so the conversion is here: a 65 536-entry table costs 256 KB
     * and one {@code pow} per entry at class load, and no per-value arithmetic.
     */
    private static final float[] HALF = new float[65536];

    static {
        for (int bits = 0; bits < 65536; bits++) {
            int sign = (bits & 0x8000) != 0 ? -1 : 1;
            int exponent = (bits >> 10) & 0x1f;
            int fraction = bits & 0x3ff;
            if (exponent == 0) {
                HALF[bits] = sign * (fraction / 1024.0f) * (1.0f / 16384.0f);
            } else if (exponent == 31) {
                HALF[bits] = fraction == 0 ? sign * Float.POSITIVE_INFINITY : Float.NaN;
            } else {
                HALF[bits] = (float) (sign * (1 + fraction / 1024.0) * Math.pow(2, exponent - 15));
            }
        }
    }

    /** Attach each object's decoded {@code mask}, in place. */
    @SuppressWarnings("unchecked")
    private static void decodeObjects(Map<String, Object> body) {
        Object objects = body.get("objects");
        if (!(objects instanceof List<?> list)) {
            return;
        }
        for (Object item : list) {
            if (item instanceof Map<?, ?>) {
                Map<String, Object> object = (Map<String, Object>) item;
                if (object.get("rle") instanceof Map<?, ?> rle) {
                    List<Object> size = items(rle.get("size"));
                    int height = ((Number) size.get(0)).intValue();
                    int width = ((Number) size.get(1)).intValue();
                    object.put("mask", rle_decode((String) rle.get("counts"), height, width));
                }
            }
        }
    }

    /** Quote one path segment, so an id can never add a path of its own. */
    private static String segment(String value) {
        return URLEncoder.encode(value, StandardCharsets.UTF_8).replace("+", "%20");
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> object(Object value) {
        return (Map<String, Object>) value;
    }

    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> array(Object value) {
        return (List<Map<String, Object>>) value;
    }

    @SuppressWarnings("unchecked")
    private static List<Object> items(Object value) {
        return (List<Object>) value;
    }

    /** A JSON reader and writer: enough for this contract, and the reason this file has no imports. */
    static final class Json {
        private final String text;
        private int at;

        private Json(String text) {
            this.text = text;
        }

        /**
         * Read one JSON document.
         *
         * @param text the document
         * @return maps, lists, strings, doubles, booleans — or {@code null}
         */
        static Object parse(String text) {
            Json reader = new Json(text);
            Object value = reader.value();
            reader.space();
            if (reader.at != text.length()) {
                throw new IllegalArgumentException("trailing content at " + reader.at);
            }
            return value;
        }

        /**
         * Write a JSON document.
         *
         * @param value maps, lists, strings, numbers, booleans — or {@code null}
         * @return the document
         */
        static String write(Object value) {
            StringBuilder out = new StringBuilder();
            write(value, out);
            return out.toString();
        }

        private static void write(Object value, StringBuilder out) {
            if (value == null) {
                out.append("null");
            } else if (value instanceof String text) {
                out.append('"').append(escape(text)).append('"');
            } else if (value instanceof Boolean || value instanceof Integer || value instanceof Long) {
                out.append(value);
            } else if (value instanceof Number number) {
                double found = number.doubleValue();
                out.append(found == Math.rint(found) ? Long.toString((long) found) : found);
            } else if (value instanceof Map<?, ?> map) {
                out.append('{');
                boolean first = true;
                for (Map.Entry<?, ?> entry : map.entrySet()) {
                    if (!first) {
                        out.append(',');
                    }
                    first = false;
                    out.append('"').append(escape(String.valueOf(entry.getKey()))).append("\":");
                    write(entry.getValue(), out);
                }
                out.append('}');
            } else if (value instanceof Iterable<?> items) {
                out.append('[');
                boolean first = true;
                for (Object item : items) {
                    if (!first) {
                        out.append(',');
                    }
                    first = false;
                    write(item, out);
                }
                out.append(']');
            } else {
                out.append('"').append(escape(String.valueOf(value))).append('"');
            }
        }

        private static String escape(String text) {
            StringBuilder out = new StringBuilder(text.length());
            for (int i = 0; i < text.length(); i++) {
                char character = text.charAt(i);
                switch (character) {
                    case '"' -> out.append("\\\"");
                    case '\\' -> out.append("\\\\");
                    case '\n' -> out.append("\\n");
                    case '\r' -> out.append("\\r");
                    case '\t' -> out.append("\\t");
                    default -> {
                        if (character < 0x20) {
                            out.append(String.format(Locale.ROOT, "\\u%04x", (int) character));
                        } else {
                            out.append(character);
                        }
                    }
                }
            }
            return out.toString();
        }

        private Object value() {
            space();
            if (at >= text.length()) {
                throw new IllegalArgumentException("unexpected end of document");
            }
            char character = text.charAt(at);
            return switch (character) {
                case '{' -> object();
                case '[' -> list();
                case '"' -> string();
                case 't' -> literal("true", Boolean.TRUE);
                case 'f' -> literal("false", Boolean.FALSE);
                case 'n' -> literal("null", null);
                default -> number();
            };
        }

        private Map<String, Object> object() {
            Map<String, Object> found = new LinkedHashMap<>();
            at++;                                  // {
            space();
            if (at < text.length() && text.charAt(at) == '}') {
                at++;
                return found;
            }
            for (;;) {
                space();
                String name = string();
                space();
                expect(':');
                found.put(name, value());
                space();
                char separator = text.charAt(at++);
                if (separator == '}') {
                    return found;
                }
                if (separator != ',') {
                    throw new IllegalArgumentException("expected , or } at " + (at - 1));
                }
            }
        }

        private List<Object> list() {
            List<Object> found = new ArrayList<>();
            at++;                                  // [
            space();
            if (at < text.length() && text.charAt(at) == ']') {
                at++;
                return found;
            }
            for (;;) {
                found.add(value());
                space();
                char separator = text.charAt(at++);
                if (separator == ']') {
                    return found;
                }
                if (separator != ',') {
                    throw new IllegalArgumentException("expected , or ] at " + (at - 1));
                }
            }
        }

        private String string() {
            expect('"');
            StringBuilder out = new StringBuilder();
            while (at < text.length()) {
                char character = text.charAt(at++);
                if (character == '"') {
                    return out.toString();
                }
                if (character != '\\') {
                    out.append(character);
                    continue;
                }
                char escape = text.charAt(at++);
                switch (escape) {
                    case '"', '\\', '/' -> out.append(escape);
                    case 'b' -> out.append('\b');
                    case 'f' -> out.append('\f');
                    case 'n' -> out.append('\n');
                    case 'r' -> out.append('\r');
                    case 't' -> out.append('\t');
                    case 'u' -> {
                        out.append((char) Integer.parseInt(text.substring(at, at + 4), 16));
                        at += 4;
                    }
                    default -> throw new IllegalArgumentException("bad escape at " + (at - 1));
                }
            }
            throw new IllegalArgumentException("unterminated string");
        }

        private Object number() {
            int start = at;
            boolean fractional = false;
            while (at < text.length() && "+-.eE0123456789".indexOf(text.charAt(at)) >= 0) {
                char character = text.charAt(at);
                fractional |= character == '.' || character == 'e' || character == 'E';
                at++;
            }
            String digits = text.substring(start, at);
            // A whole number stays whole: `rows` reading back as 10 rather than 10.0 is the difference
            // between an id and a float, and this contract's integers are mostly ids.
            return fractional ? Double.valueOf(digits) : Long.valueOf(digits);
        }

        private Object literal(String expected, Object value) {
            if (!text.startsWith(expected, at)) {
                throw new IllegalArgumentException("unexpected token at " + at);
            }
            at += expected.length();
            return value;
        }

        private void expect(char character) {
            if (at >= text.length() || text.charAt(at) != character) {
                throw new IllegalArgumentException("expected " + character + " at " + at);
            }
            at++;
        }

        private void space() {
            while (at < text.length() && Character.isWhitespace(text.charAt(at))) {
                at++;
            }
        }
    }
}
