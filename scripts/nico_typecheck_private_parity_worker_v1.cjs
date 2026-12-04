'use strict';
// Private, not wired. This comparison never supplies a compiler receipt or
// admits bytes. Protected orchestration owns verification of actual resources.
const { compareCompactDependencyClosure } = require('./nico_typecheck_closure_parity_v1.cjs');

const { observeCompactCompilerPhase } = require('./nico_typecheck_private_trace_host_v1.cjs');

const REPO_ID = 1282576027;
const SOURCE = 'faaa10b037eb58e4175561b96dadf0d929764df4';
const TREE = '2b34a0dcd034e872c21142b4c742b63e80c08714';
const LOCK = '7a4616bbd023f531925ec77f63614c80dc7e94c3';
const NODE = 'a7ec1b37e6ff9d187e4198c5b6df9a4eb1c74dd31804fb3bac55cc4ceca1ac01';
const SHA = /^[a-f0-9]{40}$/;
const HASH = /^[a-f0-9]{64}$/;
const RUN = /^[1-9][0-9]{0,19}$/;

function fixedScope(scope) {
  return scope && scope.repositoryId === REPO_ID && scope.commit === SOURCE &&
    scope.tree === TREE && scope.lockBlob === LOCK && scope.nodeSha256 === NODE &&
    scope.nextVersion === '16.3.5' && scope.compilerVersion === '6.0.3' &&
    scope.compilerSha256 === '569177652966bd528c319171c7dd22860dbf72bde116cbc4f644f1d02bb12e39' &&
    typeof scope.sourceMountSha256 === 'string' && HASH.test(scope.sourceMountSha256) &&
    typeof scope.generatedMountSha256 === 'string' && HASH.test(scope.generatedMountSha256) &&
    typeof scope.compilerLibMountSha256 === 'string' && HASH.test(scope.compilerLibMountSha256) &&
    [scope.fullDependencyMountSha256, scope.reducedDependencyMountSha256,
      scope.referencePresenceSha256].every(hash => typeof hash === 'string' && HASH.test(hash)) &&
    (scope.reducedReferencePresenceSha256 === undefined ||
      (typeof scope.reducedReferencePresenceSha256 === 'string' && HASH.test(scope.reducedReferencePresenceSha256))) &&
    typeof scope.producerSha === 'string' && SHA.test(scope.producerSha) &&
    typeof scope.producerRun === 'string' && RUN.test(scope.producerRun) &&
    scope.producerAttempt === '1';
}

// The protected producer must authenticate the loaded compiler and the complete
// reference namespace before lending these in-process resources. Only the fixed
// host below creates observations. Acquisition callbacks cannot supply a trace.
function planPrivateParity({ approvedScope, acquireCommon, acquireReference, acquireReduced, observePhase = () => {} }) {
  if (!fixedScope(approvedScope) || typeof acquireCommon !== 'function' ||
      typeof acquireReference !== 'function' || typeof acquireReduced !== 'function') {
    return { outcome: 'unavailable', phase: 'scope' };
  }
  const scope = Object.freeze({ ...approvedScope });
  let common;
  try {
    common = acquireCommon(scope);
    if (!common || common.scope !== scope || common.compilerSha256 !== scope.compilerSha256) {
      return { outcome: 'unavailable', phase: 'common' };
    }
  } catch {
    return { outcome: 'unavailable', phase: 'common' };
  }
  function acquire(acquireMount) {
    try {
      const result = acquireMount(scope);
      if (!result || result.scope !== scope || !(result.dependencies instanceof Map) ||
          !(result.independentPins instanceof Map) || result.dependencies.size === 0 ||
          result.dependencies.size !== result.independentPins.size) return null;
      return result;
    } catch {
      return null;
    }
  }
  const fullMount = acquire(acquireReference);
  if (!fullMount) return { outcome: 'unavailable', phase: 'full-reference' };
  const reducedMount = acquire(acquireReduced);
  if (!reducedMount) return { outcome: 'unavailable', phase: 'reduced-reference' };
  const reducedPresenceDigest = scope.reducedReferencePresenceSha256;
  if (!(fullMount.referencePresence instanceof Map) ||
      (reducedPresenceDigest === undefined ? reducedMount.referencePresence !== undefined :
        !(reducedMount.referencePresence instanceof Map))) {
    return { outcome: 'unavailable', phase: 'reference-presence' };
  }
  if (reducedPresenceDigest !== undefined) {
    const reducedPresence = reducedMount.referencePresence;
    if (reducedPresence.size + reducedMount.independentPins.size !==
        fullMount.referencePresence.size + fullMount.independentPins.size ||
        [...fullMount.referencePresence].some(([name, pin]) => reducedPresence.get(name) !== pin) ||
        [...fullMount.independentPins].some(([name, pin]) =>
          (reducedMount.independentPins.has(name) ? reducedMount.independentPins : reducedPresence).get(name) !== pin)) {
      return { outcome: 'unavailable', phase: 'reference-presence' };
    }
  }
  const { compiler, source, generated, compilerLibs } = common;
  const assessed = { repository: 'BoneManTGRM/NICO', commit: scope.commit, tree: scope.tree };
  function observe(dependencies, dependencyDigest, referencePresence, presenceDigest) {
    const pin = {
      ...assessed, compilerVersion: scope.compilerVersion,
      mountDigests: { source: scope.sourceMountSha256, generated: scope.generatedMountSha256,
        compilerLibs: scope.compilerLibMountSha256, dependencies: dependencyDigest },
      referencePresenceSha256: presenceDigest,
    };
    return observeCompactCompilerPhase({ scope, compiler, pin, assessed, referencePresence,
      mounts: { source, generated, compilerLibs, dependencies } });
  }
  let full, reduced;
  try {
    observePhase("full-host");
    full = observe(fullMount.dependencies, scope.fullDependencyMountSha256,
      fullMount.referencePresence, scope.referencePresenceSha256);
  } catch {
    return { outcome: 'unavailable', phase: 'full-host' };
  }
  try {
    observePhase("reduced-host");
    reduced = observe(reducedMount.dependencies, scope.reducedDependencyMountSha256,
      reducedMount.referencePresence, reducedPresenceDigest);
  } catch {
    return { outcome: 'unavailable', phase: 'reduced-host' };
  }
  observePhase("resolver-parity");
  const result = compareCompactDependencyClosure({
    full, reduced, vettedFullPins: fullMount.independentPins,
    vettedReducedPins: reducedMount.independentPins,
  });
  const { outcome, kind } = result;
  return outcome === 'mismatch' &&
    ['probes', 'roots', 'program-inputs', 'diagnostics', 'read-digests', 'resolution'].includes(kind)
    ? { outcome, phase: 'comparison', kind }
    : { outcome, phase: 'comparison' };
}
module.exports = { planPrivateParity };
