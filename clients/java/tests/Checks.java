// The Java client's own checks: no dependency, and a real HTTP server rather than a stub.
//
// `com.sun.net.httpserver` is in the JDK, so this runs with
//
//   javac -d /tmp/checks ../GlobalWheat.java Checks.java && java -ea -cp /tmp/checks Checks
//
// which is the same shape a participant needs: one file, one javac, no build system. What it checks
// is the request the client builds and the way it reads an answer; the one check that needs the
// real API is the Python live test, which is the same claim written once.

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import java.awt.image.BufferedImage;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import javax.imageio.ImageIO;

public final class Checks {

    private static final List<String> seen = new ArrayList<>();
    private static byte[] lastUpload;
    private static int failures;

    /** The 31 foreground colours of the published lattice, in colour-id order. */
    private static final int[][] LATTICE = {
        {0, 0, 170}, {0, 85, 85}, {0, 85, 255}, {0, 170, 0}, {0, 170, 170},
        {0, 255, 85}, {0, 255, 255}, {85, 0, 85}, {85, 0, 255}, {85, 85, 0},
        {85, 85, 170}, {85, 170, 85}, {85, 170, 255}, {85, 255, 0}, {85, 255, 170},
        {170, 0, 0}, {170, 0, 170}, {170, 85, 85}, {170, 85, 255}, {170, 170, 0},
        {170, 170, 170}, {170, 255, 85}, {170, 255, 255}, {255, 0, 85}, {255, 0, 255},
        {255, 85, 0}, {255, 85, 170}, {255, 170, 85}, {255, 170, 255}, {255, 255, 0},
        {255, 255, 170}
    };

    /** The GWHS annotation's five semantic classes, and each colour as the prompt writes it. */
    private static final String[][] GWHS_COLOURS = {
        {"green wheat spikelet", "0, 170, 0"},
        {"bleached wheat spikelet", "0, 255, 255"},
        {"black spotted wheat spikelet", "85, 0, 85"},
        {"brown wheat spikelet", "0, 170, 170"},
        {"blackened wheat spikelet", "0, 0, 170"}
    };

