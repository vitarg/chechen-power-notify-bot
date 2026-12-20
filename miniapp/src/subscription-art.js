const icons = {
  plus:'M5 12h14M12 5v14', minus:'M5 12h14', check:'m4 12 5 5L20 6',
  close:'m6 6 12 12M6 18 18 6', next:'m9 5 7 7-7 7', back:'m15 5-7 7 7 7',
  search:'M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0Zm-2.2 5.3L21 21',
  bell:'M9 19.8q3 3.8 6 0M5.5 9.5a6.5 6.5 0 0 1 13 0c0 3 1 4.7 2 6.2.6.9-.1 1.8-1 1.8h-15c-1 0-1.6-.9-1-1.8 1-1.5 2-3.2 2-6.2ZM12 2v1',
  map:'m2.5 5 6-2.5 7 2.5 6-2.5V19l-6 2.5-7-2.5-6 2.5ZM8.5 2.5V19m7-14v16.5',
  settlement:'M19.5 10c0 5.3-7.5 12-7.5 12S4.5 15.3 4.5 10a7.5 7.5 0 1 1 15 0ZM15 10a3 3 0 1 1-6 0 3 3 0 1 1 6 0Z',
  district:'M3 8V5a2 2 0 0 1 2-2h3m8 0h3a2 2 0 0 1 2 2v3M3 16v3a2 2 0 0 0 2 2h3m8 0h3a2 2 0 0 0 2-2v-3M7 16h10m-9 0V8l5-1v9m0-6h3v6',
  street:'M12 2v2m0 12v6M3 4h15l3 3-3 3H3Zm18 9H6l-3 3 3 3h15Z',
  zone:'M12 2v3m0 14v3M2 12h3m14 0h3M20 12a8 8 0 1 1-16 0 8 8 0 1 1 16 0Zm-5 0a3 3 0 1 1-6 0 3 3 0 1 1 6 0Z',
  clock:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 6.5V12l3.5 2',
  sun:'M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0ZM12 1.5V4m0 16v2.5M1.5 12H4m16 0h2.5M4.6 4.6l1.8 1.8m11.2 11.2 1.8 1.8m0-14.8-1.8 1.8M6.4 17.6l-1.8 1.8',
  moon:'M20.8 14.5A9 9 0 0 1 9.5 3.2 9.1 9.1 0 1 0 20.8 14.5Z',
  trash:'M3 6h18M9 6V3h6v3M5.5 6l1 14a1 1 0 0 0 1 1h9a1 1 0 0 0 1-1l1-14M10 10v7m4-7v7',
  info:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 11v5m0-8.8v.4',
  bolt:'M13.5 2 4 14h7l-.5 8L20 10h-7Z',
};
export function icon(name, size = 22, w = 1.85) {
  const template = document.createElement('template');
  template.innerHTML = `<svg class="ico" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${icons[name]}"/></svg>`;
  return template.content.firstChild;
}

