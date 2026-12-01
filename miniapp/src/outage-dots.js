// Seamless tileable liquid halftone dot renderer for MapLibre fill-pattern layers.
// 384px at 1.5x pixelRatio = 256x256 CSS px tile: crisp micro-dots + wide seamless waves.
export const DOT_TILE_SIZE = 384;
export const DOT_TILE_RATIO = 1.5;

// Exact integer divisors of DOT_TILE_SIZE (384) -> CSS spacing = gap / 1.5
export const GAP_STEPS = [8, 12, 16, 24, 32, 48];

const STATIC_PHASE = 2.0;

// 100% 2π-periodic wave vectors across the tile (zero seams in any direction)
const DIRECTION_VECTORS = {
  e: [1, 0],
  se: [1, 1],
  s: [0, 1],
  sw: [-1, 1],
  w: [-1, 0],
  nw: [-1, -1],
  n: [0, -1],
  ne: [1, -1]
};

export function createDefaultOutageStyle() {
  return {
    light: {
      labelColor: '#9f1b2f',
      full: {
        gap: 8,
        dotSize: 0.4,
        minScale: 0,
        waveGain: 1,
        alphaMin: 0.24,
        alphaMax: 0.9,
        layerOpacity: 0.94,
        color1: '#d81c38',
        color2: '#f40101',
        colorMix: 0.65,
        direction: 'water',
        speed: 0.55,
        freq: 1,
        warp: 0.85,
        power: 1.75,
        tintColor: '#d4243e',
        tintOpacity: 0.11,
        lineColor: '#d4243e',
        lineWidth: 1.2,
        lineOpacity: 1,
        dashed: false,
        dashLen: 4,
        dashGap: 3
      },
      partial: {
        gap: 8,
        dotSize: 0.4,
        minScale: 0.22,
        waveGain: 1.25,
        alphaMin: 0.22,
        alphaMax: 0.76,
        layerOpacity: 0.9,
        color1: '#d81c38',
        color2: '#ee6c1e',
        colorMix: 0.6,
        direction: 'water',
        speed: 0.5,
        freq: 1,
        warp: 0.85,
        power: 1.75,
        tintColor: '#866a04',
        tintOpacity: 0.06,
        lineColor: '#f19a04',
        lineWidth: 1.2,
        lineOpacity: 0.9,
        dashed: true,
        dashLen: 3.2,
        dashGap: 2.6
      }
    },
    dark: {
      labelColor: '#ff9aa8',
      full: {
        gap: 8,
        dotSize: 0.4,
        minScale: 0.08,
        waveGain: 1,
        alphaMin: 0.34,
        alphaMax: 0.81,
        layerOpacity: 0.68,
        color1: '#ff304e',
        color2: '#f4f2f1',
        colorMix: 1.5,
        direction: 'water',
        speed: 0.8,
        freq: 4,
        warp: 2,
        power: 0.5,
        tintColor: '#e1243e',
        tintOpacity: 0.1,
        lineColor: '#ff4d66',
        lineWidth: 1.2,
        lineOpacity: 1,
        dashed: false,
        dashLen: 4,
        dashGap: 3
      },
      partial: {
        gap: 8,
        dotSize: 0.4,
        minScale: 0,
        waveGain: 0.95,
        alphaMin: 0.22,
        alphaMax: 0.78,
        layerOpacity: 0.92,
        color1: '#ff304e',
        color2: '#ff9a2a',
        colorMix: 0.6,
        direction: 'water',
        speed: 0.5,
        freq: 1,
        warp: 0.85,
        power: 1.75,
        tintColor: '#462d01',
        tintOpacity: 0.06,
        lineColor: '#bd7800',
        lineWidth: 1.2,
        lineOpacity: 0.9,
        dashed: true,
        dashLen: 3,
        dashGap: 2.6
      }
    }
  };
}

