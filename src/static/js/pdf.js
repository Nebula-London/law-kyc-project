/* Loads the bundled pdf.js only when a page needs it. */
let library;

export async function openPdf(data, assets) {
  if (!library) {
    library = await import(`${assets}pdf.min.mjs`);
    library.GlobalWorkerOptions.workerSrc = `${assets}pdf.worker.min.mjs`;
  }
  return library.getDocument({
    data, isEvalSupported: false, enableXfa: false,
    cMapUrl: `${assets}cmaps/`, cMapPacked: true, standardFontDataUrl: `${assets}standard_fonts/`, wasmUrl: `${assets}wasm/`,
  }).promise;
}

export async function drawPage(page, scale, rotation = 0) {
  const viewport = page.getViewport({ scale, rotation: (page.rotate + rotation) % 360 });
  const canvas = document.createElement("canvas");
  canvas.width = Math.ceil(viewport.width);
  canvas.height = Math.ceil(viewport.height);
  await page.render({ canvas, canvasContext: canvas.getContext("2d"), viewport, background: "#fff" }).promise;
  return canvas;
}