    public static void main(String[] args) throws Exception {
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/", Checks::handle);
        server.start();
        String base = "http://127.0.0.1:" + server.getAddress().getPort();
        GlobalWheat.Client client = new GlobalWheat.Client("t0ken", base, 30);

        try {
            String first = (String) client.datasets().get(0).get("id");
            check("datasets", first.equals("gwhd"));

            List<Integer> rows = new ArrayList<>();
            for (Map<String, Object> row : client.iter_images("gwhd", 2, Map.of("split", "train"))) {
                rows.add(((Number) row.get("row")).intValue());
            }
            check("iter_images follows the cursor", rows.equals(List.of(1, 2, 3)));
            check("iter_images keeps the filter", seen.get(1).contains("split=train"));

            Map<String, Object> byImageId =
                    client.images(
                            "gwfss", 20, null, Map.of("image_id", "Arvalis_ARVALIS_ (1).png"));
            check(
                    "images answers the row an image id names",
                    ((Number) byImageId.get("count")).intValue() == 1);
            String imageIdCall = seen.get(seen.size() - 1);
            String imageIdQuery =
                    java.net.URLDecoder.decode(
                            imageIdCall.substring(imageIdCall.indexOf('?') + 1),
                            StandardCharsets.UTF_8);
            check(
                    "image_id is an exact upstream file name",
                    imageIdQuery.contains("image_id=Arvalis_ARVALIS_ (1).png"));

            Map<String, Object> detail = client.image("gwhs-temp", 0);
            GlobalWheat.Mask mask = (GlobalWheat.Mask) objects(detail).get(0).get("mask");
            check("image decodes its mask", mask != null && mask.count() == 2);
            check("the raw rle is kept", objects(detail).get(0).get("rle") != null);

            Map<String, Object> plain = client.image("gwhs-temp", 0, false);
            check("decode false keeps the answer", objects(plain).get(0).get("mask") == null);

            Map<String, Object> prediction =
                    client.predict("sam3.1-meta", "gwhs-temp", 7, Map.of("prompt", "wheat head"));
            check("predict answers a body", prediction.get("model").equals("sam3.1-meta"));
            String predictCall = seen.get(seen.size() - 1);
            check("predict sends the address in the body", predictCall.contains("{\"dataset\":\"gwhs-temp\",\"row\":7}"));
            check("predict sends the parameters in the query", predictCall.contains("prompt=wheat+head"));
            check("the key travels", predictCall.contains("key=t0ken"));

            Map<String, Object> counted =
                    client.predict(
                            "tasselnetv4",
                            "gwhs-temp",
                            0,
                            Map.of("boxes", List.of(List.of(1, 2, 3, 4, 1))));
            check(
                    "a count crosses unchanged",
                    ((Number) counted.get("count")).doubleValue() == 21.7);
            check(
                    "a field crosses unchanged",
                    ((List<?>) density(counted).get("values")).size() == 6
                            && objects(counted).isEmpty());
            double[][] grid = (double[][]) density(counted).get("grid");
            check(
                    "a field crosses shaped",
                    grid.length == 2 && grid[0].length == 3 && grid[1][2] == 18.2);

            Map<String, Object> classified =
                    client.predict(
                            "gwhs-head-view-cls",
                            "gwhs-temp",
                            0,
                            Map.of("min_confidence", 0.35));
            Map<?, ?> scores = (Map<?, ?>) classified.get("scores");
            check("a classification keeps its label", "side_view".equals(classified.get("label")));
            check(
                    "a classification keeps its confidence",
                    ((Number) classified.get("confidence")).doubleValue() == 0.91);
            check(
                    "a classification keeps every score",
                    ((Number) scores.get("side_view")).doubleValue() == 0.91
                            && ((Number) scores.get("frontal_view")).doubleValue() == 0.06
                            && ((Number) scores.get("others")).doubleValue() == 0.03);
            check("a classification carries no objects", objects(classified).isEmpty());
            String classifyCall = seen.get(seen.size() - 1);
            check(
                    "a classification sends its declared parameter",
                    classifyCall.contains("min_confidence=0.35"));

            Map<String, Object> featured = client.predict("dinov3-vitl16", "gwfss", 4, null);
            Map<String, Object> features =
                    (Map<String, Object>) featured.get("features");
            GlobalWheat.Features featureGrid = (GlobalWheat.Features) features.get("grid");
            check(
                    "a feature grid crosses shaped",
                    featureGrid != null
                            && featureGrid.rows == 2
                            && featureGrid.columns == 2
                            && featureGrid.dim == 3
                            && featureGrid.grid[0][1][2] == 5.0f
                            && featureGrid.grid[1][1][2] == 11.0f);
            check("the raw feature payload is kept", features.get("data") instanceof String);

            Map<String, Object> shortFeature = new LinkedHashMap<>();
            shortFeature.put("size", List.of(2, 2));
            shortFeature.put("dim", 3);
            shortFeature.put("dtype", "float16");
            shortFeature.put("data", "AAA=");
            boolean refusedShort = false;
            try {
                GlobalWheat.decode_features(shortFeature);
            } catch (IllegalArgumentException expected) {
                refusedShort = true;
            }
            check("a short feature payload is refused", refusedShort);

            Map<String, Object> pictured = client.predict("internvl-u", "gwfss", 5, null);
            Map<String, Object> image = (Map<String, Object>) pictured.get("image");
            byte[] picture = (byte[]) image.get("picture");
            check(
                    "a picture crosses as its bytes",
                    picture != null
                            && picture.length == 70
                            && (picture[0] & 0xff) == 0x89
                            && (picture[1] & 0xff) == 0x50);
            check("the picture's type is kept", "image/png".equals(image.get("media_type")));
            check("the answer's prose is kept", "warmer light".equals(pictured.get("answer")));

            Map<String, Object> generated =
                    client.generate("internvl-u", Map.of("prompt", "wheat", "image_size", "1K"));
            Map<String, Object> generatedImage =
                    (Map<String, Object>) generated.get("image");
            check(
                    "generate answers a picture",
                    ((byte[]) generatedImage.get("picture")).length == 70);
            String generateCall = seen.get(seen.size() - 1);
            check("generate asks its own route", generateCall.startsWith("/models/internvl-u/generate?"));
            check("generate sends the prompt", generateCall.contains("prompt=wheat"));
            check("generate sends no body", !generateCall.contains("{"));

            Map<String, Object> framed = client.predict("nano-banana-2.1", "gwfss", 5, null);
            Map<String, Object> framedImage = (Map<String, Object>) framed.get("image");
            byte[] cropped = (byte[]) framedImage.get("picture");
            BufferedImage croppedImage = ImageIO.read(new ByteArrayInputStream(cropped));
            check(
                    "a framed picture is cut back to its box",
                    croppedImage != null
                            && croppedImage.getWidth() == 1
                            && croppedImage.getHeight() == 1);
            check("the cropped picture is a PNG", (cropped[0] & 0xff) == 0x89);
            check(
                    "the raw picture keeps the model's bytes",
                    framedImage
                            .get("data")
                            .equals(
                                    "iVBORw0KGgoAAAANSUhEUgAAAAIAAAABCAIAAAB7QOjdAAAADUlEQVR4"
                                            + "nGM4UWEDRAALgwL5Z6uxbgAAAABJRU5ErkJggg=="));

            Map<String, Object> wrongType = new LinkedHashMap<>(image);
            wrongType.put("media_type", "text/plain");
            boolean refusedPicture = false;
            try {
                GlobalWheat.decode_image(wrongType);
            } catch (IllegalArgumentException expected) {
                refusedPicture = true;
            }
            check("a picture that is not one is refused", refusedPicture);

            client.predict(
                    "sam3.1-meta",
                    "gwhs-temp",
                    7,
                    Map.of(
                            "prompt",
                            "wheat head",
                            "boxes",
                            List.of(List.of(480, 290, 110, 360, 1)),
                            "recursive",
                            true));
            String geometryCall = seen.get(seen.size() - 1);
            check(
                    "a geometry parameter is one JSON value",
                    geometryCall.contains("boxes=%5B%5B480%2C290%2C110%2C360%2C1%5D%5D"));
            check("a geometry parameter is not five names", !geometryCall.contains("boxes=480"));
            check("a boolean is true", geometryCall.contains("recursive=true"));

            Map<String, Object> uploaded =
                    client.predict_file("sam3.1-meta", new byte[] {(byte) 0xff, (byte) 0xd8}, "photo.jpg", null);
            check("an upload answers", uploaded.get("model").equals("sam3.1-meta"));
            check("an upload sends one file part", seen.get(seen.size() - 1).contains("name=\"file\""));
            check(
                    "bytes ImageIO cannot read go as they are",
                    Arrays.equals(uploadedImage(), new byte[] {(byte) 0xff, (byte) 0xd8}));

            byte[] portrait = sidewayPhoto();
            check("the fixture carries an orientation tag", GlobalWheat.exifOrientation(portrait) == 6);
            client.predict_file("sam3.1-meta", portrait, "photo.jpg", null);
            BufferedImage sent = decode(uploadedImage());
            check("an orientation-6 photo arrives upright", sent.getHeight() > sent.getWidth());
            check(
                    "at no more than the declared side",
                    Math.max(sent.getWidth(), sent.getHeight()) <= 1008);
            check("and smaller than the photograph", uploadedImage().length < portrait.length);

            int beforeOptOut = seen.size();
            client.predict_file("sam3.1-meta", portrait, "photo.jpg", null, false);
            check(
                    "resizeBeforeSubmit false sends the original length",
                    uploadedImage().length == portrait.length);
            check("and asks the model nothing first", seen.size() - beforeOptOut == 1);

            byte[] small = photo(800, 600, 0);
            client.predict_file("sam3.1-meta", small, "small.jpg", null);
            check("an image that already fits is unchanged", Arrays.equals(uploadedImage(), small));

            client.predict_file("gwfss-segformer-b4", portrait, "photo.jpg", null);
            BufferedImage segformer = decode(uploadedImage());
            check(
                    "a model that publishes 512 gets 512",
                    Math.max(segformer.getWidth(), segformer.getHeight()) == 512);

            client.predict_file("dinov3-vitl16", portrait, "photo.jpg", Map.of("side", 536));
            BufferedImage backbone = decode(uploadedImage());
            check(
                    "a backbone side sets the upload target",
                    Math.max(backbone.getWidth(), backbone.getHeight()) > 512
                            && Math.max(backbone.getWidth(), backbone.getHeight()) <= 536);
            check(
                    "and the side still travels as a parameter",
                    seen.get(seen.size() - 1).contains("side=536"));

            client.predict_file("dinov3-vitl16", portrait, "photo.jpg", Map.of("side", 1000));
            BufferedImage capped = decode(uploadedImage());
            check(
                    "a backbone side is capped by its declared maximum",
                    Math.max(capped.getWidth(), capped.getHeight()) == 768);

            try {
                client.model("nope");
                check("a refusal raises", false);
            } catch (GlobalWheat.ApiError caught) {
                check("a refusal raises", caught.status == 401 && caught.code.equals("invalid_key"));
            }

            check("a recorded mask decodes to its area", recordedArea());
            check("a palette splits into one mask per class", palette());
            check("a semantic prompt names its one class", semanticPromptOne());
            check("a semantic prompt joins two classes", semanticPromptTwo());
            check("a semantic prompt joins three classes", semanticPromptThree());
            check("a prompt falls back to the lattice for a mixed list", promptFallback());
            check("an instance prompt names the whole lattice", instancePromptText());
            check("the lattice is the published 31 colours", latticePalette());
            check("the GWHS classes keep their own colours", gwhsColours());
            check("a prompt refuses what it cannot name", invalidPrompts());
            check("a semantic answer decodes to one mask per class", semanticDecode());
            check("confidence stops at the threshold", thresholdConfidence());
            check("instance components stay separate and specks drop", instanceDecode());
            check("a diagonal pair is one 8-connected component", diagonalComponent());
            check("an instance answer resamples from one id plane", instanceResize());
            check("a median removes single-pixel noise", medianFilter());
            check("a frame sets the answer's size", frameTarget());
            check("a frame is cut back before decoding", frameCrop());
            check("an explicit size resamples nearest", sizedDecode());
            check("decode refuses an unusable parameter", invalidDecodeParameters());
            check("json round trips", json());
        } finally {
            server.stop(0);
        }

        if (failures > 0) {
            System.out.println(failures + " check(s) failed");
            System.exit(1);
        }
        System.out.println("all checks passed");
    }

