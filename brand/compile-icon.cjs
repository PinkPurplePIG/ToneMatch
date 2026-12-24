/* Run with Node.js 24 and sharp 0.35.6: node compile-icon.cjs
 * Draw ToneMatch 04 from two outlines and the background tile. No network I/O.
 * Every PNG in the Windows icon starts from vector coordinates.
 */
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const sharp = require('sharp');
const sizes = [16, 20, 24, 28, 30, 32, 36, 40, 44, 48, 60, 64, 72, 80, 96, 128, 256];
function tile(transform, outline) {
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" width="256" height="256" role="img" aria-label="ToneMatch"><rect x="1" y="1" width="254" height="254" rx="56" fill="#191B1E" stroke="#383B3F" stroke-width="2"/><g fill="#FFD119" fill-rule="evenodd" transform="${transform}"><path d="${outline}"/></g></svg>`;
}
const small = tile("translate(36 51.8360655737705) scale(0.7540983606557377)", "M0 0H62L122 60 182 0H244V202H151V117H195V75H49V117H93V202H0Z");
const large = tile("translate(39 54.31967213114754) scale(0.7295081967213115)", "M0 0H67L122 55 177 0H244V202H146V112H192V78H52V112H98V202H0Z");

function hinted(svg, size) {
  // The original two paths use the same M H L H V sequence and symmetry.
  // Snap horizontal and vertical edges while keeping the V centered.
  const transform = svg.match(/translate\(([\d.]+) ([\d.]+)\) scale\(([\d.]+)\)/);
  const [tx, ty, scale] = transform.slice(1).map(Number);
  const shape = svg.match(/<path d="([^"]+)"/)[1];
  const points = shape.match(/\d+/g).map(Number);
  const axes = 'xyxxyxyxyxyxyxyxyx';
  if (points.length !== axes.length) throw new Error('Unexpected logo geometry');
  const grid = points.map((n, i) =>
    Math.round((n * scale + (axes[i] === 'x' ? tx : ty)) * size / 256));
  // At 20px the notch and crossbar would land on the same row.
  grid[12] = Math.max(grid[12], grid[4] + 1);
  let i = 0;
  const d = shape.replace(/\d+/g, () => String(grid[i++]));
  return svg.replace(shape, d).replace(transform[0], 'scale(' + (256 / size) + ')');
}

async function frame(size) {
  const factor = size <= 48 ? 16 : 8;
  const source = size <= 48 ? hinted(small, size) : large;
  const high = size * factor;
  const svg = source.replace('width="256" height="256"', 'width="' + high + '" height="' + high + '"');
  const raster = await sharp(Buffer.from(svg)).ensureAlpha().raw().toBuffer();
  if (raster.length !== high * high * 4) throw new Error('Unexpected render size');
  // Integrate subpixel coverage exactly over each device pixel. Weight RGB
  // by alpha so the rounded tile is clean over light and dark taskbars.
  const rgba = Buffer.alloc(size * size * 4);
  for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) {
    let r = 0, g = 0, b = 0, a = 0;
    for (let j = 0; j < factor; j++) {
      let p = 4 * ((y * factor + j) * high + x * factor);
      for (let i = 0; i < factor; i++, p += 4) {
        const coverage = raster[p + 3];
        r += raster[p] * coverage;
        g += raster[p + 1] * coverage;
        b += raster[p + 2] * coverage;
        a += coverage;
      }
    }
    const out = 4 * (y * size + x);
    if (a) {
      rgba[out] = Math.round(r / a);
      rgba[out+1] = Math.round(g / a);
      rgba[out+2] = Math.round(b / a);
      rgba[out+3] = Math.round(a / (factor * factor));
    }
  }
  return sharp(rgba, {raw: {width: size, height: size, channels: 4}})
    .png({compressionLevel: 9, palette: false}).toBuffer();
}

async function main() {
  const directory = Buffer.alloc(6 + 16 * sizes.length);
  directory.writeUInt16LE(1, 2);
  directory.writeUInt16LE(sizes.length, 4);
  const chunks = [directory];
  let offset = directory.length;
  for (const [i, size] of sizes.entries()) {
    const png = await frame(size);
    const p = 6 + i * 16;
    directory[p] = directory[p + 1] = size & 255;
    directory.writeUInt16LE(1, p + 4);
    directory.writeUInt16LE(32, p + 6);
    directory.writeUInt32LE(png.length, p + 8);
    directory.writeUInt32LE(offset, p + 12);
    chunks.push(png);
    offset += png.length;
  }
  fs.writeFileSync(path.join(__dirname, 'ToneMatch.ico'), Buffer.concat(chunks));
}
main().catch(error => { console.error(error); process.exitCode = 1; });
