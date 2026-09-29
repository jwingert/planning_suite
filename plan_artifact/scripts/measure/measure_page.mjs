#!/usr/bin/env node
// measure_page: score a plan-review page (plan_artifact skill) in headless Chromium over CDP.
//   node measure_page.mjs PAGE.html OUT_DIR   ->  OUT_DIR/measure.json, measure.md, *.png
// The page is served the way the claude.ai artifact host serves it (wrapper doctype/head/body),
// the pinned mermaid is fulfilled from the local node_modules copy, and every rule in
// SKILL.md "Text limits" + references/page_design.md "Measure checks" becomes one check.
// Exit code 0 once the page is scored; 2 on a usage error or a missing dep (node modules,
// Chromium, Pillow). The last line printed after scoring is `PASS n/N · words W · height H screens`.
import { readFileSync, writeFileSync, mkdirSync, existsSync } from 'node:fs';
import http from 'node:http';
import { spawn, spawnSync } from 'node:child_process';
import { createRequire } from 'node:module';
import path from 'node:path';
import { homedir } from 'node:os';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
// measure deps (undici, mermaid): $MEASURE_NODE_MODULES, else ~/.cache/plan_artifact/node_modules,
// else node_modules next to this file (README: install once)
const NM_CANDIDATES = process.env.MEASURE_NODE_MODULES ? [process.env.MEASURE_NODE_MODULES]
  : [path.join(homedir(), '.cache', 'plan_artifact', 'node_modules'), path.join(HERE, 'node_modules')];
const NM = NM_CANDIDATES.find(d => existsSync(path.join(d, 'undici')) && existsSync(path.join(d, 'mermaid')));
if (!NM) {
  console.log(`measure deps not found in ${NM_CANDIDATES.join(' or ')}; install once: ` +
    `mkdir -p ~/.cache/plan_artifact && cp ${path.join(HERE, 'package.json')} ~/.cache/plan_artifact/ && ` +
    'cd ~/.cache/plan_artifact && npm install');
  process.exit(2);
}
const require = createRequire(import.meta.url);
const { WebSocket } = require(path.join(NM, 'undici'));
const MERMAID_JS = path.join(NM, 'mermaid/dist/mermaid.min.js');
const MERMAID_VER = JSON.parse(readFileSync(path.join(NM, 'mermaid/package.json'), 'utf8')).version;
const onPath = names => {
  for (const d of (process.env.PATH || '').split(path.delimiter)) {
    for (const n of names) { const p = path.join(d, n); if (d && existsSync(p)) return p; }
  }
  return names[0];
};
const CHROMIUM = process.env.MEASURE_CHROMIUM || onPath(['chromium', 'chromium-browser', 'google-chrome', 'google-chrome-stable']);
const PYTHON = process.env.MEASURE_PYTHON || 'python3';    // needs Pillow for color_profile.py
const PROFILE = '/tmp/measure-page-chrome-profile';   // one run at a time; a snap chromium sees its own /tmp
const READY_CAP_MS = 20000;
const FULL_CAP_PX = 16000;
const ALLOWED_HOSTS = ['fonts.googleapis.com', 'fonts.gstatic.com', 'cdnjs.cloudflare.com'];
const PINNED_MERMAID = /^https:\/\/cdn\.jsdelivr\.net\/npm\/mermaid@[^/]+\/dist\/mermaid\.min\.js(\?.*)?$/;

const [pagePath, outDir] = process.argv.slice(2);
if (!pagePath || !outDir) { console.log('usage: node measure_page.mjs PAGE.html OUT_DIR'); process.exit(2); }
// color_profile.py needs Pillow: check before a browser starts
const pil = spawnSync(PYTHON, ['-c', 'import PIL'], { encoding: 'utf8' });
if (pil.status !== 0) {
  console.log(`measure deps: ${PYTHON} cannot import Pillow (${pil.error ? pil.error.code : 'exit ' + pil.status}); ` +
    `install it (${PYTHON} -m pip install pillow) or set MEASURE_PYTHON to a python that has it`);
  process.exit(2);
}
mkdirSync(outDir, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));

