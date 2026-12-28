import { describe, expect, it, vi } from "vitest";
import {
  MAX_IMAGE_BYTES,
  SMALL_IMAGE_BYTES,
  encodingsFor,
  fitWithin,
  isShrinkable,
  renamedFor,
  shrinkImage,
  needsConversion,
  type ImageCodec,
} from "./imageDownscale";

const MB = 1024 * 1024;

function file(name: string, type: string, size: number): File {
  return new File([new Uint8Array(size)], name, { type, lastModified: 42 });
}

/** A codec decoding every image to `width` x `height`, encoding to `sizes[type]` bytes. */
function fakeCodec(width: number, height: number, sizes: Record<string, number | null>) {
  const encode = vi.fn(async (_image: string, _w: number, _h: number, type: string) => {
    const size = sizes[type];
    return size == null ? null : new Blob([new Uint8Array(size)], { type });
  });
  const release = vi.fn();
  const codec: ImageCodec<string> = {
    decode: async () => ({ image: "bitmap", width, height }),
    encode,
    release,
  };
  return { codec, encode, release };
}

describe("fitWithin", () => {
  it("keeps an image that fits", () => {
    expect(fitWithin(2048, 1000)).toEqual({ width: 2048, height: 1000 });
  });

  it("scales the long side down, keeping the ratio", () => {
    expect(fitWithin(4032, 3024)).toEqual({ width: 2048, height: 1536 });
    expect(fitWithin(3024, 4032)).toEqual({ width: 1536, height: 2048 });
  });

  it("never rounds a side to zero", () => {
    expect(fitWithin(100_000, 10)).toEqual({ width: 2048, height: 1 });
  });
});

describe("isShrinkable", () => {
  it("takes large photos and screenshots", () => {
    expect(isShrinkable(file("a.jpg", "image/jpeg", 4 * MB))).toBe(true);
    expect(isShrinkable(file("a.png", "image/png", 4 * MB))).toBe(true);
    expect(isShrinkable(file("a.webp", "image/webp", 4 * MB))).toBe(true);
  });

  it("leaves small images, GIFs, SVGs and documents alone", () => {
    expect(isShrinkable(file("a.jpg", "image/jpeg", SMALL_IMAGE_BYTES))).toBe(false);
    expect(isShrinkable(file("a.gif", "image/gif", 4 * MB))).toBe(false);
    expect(isShrinkable(file("a.svg", "image/svg+xml", 4 * MB))).toBe(false);
    expect(isShrinkable(file("a.pdf", "application/pdf", 4 * MB))).toBe(false);
  });
});

describe("encodingsFor / renamedFor", () => {
  it("tries PNG first for a PNG, JPEG otherwise", () => {
    expect(encodingsFor("image/png")).toEqual(["image/png", "image/jpeg"]);
    expect(encodingsFor("image/webp")).toEqual(["image/jpeg"]);
  });

  it("swaps the extension", () => {
    expect(renamedFor("IMG_0001.HEIC", "image/jpeg")).toBe("IMG_0001.jpg");
    expect(renamedFor("shot.png", "image/png")).toBe("shot.png");
    expect(renamedFor("photo", "image/jpeg")).toBe("photo.jpg");
    expect(renamedFor(".png", "image/jpeg")).toBe("image.jpg");
  });
});

