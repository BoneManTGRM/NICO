'use strict';
// Private acquisition for the existing Program/lookup comparator. This command
// has no assessment entry, issuer, journal output or writable filesystem grant.
const fs = require('node:fs');
const path = require('node:path');
const {createHash} = require('node:crypto');

const hash = bytes => createHash('sha256').update(bytes).digest('hex');
const check = ok => { if (!ok) throw Error('preparation unavailable'); };
const digest = pins => hash(JSON.stringify([...pins].sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0)));
const stage = '/home/runner/work/_temp/nico-typegen-stage';
const web = stage + '/web';
const deps = web + '/node_modules';
const MAX = 8 << 20;

function read(root, name, maximum) {
  check(name.length < 1024 && !/[\x00-\x1f\\]/u.test(name) &&
    name.split('/').every(part => part && !['.', '..', '.bin'].includes(part)));
  const file = path.join(root, name);
  check(fs.realpathSync(file) === file);
  const fd = fs.openSync(file, fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW | fs.constants.O_NONBLOCK);
  try {
    const before = fs.fstatSync(fd);
    check(before.isFile() && before.nlink === 1 && before.size <= maximum);
    const raw = fs.readFileSync(fd);
    check(raw.length === before.size);
    return raw;
  } finally { fs.closeSync(fd); }
}

function mount(root, pins, budget) {
  const bytes = new Map();
  for (const [name, pin] of pins) {
    const raw = read(root, name, Math.min(MAX, budget));
    check(hash(raw) === pin);
    budget -= raw.length;
    bytes.set(name, raw);
  }
  return bytes;
}