// ───────────────────────── in-page library (serialized into the page) ─────────────────────────
function installLib() {
  if (window.__measure) return true;
  const MARK = '\u0001';                      // one rendered <code> run = one word
  const cs = el => getComputedStyle(el);
  const shown = el => {
    try { if (!el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) return false; } catch (e) { /* old engines */ }
    const r = el.getBoundingClientRect();
    return r.width > 1 && r.height > 1;
  };
  const inClosedDetails = el => {
    for (let d = el.closest('details'); d; d = d.parentElement && d.parentElement.closest('details')) {
      if (!d.open) { const s = d.querySelector(':scope > summary'); if (!s || !s.contains(el)) return true; }
    }
    return false;
  };
  const inClosedPopover = el => { const p = el.closest('[popover]'); return !!p && !p.matches(':popover-open'); };
  const blockOf = el => {
    for (let n = el; n && n !== document.body; n = n.parentElement) {
      const d = cs(n).display; if (!d.startsWith('inline') && d !== 'contents') return n;
    }
    return document.body;
  };
  const boxOf = el => {   // nearest box that is not plain inline: text in different boxes never glues
    for (let n = el; n && n !== document.body; n = n.parentElement) {
      const d = cs(n).display; if (d !== 'inline' && d !== 'contents') return n;
    }
    return document.body;
  };
  const tokens = s => {
    let n = 0;
    for (const tok of s.split(/\s+/)) {
      if (!tok) continue;
      if (tok.includes(MARK)) { n += 1; continue; }
      if (/^#\d+$/.test(tok)) continue;             // #n task chips count 0
      if (/[\p{L}\p{N}]/u.test(tok)) n += 1;         // `·` `→` `|` `—` and bare punctuation count 0
    }
    return n;
  };
  const newAcc = () => ({ s: '', box: null, codes: new Set() });
  const push = (acc, t, el, forceSpace) => {
    const data = t.data;
    if (!/\S/.test(data)) { acc.s += ' '; return; }
    const code = el.closest('code');
    const box = forceSpace ? null : boxOf(el);
    const sep = (forceSpace || (acc.box && box !== acc.box)) ? ' ' : '';
    acc.box = box;
    if (code) { if (acc.codes.has(code)) return; acc.codes.add(code); acc.s += sep + ' ' + MARK + ' '; return; }
    acc.s += sep + data;
  };
  const SKIP = 'script,style,noscript,template,title';
  const textAcc = (root, { space = false } = {}) => {
    const acc = newAcc();
    const rootInSvg = !!(root.closest && root.closest('svg'));
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let t = w.nextNode(); t; t = w.nextNode()) {
      const el = t.parentElement; if (!el || el.closest(SKIP)) continue;
      const p = el.closest('[popover]'); if (p && p !== root && root.contains(p)) continue;   // nested popups
      const svg = !!el.closest('svg');
      if (svg && !rootInSvg) continue;                                                      // icon svgs inside labels
      push(acc, t, el, space || svg);
    }
    return acc;
  };
  const wordsIn = (root, o) => tokens(textAcc(root, o).s);
  const pretty = s => s.replace(/\u0001/g, '`c`').replace(/\s+/g, ' ').trim();
  const joined = el => { const a = []; const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT); for (let t = w.nextNode(); t; t = w.nextNode()) { if (t.parentElement && t.parentElement.closest('style,script')) continue; a.push(t.data); } return a.join(' ').replace(/\s+/g, ' ').trim(); };
  const snippet = (el, n = 160) => ((el instanceof HTMLElement ? el.innerText : joined(el)) || '').replace(/\s+/g, ' ').trim().slice(0, n);
  const sel = el => {
    const parts = [];
    for (let n = el; n && n.nodeType === 1 && n !== document.body && parts.length < 5; n = n.parentElement) {
      let s = n.tagName.toLowerCase();
      if (n.id) { parts.unshift(s + '#' + CSS.escape(n.id)); break; }
      const dm = n.getAttribute('data-m');
      if (dm) s += `[data-m="${dm}"]`;
      else if (n.classList && n.classList.length) s += '.' + [...n.classList].slice(0, 2).map(c => CSS.escape(c)).join('.');
      const p = n.parentElement;
      if (p) { const sib = [...p.children].filter(c => c.tagName === n.tagName); if (sib.length > 1) s += `:nth-of-type(${sib.indexOf(n) + 1})`; }
      parts.unshift(s);
    }
    return parts.join(' > ');
  };
  // Text nodes a reader can see now (folds closed, popups closed). Whitespace-only nodes are
  // returned flagged so callers can keep word separation without paying for style lookups.
  const visibleText = ({ svg = false, verbatim = false } = {}) => {
    const out = []; const vis = new Map();
    const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let t = w.nextNode(); t; t = w.nextNode()) {
      const el = t.parentElement; if (!el) continue;
      if (!/\S/.test(t.data)) { out.push({ t, el, ws: true }); continue; }
      if (el.closest(SKIP)) continue;
      const inS = !!el.closest('svg');
      if (inS && !svg) continue;
      if (!verbatim && el.closest('[data-m="verbatim"]')) continue;
      let v = vis.get(el);
      if (v === undefined) { v = !inClosedDetails(el) && !inClosedPopover(el) && shown(el); vis.set(el, v); }
      if (v) out.push({ t, el, ws: false, svg: inS });
    }
    return out;
  };
  const svgScale = el => {
    const g = (el instanceof SVGGraphicsElement) ? el : el.closest('foreignObject');
    if (!g || !g.getScreenCTM) return 1;
    const m = g.getScreenCTM(); if (!m) return 1;
    return Math.sqrt(Math.abs(m.a * m.d - m.b * m.c)) || 1;
  };
  // colors: rgb()/rgba() parsed directly, anything else (color(srgb …), oklch, …) through a 1px canvas
  const cvs = document.createElement('canvas'); cvs.width = cvs.height = 1;
  const ctx = cvs.getContext('2d', { willReadFrequently: true });
  const cc = new Map();
  const rgba = str => {
    if (cc.has(str)) return cc.get(str);
    let v; const m = str.match(/^rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)(?:\s*[,/]\s*([\d.]+%?))?\s*\)$/);
    if (m) { let a = m[4] === undefined ? 1 : (m[4].endsWith('%') ? parseFloat(m[4]) / 100 : +m[4]); v = [+m[1], +m[2], +m[3], a]; }
    else { ctx.clearRect(0, 0, 1, 1); ctx.fillStyle = 'rgba(0,0,0,0)'; ctx.fillStyle = str; ctx.fillRect(0, 0, 1, 1); const d = ctx.getImageData(0, 0, 1, 1).data; v = [d[0], d[1], d[2], d[3] / 255]; }
    cc.set(str, v); return v;
  };
  const over = (top, bot) => { const a = top[3]; return [top[0] * a + bot[0] * (1 - a), top[1] * a + bot[1] * (1 - a), top[2] * a + bot[2] * (1 - a), 1]; };
  const lum = c => { const f = x => { x /= 255; return x <= 0.04045 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4); }; return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]); };
  const ratio = (a, b) => { const la = lum(a), lb = lum(b); return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05); };
  const hex = c => '#' + c.slice(0, 3).map(x => Math.round(x).toString(16).padStart(2, '0')).join('');
  const bgOf = (el, dark) => {
    const layers = [];
    for (let n = el; n; n = n.parentElement) { const c = rgba(cs(n).backgroundColor); if (c[3] > 0) { layers.push(c); if (c[3] >= 1) break; } }
    let out = (layers.length && layers[layers.length - 1][3] >= 1) ? layers.pop() : rgba(cs(document.body).backgroundColor);
    if (out[3] < 1) out = over(out, dark ? [18, 18, 18, 1] : [255, 255, 255, 1]);
    for (let i = layers.length - 1; i >= 0; i--) out = over(layers[i], out);
    return out;
  };
  const opacityOf = el => { let o = 1; for (let n = el; n; n = n.parentElement) o *= parseFloat(cs(n).opacity); return o; };
  const dur = s => s.split(',').map(x => { x = x.trim(); return x.endsWith('ms') ? parseFloat(x) / 1000 : parseFloat(x) || 0; });
  const hasLetters = s => /[\p{L}\p{N}]/u.test(s);
  const EMO = /\p{Extended_Pictographic}|\p{Emoji_Presentation}|\p{Regional_Indicator}/gu;
  const emojiIn = (s) => {
    const out = [];
    for (const m of s.matchAll(EMO)) {
      const cp = m[0].codePointAt(0); const vs16 = s[m.index + m[0].length] === '️';
      if (!vs16 && (cp === 0x24D8 || cp === 0x2139 || (cp >= 0x2190 && cp <= 0x21FF))) continue;   // ⓘ, ℹ, arrows
      out.push({ ch: m[0], cp: 'U+' + cp.toString(16).toUpperCase().padStart(4, '0'), ctx: s.slice(Math.max(0, m.index - 30), m.index + 30).replace(/\s+/g, ' ') });
    }
    return out;
  };

  const M = {};
  M.words = (el, o) => wordsIn(el, o);

  // Everything measured on the page as it stands (no interaction).
  M.analyze = (opt) => {
    const res = {};
    const fold = opt.fold || 900;
    const hooks = !!document.querySelector('[data-m]');
    res.hooks = hooks;

    // 1. blocks + visible words (HTML text only, verbatim excluded)
    if (opt.blocks) {
      const blocks = new Map(); let last = null;
      for (const it of visibleText({ svg: false, verbatim: false })) {
        if (it.ws) { if (last) last.s += ' '; continue; }
        const b = blockOf(it.el);
        let acc = blocks.get(b); if (!acc) blocks.set(b, acc = newAcc());
        push(acc, it.t, it.el, false); last = acc;
      }
      let words = 0; const big = []; let nBlocks = 0, longest = 0, longestText = '';
      for (const [b, acc] of blocks) {
        const n = tokens(acc.s); if (!n) continue;
        nBlocks++; words += n;
        if (n > longest) { longest = n; longestText = pretty(acc.s).slice(0, 160); }
        if (n > 25) big.push({ n, text: pretty(acc.s).slice(0, 160), selector: sel(b) });
      }
      big.sort((a, b) => b.n - a.n);
      res.blocks = { visibleWords: words, blocks: nBlocks, over25: big.length, longest, longestText, offenders: big.slice(0, 10) };
    }

    // text-bearing visible elements (HTML + SVG), used by type sizes, emoji and contrast
    const vt = visibleText({ svg: true, verbatim: true }).filter(x => !x.ws);
    if (opt.sizes) {
      const sizes = new Map(); const seen = new Set();
      for (const it of vt) {
        if (seen.has(it.el) || !hasLetters(it.t.data)) continue; seen.add(it.el);
        const px = parseFloat(cs(it.el).fontSize) * (it.svg ? svgScale(it.el) : 1);
        const k = Math.round(px * 2) / 2;
        let s = sizes.get(k); if (!s) sizes.set(k, s = { px: k, elements: 0, svg: 0, example: snippet(it.el, 60), selector: sel(it.el) });
        s.elements++; if (it.svg) s.svg++;
      }
      res.sizes = [...sizes.values()].sort((a, b) => b.elements - a.elements);
    }
    if (opt.emoji) {
      const found = [];
      const seen = new Set();
      for (const it of vt) { for (const e of emojiIn(it.t.data)) found.push({ ...e, selector: sel(it.el) }); }
      for (const p of document.querySelectorAll('[popover]')) { if (seen.has(p)) continue; seen.add(p); for (const e of emojiIn(p.textContent)) found.push({ ...e, selector: sel(p) }); }
      res.emoji = found;
    }
    if (opt.contrast) {
      const els = []; const seen = new Set();
      for (const it of vt) { if (it.svg || seen.has(it.el) || !hasLetters(it.t.data)) continue; seen.add(it.el); els.push(it.el); }
      const step = Math.max(1, els.length / 400); const sample = [];
      for (let i = 0; i < els.length && sample.length < 400; i += step) sample.push(els[Math.floor(i)]);
      const bad = []; let min = Infinity, minAt = null;
      for (const el of sample) {
        const st = cs(el); const bg = bgOf(el, opt.dark);
        const c = rgba(st.color); const fg = over([c[0], c[1], c[2], c[3] * opacityOf(el)], bg);
        const r = ratio(fg, bg); const px = parseFloat(st.fontSize); const wt = parseInt(st.fontWeight, 10) || 400;
        const large = px >= 24 || (px >= 18.66 && wt >= 700); const need = large ? 3 : 4.5;
        if (r < min) { min = r; minAt = el; }
        if (r < need) bad.push({ ratio: +r.toFixed(2), need, fg: hex(fg), bg: hex(bg), px, text: snippet(el, 60), selector: sel(el) });
      }
      bad.sort((a, b) => a.ratio - b.ratio);
      res.contrast = { sampled: sample.length, of: els.length, min: isFinite(min) ? +min.toFixed(2) : null, minText: minAt ? snippet(minAt, 60) : '', failing: bad.length, offenders: bad.slice(0, 10) };
    }
    if (opt.motion) {
      const lim = opt.reduced ? 0 : 0.12;
      const anims = document.getAnimations().map(a => ({ kind: a.constructor.name, name: a.animationName || a.transitionProperty || '', selector: a.effect && a.effect.target ? sel(a.effect.target) : '' }));
      const trans = [], declared = [];
      for (const el of document.querySelectorAll('body *')) {
        const st = cs(el);
        const tmax = Math.max(...dur(st.transitionDuration));
        const an = st.animationName !== 'none' && Math.max(...dur(st.animationDuration)) > 0;
        if (tmax <= lim && !an) continue;
        if (!shown(el)) continue;
        if (tmax > lim) trans.push({ seconds: tmax, property: st.transitionProperty, selector: sel(el), text: snippet(el, 50) });
        if (an) declared.push({ name: st.animationName, selector: sel(el), text: snippet(el, 50) });
      }
      res.motion = { animations: anims.length, animationList: anims.slice(0, 10), transitions: trans.length, transitionList: trans.slice(0, 10), declared: declared.length, declaredList: declared.slice(0, 10) };
    }
    if (opt.firstScreen) {
      // `roadmap`, `asked` and `progress` are optional: checked only when the page has them
      const need = { roadmap: '[data-m="roadmap"]', headline: '[data-m="headline"]', asked: '[data-m="asked"]', tiles: '[data-m="tiles"]', progress: '[data-m="progress"]', needs: '[data-m="needs"]', phases: '[data-m="phases"]' };
      const optional = new Set(['roadmap', 'asked', 'progress']);
      const out = { missing: [], below: [], tiles: null, bottoms: {} };
      for (const [k, q] of Object.entries(need)) {
        const el = document.querySelector(q);
        if (!el) { if (!optional.has(k)) out.missing.push(k); continue; }
        const r = el.getBoundingClientRect(); const bottom = Math.round(r.bottom + scrollY);
        out.bottoms[k] = bottom;
        if (bottom > fold || r.height === 0) out.below.push({ k, bottom, selector: sel(el) });
        if (k === 'tiles') out.tiles = el.querySelectorAll('[data-m="tile"]').length;
      }
      res.firstScreen = out;
    }
    if (opt.limits) {
      const lim = (q, max, o = {}) => {
        const els = [...document.querySelectorAll(q)]; const bad = []; let mx = 0;
        for (const el of els) {
          const n = wordsIn(el, o); mx = Math.max(mx, n);
          if (n > max) bad.push({ n, text: o.space ? joined(el).slice(0, 120) : pretty(textAcc(el, o).s).slice(0, 120), selector: sel(el) });
        }
        bad.sort((a, b) => b.n - a.n);
        return { count: els.length, max: mx, failing: bad.length, offenders: bad.slice(0, 10) };
      };
      const figs = [...document.querySelectorAll('figure[data-m="diagram"]')];
      res.limits = {
        headline: lim('[data-m="headline"]', 8),
        titles: lim('[data-m="title"]', 8),
        labels: lim('[data-m="label"]', 10),
        bc: lim('[data-m="bc-old"], [data-m="bc-new"]', 6),
        nodes: lim('figure[data-m="diagram"] g.node', 4, { space: true }),
        edges: lim('figure[data-m="diagram"] .edgeLabel', 3, { space: true }),
        figures: figs.length,
      };
      // every ARCHITECTURE diagram node carries an ⓘ (data-info naming an existing popover);
      // workflow / build diagrams carry none. Scope: data-kind="architecture"; without data-kind,
      // every diagram figure that is not inside a section whose id / heading mentions "workflow".
      const kinded = figs.some(f => f.hasAttribute('data-kind'));
      const archFigs = kinded ? figs.filter(f => f.getAttribute('data-kind') === 'architecture') : figs.filter(f => {
        const sec = f.closest('section'); if (!sec) return true;
        const h = sec.querySelector('h1,h2,h3,[data-m="title"]');
        return !`${sec.id} ${h ? h.id + ' ' + h.textContent : ''}`.toLowerCase().includes('workflow');
      });
      const nodes = archFigs.flatMap(f => [...f.querySelectorAll('g.node')]);
      const noInfo = [];
      for (const n of nodes) {
        const host = n.closest('[data-info]') || n.querySelector('[data-info]');
        const id = host && host.getAttribute('data-info');
        const pop = id && document.getElementById(id);
        if (!pop || !pop.hasAttribute('popover')) noInfo.push({ text: joined(n).slice(0, 60), id: id || '', selector: sel(n) });
      }
      res.nodeInfo = { nodes: nodes.length, missing: noInfo.length, figures: archFigs.length, allFigures: figs.length,
        allNodes: document.querySelectorAll('figure[data-m="diagram"] g.node').length, via: kinded ? 'data-kind' : 'no data-kind: all but workflow sections', offenders: noInfo.slice(0, 10) };
      // popups: ≤ 40 words and ≤ 3 sentences each; total words = depth on demand
      const pops = [...document.querySelectorAll('[popover]')]; const pbad = []; let total = 0, mxw = 0, mxs = 0;
      for (const p of pops) {
        const acc = textAcc(p); const w = tokens(acc.s); total += w;
        const s = acc.s.replace(/\s+/g, ' ').trim();
        // boundary = .?! (+ closing quote) + space + capital / digit / code; never after "e.g." or "i.e."
        const sentences = s.replace(/([.?!]["'”’)\]]*)\s+(?=["'“‘(\[]?[\p{Lu}\p{N}\u0001])/gu,
          (m, p1, off, str) => /(?:^|[^\p{L}])(?:e\.g|i\.e)\.$/iu.test(str.slice(Math.max(0, off - 5), off + 1)) ? m : p1 + '\u0002').split('\u0002').filter(x => /[\p{L}\p{N}\u0001]/u.test(x)).length;
        mxw = Math.max(mxw, w); mxs = Math.max(mxs, sentences);
        if (w > 40 || sentences > 3) pbad.push({ n: w, sentences, text: pretty(s).slice(0, 140), selector: sel(p) });
      }
      res.popups = { count: pops.length, totalWords: total, maxWords: mxw, maxSentences: mxs, failing: pbad.length, offenders: pbad.slice(0, 10) };
    }
    if (opt.numbers) {
      let figs = [...document.querySelectorAll('figure[data-m="diagram"]')];
      let via = 'figure[data-m=diagram]';
      if (!figs.length) { figs = [...document.querySelectorAll('pre.mermaid, div.mermaid')]; via = '.mermaid'; }
      res.diagrams = {
        via, list: figs.map(f => {
          const svg = f.querySelector('svg');
          const err = !!(svg && (svg.getAttribute('aria-roledescription') === 'error' || /Syntax error/i.test(svg.textContent)));
          const edges = new Set([...f.querySelectorAll('.edgePaths > path, path.flowchart-link')]).size;
          // drawn size before any fit-to-column scaling: width attribute, else the viewBox
          const vb = svg && svg.viewBox && svg.viewBox.baseVal;
          const w = svg ? (parseFloat(svg.getAttribute('width')) || (vb && vb.width) || 0) : 0;
          const h = svg && vb && vb.width ? vb.height * (w / vb.width) : 0;
          return { rendered: !!svg && !err, error: err, nodes: f.querySelectorAll('g.node').length, edges, edgeLabels: [...f.querySelectorAll('.edgeLabel')].filter(e => /[\p{L}\p{N}]/u.test(e.textContent)).length, title: snippet(f.querySelector('figcaption') || f, 60), w: Math.round(w), h: Math.round(h), selector: sel(f) };
        }),
      };
      // the plan's path identity: the footer's first <code>; it appears once on the page, in code font
      const fc = document.querySelector('footer code');
      if (fc) {
        const id = fc.textContent.trim(); let count = 0; const where = [];
        const tw = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
        for (let t = tw.nextNode(); t; t = tw.nextNode()) {
          const p = t.parentElement; if (!p || p.closest('script,style')) continue;
          let k = t.data.indexOf(id);
          while (id && k >= 0) { count++; where.push({ text: snippet(p, 60), selector: sel(p), code: !!p.closest('code'), upper: cs(p).textTransform === 'uppercase' }); k = t.data.indexOf(id, k + 1); }
        }
        res.pathIdentity = { id, count, where };
      } else res.pathIdentity = null;
      res.details = document.querySelectorAll('details').length;
      res.popoverCount = document.querySelectorAll('[popover]').length;
      res.triggers = document.querySelectorAll('[popovertarget]').length;
      res.infoNodes = document.querySelectorAll('[data-info]').length;
    }
    res.height = document.documentElement.scrollHeight;
    res.width = document.documentElement.clientWidth;
    return res;
  };

  // Page wider than the viewport? Offenders = outermost boxes past the right edge, not in a scroller.
  M.hscroll = () => {
    const de = document.documentElement; const W = de.clientWidth; const docW = de.scrollWidth;
    const clips = el => { for (let p = el.parentElement; p && p !== document.body && p !== de; p = p.parentElement) { const o = cs(p).overflowX; if (o === 'auto' || o === 'scroll' || o === 'hidden' || o === 'clip') return true; } return false; };
    const hits = [];
    if (docW > W) {
      for (const el of document.querySelectorAll('body *')) {
        const r = el.getBoundingClientRect(); if (r.width === 0 || r.right <= W + 0.5) continue;
        if (clips(el)) continue;
        const p = el.parentElement;
        if (p && p !== document.body && p.getBoundingClientRect().right > W + 0.5) continue;   // outermost only
        hits.push({ right: Math.round(r.right), width: Math.round(r.width), text: snippet(el, 60), selector: sel(el) });
        if (hits.length >= 10) break;
      }
    }
    return { W, docW, pass: docW <= W, offenders: hits };
  };
  M.openDetails = () => { const was = []; document.querySelectorAll('details').forEach((d, i) => { if (!d.open) { was.push(i); d.open = true; } }); return was; };
  M.closeDetails = was => { const all = document.querySelectorAll('details'); for (const i of was) if (all[i]) all[i].open = false; };
  M.closePopovers = () => { document.querySelectorAll(':popover-open').forEach(p => { try { p.hidePopover(); } catch (e) {} }); };
  M.isOpen = id => { const p = document.getElementById(id); return !!p && p.matches(':popover-open'); };
  // ⓘ triggers a reader can reach now, sampled evenly over the page (max n)
  M.triggers = n => {
    const all = [...document.querySelectorAll('[popovertarget]')];
    const vis = all.filter(el => !inClosedDetails(el) && !inClosedPopover(el) && shown(el));
    const step = Math.max(1, vis.length / n); const pick = [];
    for (let i = 0; i < vis.length && pick.length < n; i += step) pick.push(vis[Math.floor(i)]);
    return { total: all.length, visible: vis.length, list: pick.map((el, i) => { el.setAttribute('data-measure-trig', i); const id = el.getAttribute('popovertarget'); const t = document.getElementById(id); return { i, target: id, exists: !!t && t.hasAttribute('popover'), label: (el.getAttribute('aria-label') || snippet(el, 40)), selector: sel(el) }; }) };
  };
  M.infoNodes = n => {
    const all = [...document.querySelectorAll('[data-info]')];
    return { total: all.length, list: all.slice(0, n).map((el, i) => { el.setAttribute('data-measure-node', i); const id = el.getAttribute('data-info'); const t = document.getElementById(id); return { i, target: id, exists: !!t && t.hasAttribute('popover'), label: joined(el).slice(0, 40), selector: sel(el) }; }) };
  };
  M.aim = q => {   // scroll into view; center point + whether a click there lands on the element
    const el = document.querySelector(q); if (!el) return null;
    el.scrollIntoView({ block: 'center', inline: 'nearest' });
    const r = el.getBoundingClientRect(); const x = r.left + r.width / 2, y = r.top + r.height / 2;
    const hit = document.elementFromPoint(x, y);
    return { x, y, hit: !!hit && (hit === el || el.contains(hit)), hitSel: hit ? sel(hit) : '' };
  };
  M.focus = q => { const el = document.querySelector(q); if (el) el.focus(); return document.activeElement === el; };
  M.click = q => { const el = document.querySelector(q); if (el) { if (el.click) el.click(); else el.dispatchEvent(new MouseEvent('click', { bubbles: true })); } };
  window.__measure = M;
  return true;
}

// ───────────────────────────── local server (artifact-host wrapper) ─────────────────────────────
const pageSrc = readFileSync(pagePath, 'utf8');
const HEAD = `<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><style>:root{color-scheme:light;padding-top:env(safe-area-inset-top);padding-bottom:env(safe-area-inset-bottom)}body{margin:0;font:14px system-ui;background:#fafaf9}img{max-width:100%}[hidden]{display:none!important}</style>`;
const wrap = theme => `<!doctype html><html${theme === 'dark' ? ' data-theme="dark"' : ''}><head>${HEAD}</head><body>${pageSrc}</body></html>`;
const mermaidBody = readFileSync(MERMAID_JS);
const server = http.createServer((req, res) => {
  const u = new URL(req.url, 'http://x');
  if (u.pathname === '/page.html') { res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' }); res.end(wrap(u.searchParams.get('theme'))); return; }
  if (u.pathname === '/__harness/mermaid.min.js') { res.writeHead(200, { 'content-type': 'text/javascript' }); res.end(mermaidBody); return; }
  if (u.pathname === '/favicon.ico') { res.writeHead(204); res.end(); return; }
  res.writeHead(404); res.end();
});
await new Promise(r => server.listen(0, '127.0.0.1', r));
const LOCAL = `127.0.0.1:${server.address().port}`;

// how the page gets its diagrams drawn
const hasPlanReady = /__planReady/.test(pageSrc);
const ownMermaid = /<script[^>]+src=["'][^"']*mermaid[^"']*["']/i.test(pageSrc) || /import\s*\(\s*["'][^"']*mermaid/i.test(pageSrc) || /from\s+["'][^"']*mermaid/i.test(pageSrc);
const hasPreMermaid = /<pre[^>]*class=["'][^"']*\bmermaid\b/i.test(pageSrc) || /<div[^>]*class=["'][^"']*\bmermaid\b/i.test(pageSrc);
const readyMode = hasPlanReady ? 'planReady' : ownMermaid ? 'own-mermaid' : hasPreMermaid ? 'injected-mermaid' : 'static';

// ─────────────────────────────────────── chromium + CDP ───────────────────────────────────────
const dbgPort = 9300 + Math.floor(Math.random() * 600);
const chrome = spawn(CHROMIUM, ['--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
  `--remote-debugging-port=${dbgPort}`, `--user-data-dir=${PROFILE}`, '--hide-scrollbars', '--mute-audio',
  '--disable-extensions', '--disable-background-networking', '--force-color-profile=srgb', 'about:blank'],
  { stdio: ['ignore', 'ignore', 'ignore'], detached: true });
let chromeExited = false; chrome.on('exit', () => { chromeExited = true; });
chrome.on('error', e => {
  console.log(`measure deps: cannot start Chromium '${CHROMIUM}' (${e.code || e.message}); ` +
    'install Chromium or Chrome, or set MEASURE_CHROMIUM to its binary');
  process.exit(2);
});

const log = { requests: [], console: [], notes: [], failed: [], harness: [] };
let runTag = 'boot';
let cdp = null, SID = null;
const pending = new Map(); const listeners = [];
let nextId = 1;
function send(method, params = {}, sessionId = SID, timeout = 60000) {
  return new Promise((res, rej) => {
    const id = nextId++;
    const to = setTimeout(() => { pending.delete(id); rej(new Error(`CDP timeout ${method}`)); }, timeout);
    pending.set(id, { res: v => { clearTimeout(to); res(v); }, rej: e => { clearTimeout(to); rej(e); } });
    const msg = { id, method, params }; if (sessionId) msg.sessionId = sessionId;
    cdp.send(JSON.stringify(msg));
  });
}
function waitEvent(method, timeout) {
  return new Promise(res => {
    const h = m => { if (m.method === method && m.sessionId === SID) { done(true); } };
    const to = setTimeout(() => done(false), timeout);
    function done(v) { clearTimeout(to); const i = listeners.indexOf(h); if (i >= 0) listeners.splice(i, 1); res(v); }
    listeners.push(h);
  });
}
async function evaluate(expr, timeout = 60000) {
  const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true }, SID, timeout);
  if (r.exceptionDetails) throw new Error('page eval: ' + (r.exceptionDetails.exception && r.exceptionDetails.exception.description || r.exceptionDetails.text));
  return r.result.value;
}
const call = (fn, ...args) => evaluate(`window.__measure.${fn}(${args.map(a => JSON.stringify(a)).join(',')})`);

async function onEvent(m) {
  for (const h of [...listeners]) h(m);
  if (m.sessionId !== SID) return;
  const p = m.params || {};
  switch (m.method) {
    case 'Fetch.requestPaused': {
      const url = p.request.url;
      try {
        if (PINNED_MERMAID.test(url)) {
          log.notes.push(`${runTag}: ${url} served from local mermaid ${MERMAID_VER}`);
          await send('Fetch.fulfillRequest', { requestId: p.requestId, responseCode: 200, responseHeaders: [{ name: 'Content-Type', value: 'text/javascript; charset=utf-8' }, { name: 'Access-Control-Allow-Origin', value: '*' }], body: mermaidBody.toString('base64') });
        } else await send('Fetch.continueRequest', { requestId: p.requestId });
      } catch (e) { log.harness.push(`fetch ${url}: ${e.message}`); }
      break;
    }
    case 'Network.requestWillBeSent': log.requests.push({ run: runTag, url: p.request.url, id: p.requestId }); break;
    case 'Network.loadingFailed': { const r = log.requests.find(x => x.id === p.requestId); log.failed.push({ run: runTag, url: r ? r.url : '?', error: p.errorText }); break; }
    case 'Runtime.consoleAPICalled':
      if (p.type === 'error' || p.type === 'assert') log.console.push({ run: runTag, kind: 'console.' + p.type, text: (p.args || []).map(a => a.value !== undefined ? String(a.value) : (a.description || a.type)).join(' ').slice(0, 300) });
      break;
    case 'Runtime.exceptionThrown': { const d = p.exceptionDetails; log.console.push({ run: runTag, kind: 'exception', text: ((d.exception && d.exception.description) || d.text || '').slice(0, 300) }); break; }
    case 'Log.entryAdded': {
      const e = p.entry;
      if (e.level !== 'error') break;
      let host = ''; try { host = new URL(e.url).hostname; } catch (err) {}
      if (e.source === 'network' && (host === 'fonts.googleapis.com' || host === 'fonts.gstatic.com')) { log.notes.push(`${runTag}: font load failed (offline?) ${e.url}`); break; }
      log.console.push({ run: runTag, kind: 'log.' + e.source, text: `${e.text} ${e.url || ''}`.trim().slice(0, 300) });
      break;
    }
    case 'Page.javascriptDialogOpening': send('Page.handleJavaScriptDialog', { accept: true }).catch(() => {}); break;
  }
}

async function connect() {
  let ver = null;
  for (let i = 0; i < 80 && !chromeExited; i++) {
    try { ver = await (await fetch(`http://127.0.0.1:${dbgPort}/json/version`)).json(); if (ver.webSocketDebuggerUrl) break; } catch (e) {}
    await sleep(250);
  }
  if (!ver || !ver.webSocketDebuggerUrl) throw new Error('chromium did not start (profile locked by another run?)');
  cdp = new WebSocket(ver.webSocketDebuggerUrl);
  await new Promise((res, rej) => { cdp.onopen = res; cdp.onerror = rej; });
  cdp.onmessage = ev => {
    const m = JSON.parse(ev.data);
    if (m.id !== undefined && pending.has(m.id)) { const q = pending.get(m.id); pending.delete(m.id); m.error ? q.rej(new Error(`${JSON.stringify(m.error)}`)) : q.res(m.result); return; }
    if (m.method) onEvent(m);
  };
  const { targetId } = await send('Target.createTarget', { url: 'about:blank' }, null);
  ({ sessionId: SID } = await send('Target.attachToTarget', { targetId, flatten: true }, null));
  for (const d of ['Page', 'Runtime', 'Network', 'Log']) await send(d + '.enable');
  await send('Fetch.enable', { patterns: [{ urlPattern: 'https://cdn.jsdelivr.net/npm/mermaid@*', requestStage: 'Request' }] });
}

// ──────────────────────────────────────────── runs ────────────────────────────────────────────
let readyCap = READY_CAP_MS;
async function openRun({ tag, width, height, mobile = false, theme = 'light', reduced = false }) {
  runTag = tag;
  await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile, screenWidth: width, screenHeight: height });
  await send('Emulation.setTouchEmulationEnabled', { enabled: mobile, maxTouchPoints: mobile ? 5 : 1 });
  await send('Emulation.setEmulatedMedia', { media: 'screen', features: [
    { name: 'prefers-color-scheme', value: theme === 'dark' ? 'dark' : 'light' },
    { name: 'prefers-reduced-motion', value: reduced ? 'reduce' : 'no-preference' }] });
  const t0 = Date.now();
  const loaded = waitEvent('Page.loadEventFired', READY_CAP_MS);
  await send('Page.navigate', { url: `http://${LOCAL}/page.html?theme=${theme}` });
  const loadOk = await loaded;
  let ok = loadOk, detail = loadOk ? '' : 'load event timeout';
  const left = () => Math.max(0, readyCap - (Date.now() - t0));
  if (readyMode === 'planReady') {
    ok = false;
    while (left() > 0) { try { if (await evaluate('window.__planReady === true', 5000)) { ok = true; break; } } catch (e) {} await sleep(150); }
    if (!ok) detail = `window.__planReady not true after ${Math.round(readyCap / 1000)} s`;
  } else if (readyMode === 'own-mermaid') {
    ok = false;
    while (left() > 0) {
      try { if (await evaluate(`typeof mermaid !== 'undefined' && ![...document.querySelectorAll('pre.mermaid, div.mermaid')].some(e => !e.querySelector('svg'))`, 5000)) { ok = true; break; } } catch (e) {}
      await sleep(150);
    }
    if (!ok) detail = 'page-loaded mermaid did not render every block';
  } else if (readyMode === 'injected-mermaid') {
    const r = await evaluate(`new Promise(res => {
      const to = setTimeout(() => res('timeout'), ${left()});
      const s = document.createElement('script'); s.src = '/__harness/mermaid.min.js';
      s.onload = async () => { try { mermaid.initialize({ startOnLoad: false, theme: ${JSON.stringify(theme === 'dark' ? 'dark' : 'default')} });
        await mermaid.run({ querySelector: 'pre.mermaid', suppressErrors: true }); clearTimeout(to); res('ok'); } catch (e) { clearTimeout(to); res('error: ' + e.message); } };
      s.onerror = () => { clearTimeout(to); res('script load failed'); };
      document.head.appendChild(s); })`, READY_CAP_MS + 5000);
    ok = r === 'ok'; if (!ok) detail = `harness mermaid: ${r}`;
  }
  if (!ok) readyCap = Math.min(readyCap, 5000);    // one timeout is enough evidence; later runs wait 5 s
  await evaluate(`Promise.race([document.fonts.ready.then(() => 1), new Promise(r => setTimeout(r, 5000))])`).catch(() => {});
  await sleep(400);
  await evaluate(`(${installLib.toString()})()`);
  await evaluate('window.scrollTo(0, 0)');
  return { tag, mode: readyMode, ok, ms: Date.now() - t0, detail };
}
async function shot(file, clipH, width) {
  const params = { format: 'png' };
  if (clipH) Object.assign(params, { captureBeyondViewport: true, clip: { x: 0, y: 0, width, height: clipH, scale: 1 } });
  const r = await send('Page.captureScreenshot', params, SID, 120000);
  writeFileSync(path.join(outDir, file), Buffer.from(r.data, 'base64'));
  return path.join(outDir, file);
}
async function fullShot(file, width) {
  const H = await evaluate('document.documentElement.scrollHeight');
  const p = await shot(file, Math.min(H, FULL_CAP_PX), width);
  await send('Emulation.setDeviceMetricsOverride', { width, height: 900, deviceScaleFactor: 1, mobile: false, screenWidth: width, screenHeight: 900 });
  await evaluate('window.scrollTo(0, 0)');
  return { path: p, pageHeight: H, capped: H > FULL_CAP_PX };
}
const key = async (k, code, vk, text) => {
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: k, code, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk, ...(text ? { text } : {}) });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: k, code, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk });
};
async function clickAt(x, y) {
  await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y });
  await sleep(40);
  await send('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', buttons: 1, clickCount: 1 });
  await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', buttons: 0, clickCount: 1 });
}
// Open each ⓘ like a reader: focus, real mouse click, Escape; then keyboard Enter. Diagram nodes: click.
async function probePopups() {
  const out = { triggers: 0, visible: 0, tested: 0, opened: 0, closed: 0, keyboard: 0, covered: 0, nodes: { total: 0, tested: 0, opened: 0, keyboard: 0 }, offenders: [] };
  await call('closePopovers');
  const T = await call('triggers', 25);
  Object.assign(out, { triggers: T.total, visible: T.visible });
  for (const t of T.list) {
    const q = `[data-measure-trig="${t.i}"]`;
    out.tested++;
    if (!t.exists) { out.offenders.push({ text: t.label, selector: t.selector, why: `popovertarget "${t.target}" has no [popover] element` }); continue; }
    await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: 0, y: 0 });
    const aim = await call('aim', q);
    await call('focus', q); await sleep(80);
    if (aim.hit) await clickAt(aim.x, aim.y); else { out.covered++; await call('click', q); }
    await sleep(200);
    const opened = await call('isOpen', t.target);
    if (opened) out.opened++;
    await key('Escape', 'Escape', 27); await sleep(150);
    const closed = !(await call('isOpen', t.target));
    if (opened && closed) out.closed++;
    await call('closePopovers');
    await call('focus', q); await key('Enter', 'Enter', 13, '\r'); await sleep(150);
    if (await call('isOpen', t.target)) out.keyboard++;
    await key('Escape', 'Escape', 27); await call('closePopovers'); await sleep(60);
    if (!opened || !closed) out.offenders.push({ text: t.label, selector: t.selector, why: !opened ? `click did not open #${t.target}${aim.hit ? '' : ' (covered by ' + aim.hitSel + ')'}` : 'Escape did not close it' });
  }
  const N = await call('infoNodes', 150);
  out.nodes.total = N.total;
  for (const n of N.list) {
    const q = `[data-measure-node="${n.i}"]`;
    out.nodes.tested++;
    if (!n.exists) { out.offenders.push({ text: n.label, selector: n.selector, why: `data-info "${n.target}" has no [popover] element` }); continue; }
    const aim = await call('aim', q);
    if (!aim) continue;
    await clickAt(aim.x, aim.y); await sleep(200);
    const opened = await call('isOpen', n.target);
    if (opened) out.nodes.opened++;
    else out.offenders.push({ text: n.label, selector: n.selector, why: `click on node did not open #${n.target}` });
    await key('Escape', 'Escape', 27); await call('closePopovers'); await sleep(60);
    await call('focus', q); await key('Enter', 'Enter', 13, '\r'); await sleep(150);
    if (await call('isOpen', n.target)) out.nodes.keyboard++;
    await key('Escape', 'Escape', 27); await call('closePopovers');
  }
  return out;
}
function colorProfile(files) {
  const r = spawnSync(PYTHON, [path.join(HERE, 'color_profile.py'), ...files], { encoding: 'utf8', maxBuffer: 1 << 24 });
  if (r.status !== 0) throw new Error('color_profile.py: ' + (r.stderr || '').slice(-400));
  return JSON.parse(r.stdout);
}

