'use strict';
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {createRequire} = require('node:module');
const web = path.resolve(__dirname, '../../apps/web');
const ts = createRequire(path.join(web, 'package.json'))('typescript');
const identityFile = path.join(web, 'lib/proof-serving-identity.ts');
const identity = ts.transpileModule(fs.readFileSync(identityFile, 'utf8'), {
  compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022},
}).outputText;

module.exports = function runAssessmentRoute(code, sandbox, options) {
  const mod = {exports: {}};
  const context = vm.createContext(sandbox);
  // Keep the helper in the route's realm and pass it only its declared builtin.
  const init = vm.compileFunction(identity, ['module', 'exports', 'require'], {
    filename: identityFile, parsingContext: context,
  });
  init(mod, mod.exports, name => {
    if (name !== 'node:crypto') throw new Error('Unexpected identity dependency: ' + name);
    return require('node:crypto');
  });
  context.require = name => {
    if (name !== '../../../../../lib/proof-serving-identity') throw new Error('Unexpected route dependency: ' + name);
    return mod.exports;
  };
  return vm.runInContext(code, context, options);
};
