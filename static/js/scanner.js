// Offline-capable Barcode Scanner helper (Live Camera + Photo Capture + Code-128B Canvas fallback)
(function (global) {
  const CODE128_PATTERNS = [
    "212222","222122","222221","121223","121322","131222","122213","122312","132212","221213",
    "221312","231212","112232","122132","122231","113222","123122","123221","223211","221132",
    "221231","213212","223112","312131","311222","321122","321221","312212","322112","322211",
    "212123","212321","232121","111323","131123","131321","112313","132113","132311","211313",
    "231113","231311","112133","112331","132131","113123","113321","133121","313121","211331",
    "231131","213113","213311","213131","311123","311321","331121","312113","312311","332111",
    "314111","221411","431111","111224","111422","121124","121421","141122","141221","112214",
    "112412","122114","122411","142112","142211","241211","221114","413111","241112","134111",
    "111242","121142","121241","114212","124112","124211","411212","421112","421211","212141",
    "214121","412121","111143","111341","131141","114113","114311","411113","411311","113141",
    "114131","311141","411131","211412","211214","211232","2331112"
  ];
  const PATTERN_MAP = {};
  CODE128_PATTERNS.forEach((p, idx) => { PATTERN_MAP[p] = idx; });

  function decodeCode128Row(gray, width, threshold) {
    // Convert row to runs of black (1) and white (0)
    const runs = [];
    let cur = gray[0] < threshold ? 1 : 0;
    let len = 1;
    for (let x = 1; x < width; x++) {
      const bit = gray[x] < threshold ? 1 : 0;
      if (bit === cur) {
        len++;
      } else {
        runs.push({ bit, len });
        cur = bit;
        len = 1;
      }
    }
    runs.push({ bit: cur, len });

    // Find Start B (104: "211214")
    for (let i = 0; i <= runs.length - 13; i++) {
      if (runs[i].bit !== 1) continue;
      const sum6 = runs[i].len + runs[i + 1].len + runs[i + 2].len + runs[i + 3].len + runs[i + 4].len + runs[i + 5].len;
      const unit = sum6 / 11;
      if (unit < 1) continue;
      const startPat = runs.slice(i, i + 6).map((r) => Math.max(1, Math.min(4, Math.round(r.len / unit)))).join("");
      if (PATTERN_MAP[startPat] !== 104) continue;

      const codes = [104];
      let pos = i + 6;
      while (pos + 6 <= runs.length) {
        const s = runs.slice(pos, pos + 6).reduce((a, r) => a + r.len, 0);
        const u = s / 11;
        const pat = runs.slice(pos, pos + 6).map((r) => Math.max(1, Math.min(4, Math.round(r.len / u)))).join("");
        const code = PATTERN_MAP[pat];
        if (code === undefined) break;
        if (code === 106) break;
        codes.push(code);
        pos += 6;
      }
      if (codes.length >= 3) {
        const check = codes[codes.length - 1];
        const dataCodes = codes.slice(1, -1);
        let sum = 104;
        dataCodes.forEach((c, idx) => { sum += c * (idx + 1); });
        if ((sum % 103) === check) {
          return dataCodes.map((c) => String.fromCharCode(c + 32)).join("");
        }
      }
    }
    return null;
  }

  function decodeCanvasCode128(canvas) {
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    const { width, height } = canvas;
    const imgData = ctx.getImageData(0, 0, width, height).data;
    const gray = new Uint8Array(width);
    // Sample horizontal scanlines across the image
    for (let yFrac = 0.25; yFrac <= 0.75; yFrac += 0.05) {
      const y = Math.floor(height * yFrac);
      let min = 255, max = 0;
      for (let x = 0; x < width; x++) {
        const idx = (y * width + x) * 4;
        const g = (imgData[idx] * 0.299 + imgData[idx + 1] * 0.587 + imgData[idx + 2] * 0.114) | 0;
        gray[x] = g;
        if (g < min) min = g;
        if (g > max) max = g;
      }
      if (max - min < 30) continue;
      const threshold = (min + max) / 2;
      const result = decodeCode128Row(gray, width, threshold);
      if (result) return result;
    }
    return null;
  }

  async function decodeImageSource(source) {
    if ("BarcodeDetector" in global) {
      try {
        const detector = new global.BarcodeDetector({
          formats: ["code_128", "ean_13", "ean_8", "upc_a", "upc_e", "code_39", "qr_code"]
        });
        const barcodes = await detector.detect(source);
        if (barcodes && barcodes.length > 0 && barcodes[0].rawValue) {
          return barcodes[0].rawValue;
        }
      } catch (e) {
        // Fallback below
      }
    }

    // Fallback: draw onto canvas and run Code-128B scanline decoder
    const canvas = document.createElement("canvas");
    const w = source.videoWidth || source.naturalWidth || source.width;
    const h = source.videoHeight || source.naturalHeight || source.height;
    if (!w || !h) return null;
    const maxW = 1200;
    const scale = w > maxW ? maxW / w : 1;
    canvas.width = Math.round(w * scale);
    canvas.height = Math.round(h * scale);
    canvas.getContext("2d").drawImage(source, 0, 0, canvas.width, canvas.height);
    return decodeCanvasCode128(canvas);
  }

  async function decodeImageFile(file) {
    return new Promise((resolve) => {
      const img = new Image();
      img.onload = async () => {
        const code = await decodeImageSource(img);
        URL.revokeObjectURL(img.src);
        resolve(code);
      };
      img.onerror = () => resolve(null);
      img.src = URL.createObjectURL(file);
    });
  }

  global.SanviScanner = {
    decodeImageSource,
    decodeImageFile
  };
})(window);