// A caught exception discloses only the fixed acquisition phase.
let unavailable = 77;
function mark(name) {
  // Parent reads this ephemeral pipe and recognizes only fixed markers.
  // Diagnostic failure cannot change the comparison result.
  try { fs.writeSync(2, 'NICO_COMPARE_PHASE:' + name + '\n'); } catch {}
}
function compare() {
  mark('entry');
  const {planPrivateParity} = require('./nico_typecheck_private_parity_worker_v1.cjs');
  check(typeof planPrivateParity === 'function');
  unavailable = 70;
  mark('imports');
  const [revision, run] = process.argv.slice(2);
  check(process.getuid() !== 0 && /^[a-f0-9]{40}$/u.test(revision) && /^[1-9][0-9]{0,19}$/u.test(run));
  // The parent sends the projection only after checking its independent hash
  // on the actual read-only installation. The host synthesizes directories.
  const census = JSON.parse(fs.readFileSync(0));
  const full = new Map(), reduced = new Map(), presence = new Map(), libs = new Map();
  const directories = new Set();
  const visible = name => !name.split('/').includes('.bin');
  check(Object.keys(census.symlinks).every(name => !visible(name)));
  for (const [name, [size, pin]] of Object.entries(census.files)) {
    check(visible(name));
    for (let dir = path.posix.dirname(name); dir !== '.'; dir = path.posix.dirname(dir)) {
      check(dir !== '/');
      directories.add(dir);
    }
    const text = name !== '.package-lock.json' && size <= MAX && /\.(?:[cm]?[tj]s|[tj]sx|json)$/u.test(name);
    (text ? full : presence).set(name, pin);
    if (size > 0 && (/\.d\.(?:ts|mts|cts)$/u.test(name) || path.posix.basename(name) === 'package.json')) {
      reduced.set(name, pin);
    }
    if (/^typescript\/lib\/lib(?:\.[\w.-]+)?\.d\.ts$/u.test(name)) libs.set(path.posix.basename(name), pin);
  }
  const actualDirs = census.directories.filter(visible);
  check(actualDirs.length === directories.size && actualDirs.every(dir => directories.has(dir)));
  const scope = {
    repositoryId: 1282576027, commit: 'faaa10b037eb58e4175561b96dadf0d929764df4',
    tree: '2b34a0dcd034e872c21142b4c742b63e80c08714', lockBlob: '7a4616bbd023f531925ec77f63614c80dc7e94c3',
    nodeSha256: 'a7ec1b37e6ff9d187e4198c5b6df9a4eb1c74dd31804fb3bac55cc4ceca1ac01',
    compilerSha256: '569177652966bd528c319171c7dd22860dbf72bde116cbc4f644f1d02bb12e39',
    nextVersion: '16.3.5', compilerVersion: '6.0.3', producerSha: revision, producerRun: run, producerAttempt: '1',
    sourceMountSha256: '71d52e24a78cfacb2f74de88df46ee5f7e524c67694af3b54094220f000f1f8a',
    generatedMountSha256: 'e22298c53a5fd3282a628c249d1b56a38c967ebbcb37abe383f8cf706e23483c',
    compilerLibMountSha256: '812f56c8d8a031e359fada05d4820b4a1d5b48b5c3fdd862f653f2a5e34affec',
    fullDependencyMountSha256: '6be9794e7ad90acd90b891ce90d60fddeb40827462077e08627067f9585b9c8d',
    reducedDependencyMountSha256: 'ad5fd9cb4ac66acfa73f6a5d66f1130bc0633babc5bba0d765376c73b46d602a',
    referencePresenceSha256: '24712b2f5d98c2a622bb09a75c50bd74fb3ea1ef06d592a08028f81ba101c7f7',
  };
  check(digest(full) === scope.fullDependencyMountSha256 && digest(reduced) === scope.reducedDependencyMountSha256 &&
    digest(presence) === scope.referencePresenceSha256 && digest(libs) === scope.compilerLibMountSha256);
  // Preserve the authenticated installed namespace in both phases. Omitted
  // reduced files are visible to probes but still have no readable bytes.
  const reducedPresence = new Map(presence);
  for (const [name, pin] of reduced) check(full.get(name) === pin);
  for (const [name, pin] of full) {
    check(!presence.has(name));
    if (!reduced.has(name)) reducedPresence.set(name, pin);
  }
  check(reduced.size + reducedPresence.size === full.size + presence.size);
  scope.reducedReferencePresenceSha256 = digest(reducedPresence);
  unavailable = 71;
  mark('census');
  const inventory = read(stage, 'source-inventory.json', 512 << 10);
  check(hash(inventory) === '95d70649d89920d2076cc59d027ebe602d8b68b8e781915015a120350c85389f');
  const source = mount(web, new Map(Object.entries(JSON.parse(inventory).web_files)), 20 << 20);
  const generated = new Map();
  for (const name of ['cache-life.d.ts', 'root-params.d.ts', 'routes.d.ts', 'validator.ts']) {
    generated.set(name, read(web + '/.next/types', name, 1 << 20));
  }
  const compilerLibs = mount(deps + '/typescript/lib', libs, 8 << 20);
  const commonBytes = [source, generated, compilerLibs].reduce((sum, m) =>
    sum + [...m.values()].reduce((n, raw) => n + raw.length, 0), 0);
  const entry = 'typescript/lib/typescript.js';
  check(hash(read('/run', entry, 10 << 20)) === scope.compilerSha256);
  const compiler = require('/run/' + entry);
  unavailable = 76;
  mark('compiler');
  const result = planPrivateParity({
    approvedScope: scope, observePhase: mark, projectFullReads: true,
    acquireCommon: scope => ({scope, compiler, compilerSha256: scope.compilerSha256, source, generated, compilerLibs}),
    acquireReference: scope => ({scope, dependencies: mount(deps, full, (128 << 20) - commonBytes),
      independentPins: full, referencePresence: presence}),
    acquireReduced: scope => ({scope, dependencies: mount(deps, reduced, (32 << 20) - commonBytes),
      independentPins: reduced, referencePresence: reducedPresence}),
  });
  if (result.phase === 'comparison') {
    if (result.outcome === 'match') return 0;
    if (result.outcome === 'mismatch') {
      switch (result.kind) {
        case 'probes': return 93;
        case 'roots': return 94;
        case 'program-inputs': return 95;
        case 'diagnostics': return 96;
        case 'read-digests': return 97;
        case 'resolution': return 98;
        default: return 68;
      }
    }
    if (result.outcome === 'unavailable') {
      switch (result.kind) {
        case 'resolution-target-digest': return 99;
        case 'resolution-capture': return 100;
        case 'closure-validation': return 101;
      }
    }
    return 76;
  }
  if (result.outcome === 'unavailable') {
    switch (result.phase) {
      case 'scope': return 70;
      case 'common': return 71;
      case 'full-reference':
      case 'reference-presence': return 72;
      case 'reduced-reference': return 73;
      case 'full-host': return 74;
      case 'reduced-host': return 75;
    }
  }
  return 76;
}
try { process.exitCode = compare(); } catch { process.exitCode = unavailable; }
