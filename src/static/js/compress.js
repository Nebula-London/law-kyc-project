/* Gets every file under the limit in the browser, before it is sent.

   Photos: the long edge comes down to 3000 px, then JPEG quality and size step
   down only as far as needed. PDFs over the limit: each page is redrawn as a
   JPEG and the pages are put into a new PDF. Files already small enough are
   sent untouched, so originals stay original wherever possible. */
import { openPdf, drawPage } from "./pdf.js";

const LONG_EDGE = 3000;
const COMFORTABLE = 2_500_000; // larger photos are slow to send on mobile data

const toBlob = (canvas, quality) => new Promise((resolve, reject) => {
  canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error("This photo could not be processed."))), "image/jpeg", quality);
});

function scaled(source, width, height) {
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(width);
  canvas.height = Math.round(height);
  const pen = canvas.getContext("2d");
  pen.fillStyle = "#fff"; // transparent PNGs would otherwise turn black
  pen.fillRect(0, 0, canvas.width, canvas.height);
  pen.imageSmoothingQuality = "high";
  pen.drawImage(source, 0, 0, canvas.width, canvas.height);
  return canvas;
}

async function shrink(source, width, height, target, edge = LONG_EDGE) {
  let factor = Math.min(1, edge / Math.max(width, height));
  for (;;) {
    const canvas = scaled(source, width * factor, height * factor);
    for (const quality of [0.88, 0.8, 0.72, 0.62]) {
      const blob = await toBlob(canvas, quality);
      if (blob.size < target) return { blob, canvas };
    }
    factor *= 0.8;
    if (Math.max(width, height) * factor < 700) throw new Error("This file cannot be made small enough and still be read. Please split it into parts.");
  }
}

export async function prepare(file, limit, assets) {
  const name = file.name || "photo.jpg";
  const isPdf = file.type === "application/pdf" || /\.pdf$/i.test(name);
  if (isPdf) return file.size < limit ? { blob: file, name } : { blob: await shrinkPdf(file, limit, assets), name, shrunk: true };
  let bitmap;
  try {
    bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
  } catch {
    // Chrome and Firefox cannot read HEIC. The server converts it.
    if (file.size < limit) return { blob: file, name };
    throw new Error("Your browser cannot open this kind of photo and it is over 5 MB. Please save it as a JPG, or take the photo here.");
  }
  try {
    const { width, height } = bitmap;
    const small = scaled(bitmap, ...fit(width, height, 640));
    const quality = assess(small);
    const plain = file.type === "image/jpeg" || file.type === "image/png";
    if (plain && file.size < COMFORTABLE && file.size < limit) return { blob: file, name, ...quality };
    const { blob } = await shrink(bitmap, width, height, Math.min(limit, COMFORTABLE));
    return { blob, name: name.replace(/\.\w+$/, "") + ".jpg", shrunk: true, ...quality };
  } finally {
    bitmap.close();
  }
}

const fit = (w, h, edge) => { const f = Math.min(1, edge / Math.max(w, h)); return [w * f, h * f]; };

/* Looks for blur (few sharp edges) and poor light. It advises, it never blocks. */
export function assess(canvas) {
  const { width, height } = canvas;
  const { data } = canvas.getContext("2d").getImageData(0, 0, width, height);
  const grey = new Float32Array(width * height);
  let light = 0;
  for (let i = 0; i < grey.length; i += 1) {
    grey[i] = 0.299 * data[i * 4] + 0.587 * data[i * 4 + 1] + 0.114 * data[i * 4 + 2];
    light += grey[i];
  }
  light /= grey.length;
  // Variance of the Laplacian over a grid. A sharp document scores high in the
  // tiles that hold text, so judge the best tiles and ignore empty paper.
  const across = 8, down = 8, scores = [];
  for (let ty = 0; ty < down; ty += 1) {
    for (let tx = 0; tx < across; tx += 1) {
      let sum = 0, squares = 0, count = 0;
      const x1 = Math.max(1, Math.floor(tx * width / across)), x2 = Math.min(width - 1, Math.floor((tx + 1) * width / across));
      const y1 = Math.max(1, Math.floor(ty * height / down)), y2 = Math.min(height - 1, Math.floor((ty + 1) * height / down));
      for (let y = y1; y < y2; y += 1) {
        for (let x = x1; x < x2; x += 1) {
          const i = y * width + x;
          const v = grey[i - 1] + grey[i + 1] + grey[i - width] + grey[i + width] - 4 * grey[i];
          sum += v; squares += v * v; count += 1;
        }
      }
      if (count) scores.push(squares / count - (sum / count) ** 2);
    }
  }
  scores.sort((a, b) => b - a);
  const sharpness = scores.slice(0, 12).reduce((a, b) => a + b, 0) / Math.min(12, scores.length);
  let warning = "";
  if (light < 55) warning = "This photo looks dark. Try again near a window or under a light.";
  else if (sharpness < 60) warning = "This photo looks blurry. Hold the phone still, tap the page to focus, and try again.";
  return { sharpness: Math.round(sharpness), light: Math.round(light), warning };
}

