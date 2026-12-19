// Minimal STORED-zip extractor (no deps). The Octave server bundles pi
// homes with ZIP_STORED (text files; compression buys nothing and keeps
// this ~60 lines, safe everywhere Node runs).
//
// Only method 0 entries are accepted — anything else means the server
// changed formats and we fail loud rather than write garbage.

import { mkdirSync, writeFileSync, existsSync } from "node:fs";
import path from "node:path";

const EOCD_SIG = 0x06054b50;
const CD_SIG = 0x02014b50;
const LOCAL_SIG = 0x04034b50;

export function extractStoredZip(buffer, destRoot) {
  const eocd = findEocd(buffer);
  const { cdOffset, total } = eocd;

  const written = [];
  let p = cdOffset;
  for (let i = 0; i < total; i++) {
    if (buffer.readUInt32LE(p) !== CD_SIG) {
      throw new Error("corrupt zip: bad central directory entry");
    }
    const method = buffer.readUInt16LE(p + 10);
    const compSize = buffer.readUInt32LE(p + 20);
    const uncompSize = buffer.readUInt32LE(p + 24);
    const nameLen = buffer.readUInt16LE(p + 28);
    const extraLen = buffer.readUInt16LE(p + 30);
    const commentLen = buffer.readUInt16LE(p + 32);
    const localOffset = buffer.readUInt32LE(p + 42);
    const name = buffer.toString("utf8", p + 46, p + 46 + nameLen);
    p += 46 + nameLen + extraLen + commentLen;

    if (name.endsWith("/")) continue; // directory entry
    if (method !== 0) {
      throw new Error(`zip entry ${name}: compression ${method} unsupported`);
    }
    if (uncompSize !== compSize) {
      throw new Error(`zip entry ${name}: stored size mismatch`);
    }

    // Local header: skip its own name/extra to reach the payload.
    if (buffer.readUInt32LE(localOffset) !== LOCAL_SIG) {
      throw new Error(`corrupt zip: bad local header for ${name}`);
    }
    const lNameLen = buffer.readUInt16LE(localOffset + 26);
    const lExtraLen = buffer.readUInt16LE(localOffset + 28);
    const dataStart = localOffset + 30 + lNameLen + lExtraLen;
    const data = buffer.subarray(dataStart, dataStart + compSize);

    const target = safeJoin(destRoot, name);
    mkdirSync(path.dirname(target), { recursive: true });
    writeFileSync(target, data);
    written.push(name);
  }
  return written;
}

function findEocd(buffer) {
  const min = Math.max(0, buffer.length - 66_000);
  for (let p = buffer.length - 22; p >= min; p--) {
    if (buffer.readUInt32LE(p) === EOCD_SIG) {
      const total = buffer.readUInt16LE(p + 10);
      const cdOffset = buffer.readUInt32LE(p + 16);
      const commentLen = buffer.readUInt16LE(p + 20);
      if (p + 22 + commentLen !== buffer.length) continue; // false hit
      return { total, cdOffset };
    }
  }
  throw new Error("corrupt zip: end-of-directory not found");
}

// Reject path traversal and absolute paths — the server is trusted, but
// a config bundle must never escape the device's config directory.
function safeJoin(root, rel) {
  const parts = rel.split(/[\\/]+/).filter(Boolean);
  for (const part of parts) {
    if (part === ".." || part.includes(":")) {
      throw new Error(`zip entry escapes destination: ${rel}`);
    }
  }
  const target = path.resolve(root, ...parts);
  if (!target.startsWith(path.resolve(root) + path.sep)) {
    throw new Error(`zip entry escapes destination: ${rel}`);
  }
  return target;
}

export function isExtracted(dir) {
  return existsSync(path.join(dir, "settings.json"));
}