// ─────────────────────────────────────────── main ───────────────────────────────────────────
const R = { ready: [], shots: {} };
try {
  await connect();

  // A. desktop light: text, type, limits, first screen, contrast, motion, hscroll, popups
  R.ready.push(await openRun({ tag: 'desktop-light', width: 1280, height: 900 }));
  R.shots.desktopLightFirst = await shot('desktop-light-first.png');
  R.light = await call('analyze', { blocks: true, sizes: true, emoji: true, contrast: true, motion: true, firstScreen: true, limits: true, numbers: true, fold: 900 });
  R.fullLight = await fullShot('desktop-light-full.png', 1280);
  R.hs1280closed = await call('hscroll');
  const was = await call('openDetails'); await sleep(400);
  R.hs1280open = await call('hscroll');
  await call('closeDetails', was); await sleep(200);
  R.popups = await probePopups();

  // B. desktop dark: screenshots + contrast
  R.ready.push(await openRun({ tag: 'desktop-dark', width: 1280, height: 900, theme: 'dark' }));
  R.shots.desktopDarkFirst = await shot('desktop-dark-first.png');
  R.dark = await call('analyze', { contrast: true, emoji: true, dark: true });
  R.fullDark = await fullShot('desktop-dark-full.png', 1280);

  // C. reduced motion
  R.ready.push(await openRun({ tag: 'desktop-reduced-motion', width: 1280, height: 900, reduced: true }));
  R.reduced = await call('analyze', { motion: true, reduced: true });

  // D. phone
  R.ready.push(await openRun({ tag: 'phone-light', width: 390, height: 844, mobile: true }));
  R.shots.phoneLightFirst = await shot('phone-light-first.png');
  R.phone = await call('analyze', {});
  R.hs390closed = await call('hscroll');
  await call('openDetails'); await sleep(400);
  R.hs390open = await call('hscroll');
} catch (e) {
  log.harness.push('fatal: ' + (e.stack || e.message).slice(0, 600));
}
// shut the browser down (Browser.close, then the process group), never leave chromium behind
try { if (cdp) await send('Browser.close', {}, null, 5000); } catch (e) {}
await sleep(500);
try { process.kill(-chrome.pid, 'SIGTERM'); } catch (e) {}
try { cdp && cdp.close(); } catch (e) {}
server.close();

