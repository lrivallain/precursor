/**
 * Shrink a photo before it is uploaded, so it fits every model provider's
 * per-image limit (GitHub Copilot refuses ~3 MB and over with a 413). A phone
 * photo is 3-8 MB at 4000+ px; models look at ~1500 px anyway.
 *
 * Re-encoding drops the EXIF block too (location included), after applying its
 * orientation. The backend keeps a guard of its own for images that don't come
 * through the browser (`services/image_downscale.py`).
 */

/** Longest side, in pixels, of an image sent to a model. */
export const MAX_IMAGE_SIDE = 2048;
/** Images up to this size are kept as they are, whatever their dimensions. */
export const SMALL_IMAGE_BYTES = 512 * 1024;
/**
 * Kept as they are when they also fit {@link MAX_IMAGE_SIDE}: under Copilot's
 * 3 MB (3,145,728) even once base64-encoded.
 */
export const MAX_IMAGE_BYTES = 2.25 * 1024 * 1024;
export const JPEG_QUALITY = 0.85;

/** Draws images; the browser's canvas in the app, a fake in tests. */
export interface ImageCodec<T = unknown> {
  /** Decode `file`, with its EXIF orientation applied. */
  decode(file: Blob): Promise<{ image: T; width: number; height: number }>;
  /** Draw `image` at `width` x `height` and encode it; `null` if the browser can't. */
  encode(image: T, width: number, height: number, type: string, quality: number): Promise<Blob | null>;
  /** Free what `decode` holds. */
  release?(image: T): void;
}

// Animated (GIF) and vector (SVG) images would lose what they are.
const KEPT_AS_IS = new Set(["image/gif", "image/svg+xml"]);
// The image types the server takes (`ALLOWED_ATTACHMENT_MIMES`). Any other one
// (HEIC, AVIF...) is re-encoded whatever its size, where the browser decodes it.
const UPLOADABLE = new Set(["image/png", "image/jpeg", "image/webp", "image/gif"]);

/** Whether `file` is an image the server only takes in another format. */
export function needsConversion(file: Blob): boolean {
  const type = file.type.toLowerCase();
  return type.startsWith("image/") && !KEPT_AS_IS.has(type) && !UPLOADABLE.has(type);
}

/** Whether `file` is an image this module may re-encode at all. */
export function isShrinkable(file: Blob): boolean {
  const type = file.type.toLowerCase();
  if (!type.startsWith("image/") || KEPT_AS_IS.has(type)) return false;
  return file.size > SMALL_IMAGE_BYTES || needsConversion(file);
}

/** The size to draw a `width` x `height` image at, its long side at most `maxSide`. */
export function fitWithin(width: number, height: number, maxSide = MAX_IMAGE_SIDE): { width: number; height: number } {
  const long = Math.max(width, height);
  if (long <= maxSide) return { width, height };
  const scale = maxSide / long;
  return { width: Math.max(1, Math.round(width * scale)), height: Math.max(1, Math.round(height * scale)) };
}

/**
 * The formats to try, in order. A PNG (a screenshot, maybe with transparency)
 * stays a PNG when that is small enough, else it becomes a JPEG like a photo.
 */
export function encodingsFor(type: string): string[] {
  return type.toLowerCase() === "image/png" ? ["image/png", "image/jpeg"] : ["image/jpeg"];
}

/** `name` with the extension of `type`. */
export function renamedFor(name: string, type: string): string {
  const ext = type === "image/png" ? ".png" : ".jpg";
  const base = name.replace(/\.[^./\\]*$/, "") || "image";
  return `${base}${ext}`;
}

/**
 * `file` small enough for a model: drawn at most {@link MAX_IMAGE_SIDE} px on
 * its long side and re-encoded (a HEIC photo becomes a JPEG whatever its size).
 * Anything else (a document, a GIF, a small image, one the browser can't
 * decode) comes back unchanged; this never throws.
 */
export async function shrinkImage(file: File, codec: ImageCodec | null = browserCodec()): Promise<File> {
  if (!codec || !isShrinkable(file)) return file;
  let decoded: { image: unknown; width: number; height: number };
  try {
    decoded = await codec.decode(file);
  } catch {
    return file;
  }
  try {
    const { width, height } = fitWithin(decoded.width, decoded.height);
    const convert = needsConversion(file);
    const resized = width !== decoded.width || height !== decoded.height;
    if (!resized && !convert && file.size <= MAX_IMAGE_BYTES) return file;
    const best = await smallestEncoding(codec, decoded.image, width, height, file.type);
    // Same format and dimensions, no gain: the original is as good, and better.
    if (!best || (!resized && !convert && best.blob.size >= file.size)) return file;
    // Even over the cap, a 2048 px copy beats the original: the server
    // squeezes it further before it reaches a model.
    return new File([best.blob], renamedFor(file.name, best.type), {
      type: best.type,
      lastModified: file.lastModified,
    });
  } catch {
    return file;
  } finally {
    codec.release?.(decoded.image);
  }
}

/** The first encoding of {@link encodingsFor} under the cap, else the smallest. */
async function smallestEncoding(
  codec: ImageCodec,
  image: unknown,
  width: number,
  height: number,
  sourceType: string,
): Promise<{ blob: Blob; type: string } | null> {
  let best: { blob: Blob; type: string } | null = null;
  for (const type of encodingsFor(sourceType)) {
    const blob = await codec.encode(image, width, height, type, JPEG_QUALITY);
    if (!blob) continue;
    if (!best || blob.size < best.blob.size) best = { blob, type };
    if (blob.size <= MAX_IMAGE_BYTES) break;
  }
  return best;
}

/** The browser's codec, or `null` where there is no canvas (tests, old browsers). */
export function browserCodec(): ImageCodec<ImageBitmap> | null {
  if (typeof createImageBitmap !== "function") return null;
  if (typeof OffscreenCanvas === "undefined" && typeof document === "undefined") return null;
  return {
    decode: async (file) => {
      const image = await decodeOriented(file);
      return { image, width: image.width, height: image.height };
    },
    encode: (image, width, height, type, quality) => drawAndEncode(image, width, height, type, quality),
    release: (image) => image.close(),
  };
}

async function decodeOriented(file: Blob): Promise<ImageBitmap> {
  try {
    return await createImageBitmap(file, { imageOrientation: "from-image" });
  } catch {
    // Older engines lack "from-image" (and apply the orientation anyway).
    return await createImageBitmap(file);
  }
}

async function drawAndEncode(
  image: ImageBitmap,
  width: number,
  height: number,
  type: string,
  quality: number,
): Promise<Blob | null> {
  if (typeof OffscreenCanvas !== "undefined") {
    const canvas = new OffscreenCanvas(width, height);
    const ctx = canvas.getContext("2d");
    if (ctx) {
      paint(ctx, image, width, height, type);
      return await canvas.convertToBlob({ type, quality });
    }
    if (typeof document === "undefined") return null;
  }
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  paint(ctx, image, width, height, type);
  return await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, type, quality));
}

function paint(
  ctx: OffscreenCanvasRenderingContext2D | CanvasRenderingContext2D,
  image: ImageBitmap,
  width: number,
  height: number,
  type: string,
): void {
  if (type === "image/jpeg") {
    // JPEG has no alpha: transparent pixels would turn black.
    ctx.fillStyle = "#fff";
    ctx.fillRect(0, 0, width, height);
  }
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = "high";
  ctx.drawImage(image, 0, 0, width, height);
}
