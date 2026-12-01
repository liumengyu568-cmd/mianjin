import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const css = readFileSync(new URL('../web_v3/styles.css', import.meta.url), 'utf8');
const html = readFileSync(new URL('../web_v3/index.html', import.meta.url), 'utf8');
const rule = selector => css.slice(css.indexOf(selector + ' {')).split('}')[0];
const value = (source, property) => Number(source.match(new RegExp(`(?:^|[;{])\\s*${property}:\\s*(-?[\\d.]+)%`))[1]);

test('every toast keyframe remains inserted; fixed lip clips every descending frame', () => {
  const bread = rule('.bread');
  const height = 1448 * value(bread, 'width') / 100 * 1312 / 1199;
  const top = 1086 * value(bread, 'top') / 100;
  const shifts = [...css.matchAll(/translateY\((-?[\d.]+)%\)/g)].map(m => Number(m[1]) / 100);
  const contour = rule('.bread-window').match(/polygon\(([^)]+)\)/)[1].split(',').map(p => p.trim().split(/\s+/).map(parseFloat));
  // Surveyed inner front lip: x=420…1057, y=229…158 on the source asset.
  for (const [x, y] of contour.filter(([x, y]) => x >= 29 && x <= 73 && y > 0)) {
    assert.ok(Math.abs(y * 10.86 - (276 - x * 14.48 * .111)) < 6, 'clip must track the inner lip');
  }
  const lipBottom = Math.max(...contour.map(([, y]) => y * 10.86));
  for (let i = 0; i <= 100; i++) {
    const shift = Math.min(...shifts) + (Math.max(...shifts) - Math.min(...shifts)) * i / 100;
    // A large overlap prevents the slice lifting fully out even at overshoot.
    assert.ok(top + height * (1 + shift) > lipBottom + 200);
  }
  assert.ok(!rule('.bread-window').includes('transform:'), 'occlusion must stay fixed while bread moves');
  assert.equal((html.match(/class="bread-window"/g) || []).length, 2, 'main and mini use the same occlusion');
});

test('lever stem follows the slanted rail with clearance at both endpoints', () => {
  const lever = rule('.lever');
  const [, lx, dx] = lever.match(/left: calc\(([\d.]+)% - var\(--lever-travel\) \* ([\d.]+)%\)/).map(Number);
  const [, ty, dy] = lever.match(/top: calc\(([\d.]+)% \+ var\(--lever-travel\) \* ([\d.]+)%\)/).map(Number);
  const width = 1448 * value(lever, 'width') / 100;
  for (let i=0; i<=100; i++) {
    const t=i/100;
    const x=1448*(lx-dx*t)/100 + width*2088/2172;
    const y=1086*(ty+dy*t)/100 + width/3*0.5;
    const railX=254+(239-254)*(y-355)/(577-355);
    assert.ok(Math.abs(x-railX)<2, `stem misses rail at ${t}`);
    assert.ok(y>=348 && y<=585, 'stem must remain inside rail endpoints');
  }
});
