'use strict';
// Source-only companion to nico_typecheck_resolver_parity_v1.cjs. No runtime
// wiring, snapshot access, file I/O or public output. Include both compilation
// roots and reference resolution output before treating these checks as parity.
const crypto = require('node:crypto');
const { compareResolverOutcomes, compareCapturedResolverOutcomes } = require('./nico_typecheck_resolver_parity_v1.cjs');
const REQUIRED = ['readFile', 'fileExists', 'directoryExists', 'readDirectory', 'getDirectories', 'realpath', 'getSourceFile'];
const MAX_PROBES = 120000;
const MAX_BYTES = 32 * 1024 * 1024;
const SHA = /^[a-f0-9]{64}$/;
const fail = () => { throw new Error('typescript_closure_parity_unavailable'); };
const digest = text => crypto.createHash('sha256').update(text).digest('hex');

function atom(value) {
  if (value === undefined || value === null) return ['absent'];
  if (typeof value === 'boolean') return ['bool', value];
  if (typeof value === 'number' && Number.isSafeInteger(value)) return ['int', value];
  if (typeof value === 'string' && value.length <= 4096) return ['str', value];
  if (Array.isArray(value) && value.length <= 12000) {
    return ['list', value.map(item => {
      if (typeof item !== 'string' || item.length > 4096) return fail();
      return item;
    })];
  }
  return fail();
}

function instrumentCompilerHost(host) {
  const trace = [];
  let bytes = 0;
  const wrapped = { ...host };
  function append(row) {
    const line = JSON.stringify(row);
    bytes += Buffer.byteLength(line);
    if (trace.length >= MAX_PROBES || bytes > MAX_BYTES) fail();
    trace.push(line);
  }
  for (const name of REQUIRED) {
    if (typeof host[name] !== 'function') fail();
    wrapped[name] = (...args) => {
      // For TS 6's getSourceFile call only the first argument is a lookup
      // target; its auxiliary language/create flags are not filesystem probes.
      const key = (name === 'getSourceFile' ? args.slice(0, 1) : args).map(atom);
      const result = host[name].apply(host, args);
      let value;
      if (name === 'readFile') {
        if (result !== undefined && typeof result !== 'string') fail();
        value = result === undefined ? ['absent'] : ['text-sha256', digest(result)];
      } else if (name === 'getSourceFile') {
        if (result !== undefined && (!result || typeof result.fileName !== 'string')) fail();
        value = result === undefined ? ['absent'] : atom(result.fileName);
      } else {
        value = atom(result);
      }
      append([name, key, value]);
      return result;
    };
  }
  return { host: wrapped, privateTrace: () => trace.slice() };
}

function compareLockedMountEntries(actual, independentPins) {
  if (!(actual instanceof Map) || !(independentPins instanceof Map) ||
      actual.size === 0 || actual.size > 12000 || actual.size > independentPins.size) fail();
  let bytes = 0;
  for (const [path, raw] of actual) {
    const pin = independentPins.get(path);
    if (!Buffer.isBuffer(raw) || raw.byteLength > 8 * 1024 * 1024 ||
        typeof pin !== 'string' || !SHA.test(pin) || digest(raw) !== pin) fail();
    bytes += raw.byteLength;
    if (bytes > 128 * 1024 * 1024) fail();
  }
}

function sortedReads(value) {
  if (!(value instanceof Map) || value.size === 0 || value.size > 12000) fail();
  const rows = [];
  for (const [path, hash] of value) {
    if (typeof path !== 'string' || path.length > 4096 ||
        typeof hash !== 'string' || !SHA.test(hash)) fail();
    rows.push(JSON.stringify([path, hash]));
  }
  return rows.sort();
}
function same(a, b) {
  return Array.isArray(a) && Array.isArray(b) && a.length === b.length &&
    a.every((x, i) => x === b[i]);
}
function compareCheckedClosure({ full, reduced, vettedFullPins, vettedReducedPins }, compareResolver, classifyMismatch = false) {
  try {
    compareLockedMountEntries(full.dependencies, vettedFullPins);
    compareLockedMountEntries(reduced.dependencies, vettedReducedPins);
    if (full.dependencies.size !== vettedFullPins.size ||
        reduced.dependencies.size !== vettedReducedPins.size) fail();
    for (const [path, hash] of vettedReducedPins) {
      if (vettedFullPins.get(path) !== hash) fail();
    }
    // Inputs are canonical arrays from the matching trusted host, not report
    // payloads. Maintain lookup order and include negatives. Purposely strict:
    // an extra directory candidate/probe of uncertain effect is a mismatch.
    const mismatch = kind => classifyMismatch
      ? { outcome: 'mismatch', kind } : { outcome: 'mismatch' };
    if (!same(full.probes, reduced.probes)) return mismatch('probes');
    if (!same(full.roots, reduced.roots)) return mismatch('roots');
    if (!same(full.programInputs, reduced.programInputs)) return mismatch('program-inputs');
    if (!same(full.diagnosticRows, reduced.diagnosticRows)) return mismatch('diagnostics');
    if (!same(sortedReads(full.readInputs), sortedReads(reduced.readInputs))) return mismatch('read-digests');
    for (const phase of [full, reduced]) {
      if (!Array.isArray(phase.probes) || phase.probes.length === 0 ||
          !Array.isArray(phase.roots) || phase.roots.length === 0 ||
          !Array.isArray(phase.programInputs) || phase.programInputs.length === 0 ||
          !Array.isArray(phase.diagnosticRows)) fail();
    }
    const result = compareResolver(full, reduced);
    return result.outcome === 'mismatch' ? mismatch('resolution') : result;
  } catch {
    return classifyMismatch ? { outcome: 'unavailable', kind: 'closure-validation' } : { outcome: 'unavailable' };
  }
}
function comparePrivateDependencyClosure(input) {
  return compareCheckedClosure(input, compareResolverOutcomes);
}
function compareCompactDependencyClosure(input) {
  return compareCheckedClosure(input, compareCapturedResolverOutcomes, true);
}
module.exports = { instrumentCompilerHost, comparePrivateDependencyClosure, compareCompactDependencyClosure };