async function shrinkPdf(file, limit, assets) {
  let pdf;
  try {
    pdf = await openPdf(new Uint8Array(await file.arrayBuffer()), assets);
  } catch (error) {
    throw new Error(error?.name === "PasswordException"
      ? "This PDF needs a password to open. Please save an unlocked copy or take photos of the pages."
      : "This PDF is damaged and will not open. Please send it again or use photos.");
  }
  const budget = (limit * 0.97 - 2000 * pdf.numPages) / pdf.numPages;
  if (budget < 45_000) throw new Error(`This PDF has ${pdf.numPages} pages and is too big to send in one go. Please split it into parts.`);
  const pages = [];
  for (let number = 1; number <= pdf.numPages; number += 1) {
    const page = await pdf.getPage(number);
    const { width, height } = page.getViewport({ scale: 1 });
    const edge = Math.min(2400, Math.max(width, height) * 200 / 72); // 200 dots per inch
    const canvas = await drawPage(page, edge / Math.max(width, height));
    const small = await shrink(canvas, canvas.width, canvas.height, budget, edge);
    pages.push({ jpeg: new Uint8Array(await small.blob.arrayBuffer()), pixels: [small.canvas.width, small.canvas.height], size: [width, height] });
    page.cleanup();
  }
  const blob = imagesToPdf(pages);
  if (blob.size >= limit) throw new Error("This PDF cannot be made small enough. Please split it into parts.");
  return blob;
}

/* Writes a minimal PDF with one JPEG per page. */
export function imagesToPdf(pages) {
  const encoder = new TextEncoder();
  const parts = [], offsets = [];
  let length = 0;
  const push = (chunk) => { const bytes = typeof chunk === "string" ? encoder.encode(chunk) : chunk; parts.push(bytes); length += bytes.length; };
  const object = (number, body) => { offsets[number] = length; push(`${number} 0 obj\n`); body(); push("\nendobj\n"); };
  push("%PDF-1.4\n");
  push(new Uint8Array([37, 226, 227, 207, 211, 10]));
  object(1, () => push("<< /Type /Catalog /Pages 2 0 R >>"));
  object(2, () => push(`<< /Type /Pages /Count ${pages.length} /Kids [${pages.map((_, i) => `${3 + i * 3} 0 R`).join(" ")}] >>`));
  pages.forEach(({ jpeg, pixels: [pw, ph], size: [w, h] }, i) => {
    const id = 3 + i * 3;
    const draw = `q ${w.toFixed(2)} 0 0 ${h.toFixed(2)} 0 0 cm /Im0 Do Q`;
    object(id, () => push(`<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${w.toFixed(2)} ${h.toFixed(2)}] /Resources << /XObject << /Im0 ${id + 2} 0 R >> >> /Contents ${id + 1} 0 R >>`));
    object(id + 1, () => push(`<< /Length ${draw.length} >>\nstream\n${draw}\nendstream`));
    object(id + 2, () => { push(`<< /Type /XObject /Subtype /Image /Width ${pw} /Height ${ph} /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length ${jpeg.length} >>\nstream\n`); push(jpeg); push("\nendstream"); });
  });
  const start = length, total = 3 + pages.length * 3;
  push(`xref\n0 ${total}\n0000000000 65535 f \n`);
  for (let n = 1; n < total; n += 1) push(`${String(offsets[n]).padStart(10, "0")} 00000 n \n`);
  push(`trailer\n<< /Size ${total} /Root 1 0 R >>\nstartxref\n${start}\n%%EOF\n`);
  return new Blob(parts, { type: "application/pdf" });
}