try {
  if (R.fullLight && R.fullDark) {
    const cp = colorProfile([R.fullLight.path, R.fullDark.path]);
    R.colorLight = cp[R.fullLight.path]; R.colorDark = cp[R.fullDark.path];
  }
} catch (e) { log.harness.push(e.message); }

// ─────────────────────────────────────────── checks ───────────────────────────────────────────
try {
const checks = [];
const add = (id, pass, value, limit, offenders = []) => checks.push({ id, pass: !!pass, value, limit, offenders: offenders.slice(0, 10) });
const L = R.light || {};
const hooks = !!L.hooks;
const miss = id => add(id, false, 'harness error', '', []);
const NO_HOOKS = 'no hooks';

add('page_ready', R.ready.length === 4 && R.ready.every(r => r.ok), R.ready.map(r => `${r.tag} ${r.ok ? r.ms + ' ms' : 'FAIL'}`).join(' · ') + ` (${readyMode})`, `every run ready ≤ ${READY_CAP_MS / 1000} s`,
  R.ready.filter(r => !r.ok).map(r => ({ text: r.detail, selector: r.tag })));

if (L.blocks) add('blocks_le_25', L.blocks.over25 === 0, `${L.blocks.over25} blocks > 25 w · longest ${L.blocks.longest}`, '0 blocks > 25 words', L.blocks.offenders.map(o => ({ text: `${o.n} w: ${o.text}`, selector: o.selector })));
else miss('blocks_le_25');

if (L.limits) add('popups_depth', L.popups.totalWords >= 30, `${L.popups.totalWords} words in ${L.popups.count} popups`, '≥ 30 words');
else miss('popups_depth');

if (R.popups) {
  const P = R.popups; const any = P.tested > 0;
  const ok = any && P.opened === P.tested && P.closed === P.tested && P.nodes.opened === P.nodes.tested;
  add('popups_open', ok, any
    ? `click ${P.opened}/${P.tested} · Escape ${P.closed}/${P.tested} · Enter ${P.keyboard}/${P.tested} · nodes ${P.nodes.opened}/${P.nodes.tested} (${P.triggers} triggers, ${P.visible} reachable)`
    : `no triggers (${P.triggers} [popovertarget], ${P.visible} reachable)`, 'all sampled open on click, close on Escape', P.offenders.map(o => ({ text: `${o.why} · ${o.text}`, selector: o.selector })));
} else miss('popups_open');

if (L.sizes) add('type_sizes_le_3', L.sizes.length <= 3, `${L.sizes.length} sizes: ${L.sizes.map(s => s.px + 'px').join(', ')}`, '≤ 3 sizes',
  L.sizes.map(s => ({ text: `${s.px}px × ${s.elements}${s.svg ? ` (${s.svg} svg)` : ''}: ${s.example}`, selector: s.selector })));
else miss('type_sizes_le_3');

if (L.motion && R.reduced && R.reduced.motion) {
  const a = L.motion, b = R.reduced.motion;
  const ok = a.animations === 0 && a.transitions === 0 && a.declared === 0 && b.animations === 0 && b.transitions === 0 && b.declared === 0;
  const offs = [...a.animationList.map(x => ({ text: `running ${x.kind} ${x.name}`, selector: x.selector })),
    ...a.declaredList.map(x => ({ text: `animation ${x.name}: ${x.text}`, selector: x.selector })),
    ...a.transitionList.map(x => ({ text: `transition ${x.seconds}s (${x.property}): ${x.text}`, selector: x.selector })),
    ...b.transitionList.map(x => ({ text: `reduced-motion: transition ${x.seconds}s (${x.property})`, selector: x.selector })),
    ...b.animationList.map(x => ({ text: `reduced-motion: running ${x.kind} ${x.name}`, selector: x.selector }))];
  add('no_motion', ok, `anims ${a.animations} · decl ${a.declared} · trans>0.12s ${a.transitions} | reduce: anims ${b.animations} · trans>0 ${b.transitions}`, '0 · 0 · 0 | 0 · 0', offs);
} else miss('no_motion');

if (L.emoji && R.dark) {
  const e = L.emoji;
  add('no_emoji', e.length === 0, e.length ? `${e.length}: ${[...new Set(e.map(x => x.ch))].join(' ')}` : '0', '0', e.map(x => ({ text: `${x.ch} ${x.cp} in "${x.ctx}"`, selector: x.selector })));
} else miss('no_emoji');

if (R.colorLight && R.colorDark) {
  const cl = R.colorLight, cd = R.colorDark;
  const pct = x => (x * 100).toFixed(1) + '%';
  add('saturated_le_10pct', cl.saturated_share <= 0.10 && cd.saturated_share <= 0.10, `light ${pct(cl.saturated_share)} · dark ${pct(cd.saturated_share)}`, '≤ 10%');
  const fam = c => c.families.map(f => `${f.hex} ${Math.round(f.share * 100)}%`).join(', ');
  add('hues_le_4', cl.families.length <= 4 && cd.families.length <= 4, `light ${cl.families.length} · dark ${cd.families.length}`, '≤ 4 families',
    [{ text: `light: ${fam(cl)}`, selector: 'desktop-light-full.png' }, { text: `dark: ${fam(cd)}`, selector: 'desktop-dark-full.png' }]);
} else { miss('saturated_le_10pct'); miss('hues_le_4'); }

const FIRST_LIMIT = 'roadmap (if present) · headline · asked (if present) · 4 tiles · progress (if present) · needs · phases above 900 px';
if (!hooks) add('first_screen', false, NO_HOOKS, FIRST_LIMIT);
else if (L.firstScreen) {
  const f = L.firstScreen; const tilesOk = f.tiles === 4;
  const ok = !f.missing.length && !f.below.length && tilesOk;
  const parts = [];
  if (f.missing.length) parts.push('missing ' + f.missing.join(', '));
  if (f.below.length) parts.push('below fold ' + f.below.map(b => `${b.k}@${b.bottom}`).join(', '));
  if (f.tiles !== null && !tilesOk) parts.push(`${f.tiles} tiles`);
  const found = Object.keys(f.bottoms);
  add('first_screen', ok, ok ? `all ${found.length} above 900 (${found.join(', ')}; max bottom ${Math.max(...Object.values(f.bottoms))})` : parts.join(' · '), FIRST_LIMIT,
    [...f.missing.map(k => ({ text: `missing [data-m=${k}]`, selector: '' })), ...f.below.map(b => ({ text: `${b.k} ends at y=${b.bottom}`, selector: b.selector }))]);
} else miss('first_screen');

const limitCheck = (id, obj, limit, required) => {
  if (!hooks) return add(id, false, NO_HOOKS, limit);
  if (!obj) return miss(id);
  if (!obj.count) return add(id, !required, required ? '0 found' : 'none on page', limit);
  add(id, obj.failing === 0, `${obj.failing}/${obj.count} over · max ${obj.max}`, limit, obj.offenders.map(o => ({ text: `${o.n} w: ${o.text}`, selector: o.selector })));
};
const LM = L.limits || {};
limitCheck('headline_le_8', LM.headline, '≤ 8 words', true);
limitCheck('titles_le_8', LM.titles, '≤ 8 words', true);
limitCheck('labels_le_10', LM.labels, '≤ 10 words', true);
limitCheck('bc_sides_le_6', LM.bc, '≤ 6 words per side', false);
if (hooks && LM.figures && LM.nodes && !LM.nodes.count) add('node_labels_le_4', false, `${LM.figures} diagrams, 0 nodes rendered`, '≤ 4 words');
else limitCheck('node_labels_le_4', LM.nodes, '≤ 4 words', false);
limitCheck('edge_labels_le_3', LM.edges, '≤ 3 words', false);
{
  const LIM = 'every architecture node → ⓘ popover';
  const NI = L.nodeInfo;
  if (!hooks) add('nodes_have_info', false, NO_HOOKS, LIM);
  else if (!NI) miss('nodes_have_info');
  else if (!NI.figures) add('nodes_have_info', false, `0 architecture diagrams (${NI.via})`, LIM);
  else if (!NI.nodes) add('nodes_have_info', false, `${NI.figures} architecture diagrams, 0 nodes rendered`, LIM);
  else add('nodes_have_info', NI.missing === 0, `${NI.nodes - NI.missing}/${NI.nodes} checked nodes have ⓘ · ${NI.figures}/${NI.allFigures} diagrams, ${NI.nodes}/${NI.allNodes} nodes checked (${NI.via})`, LIM,
    NI.offenders.map(o => ({ text: `no ⓘ: ${o.text}`, selector: o.selector })));
}
if (L.popups && !L.popups.count) add('popups_le_40w_3s', false, NO_HOOKS, '≤ 40 words, ≤ 3 sentences');
else if (L.popups) add('popups_le_40w_3s', L.popups.failing === 0, `${L.popups.failing}/${L.popups.count} over · max ${L.popups.maxWords} w, ${L.popups.maxSentences} s`, '≤ 40 words, ≤ 3 sentences',
  L.popups.offenders.map(o => ({ text: `${o.n} w, ${o.sentences} s: ${o.text}`, selector: o.selector })));
else miss('popups_le_40w_3s');

{
  const hs = [['1280 closed', R.hs1280closed], ['1280 open', R.hs1280open], ['390 closed', R.hs390closed], ['390 open', R.hs390open]];
  if (hs.every(([, h]) => h)) add('no_hscroll', hs.every(([, h]) => h.pass), hs.map(([k, h]) => `${k} ${h.docW}/${h.W}`).join(' · '), 'scrollWidth ≤ viewport',
    hs.flatMap(([k, h]) => h.offenders.map(o => ({ text: `${k}: right ${o.right} (w ${o.width}) ${o.text}`, selector: o.selector }))));
  else miss('no_hscroll');
}
{
  const bad = []; const hosts = new Set();
  for (const r of log.requests) {
    let u; try { u = new URL(r.url); } catch (e) { continue; }
    if (!/^https?:$/.test(u.protocol)) continue;
    hosts.add(u.host);
    const ok = u.host === LOCAL || ALLOWED_HOSTS.includes(u.hostname) || (u.hostname === 'cdn.jsdelivr.net' && u.pathname.startsWith('/npm/'));
    if (!ok && !bad.some(b => b.text === r.url)) bad.push({ text: r.url, selector: r.run });
  }
  const shown = [...hosts].map(h => h === LOCAL ? 'local' : h);
  add('hosts_allowed', bad.length === 0, `${bad.length} disallowed · hosts: ${shown.join(', ')}`, 'fonts.googleapis/gstatic, jsdelivr /npm/, cdnjs', bad);
}
{
  const norm = s => s.replace(/http:\/\/127\.0\.0\.1:\d+\/page\.html\?theme=\w+/g, 'page.html');
  const uniq = []; for (const c of log.console) { const text = norm(c.text); if (!uniq.some(u => u.text === text)) uniq.push({ ...c, text }); }
  add('console_clean', uniq.length === 0, `${uniq.length} errors`, '0', uniq.map(c => ({ text: `${c.kind}: ${c.text}`, selector: c.run })));
}
if (L.contrast && R.dark && R.dark.contrast) {
  const a = L.contrast, b = R.dark.contrast;
  add('contrast_body', a.failing === 0 && b.failing === 0, `light min ${a.min} (${a.failing} fail / ${a.sampled}) · dark min ${b.min} (${b.failing} fail / ${b.sampled})`, '≥ 4.5 (≥ 3 large)',
    [...a.offenders.map(o => ({ text: `light ${o.ratio} < ${o.need} ${o.fg} on ${o.bg}: ${o.text}`, selector: o.selector })), ...b.offenders.map(o => ({ text: `dark ${o.ratio} < ${o.need} ${o.fg} on ${o.bg}: ${o.text}`, selector: o.selector }))]);
} else miss('contrast_body');

{
  const D = L.diagrams;
  const LIM = 'each diagram ≤ 1064 × 860 px drawn';
  if (!D || !D.list.length) add('diagram_size', false, D ? '0 diagrams' : 'harness error', LIM);
  else {
    const big = D.list.filter(x => x.w > 1064 || x.h > 860);
    const mw = Math.max(...D.list.map(x => x.w)), mh = Math.max(...D.list.map(x => x.h));
    add('diagram_size', big.length === 0, `${big.length}/${D.list.length} over · max ${mw} × ${mh}`, LIM,
      big.map(x => ({ text: `${x.w} × ${x.h}: ${x.title}`, selector: x.selector })));
  }
}
{
  const PI = L.pathIdentity;
  const LIM = 'plan path once, in <code>, not uppercased';
  if (!PI) add('path_identity_once', false, 'no footer <code>', LIM);
  else {
    const ok = PI.count === 1 && PI.where.every(w => w.code && !w.upper);
    add('path_identity_once', ok, `${PI.count}× ${PI.id}`, LIM, PI.where.map(w => ({ text: `${w.code ? 'code' : 'not code'}${w.upper ? ', uppercased' : ''}: ${w.text}`, selector: w.selector })));
  }
}

// ─────────────────────────────────────────── numbers ───────────────────────────────────────────
const H1280 = L.height || null, H390 = R.phone ? R.phone.height : null;
const numbers = {
  visible_words_1280: L.blocks ? L.blocks.visibleWords : null,
  visible_blocks_1280: L.blocks ? L.blocks.blocks : null,
  page_height_1280_px: H1280, screens_1280: H1280 ? +(H1280 / 900).toFixed(1) : null,
  page_height_390_px: H390, screens_390: H390 ? +(H390 / 844).toFixed(1) : null,
  details: L.details ?? null, popovers: L.popoverCount ?? null, popover_triggers: L.triggers ?? null, info_nodes: L.infoNodes ?? null,
  diagrams: L.diagrams ? L.diagrams.list.length : null,
  diagram_list: L.diagrams ? L.diagrams.list : [], diagrams_found_via: L.diagrams ? L.diagrams.via : null,
  type_sizes: L.sizes ? L.sizes.map(s => ({ px: s.px, elements: s.elements, svg: s.svg })) : [],
  popup_words: L.limits ? L.popups.totalWords : null,
  saturated_light: R.colorLight ? R.colorLight.saturated_share : null, saturated_dark: R.colorDark ? R.colorDark.saturated_share : null,
  hue_families_light: R.colorLight ? R.colorLight.families : [], hue_families_dark: R.colorDark ? R.colorDark.families : [],
};
const passN = checks.filter(c => c.pass).length;
const summary = `PASS ${passN}/${checks.length} · words ${numbers.visible_words_1280 ?? '?'} · height ${numbers.screens_1280 ?? '?'} screens`;
const report = {
  page: path.resolve(pagePath), measured: new Date().toISOString(), mermaid_local: MERMAID_VER, ready_mode: readyMode, hooks,
  ready: R.ready, summary, checks, numbers,
  screenshots: ['desktop-light-first.png', 'desktop-dark-first.png', 'phone-light-first.png', 'desktop-light-full.png', 'desktop-dark-full.png'],
  full_page_capped: R.fullLight ? R.fullLight.capped : null,
  network: { requests: log.requests.length, failed: log.failed.slice(0, 20) }, notes: [...new Set(log.notes)].slice(0, 30), harness_errors: log.harness,
};
writeFileSync(path.join(outDir, 'measure.json'), JSON.stringify(report, null, 1));

const esc = s => String(s ?? '').replace(/\|/g, '\\|').replace(/\n/g, ' ');
const md = [];
md.push(`# measure_page · ${path.basename(pagePath)}`, '', `${summary}  `, `${report.measured} · ready mode \`${readyMode}\` · hooks ${hooks ? 'yes' : 'no'} · local mermaid ${MERMAID_VER}`, '');
md.push('| check | result | value | limit |', '|---|---|---|---|');
for (const c of checks) md.push(`| \`${c.id}\` | ${c.pass ? 'pass' : '**FAIL**'} | ${esc(c.value)} | ${esc(c.limit)} |`);
md.push('', '| number | value |', '|---|---|');
md.push(`| visible words (1280, folds closed) | ${numbers.visible_words_1280} in ${numbers.visible_blocks_1280} blocks |`);
md.push(`| page height 1280 | ${H1280} px · ${numbers.screens_1280} screens (÷900) |`);
md.push(`| page height 390 | ${H390} px · ${numbers.screens_390} screens (÷844) |`);
md.push(`| details · popovers · triggers · ⓘ nodes | ${numbers.details} · ${numbers.popovers} · ${numbers.popover_triggers} · ${numbers.info_nodes} |`);
md.push(`| diagrams (${numbers.diagrams_found_via}) | ${numbers.diagrams}: ${numbers.diagram_list.map(d => `${d.nodes}n/${d.edges}e${d.rendered ? '' : ' NOT RENDERED'}`).join(', ')} |`);
const fails = checks.filter(c => !c.pass && c.offenders.length);
if (fails.length) {
  md.push('', '## Offenders (first 5 per failing check)');
  for (const c of fails) { md.push('', `**${c.id}**`); for (const o of c.offenders.slice(0, 5)) md.push(`- ${esc(o.text).slice(0, 200)}${o.selector ? ` — \`${esc(o.selector)}\`` : ''}`); }
}
if (log.harness.length) md.push('', '## Harness errors', ...log.harness.map(h => `- ${esc(h)}`));
if (report.notes.length) md.push('', '## Notes', ...report.notes.slice(0, 10).map(n => `- ${esc(n)}`));
writeFileSync(path.join(outDir, 'measure.md'), md.join('\n') + '\n');

for (const c of checks) console.log(`${c.pass ? 'pass' : 'FAIL'}  ${c.id.padEnd(20)} ${c.value}`);
if (log.harness.length) console.log('harness errors:', log.harness.join(' | '));
console.log(summary);
} catch (e) {
  console.log('harness error while scoring: ' + (e.stack || e.message));
  if (log.harness.length) console.log('harness errors:', log.harness.join(' | '));
  console.log('PASS 0/0 · words ? · height ? screens');
}
process.exit(0);