    private static void check(String name, boolean passed) {
        if (!passed) {
            failures++;
            System.out.println("FAIL " + name);
        } else {
            System.out.println("ok   " + name);
        }
    }

    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> objects(Map<String, Object> body) {
        return (List<Map<String, Object>>) body.get("objects");
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> density(Map<String, Object> body) {
        return (Map<String, Object>) body.get("density");
    }

    /** A 4000x3000 photograph stored sideways, tagged orientation 6, as a portrait phone writes one. */
    private static byte[] sidewayPhoto() throws IOException {
        return photo(4000, 3000, 6);
    }

    /**
     * Build a JPEG with an EXIF orientation tag, written by hand because ImageIO cannot write one.
     *
     * @param width the stored width
     * @param height the stored height
     * @param orientation the tag 0x0112 value, or 0 for none
     * @return the file's bytes
     */
    private static byte[] photo(int width, int height, int orientation) throws IOException {
        BufferedImage image = new BufferedImage(width, height, BufferedImage.TYPE_INT_RGB);
        for (int y = 0; y < height; y += 16) {
            for (int x = 0; x < width; x += 16) {
                image.setRGB(x, y, (x * 255 / width) << 16 | (y * 255 / height) << 8 | 96);
            }
        }
        ByteArrayOutputStream encoded = new ByteArrayOutputStream();
        ImageIO.write(image, "jpeg", encoded);
        if (orientation == 0) {
            return encoded.toByteArray();
        }
        byte[] jpeg = encoded.toByteArray();
        byte[] segment = exifApp1(orientation);
        ByteArrayOutputStream tagged = new ByteArrayOutputStream();
        tagged.write(jpeg, 0, 2);                       // SOI, then the APP1, then the rest
        tagged.write(segment);
        tagged.write(jpeg, 2, jpeg.length - 2);
        return tagged.toByteArray();
    }

    /** One APP1 segment whose only TIFF entry is the orientation tag, big-endian. */
    private static byte[] exifApp1(int orientation) {
        byte[] tiff = {
            'M', 'M', 0, 42, 0, 0, 0, 8,               // big-endian, IFD0 at offset 8
            0, 1,                                       // one entry
            0x01, 0x12,                                 // tag 0x0112
            0, 3,                                       // type SHORT
            0, 0, 0, 1,                                 // count 1
            (byte) (orientation >> 8), (byte) orientation, 0, 0,
            0, 0, 0, 0                                  // no next IFD
        };
        int length = 2 + 6 + tiff.length;               // the two length bytes, "Exif\0\0", the TIFF
        ByteArrayOutputStream segment = new ByteArrayOutputStream();
        segment.write(0xff);
        segment.write(0xe1);
        segment.write(length >> 8);
        segment.write(length & 0xff);
        segment.writeBytes("Exif\0\0".getBytes(StandardCharsets.US_ASCII));
        segment.writeBytes(tiff);
        return segment.toByteArray();
    }

    /** The image part of the multipart body the handler recorded last. */
    private static byte[] uploadedImage() {
        byte[] header = "\r\n\r\n".getBytes(StandardCharsets.US_ASCII);
        int start = indexOf(lastUpload, header) + header.length;
        int end = lastUpload.length;
        for (int at = lastUpload.length - 4; at > start; at--) {
            if (lastUpload[at] == '\r'
                    && lastUpload[at + 1] == '\n'
                    && lastUpload[at + 2] == '-'
                    && lastUpload[at + 3] == '-') {
                end = at;
                break;
            }
        }
        return Arrays.copyOfRange(lastUpload, start, end);
    }

    private static int indexOf(byte[] haystack, byte[] needle) {
        for (int at = 0; at + needle.length <= haystack.length; at++) {
            boolean found = true;
            for (int offset = 0; offset < needle.length; offset++) {
                if (haystack[at + offset] != needle[offset]) {
                    found = false;
                    break;
                }
            }
            if (found) {
                return at;
            }
        }
        throw new IllegalStateException("the multipart body has no header separator");
    }

    private static BufferedImage decode(byte[] image) throws IOException {
        return ImageIO.read(new ByteArrayInputStream(image));
    }

    /** Every recorded object's pixel count is the {@code area} beside it. */
    private static boolean recordedArea() throws IOException {
        String text =
                new String(
                        java.nio.file.Files.readAllBytes(example()),
                        StandardCharsets.UTF_8);
        Map<String, Object> document = (Map<String, Object>) GlobalWheat.Json.parse(text);
        Map<String, Object> response = (Map<String, Object>) document.get("response");
        for (Map<String, Object> object : (List<Map<String, Object>>) response.get("objects")) {
            Map<String, Object> rle = (Map<String, Object>) object.get("rle");
            List<Object> size = (List<Object>) rle.get("size");
            GlobalWheat.Mask mask =
                    GlobalWheat.rle_decode(
                            (String) rle.get("counts"),
                            ((Number) size.get(0)).intValue(),
                            ((Number) size.get(1)).intValue());
            if (mask.count() != ((Number) object.get("area")).intValue()) {
                return false;
            }
        }
        return true;
    }

    /** Find the recorded call by walking up from the working directory, so any cwd can run this. */
    private static java.nio.file.Path example() {
        java.nio.file.Path at = java.nio.file.Path.of("").toAbsolutePath();
        while (at != null) {
            java.nio.file.Path candidate =
                    at.resolve("clients/fixtures/example-prediction.json");
            if (java.nio.file.Files.isRegularFile(candidate)) {
                return candidate;
            }
            at = at.getParent();
        }
        throw new IllegalStateException("cannot find clients/fixtures/example-prediction.json");
    }

    private static boolean palette() {
        int green = 0x32ff84;
        int[] pixels = {green, 0xff000000};
        List<Map<String, Object>> classes = new ArrayList<>();
        classes.add(Map.of("name", "head", "color", "#32ff84"));
        classes.add(Map.of("name", "background", "color", "#000000"));
        Map<String, GlobalWheat.Mask> masks = GlobalWheat.label_masks(pixels, 2, 1, classes);
        return masks.get("head").count() == 1 && masks.get("background").count() == 1;
    }

    private static boolean json() {
        String text = "{\"a\":[1,2.5,\"x\",true,null],\"b\":{}}";
        String again = GlobalWheat.Json.write(GlobalWheat.Json.parse(text));
        return again.equals("{\"a\":[1,2.5,\"x\",true,null],\"b\":{}}");
    }

    // -- prompts asked for in words ---------------------------------------

    /** One GWHS class: the annotation's own colour, and the exact single-clause prompt. */
    private static boolean semanticPromptOne() {
        Map<String, Object> spec = GlobalWheat.mask_prompt("green wheat spikelet");
        String expected =
                "Generate a pixel-aligned semantic segmentation map of the input image. Fill every"
                        + " green wheat spikelet pixel with flat solid RGB(0, 170, 0). Fill all other"
                        + " pixels with flat solid RGB(0, 0, 0). Use exact flat RGB values only, with"
                        + " no shading, no gradients, no anti-aliasing, and no text.";
        List<Map<String, Object>> palette = palette(spec);
        return "semantic".equals(spec.get("task"))
                && expected.equals(spec.get("prompt"))
                && palette.size() == 1
                && "green wheat spikelet".equals(palette.get(0).get("category"))
                && Arrays.equals(triplet(palette.get(0)), new int[] {0, 170, 0});
    }

    /** Two classes joined by "and", in the order the caller named them. */
    private static boolean semanticPromptTwo() {
        Map<String, Object> spec =
                GlobalWheat.mask_prompt("green wheat spikelet, bleached wheat spikelet");
        String expected =
                "Generate a pixel-aligned semantic segmentation map of the input image. Fill every"
                        + " green wheat spikelet pixel with flat solid RGB(0, 170, 0) and every"
                        + " bleached wheat spikelet pixel with flat solid RGB(0, 255, 255). Fill all"
                        + " other pixels with flat solid RGB(0, 0, 0). Use exact flat RGB values only,"
                        + " with no shading, no gradients, no anti-aliasing, and no text.";
        return expected.equals(spec.get("prompt")) && palette(spec).size() == 2;
    }

    /** Three classes take the serial comma, so a clause never runs into the next. */
    private static boolean semanticPromptThree() {
        Map<String, Object> spec =
                GlobalWheat.mask_prompt(
                        "green wheat spikelet, bleached wheat spikelet, black spotted wheat spikelet");
        String expected =
                "Generate a pixel-aligned semantic segmentation map of the input image. Fill every"
                        + " green wheat spikelet pixel with flat solid RGB(0, 170, 0), every bleached"
                        + " wheat spikelet pixel with flat solid RGB(0, 255, 255), and every black"
                        + " spotted wheat spikelet pixel with flat solid RGB(85, 0, 85). Fill all"
                        + " other pixels with flat solid RGB(0, 0, 0). Use exact flat RGB values only,"
                        + " with no shading, no gradients, no anti-aliasing, and no text.";
        List<Map<String, Object>> palette = palette(spec);
        return expected.equals(spec.get("prompt"))
                && palette.size() == 3
                && Arrays.equals(triplet(palette.get(2)), new int[] {85, 0, 85});
    }

    /**
     * The GWHS colours are all or nothing: one class outside the five drops the whole palette to
     * the lattice, so two prompts never disagree about a class's colour.
     */
    private static boolean promptFallback() {
        List<Map<String, Object>> palette =
                palette(GlobalWheat.mask_prompt("green wheat spikelet, stem"));
        return palette.size() == 2
                && Arrays.equals(triplet(palette.get(0)), new int[] {0, 0, 170})
                && Arrays.equals(triplet(palette.get(1)), new int[] {0, 85, 85})
                && Arrays.equals(
                        triplet(palette(GlobalWheat.mask_prompt("leaf, stem")).get(1)),
                        new int[] {0, 85, 85});
    }

    /** One category, all 31 colours, and the exact list the prompt reads out. */
    private static boolean instancePromptText() {
        Map<String, Object> spec = GlobalWheat.mask_prompt("wheat head", "instance");
        StringBuilder list = new StringBuilder();
        for (int[] colour : LATTICE) {
            if (list.length() > 0) {
                list.append(", ");
            }
            list.append("RGB(")
                    .append(colour[0])
                    .append(", ")
                    .append(colour[1])
                    .append(", ")
                    .append(colour[2])
                    .append(')');
        }
        String expected =
                "Generate a pixel-aligned instance segmentation map of every visible wheat head"
                        + " in the input image. Fill all background pixels with flat solid RGB(0, 0,"
                        + " 0). Assign each distinct wheat head instance a different flat solid"
                        + " color chosen strictly from this RGB list: "
                        + list
                        + ". Use exact flat RGB values only, with no shading, no gradients, no"
                        + " anti-aliasing, and no text. Adjacent or touching wheat head instances"
                        + " must use different RGB values from the list and be separated cleanly"
                        + " without color blending; preserve exact object silhouettes and positions.";
        return "instance".equals(spec.get("task"))
                && expected.equals(spec.get("prompt"))
                && "wheat head".equals(palette(spec).get(0).get("category"));
    }

    /** The prompt's palette is the published 31-colour lattice, in colour-id order. */
    private static boolean latticePalette() {
        List<Map<String, Object>> palette =
                palette(GlobalWheat.mask_prompt("wheat head", "instance"));
        if (palette.size() != LATTICE.length || palette.size() != 31) {
            return false;
        }
        for (int index = 0; index < LATTICE.length; index++) {
            if (!Arrays.equals(triplet(palette.get(index)), LATTICE[index])
                    || !"wheat head".equals(palette.get(index).get("category"))) {
                return false;
            }
        }
        return true;
    }

    /** Every GWHS class keeps its colour, and a differently cased name is the same class. */
    private static boolean gwhsColours() {
        for (String[] entry : GWHS_COLOURS) {
            Map<String, Object> spec = GlobalWheat.mask_prompt(entry[0]);
            List<Map<String, Object>> palette = palette(spec);
            if (palette.size() != 1
                    || !entry[0].equals(palette.get(0).get("category"))
                    || !((String) spec.get("prompt")).contains("RGB(" + entry[1] + ")")) {
                return false;
            }
        }
        Map<String, Object> folded = GlobalWheat.mask_prompt("Green Wheat Spikelet");
        return Arrays.equals(triplet(palette(folded).get(0)), new int[] {0, 170, 0})
                && "Green Wheat Spikelet".equals(palette(folded).get(0).get("category"));
    }

    /** Empty, repeated, too many, or a task this contract does not have is refused, not guessed. */
    private static boolean invalidPrompts() {
        return refused(() -> GlobalWheat.mask_prompt("wheat head", "panoptic"))
                && refused(() -> GlobalWheat.mask_prompt(""))
                && refused(() -> GlobalWheat.mask_prompt("   "))
                && refused(() -> GlobalWheat.mask_prompt("wheat head, "))
                && refused(() -> GlobalWheat.mask_prompt("wheat head,,leaf"))
                && refused(() -> GlobalWheat.mask_prompt("leaf, Leaf"))
                && refused(() -> GlobalWheat.mask_prompt("a,b,c,d,e,f,g,h,i,j"))
                && refused(() -> GlobalWheat.mask_prompt("a,b", "instance"))
                && refused(() -> GlobalWheat.mask_prompt(List.of("a", "b"), "instance"))
                && refused(() -> GlobalWheat.mask_prompt(List.<String>of(), "semantic"))
                && refused(() -> GlobalWheat.mask_prompt((String) null));
    }

    // -- decoding a mask answer -------------------------------------------

    /** Two classes, exact colours: areas, boxes, scores and decoded masks all agree. */
    private static boolean semanticDecode() throws IOException {
        int[] pixels = new int[6 * 4];
        paint(pixels, 6, 0, 0, 3, 2, rgb(0, 170, 0));
        paint(pixels, 6, 3, 0, 3, 1, rgb(0, 255, 255));
        Map<String, Object> spec =
                GlobalWheat.mask_prompt("green wheat spikelet, bleached wheat spikelet");
        List<Map<String, Object>> found = GlobalWheat.decode_mask(pictured(6, 4, pixels), spec);
        if (found.size() != 2) {
            return false;
        }
        GlobalWheat.Mask green = (GlobalWheat.Mask) found.get(0).get("mask");
        GlobalWheat.Mask bleached = (GlobalWheat.Mask) found.get(1).get("mask");
        return "green wheat spikelet".equals(found.get(0).get("category"))
                && area(found.get(0)) == 6
                && boxes(found.get(0), 0, 0, 3, 2)
                && Math.abs(score(found.get(0)) - 1.0) < 1e-12
                && green.width == 6
                && green.height == 4
                && green.count() == 6
                && green.data[0]
                && !green.data[3]
                && "bleached wheat spikelet".equals(found.get(1).get("category"))
                && area(found.get(1)) == 3
                && boxes(found.get(1), 3, 0, 3, 1)
                && bleached.count() == 3;
    }

    /** A pixel near a colour scores below 1; past the threshold it is background; 0 is exact. */
    private static boolean thresholdConfidence() throws IOException {
        Map<String, Object> answer =
                pictured(3, 1, new int[] {rgb(0, 0, 200), rgb(0, 0, 40), rgb(0, 0, 250)});
        Map<String, Object> spec = GlobalWheat.mask_prompt("leaf");
        List<Map<String, Object>> near = GlobalWheat.decode_mask(answer, spec);
        List<Map<String, Object>> far = GlobalWheat.decode_mask(answer, spec, 100.0, 5, 0);
        List<Map<String, Object>> exact = GlobalWheat.decode_mask(answer, spec, 0.0, 5, 0);
        return near.size() == 1
                && area(near.get(0)) == 1
                && Math.abs(score(near.get(0)) - (1.0 - 30.0 / 56.0)) < 1e-12
                && far.size() == 1
                && area(far.get(0)) == 2
                && Math.abs(score(far.get(0)) - 0.45) < 1e-12
                && exact.isEmpty();
    }

    /**
     * Two components of one colour are two objects, because a colour says which class a pixel is
     * rather than that every pixel of it is one body; ids follow palette then reading order, and a
     * component smaller than {@code min_pixels} is a speck and drops.
     */
    private static boolean instanceDecode() throws IOException {
        int[] pixels = new int[10 * 4];
        paint(pixels, 10, 0, 0, 2, 4, rgb(0, 0, 170));
        paint(pixels, 10, 4, 0, 2, 4, rgb(0, 0, 170));
        paint(pixels, 10, 7, 0, 3, 1, rgb(0, 85, 85));
        paint(pixels, 10, 7, 1, 2, 1, rgb(0, 85, 85));
        paint(pixels, 10, 7, 3, 3, 1, rgb(0, 85, 85));
        Map<String, Object> spec = GlobalWheat.mask_prompt("wheat head", "instance");
        List<Map<String, Object>> found =
                GlobalWheat.decode_mask(pictured(10, 4, pixels), spec);
        if (found.size() != 3) {
            return false;
        }
        GlobalWheat.Mask first = (GlobalWheat.Mask) found.get(0).get("mask");
        GlobalWheat.Mask second = (GlobalWheat.Mask) found.get(1).get("mask");
        GlobalWheat.Mask joined = (GlobalWheat.Mask) found.get(2).get("mask");
        return "wheat head".equals(found.get(0).get("category"))
                && "wheat head".equals(found.get(1).get("category"))
                && "wheat head".equals(found.get(2).get("category"))
                && area(found.get(0)) == 8
                && boxes(found.get(0), 0, 0, 2, 4)
                && Math.abs(score(found.get(0)) - 1.0) < 1e-12
                && first.count() == 8
                && !first.data[4]
                && area(found.get(1)) == 8
                && boxes(found.get(1), 4, 0, 2, 4)
                && second.count() == 8
                && !second.data[0]
                && area(found.get(2)) == 5
                && boxes(found.get(2), 7, 0, 3, 2)
                && joined.count() == 5
                && !joined.data[3 * 10 + 7];
    }

    /**
     * Every surviving component becomes one id in a single plane, and that plane — not each mask —
     * is resampled: an instance no output pixel samples is omitted, and no pixel lands in two
     * masks.
     */
    private static boolean instanceResize() throws IOException {
        int[] pixels = new int[8 * 2];
        paint(pixels, 8, 0, 0, 2, 2, rgb(0, 0, 170));
        pixels[8 + 3] = rgb(0, 0, 170);
        paint(pixels, 8, 6, 0, 2, 2, rgb(0, 0, 170));
        Map<String, Object> spec = GlobalWheat.mask_prompt("wheat head", "instance");
        List<Map<String, Object>> found =
                GlobalWheat.decode_mask(
                        pictured(8, 2, pixels), spec, 56.0, 1, 0, new int[] {4, 2});
        if (found.size() != 2) {
            return false;
        }
        GlobalWheat.Mask left = (GlobalWheat.Mask) found.get(0).get("mask");
        GlobalWheat.Mask right = (GlobalWheat.Mask) found.get(1).get("mask");
        return area(found.get(0)) == 2
                && boxes(found.get(0), 0, 0, 1, 2)
                && Math.abs(score(found.get(0)) - 1.0) < 1e-12
                && left.width == 4
                && left.height == 2
                && left.count() == 2
                && left.data[0]
                && left.data[4]
                && !left.data[3]
                && area(found.get(1)) == 2
                && boxes(found.get(1), 3, 0, 1, 2)
                && right.width == 4
                && right.height == 2
                && right.count() == 2
                && right.data[3]
                && right.data[7]
                && !right.data[0];
    }

    /**
     * An instance answer's components are 8-connected: two pixels meeting at a corner are one
     * body, so a diagonal pair of exactly {@code min_pixels} survives as one instance.
     */
    private static boolean diagonalComponent() throws IOException {
        int[] pixels = new int[3 * 3];
        pixels[0] = rgb(0, 0, 170);
        pixels[4] = rgb(0, 0, 170);
        Map<String, Object> spec = GlobalWheat.mask_prompt("head", "instance");
        List<Map<String, Object>> found =
                GlobalWheat.decode_mask(pictured(3, 3, pixels), spec, 56.0, 2, 0);
        return found.size() == 1
                && area(found.get(0)) == 2
                && boxes(found.get(0), 0, 0, 2, 2);
    }

    /** A one-pixel hole in one class is noise; a 3x3 median closes it and moves nothing. */
    private static boolean medianFilter() throws IOException {
        int[] pixels = new int[25];
        Arrays.fill(pixels, rgb(0, 0, 170));
        pixels[2 * 5 + 2] = rgb(0, 0, 0);
        Map<String, Object> answer = pictured(5, 5, pixels);
        Map<String, Object> spec = GlobalWheat.mask_prompt("leaf");
        List<Map<String, Object>> raw = GlobalWheat.decode_mask(answer, spec);
        List<Map<String, Object>> filtered = GlobalWheat.decode_mask(answer, spec, 56.0, 5, 3);
        GlobalWheat.Mask hole = (GlobalWheat.Mask) raw.get(0).get("mask");
        GlobalWheat.Mask closed = (GlobalWheat.Mask) filtered.get(0).get("mask");
        return raw.size() == 1
                && area(raw.get(0)) == 24
                && !hole.data[12]
                && filtered.size() == 1
                && area(filtered.get(0)) == 25
                && closed.data[12];
    }

    /** The frame's pixel size is what the masks come back at, resampled nearest. */
    private static boolean frameTarget() throws IOException {
        Map<String, Object> answer =
                pictured(2, 1, new int[] {rgb(0, 170, 0), rgb(0, 255, 255)});
        answer.put("frame", frame(8, 4, 0.0, 0.0, 1.0, 1.0));
        Map<String, Object> spec =
                GlobalWheat.mask_prompt("green wheat spikelet, bleached wheat spikelet");
        List<Map<String, Object>> found = GlobalWheat.decode_mask(answer, spec);
        if (found.size() != 2) {
            return false;
        }
        GlobalWheat.Mask green = (GlobalWheat.Mask) found.get(0).get("mask");
        GlobalWheat.Mask bleached = (GlobalWheat.Mask) found.get(1).get("mask");
        return green.width == 8
                && green.height == 4
                && green.count() == 16
                && bleached.count() == 16
                && boxes(found.get(0), 0, 0, 4, 4)
                && boxes(found.get(1), 4, 0, 4, 4);
    }

    /** The picture is cut back to the frame before anything is labelled. */
    private static boolean frameCrop() throws IOException {
        int[] pixels = {
            rgb(0, 170, 0), rgb(0, 170, 0), rgb(0, 255, 255), rgb(0, 255, 255),
            rgb(0, 170, 0), rgb(0, 170, 0), rgb(0, 255, 255), rgb(0, 255, 255)
        };
        Map<String, Object> answer = pictured(4, 2, pixels);
        answer.put("frame", frame(8, 4, 0.0, 0.0, 0.5, 1.0));
        Map<String, Object> spec =
                GlobalWheat.mask_prompt("green wheat spikelet, bleached wheat spikelet");
        List<Map<String, Object>> found = GlobalWheat.decode_mask(answer, spec);
        // The crop keeps the left half — green only — and nearest then fills 8x4 with it.
        return found.size() == 1
                && "green wheat spikelet".equals(found.get(0).get("category"))
                && area(found.get(0)) == 32
                && ((GlobalWheat.Mask) found.get(0).get("mask")).width == 8;
    }

    /** An explicit size wins over the frame, and halves a 4x2 picture to 3x2 by nearest. */
    private static boolean sizedDecode() throws IOException {
        int[] pixels = {
            rgb(0, 170, 0), rgb(0, 170, 0), rgb(0, 255, 255), rgb(0, 255, 255),
            rgb(0, 170, 0), rgb(0, 170, 0), rgb(0, 255, 255), rgb(0, 255, 255)
        };
        Map<String, Object> spec =
                GlobalWheat.mask_prompt("green wheat spikelet, bleached wheat spikelet");
        List<Map<String, Object>> found =
                GlobalWheat.decode_mask(pictured(4, 2, pixels), spec, 56.0, 5, 0, new int[] {3, 2});
        return found.size() == 2
                && area(found.get(0)) == 4
                && boxes(found.get(0), 0, 0, 2, 2)
                && area(found.get(1)) == 2
                && boxes(found.get(1), 2, 0, 1, 2);
    }

    /** A parameter this decoder cannot honour is refused with a reason, not rounded. */
    private static boolean invalidDecodeParameters() throws IOException {
        Map<String, Object> answer = pictured(1, 1, new int[] {rgb(0, 170, 0)});
        Map<String, Object> spec = GlobalWheat.mask_prompt("leaf");
        return refused(() -> GlobalWheat.decode_mask(answer, spec, -1, 5, 0))
                && refused(() -> GlobalWheat.decode_mask(answer, spec, 56, 0, 0))
                && refused(() -> GlobalWheat.decode_mask(answer, spec, 56, 5, 2))
                && refused(() -> GlobalWheat.decode_mask(answer, spec, 56, 5, 4))
                && refused(() -> GlobalWheat.decode_mask(answer, spec, 56, 5, 0, new int[] {1}))
                && refused(
                        () -> GlobalWheat.decode_mask(answer, spec, 56, 5, 0, new int[] {0, 4}))
                && refused(
                        () ->
                                GlobalWheat.decode_mask(
                                        answer, Map.<String, Object>of("task", "panoptic")))
                && refused(
                        () ->
                                GlobalWheat.decode_mask(
                                        answer, Map.<String, Object>of("task", "semantic")))
                && refused(() -> GlobalWheat.decode_mask(new LinkedHashMap<>(), spec));
    }

    /** Whether a call refuses its input with {@link IllegalArgumentException}. */
    private static boolean refused(Runnable call) {
        try {
            call.run();
            return false;
        } catch (IllegalArgumentException expected) {
            return true;
        }
    }

    /** A packed opaque pixel. */
    private static int rgb(int red, int green, int blue) {
        return 0xff000000 | (red << 16) | (green << 8) | blue;
    }

    /** Paint one filled rectangle into a row-major pixel grid. */
    private static void paint(
            int[] pixels, int width, int left, int top, int boxWidth, int boxHeight, int colour) {
        for (int y = top; y < top + boxHeight; y++) {
            for (int x = left; x < left + boxWidth; x++) {
                pixels[y * width + x] = colour;
            }
        }
    }

    /** An answer with the pixels given as its PNG picture, the way a model returns one. */
    private static Map<String, Object> pictured(int width, int height, int[] pixels)
            throws IOException {
        BufferedImage image = new BufferedImage(width, height, BufferedImage.TYPE_INT_RGB);
        image.setRGB(0, 0, width, height, pixels, 0, width);
        ByteArrayOutputStream encoded = new ByteArrayOutputStream();
        ImageIO.write(image, "png", encoded);
        Map<String, Object> field = new LinkedHashMap<>();
        field.put("media_type", "image/png");
        field.put("width", width);
        field.put("height", height);
        field.put("data", Base64.getEncoder().encodeToString(encoded.toByteArray()));
        Map<String, Object> answer = new LinkedHashMap<>();
        answer.put("objects", new ArrayList<>());
        answer.put("image", field);
        return answer;
    }

    /** The frame record an answer carries: the caller's size, and where it sits on the canvas. */
    private static Map<String, Object> frame(
            int width, int height, double left, double top, double right, double bottom) {
        Map<String, Object> frame = new LinkedHashMap<>();
        frame.put("width", width);
        frame.put("height", height);
        frame.put("content", List.of(left, top, right, bottom));
        return frame;
    }

    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> palette(Map<String, Object> spec) {
        return (List<Map<String, Object>>) spec.get("palette");
    }

    @SuppressWarnings("unchecked")
    private static int[] triplet(Map<String, Object> entry) {
        List<Object> rgb = (List<Object>) entry.get("rgb");
        return new int[] {
            ((Number) rgb.get(0)).intValue(),
            ((Number) rgb.get(1)).intValue(),
            ((Number) rgb.get(2)).intValue()
        };
    }

    private static int area(Map<String, Object> entry) {
        return ((Number) entry.get("area")).intValue();
    }

    private static double score(Map<String, Object> entry) {
        return ((Number) entry.get("score")).doubleValue();
    }

    /** Whether an entry's box is exactly the four numbers given. */
    private static boolean boxes(
            Map<String, Object> entry, double left, double top, double width, double height) {
        List<?> box = (List<?>) entry.get("bbox");
        return box.size() == 4
                && ((Number) box.get(0)).doubleValue() == left
                && ((Number) box.get(1)).doubleValue() == top
                && ((Number) box.get(2)).doubleValue() == width
                && ((Number) box.get(3)).doubleValue() == height;
    }

    /** One handler for every path the checks call, recording each request it was asked for. */
    @SuppressWarnings("unchecked")
    private static void handle(HttpExchange exchange) throws IOException {
        String path = exchange.getRequestURI().getPath();
        String query = exchange.getRequestURI().getRawQuery();
        Map<String, Object> headers = new LinkedHashMap<>();
        headers.put("key", exchange.getRequestHeaders().getFirst("X-API-Key"));
        byte[] raw = exchange.getRequestBody().readAllBytes();
        String body = new String(raw, StandardCharsets.UTF_8);
        seen.add(path + "?" + query + " " + body + " key=" + headers.get("key"));
        // The multipart body holds the upload as bytes; the recorded string has already mangled it.
        lastUpload = path.endsWith("/predict/upload") ? raw : null;

        String answer;
        int status = 200;
        switch (path) {
            case "/datasets" -> answer = "{\"datasets\":[{\"id\":\"gwhd\",\"rows\":10}]}";
            case "/datasets/gwhd/images" ->
                    answer =
                            query != null && query.contains("cursor=")
                                    ? "{\"dataset\":\"gwhd\",\"count\":1,\"next_cursor\":null,\"images\":[{\"row\":3}]}"
                                    : "{\"dataset\":\"gwhd\",\"count\":2,\"next_cursor\":\"c1\",\"images\":[{\"row\":1},{\"row\":2}]}";
            case "/datasets/gwfss/images" ->
                    answer =
                            "{\"dataset\":\"gwfss\",\"count\":1,\"next_cursor\":null,"
                                    + "\"images\":[{\"row\":20,\"image_id\":\"Arvalis_ARVALIS_ (1).png\"}]}";
            case "/datasets/gwhs-temp/images/0" ->
                    answer =
                            "{\"dataset\":\"gwhs-temp\",\"row\":0,\"objects\":[{\"idx\":0,\"category\":\"head\","
                                    + "\"bbox\":[0,0,1,1],\"area\":2,\"rle\":{\"size\":[2,2],\"counts\":\"0120\"}}]}";
            case "/models/sam3.1-meta" ->
                    answer =
                            "{\"id\":\"sam3.1-meta\",\"resolution\":1008,\"declared\":true,\"parameters\":["
                                    + "{\"name\":\"imgsz\",\"type\":\"number\",\"values\":[672,784,896,1008]}]}";
            case "/models/gwfss-segformer-b4" ->
                    answer =
                            "{\"id\":\"gwfss-segformer-b4\",\"resolution\":512,\"declared\":true,\"parameters\":[]}";
            case "/models/dinov3-vitl16" ->
                    answer =
                            "{\"id\":\"dinov3-vitl16\",\"resolution\":512,\"declared\":true,\"parameters\":["
                                    + "{\"name\":\"side\",\"type\":\"number\",\"default\":512,"
                                    + "\"minimum\":224,\"maximum\":768,\"above_maximum\":\"clamp\"}]}";
            case "/models/dinov3-vitl16/predict/upload" ->
                    answer = "{\"model\":\"dinov3-vitl16\",\"objects\":[]}";
            case "/models/sam3.1-meta/predict", "/models/sam3.1-meta/predict/upload" ->
                    answer =
                            "{\"model\":\"sam3.1-meta\",\"objects\":[{\"idx\":0,\"category\":\"head\","
                                    + "\"bbox\":[0,0,1,1],\"area\":2,\"rle\":{\"size\":[2,2],\"counts\":\"0120\"}}]}";
            case "/models/gwfss-segformer-b4/predict/upload" ->
                    answer = "{\"model\":\"gwfss-segformer-b4\",\"objects\":[]}";
            case "/models/tasselnetv4/predict" ->
                    answer =
                            "{\"model\":\"tasselnetv4\",\"objects\":[],\"count\":21.7,"
                                    + "\"density\":{\"size\":[2,3],\"values\":[0.0,1.5,0.0,2.0,0.0,18.2]},"
                                    + "\"resolution_used\":384}";
            case "/models/gwhs-head-view-cls/predict" ->
                    answer =
                            "{\"model\":\"gwhs-head-view-cls\",\"objects\":[],"
                                    + "\"label\":\"side_view\",\"confidence\":0.91,"
                                    + "\"scores\":{\"side_view\":0.91,\"frontal_view\":0.06,"
                                    + "\"others\":0.03},\"resolution_used\":512}";
            case "/models/dinov3-vitl16/predict" ->
                    answer =
                            "{\"model\":\"dinov3-vitl16\",\"objects\":[],"
                                    + "\"embedding\":[0.5,-0.25],"
                                    + "\"features\":{\"size\":[2,2],\"dim\":3,\"dtype\":\"float16\","
                                    + "\"data\":\"AAAAPABAAEIARABFAEYARwBIgEgASYBJ\"},"
                                    + "\"resolution_used\":32}";
            case "/models/internvl-u/generate" ->
                    answer =
                            "{\"model\":\"internvl-u\",\"objects\":[],\"answer\":\"here it is\","
                                    + "\"image\":{\"media_type\":\"image/png\",\"width\":2,\"height\":1,"
                                    + "\"data\":\"iVBORw0KGgoAAAANSUhEUgAAAAIAAAABCAIAAAB7QOjdAAAADUlEQVR4"
                                    + "nGM4UWEDRAALgwL5Z6uxbgAAAABJRU5ErkJggg==\"},"
                                    + "\"resolution_used\":1024}";
            case "/models/internvl-u/predict" ->
                    answer =
                            "{\"model\":\"internvl-u\",\"objects\":[],\"answer\":\"warmer light\","
                                    + "\"image\":{\"media_type\":\"image/png\",\"width\":2,\"height\":1,"
                                    + "\"data\":\"iVBORw0KGgoAAAANSUhEUgAAAAIAAAABCAIAAAB7QOjdAAAADUlEQVR4"
                                    + "nGM4UWEDRAALgwL5Z6uxbgAAAABJRU5ErkJggg==\"},"
                                    + "\"frame\":{\"width\":8,\"height\":4,\"content\":[0.0,0.0,1.0,1.0]},"
                                    + "\"resolution_used\":1024}";
            case "/models/nano-banana-2.1/predict" ->
                    answer =
                            "{\"model\":\"nano-banana-2.1\",\"objects\":[],"
                                    + "\"image\":{\"media_type\":\"image/png\",\"width\":2,\"height\":1,"
                                    + "\"data\":\"iVBORw0KGgoAAAANSUhEUgAAAAIAAAABCAIAAAB7QOjdAAAADUlEQVR4"
                                    + "nGM4UWEDRAALgwL5Z6uxbgAAAABJRU5ErkJggg==\"},"
                                    + "\"frame\":{\"width\":8,\"height\":4,\"content\":[0.0,0.0,0.5,1.0]},"
                                    + "\"resolution_used\":1024}";
            default -> {
                status = 401;
                answer = "{\"error\":{\"code\":\"invalid_key\",\"message\":\"that key is not in the pool\"}}";
            }
        }
        byte[] bytes = answer.getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().add("Content-Type", "application/json");
        exchange.sendResponseHeaders(status, bytes.length);
        try (InputStream ignored = null; var out = exchange.getResponseBody()) {
            out.write(bytes);
        }
    }
}
