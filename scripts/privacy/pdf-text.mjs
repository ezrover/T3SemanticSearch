// Text of a printed PDF, decoded through each font's ToUnicode map (Chromium stores glyph codes, not characters).
// Fails closed: a font with no map, or a compressed object stream, is reported instead of silently skipped.
// Text inside images is not read.
import { inflateRawSync, inflateSync } from "node:zlib";

export const UNDECODABLE = ["[undecodable", "pdf-text]"].join("-");

function inflate(raw) {
  try { return inflateSync(raw); }
  catch { try { return inflateRawSync(raw); } catch { return raw; } }
}

function readObjects(buf, latin) {
  const objects = new Map();
  const head = /(\d+)\s+\d+\s+obj\b/g;
  for (let m = head.exec(latin); m; m = head.exec(latin)) {
    const start = head.lastIndex;
    let end = latin.indexOf("endobj", start);
    if (end < 0) break;
    let dict = latin.slice(start, end);
    let stream = null;
    const s = /\bstream(\r\n|\n|\r)/.exec(dict);
    if (s) {
      const bodyStart = start + s.index + s[0].length;
      const bodyEnd = latin.indexOf("endstream", bodyStart);
      if (bodyEnd < 0) break;
      dict = dict.slice(0, s.index);
      stream = inflate(buf.subarray(bodyStart, bodyEnd));
      end = latin.indexOf("endobj", bodyEnd);
      if (end < 0) end = bodyEnd;
    }
    objects.set(Number(m[1]), { dict, stream });
    head.lastIndex = end;
  }
  return objects;
}

const utf16 = (hex) => String.fromCharCode(...(hex.match(/.{4}/g) ?? []).map((h) => parseInt(h, 16)));

/** Parse a ToUnicode CMap into { width: hex digits per code, map: code -> text }. */
function parseCMap(text) {
  const map = new Map();
  const width = /begincodespacerange\s*<([0-9a-f]+)>/i.exec(text)?.[1].length ?? 4;
  for (const [, block] of text.matchAll(/beginbfchar([\s\S]*?)endbfchar/g)) {
    for (const [, from, to] of block.matchAll(/<([0-9a-f]+)>\s*<([0-9a-f]+)>/gi)) map.set(parseInt(from, 16), utf16(to));
  }
  for (const [, block] of text.matchAll(/beginbfrange([\s\S]*?)endbfrange/g)) {
    for (const [, lo, hi, single, list] of block.matchAll(/<([0-9a-f]+)>\s*<([0-9a-f]+)>\s*(?:<([0-9a-f]+)>|\[([^\]]*)\])/gi)) {
      const items = list?.match(/[0-9a-f]+/gi);
      for (let code = parseInt(lo, 16), i = 0; code <= parseInt(hi, 16); code++, i++) {
        if (items) { if (items[i]) map.set(code, utf16(items[i])); continue; }
        const base = utf16(single);
        map.set(code, base.slice(0, -1) + String.fromCharCode(base.charCodeAt(base.length - 1) + i));
      }
    }
  }
  return { width, map };
}

/** The body of a dictionary value that is either inline `<< ... >>` or a reference `n 0 R`. */
function dictValue(objects, dict, key) {
  const at = new RegExp(`/${key}(?![A-Za-z])\\s*`).exec(dict);
  if (!at) return "";
  const rest = dict.slice(at.index + at[0].length);
  const ref = /^(\d+)\s+\d+\s+R/.exec(rest);
  if (ref) return objects.get(Number(ref[1]))?.dict ?? "";
  if (!rest.startsWith("<<")) return "";
  let depth = 0;
  for (const m of rest.matchAll(/<<|>>/g)) {
    depth += m[0] === "<<" ? 1 : -1;
    if (depth === 0) return rest.slice(2, m.index);
  }
  return rest;
}

const TOKEN = /\/([^\s/[\]<>()]+)\s+-?[\d.]+\s+Tf|<([0-9a-fA-F\s]*)>|\(((?:\\[\s\S]|[^\\()])*)\)|(-?[\d.]+)\s+(-?[\d.]+)\s+T[dD]\b|\b(ET|T\*|Tm)\b/g;

function decodeContent(content, fonts) {
  let out = "";
  let font = null;
  for (const [, name, hex, literal, , dy, brk] of content.matchAll(TOKEN)) {
    if (name !== undefined) { font = fonts.get(name) ?? null; continue; }
    if (brk || (dy !== undefined && Number(dy) !== 0)) { out += "\n"; continue; }
    if (dy !== undefined) continue;
    let codes = hex?.replace(/\s+/g, "");
    if (literal !== undefined) {
      const bytes = literal.replace(/\\([0-7]{1,3})|\\([\s\S])/g, (_, oct, ch) => (oct ? String.fromCharCode(parseInt(oct, 8)) : ch));
      codes = [...bytes].map((c) => c.charCodeAt(0).toString(16).padStart(2, "0")).join("");
    }
    if (!codes) continue;
    if (!font) return `${out}\n${UNDECODABLE}`;
    for (let i = 0; i < codes.length; i += font.width) out += font.map.get(parseInt(codes.slice(i, i + font.width), 16)) ?? "";
  }
  return out;
}

function drawnText(objects) {
  const chunks = [];
  const cmaps = new Map();
  const fontsOf = (dict) => {
    const fonts = new Map();
    const list = dictValue(objects, dictValue(objects, dict, "Resources"), "Font");
    for (const [, name, num] of list.matchAll(/\/([^\s/[\]<>()]+)\s+(\d+)\s+\d+\s+R/g)) {
      const toUnicode = /\/ToUnicode\s+(\d+)\s+\d+\s+R/.exec(objects.get(Number(num))?.dict ?? "")?.[1];
      if (!toUnicode) continue;
      if (!cmaps.has(toUnicode)) cmaps.set(toUnicode, parseCMap(objects.get(Number(toUnicode))?.stream?.toString("latin1") ?? ""));
      fonts.set(name, cmaps.get(toUnicode));
    }
    return fonts;
  };
  for (const { dict, stream } of objects.values()) {
    if (/\/Type\s*\/ObjStm/.test(dict)) chunks.push(UNDECODABLE);
    if (/\/Type\s*\/Page(?![A-Za-z])/.test(dict)) {
      const refs = /\/Contents\s*(\[[^\]]*\]|\d+\s+\d+\s+R)/.exec(dict)?.[1] ?? "";
      const body = [...refs.matchAll(/(\d+)\s+\d+\s+R/g)].map((m) => objects.get(Number(m[1]))?.stream?.toString("latin1") ?? "").join("\n");
      chunks.push(decodeContent(body, fontsOf(dict)));
    } else if (/\/Subtype\s*\/Form(?![A-Za-z])/.test(dict) && stream) {
      chunks.push(decodeContent(stream.toString("latin1"), fontsOf(dict)));
    }
  }
  return chunks.join("\n");
}

/** Readable text of a PDF buffer: drawn page text, every stream, and the dictionaries (metadata, links). */
export function extractPdfText(buf) {
  const latin = buf.toString("latin1");
  const objects = readObjects(buf, latin);
  const printable = (s) => s.replace(/[^\x09\x0a\x0d\x20-\x7e]+/g, " ");
  const streams = [...objects.values()].filter((o) => o.stream).map((o) => printable(o.stream.toString("utf8")));
  const dicts = [...objects.values()].map((o) => printable(o.dict));
  return [drawnText(objects), ...streams, ...dicts].join("\n");
}