function parseHex(hex, fallback) {
  if (typeof hex !== 'string') return fallback;
  const clean = hex.trim().replace('#', '');
  if (!/^[0-9a-fA-F]{6}$/.test(clean)) return fallback;
  const n = parseInt(clean, 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

function snapGap(value) {
  let best = GAP_STEPS[0];
  let bestDiff = Infinity;
  for (const step of GAP_STEPS) {
    const diff = Math.abs(step - value);
    if (diff < bestDiff) {
      bestDiff = diff;
      best = step;
    }
  }
  return best;
}

export function createOutageDots(getConfig) {
  const canvas = document.createElement('canvas');
  canvas.width = DOT_TILE_SIZE;
  canvas.height = DOT_TILE_SIZE;
  const ctx = canvas.getContext('2d', {willReadFrequently: true});

  return function render(zoom, elapsedMs) {
    const cfg = getConfig();
    const regional = zoom < 9.2;
    const rawGap = snapGap(cfg.gap);
    const regionalIdx = Math.max(0, GAP_STEPS.indexOf(rawGap) - 1);
    const gap = regional ? GAP_STEPS[regionalIdx] : rawGap;

    const baseRadius = cfg.dotSize * DOT_TILE_RATIO * (regional ? 0.86 : 1);
    const speed = Math.max(0, cfg.speed);
    const t = elapsedMs === null ? STATIC_PHASE : STATIC_PHASE + elapsedMs * 0.001 * speed;

    const [r1, g1, b1] = parseHex(cfg.color1, [255, 48, 78]);
    const [r2, g2, b2] = parseHex(cfg.color2, [255, 154, 42]);
    const alphaMin = Math.max(0, Math.min(1, cfg.alphaMin));
    const alphaMax = Math.max(alphaMin, Math.min(1, cfg.alphaMax));
    const alphaSpan = alphaMax - alphaMin;
    const freq = Math.max(1, Math.min(4, Math.round(cfg.freq || 1)));
    const warpAmt = Math.max(0, cfg.warp ?? 0.85);
    const power = Math.max(0.4, cfg.power ?? 1.75);
    const colorMix = Math.max(0, cfg.colorMix ?? 0.65);
    const colorMixCap = Math.min(1, colorMix);
    const dir = cfg.direction || 'water';
    const vec = DIRECTION_VECTORS[dir];

    ctx.clearRect(0, 0, DOT_TILE_SIZE, DOT_TILE_SIZE);

    const count = DOT_TILE_SIZE / gap;
    const stepRad = (Math.PI * 2) / count;
    const halfOffset = stepRad * 0.5;

    for (let row = 0; row < count; row++) {
      const cy = (row + 0.5) * gap;
      const v = row * stepRad + halfOffset;
      const cosV = Math.cos(v - t * 0.6) * 0.55 * warpAmt;
      const w2Warp = Math.cos(v + t * 0.5) * 0.6 * warpAmt;

      for (let col = 0; col < count; col++) {
        const cx = (col + 0.5) * gap;
        const u = col * stepRad + halfOffset;

        let wave;
        if (vec) {
          const [kx, ky] = vec;
          const perp = -ky * u + kx * v;
          const warp = Math.sin(perp + t * 0.8) * warpAmt;
          const phase = freq * (kx * u + ky * v) - t * 2.1 + warp;
          wave = 0.5 + 0.5 * Math.sin(phase);
        } else {
          const warp = Math.sin(u + t * 0.75) * warpAmt + cosV;
          const w1 = Math.sin(freq * (u + v) - t * 2.0 + warp);
          const w2 = Math.sin(freq * (u - v) + t * 1.4 + w2Warp);
          wave = 0.5 + 0.5 * (w1 * 0.65 + w2 * 0.35);
        }

        const s = Math.pow(Math.max(0, Math.min(1, wave)), power);
        const radius = baseRadius * (cfg.minScale + s * cfg.waveGain);
        if (radius < 0.2) continue;

        const alpha = Math.min(1, alphaMin + s * alphaSpan);
        if (alpha < 0.01) continue;

        let mix = 0;
        if (colorMix > 0) {
          const raw = (0.5 + 0.5 * Math.sin(u - v + t * 0.65) + wave * colorMix) % 2;
          mix = Math.max(0, Math.min(1, (raw > 1 ? 2 - raw : raw) * colorMixCap));
        }

        const cr = Math.round(r1 + (r2 - r1) * mix);
        const cg = Math.round(g1 + (g2 - g1) * mix);
        const cb = Math.round(b1 + (b2 - b1) * mix);

        ctx.fillStyle = `rgba(${cr},${cg},${cb},${alpha.toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(cx, cy, radius, 0, Math.PI * 2);
        ctx.fill();
      }
    }

    return ctx.getImageData(0, 0, DOT_TILE_SIZE, DOT_TILE_SIZE);
  };
}
