// Each palette is one repeating strip of colour along a diagonal line.
// The head stays in the same position as its tail changes length or splits in two.
const size = 256;
const palettes = [
  [[0.57, '#88072e00'], [0.69, '#900d38aa'], [0.83, '#ce1045'], [0.94, '#ff536b'], [0.97, '#ad143400']],
  [[0.35, '#914c3200'], [0.57, '#aa5d3780'], [0.79, '#db8550'], [0.94, '#ffdc9c'], [0.97, '#e6a46400']],
  [[0.59, '#b4594400'], [0.69, '#f29b70'], [0.73, '#ea8d6000'], [0.79, '#e6804900'], [0.94, '#ffce92'], [0.97, '#ffb58600']]
];

export function createHatchTrails(dark) {
  const canvas = document.createElement('canvas');
  canvas.width = size;
  canvas.height = 1;
  const ctx = canvas.getContext('2d');
  const base = dark ? '#ab6a60' : '#a84738';
  ctx.fillStyle = base;
  ctx.fillRect(0, 0, size, 1);
  const restingColor = ctx.getImageData(0, 0, 1, 1).data;
  const colors = palettes.map(stops => {
    ctx.fillStyle = base;
    ctx.fillRect(0, 0, size, 1);
    const gradient = ctx.createLinearGradient(0, 0, size, 0);
    for (const [offset, color] of stops) gradient.addColorStop(offset, color);
    ctx.fillStyle = gradient;
    ctx.fillRect(0, 0, size, 1);
    return ctx.getImageData(0, 0, size, 1).data;
  });
  const image = new ImageData(size, size);
  const linePixels = [];
  const phaseOffsets = [];
  const mixed = new Uint8ClampedArray(size * 4);
  let spacing;

  function setSpacing(next) {
    spacing = next;
    linePixels.length = phaseOffsets.length = 0;
    image.data.fill(0);
    for (let y = 0; y < size; y++) {
      for (let x = 0; x < size; x++) {
        const diagonal = x + y + 1 - spacing / 2;
        const line = Math.round(diagonal / spacing);
        const distance = Math.abs(diagonal - line * spacing) / Math.SQRT2;
        const coverage = Math.min(1, 1.35 - distance);
        if (coverage <= 0) continue;
        const pixel = (y * size + x) * 4;
        image.data[pixel + 3] = Math.round(255 * coverage);
        // Wrap the line index so adjacent map tiles meet with the same colour.
        const index = line % (size / spacing);
        const stagger = 52 * Math.sin(index * 1.25) + 25 * Math.sin(index * 0.38);
        linePixels.push(pixel);
        phaseOffsets.push(Math.round(x + stagger));
      }
    }
  }

  return function render(zoom, elapsed) {
    const next = zoom < 11 ? 8 : zoom < 14 ? 16 : 32;
    if (spacing !== next) setSpacing(next);
    const phase = (elapsed / 6000) % 3;
    const index = Math.floor(phase);
    const from = colors[index], to = colors[(index + 1) % 3];
    // Hold each variant, then ease into the next over the final two seconds.
    const fraction = Math.max(0, (phase - index) * 3 - 2);
    const blend = fraction * fraction * (3 - 2 * fraction);
    const intensity = Math.min(1, elapsed / 1200);
    for (let i = 0; i < mixed.length; i++) {
      const color = from[i] + (to[i] - from[i]) * blend;
      const resting = restingColor[i % 4];
      mixed[i] = resting + (color - resting) * intensity;
    }
    const shift = Math.floor(elapsed * size / 6000) % size;
    for (let i = 0; i < linePixels.length; i++) {
      const src = ((phaseOffsets[i] - shift + size * 2) % size) * 4;
      const dst = linePixels[i];
      image.data[dst] = mixed[src];
      image.data[dst + 1] = mixed[src + 1];
      image.data[dst + 2] = mixed[src + 2];
    }
    return image;
  };
}