// Опоры и провода в перспективе. Над левой частью хребта остаётся место для текста.
function landscape(){
  const tower=(x,y,k)=>`<g transform="translate(${x} ${y}) scale(${k})" fill="none" stroke="var(--wire)" stroke-linejoin="round" stroke-linecap="round">
    <path d="M-14 84-6 54-3.5 31-3 10 0 0 3 10 3.5 31 6 54 14 84M-3 10h6M-4 30h8M-5 43h10M-6 54h12M-9 66H9M-12 77h24" stroke-width="1.45"/>
    <path d="M-3 10 3 20-4 30 5 43-6 54 9 66-12 77 14 84M3 10-3 20 4 30-5 43 6 54-9 66 12 77-14 84" stroke-width="1.1"/>
    <path d="M-3 9-14 16H14L3 9M-4 20-17 28H17L4 20M-5 32-20 40H20L5 32M-12 16l3-3 2 3 4-6m15 6-3-3-2 3-4-6M-14 28l4-4 3 4 3-7m18 7-4-4-3 4-3-7M-17 40l4-4 3 4 5-7m22 7-4-4-3 4-5-7" stroke-width="1.05"/>
    <path d="M-13 16v4m26-4v4M-16 28v4m32-4v4M-19 40v4m38-4v4" stroke-width="1.65"/>
  </g>`;
  const forest=Array.from({length:67},(_,i)=>{
    const x = i * 5.5 + (i * 11 % 3);
    const y = 102 + Math.sin(x / 73) * 5 - Math.max(0, x - 288) * .11;
    const h = 3 + ((i * 17 + i * i) % 11);
    return `M${x} ${y.toFixed(1)}l2 -${h} 2 ${h}v10h-4Z`;
  }).join('');
  return `<svg class="scene" viewBox="0 0 358 110" aria-hidden="true">
    <g fill="var(--sun)">
      <circle cx="254" cy="51" r="37" opacity=".14"/>
      <circle cx="254" cy="51" r="28" opacity=".2"/>
      <circle cx="254" cy="51" r="19"/>
    </g>
    <g class="night" fill="#fff3d4"><circle cx="256" cy="49" r="3" opacity=".6"/><path d="m219 21 1 3 3 1-3 1-1 3-1-3-3-1 3-1Zm113-10 .9 2.4 2.3.8-2.3.8-.9 2.4-.8-2.4-2.4-.8 2.4-.8Z"/>
      <circle cx="240" cy="13" r="1"/><circle cx="276" cy="23" r=".9"/><circle cx="192" cy="9" r=".85"/><circle cx="289" cy="8" r="1"/><circle cx="207" cy="45" r="1"/><circle cx="346" cy="31" r="1.15"/></g>
      <path class="day" d="M201 46q3-1 6 2 1-3 5-4m-23 13q3-1 5 2 1-3 4-3m18-22q2 0 4 2 2-3 5-2" stroke="#755446" stroke-width="1.25" fill="none" stroke-linecap="round"/>
    <path d="M12 69h61m-35-5h18m47 5h23m82-8h27m-6-4h13m30-13h30m18-6h38" fill="none" stroke="var(--air)" stroke-width="2" opacity=".7" stroke-linecap="round"/>
    <path fill="var(--ridge)" d="m0 79 24 5 17-3 19 5 19-4 18 2 32-10 11 2 11-6 23 10 29-8 12-6 8 1 19-15 15 9 9-4 12 6 13-7 11 1 22-10 8 4 26-11V110H0Z"/>
    <path fill="var(--snow)" opacity=".8" d="m201 73 14-7 8 1 19-15 15 9 9-4 12 6-11-2 4 5-12-2-9-5 3 5-10-6-8 7 1-4-10 9-11-1ZM118 78l11-4 11 2 11-6 16 7-16-3-6 5-6-1-8-1Z"/>
    <path fill="var(--hills)" d="M0 86 33 83 77 94 118 80 137 84 162 89 191 80 214 77 237 70 255 74 280 66 300 71 332 60 358 55V110H0Z"/>
    <path fill="var(--wood)" d="M0 86 27 89 59 96 87 90 114 92 141 87 186 96 206 90 246 82 268 83 295 75 331 74 358 62V110H0Z"/>
    <g fill="none" stroke="var(--wire)" stroke-width=".79" opacity=".87">
      <path d="M48 80Q108 101 165 82Q226 91 292 34Q327 47 361 27M49 83Q113 106 164 86Q235 97 289 46Q324 58 362 37M50 86Q103 109 163 89Q224 104 286 58Q323 71 362 51"/>
      <path d="M173 82Q248 89 318 34Q340 41 361 23M174 86Q247 96 321 46Q342 52 362 34M175 89Q250 104 324 58Q342 65 363 47"/>
    </g>
    ${tower(45,75,.25)}${tower(169,76,.31)}${tower(305,14,1)}
    <g fill="var(--front)">
      <path d="M0 93Q39 97 72 102T138 100Q157 96 190 101T250 96L288 92 307 94 337 84 358 80V110H0Z"/>
      <path d="${forest}"/>
    </g>
  </svg>`;
}

const scene = document.createElement('template');
scene.innerHTML = landscape();

export function scenery() {
  return scene.content.cloneNode(true);
}
