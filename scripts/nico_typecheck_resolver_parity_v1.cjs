'use strict';
// Private, source-only comparator for the pinned TS 6.0.3 host. No compiler
// launch, I/O, logs, or public receipt. Callers must independently authenticate
// the complete and reduced dependency populations and instrument both hosts.
const posix = require('node:path').posix;
const LIMIT = 50000;
const MAX_BYTES = 16 * 1024 * 1024;
const SHA = /^[a-f0-9]{64}$/;
const ROOT = '/project/apps/web/';
const LIB = '/compiler/lib/';
const missingTargetDigest = Symbol();

function need(value) {
  if (!value) throw new Error('unverified_typescript_resolver_parity_shape');
}
function string(value) {
  need(typeof value === 'string' && value.length > 0 && value.length <= 4096 &&
       !/[\u0000-\u001f\\]/u.test(value));
  return value;
}
function virtual(value) {
  const path = string(value);
  need((path.startsWith(ROOT) || path.startsWith(LIB)) && posix.normalize(path) === path);
  return path;
}
function optionalString(value) {
  return value === undefined ? null : string(value);
}
function optionalVirtual(value) {
  return value === undefined ? null : virtual(value);
}
function resolutionMode(value) {
  // ResolutionMode in this pinned compiler: CommonJS, ESNext, or undefined.
  need(value === undefined || value === 1 || value === 99);
  return value === undefined ? null : value;
}
function packageIdentity(value) {
  if (value === undefined) return null;
  need(value && typeof value === 'object' && !Array.isArray(value));
  need(typeof value.subModuleName === 'string');
  return [string(value.name), value.subModuleName === '' ? '' : string(value.subModuleName),
          string(value.version), optionalString(value.peerDependencies)];
}
function boundedRows() {
  let size = 0;
  const rows = [];
  return {
    append(row) {
      need(rows.length < LIMIT);
      const encoded = JSON.stringify(row);
      size += Buffer.byteLength(encoded);
      need(size <= MAX_BYTES);
      rows.push(encoded);
    },
    canonical() { return rows.sort(); }
  };
}
function collect(program, readInputs, resolveDigest) {
  need(program && readInputs instanceof Map);
  need(typeof program.forEachResolvedModule === 'function' &&
       typeof program.forEachResolvedTypeReferenceDirective === 'function' &&
       typeof program.getAutomaticTypeDirectiveNames === 'function' &&
       typeof program.getAutomaticTypeDirectiveResolutions === 'function');
  const rows = boundedRows();
  const add = (kind, resolution, specifier, mode, importer) => {
    need(resolution && typeof resolution === 'object' && !Array.isArray(resolution));
    const target = kind === 'module' ? resolution.resolvedModule : resolution.resolvedTypeReferenceDirective;
    const key = [kind, importer === undefined ? null : virtual(importer),
                 string(specifier), resolutionMode(mode)];
    if (target === undefined) { rows.append([...key, null]); return; }
    need(target && typeof target === 'object' && !Array.isArray(target));
    const path = virtual(target.resolvedFileName);
    const wasRead = readInputs.has(path);
    const observed = readInputs.get(path);
    // Resolve-only entries authenticate identity, not compiler byte access.
    // The confined getter uses an exact canonical key in the admitted mount.
    const known = resolveDigest === undefined ? undefined : resolveDigest(path);
    if (resolveDigest !== undefined &&
        (typeof known !== 'string' || !SHA.test(known))) throw missingTargetDigest;
    if (wasRead || resolveDigest === undefined) {
      if (typeof observed !== 'string' || !SHA.test(observed)) throw missingTargetDigest;
      need(resolveDigest === undefined || observed === known);
    }
    const rawDigest = wasRead ? observed : known;
    const identity = resolveDigest === undefined ? rawDigest :
      [wasRead ? 'compiler-read' : 'resolved-but-not-read', rawDigest];
    need(target.isExternalLibraryImport === undefined || typeof target.isExternalLibraryImport === 'boolean');
    need(target.primary === undefined || typeof target.primary === 'boolean');
    rows.append([...key, [path, identity, optionalVirtual(target.originalPath),
      optionalString(target.extension), target.isExternalLibraryImport ?? null,
      target.primary ?? null, packageIdentity(target.packageId)]]);
  };
  program.forEachResolvedModule((r,s,m,p) => add('module',r,s,m,p));
  program.forEachResolvedTypeReferenceDirective((r,s,m,p) => add('type',r,s,m,p));
  const names = program.getAutomaticTypeDirectiveNames();
  need(Array.isArray(names) && names.length <= LIMIT && new Set(names).size === names.length);
  for (const name of names) rows.append(['automatic-name', string(name)]);
  const automatic = program.getAutomaticTypeDirectiveResolutions();
  // In 6.0.3 the cache is undefined when no auto type population was created.
  need(automatic === undefined ? names.length === 0 : typeof automatic.forEach === 'function');
  if (automatic !== undefined) automatic.forEach((r,s,m) => add('automatic',r,s,m));
  return rows.canonical();
}
function same(left, right) {
  return left.length === right.length && left.every((row, i) => row === right[i]);
}
function compareResolverOutcomes(full, reduced) {
  // No records are returned (including digest: path names may be guessable).
  try {
    const a = collect(full.program, full.readInputs);
    const b = collect(reduced.program, reduced.readInputs);
    return { outcome: same(a, b) ? 'match' : 'mismatch' };
  } catch {
    return { outcome: 'unavailable' };
  }
}
// The compact token is valid only for this module instance. It holds the
// exact bounded rows (or an invalid sentinel), never the live Program.
const compactRows = new WeakMap();
function captureResolverObservation(program, readInputs, resolveDigest) {
  const token = Object.freeze(Object.create(null));
  try {
    compactRows.set(token, collect(program, readInputs, resolveDigest));
  } catch (error) {
    compactRows.set(token, error === missingTargetDigest ? missingTargetDigest : null);
  }
  return token;
}
function compareCapturedResolverOutcomes(full, reduced) {
  const a = compactRows.get(full.resolverObservation);
  const b = compactRows.get(reduced.resolverObservation);
  if (a === missingTargetDigest || b === missingTargetDigest) return { outcome: 'unavailable', kind: 'resolution-target-digest' };
  if (!Array.isArray(a) || !Array.isArray(b)) return { outcome: 'unavailable', kind: 'resolution-capture' };
  return { outcome: same(a, b) ? 'match' : 'mismatch' };
}
module.exports = { compareResolverOutcomes, captureResolverObservation, compareCapturedResolverOutcomes };
