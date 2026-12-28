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
/** Kept as they are when they also fit {@link MAX_IMAGE_SIDE}. */
export const MAX_IMAGE_BYTES = 2.5 * 1024 * 1024;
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

// Animated (GIF) and vector (SVG) images would lose what they are; HEIC is left
// for the browser to convert, as Safari does when it picks a photo.
const KEPT_AS_IS = new Set(["image/gif", "image/svg+xml"]);

/** Whether `file` is an image this module may re-encode at all. */
export function isShrinkable(file: Blob): boolean {
  const type = file.type.toLowerCase();
  return type.startsWith("image/") && !KEPT_AS_IS.has(type) && file.size > SMALL_IMAGE_BYTES;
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
 * its long side and re-encoded. Anything else (a document, a GIF, a small
 * image, one the browser can't decode) comes back unchanged; this never throws.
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
    const resized = width !== decoded.width || height !== decoded.height;
    if (!resized && file.size <= MAX_IMAGE_BYTES) return file;
    for (const type of encodingsFor(file.type)) {
      const blob = await codec.encode(decoded.image, width, height, type, JPEG_QUALITY);
      if (!blob || blob.size > MAX_IMAGE_BYTES) continue;
      // Same dimensions and no gain: the original is as good and keeps its quality.
      if (!resized && blob.size >= file.size) return file;
      return new File([blob], renamedFor(file.name, type), { type, lastModified: file.lastModified });
    }
    return file;
  } catch {
    return file;
  } finally {
    codec.release?.(decoded.image);
  }
}

/** Shrink each image of `files` (see {@link shrinkImage}), in order. */
export async function shrinkImages(files: readonly File[], codec?: ImageCodec | null): Promise<File[]> {
  const out: File[] = [];
  for (const file of files) out.push(await shrinkImage(file, codec));
  return out;
}

/** The browser's codec, or `null` where there is no canvas (tests, old browsers). */
export function browserCodec(): ImageCodec<ImageBitmap> | null {
  if (typeof createImageBitmap !== "function") return null;
  if (typeof OffscreenCanvas === "undefined" && typeof document === "undefined") return null;
  return {
    decode: async (file) => {
      const image = await createImageBitmap(file, { imageOrientation: "from-image" });
      return { image, width: image.width, height: image.height };
    },
    encode: (image, width, height, type, quality) => drawAndEncode(image, width, height, type, quality),
    release: (image) => image.close(),
  };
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
    if (!ctx) return null;
    paint(ctx, image, width, height, type);
    return await canvas.convertToBlob({ type, quality });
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