describe("shrinkImage", () => {
  it("downscales a phone photo to a JPEG", async () => {
    const { codec, encode, release } = fakeCodec(4032, 3024, { "image/jpeg": 900_000 });
    const out = await shrinkImage(file("IMG_1234.jpeg", "image/jpeg", 6 * MB), codec);
    expect(encode).toHaveBeenCalledWith("bitmap", 2048, 1536, "image/jpeg", 0.85);
    expect(out.name).toBe("IMG_1234.jpg");
    expect(out.type).toBe("image/jpeg");
    expect(out.size).toBe(900_000);
    expect(out.lastModified).toBe(42);
    expect(release).toHaveBeenCalledWith("bitmap");
  });

  it("keeps a large screenshot a PNG when that is small enough", async () => {
    const { codec } = fakeCodec(3000, 2000, { "image/png": 1 * MB, "image/jpeg": 400_000 });
    const out = await shrinkImage(file("shot.png", "image/png", 5 * MB), codec);
    expect(out.type).toBe("image/png");
    expect(out.name).toBe("shot.png");
  });

  it("falls back to JPEG when the PNG is still too big", async () => {
    const { codec } = fakeCodec(3000, 2000, { "image/png": MAX_IMAGE_BYTES + 1, "image/jpeg": 700_000 });
    const out = await shrinkImage(file("photo.png", "image/png", 7 * MB), codec);
    expect(out.type).toBe("image/jpeg");
    expect(out.name).toBe("photo.jpg");
  });

  it("returns an image that already fits as it is", async () => {
    const { codec, encode } = fakeCodec(1600, 1200, { "image/jpeg": 100 });
    const original = file("a.jpg", "image/jpeg", 2 * MB);
    expect(await shrinkImage(original, codec)).toBe(original);
    expect(encode).not.toHaveBeenCalled();
  });

  it("re-encodes a heavy image that fits in pixels, unless that gains nothing", async () => {
    const heavy = file("a.jpg", "image/jpeg", 4 * MB);
    const smaller = fakeCodec(1600, 1200, { "image/jpeg": 1 * MB });
    expect((await shrinkImage(heavy, smaller.codec)).size).toBe(1 * MB);

    const notSmaller = fakeCodec(1600, 1200, { "image/jpeg": 5 * MB });
    expect(await shrinkImage(heavy, notSmaller.codec)).toBe(heavy);
  });

  it("returns the original when decoding or encoding fails", async () => {
    const original = file("a.jpg", "image/jpeg", 4 * MB);
    const broken: ImageCodec = {
      decode: async () => {
        throw new Error("unsupported");
      },
      encode: async () => null,
    };
    expect(await shrinkImage(original, broken)).toBe(original);

    const { codec, release } = fakeCodec(4000, 3000, { "image/jpeg": null });
    expect(await shrinkImage(original, codec)).toBe(original);
    expect(release).toHaveBeenCalled();
  });

  it("does nothing without a codec or for files it skips", async () => {
    const photo = file("a.jpg", "image/jpeg", 4 * MB);
    expect(await shrinkImage(photo, null)).toBe(photo);
    const { codec, encode } = fakeCodec(4000, 3000, { "image/jpeg": 100 });
    const gif = file("a.gif", "image/gif", 4 * MB);
    expect(await shrinkImage(gif, codec)).toBe(gif);
    expect(encode).not.toHaveBeenCalled();
  });
});

describe("shrinkImage, past the cap", () => {
  it("keeps a resized copy still over the cap: smaller than the original", async () => {
    const { codec } = fakeCodec(4032, 3024, { "image/png": 4 * MB, "image/jpeg": 3 * MB });
    const out = await shrinkImage(file("noisy.png", "image/png", 8 * MB), codec);
    expect(out.type).toBe("image/jpeg");
    expect(out.size).toBe(3 * MB);
  });
});

describe("HEIC and other formats the server refuses", () => {
  it("are converted to JPEG whatever their size", async () => {
    const small = file("IMG_0002.HEIC", "image/heic", 100_000);
    expect(needsConversion(small)).toBe(true);
    expect(isShrinkable(small)).toBe(true);
    const { codec } = fakeCodec(1600, 1200, { "image/jpeg": 200_000 });
    const out = await shrinkImage(small, codec);
    expect(out.name).toBe("IMG_0002.jpg");
    expect(out.type).toBe("image/jpeg");
  });

  it("leave the formats the server takes alone", () => {
    expect(needsConversion(file("a.webp", "image/webp", 10))).toBe(false);
    expect(needsConversion(file("a.gif", "image/gif", 10))).toBe(false);
    expect(needsConversion(file("a.pdf", "application/pdf", 10))).toBe(false);
  });
});
