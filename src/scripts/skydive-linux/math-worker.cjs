"use strict";
// Turns the TeX in one displayed label into SVG paths. The Overlay owns this
// process. It reads JSON lines and has no network, display or profile access.
const {join} = require("node:path");
const {createInterface} = require("node:readline");

const packages = ["base","ams","amscd","boldsymbol","braket","bussproofs","cancel","cases","centernot","color",
  "colortbl","empheq","enclose","extpfeil","gensymb","mathtools","mhchem","newcommand","physics","upgreek",
  "configmacros"];
global.MathJax = {
  loader: {load: []},
  startup: {typeset: false},
  tex: {packages, maxMacros: 1000, maxBuffer: 8192,
    // physics turns the division sign into a divergence. Keep the usual one.
    macros: {div: "\\mathbin{\u00f7}"},
    formatError(_, error) { throw error; }},
  svg: {fontCache: "none"},
};
for (const part of ["startup","core","liteDOM","tex-full","svg","svg-font"])
  require(join(__dirname, "mathjax", part + ".js"));

const rtl = "\u0590-\u08ff";
const rtlRun = new RegExp(`(\\\\(?:text\\w*|mbox)\\{[^{}]*\\})|[${rtl}](?:[${rtl}\\s"'-]*[${rtl}])?`, "g");

// Labels are one line and have no equation numbering of their own.
function normalize(tex) {
  tex = tex.replace(rtlRun, (run, text) => text ?? `{\\text{${run}}}`);
  tex = tex.replace(/\\tag\*?\{([^{}]*)\}/g, "\\qquad\\text{($1)}");
  if (/\\\\/.test(tex) && !/\\begin\b/.test(tex)) {
    const kind = tex.includes("&") ? "aligned" : "gathered";
    tex = `\\begin{${kind}}${tex}\\end{${kind}}`;
  }
  return tex;
}

// MathJax places letters it has no glyph for one by one, left to right. Give
// Hebrew and Arabic text back to the font as one run, centred in its space.
function joinText(svg) {
  return svg.replace(/(<g data-mml-node="mtext"[^>]*>)((?:<text [^>]*>[^<]*<\/text>|<path [^>]*><\/path>)+)<\/g>/g, (all, open, body) => {
    const glyphs = [...body.matchAll(/<(text|path) ([^>]*)>([^<]*)/g)].map(([, kind, attributes, text]) => ({
      text: kind === "text" ? text : String.fromCodePoint(parseInt(/data-c="([0-9A-F]+)"/.exec(attributes)[1], 16)),
      x: Number(/translate\(([-\d.]+)/.exec(attributes)?.[1] ?? 0), wide: kind === "text",
    }));
    if (!glyphs.some(g => new RegExp(`[${rtl}]`).test(g.text))) return all;
    while (glyphs.at(-1).text === "\u00a0") glyphs.pop();
    const from = glyphs.findIndex(g => g.text !== "\u00a0"), last = glyphs.at(-1);
    const middle = (glyphs[from].x + last.x + (last.wide ? 600 : 500)) / 2;
    return `${open}<text transform="translate(${middle},0) scale(1,-1)" text-anchor="middle" direction="rtl" ` +
      `font-size="884px" font-family="Cantarell, sans-serif">${glyphs.slice(from).map(g => g.text).join("")}</text></g>`;
  });
}

function render(tex, display) {
  const {tex2svg, startup} = global.MathJax;
  const svg = startup.adaptor.innerHTML(tex2svg(normalize(tex), {display}));
  const box = /^<svg [^>]*viewBox="([-\d. ]+)"/.exec(svg)?.[1].split(" ").map(Number);
  if (box?.length !== 4 || !box.every(Number.isFinite) || svg.includes("merror")) throw Error("No formula");
  const [, top, width, height] = box;
  // Font units, 1000 to an em, with the baseline at zero.
  return {svg: joinText(svg), width, ascent: -top, descent: height + top};
}

async function main() {
  await global.MathJax.startup.promise;
  for await (const line of createInterface({input: process.stdin})) {
    let answer;
    try {
      const {tex, display} = JSON.parse(line);
      answer = render(tex, display);
    } catch { answer = {}; }
    process.stdout.write(JSON.stringify(answer) + "\n");
  }
}
main();
