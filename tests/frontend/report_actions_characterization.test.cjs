'use strict';
// Isolated actual TSX renderer, not browser/production evidence.
// Baseline retains all readiness/approval behavior, updated only for bilingual generation.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {createRequire} = require('node:module');
const {test} = require('node:test');
const root = path.resolve(__dirname, '../..');
const ts = createRequire(path.join(root, 'apps/web/package.json'))('typescript');
const source = fs.readFileSync(path.join(root, 'apps/web/app/assessment/AssessmentWorkspace.tsx'), 'utf8');
const parsed = ts.createSourceFile('workspace.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
const declarations = [], scopedDeclarations = [];
function visit(node) {
  if (ts.isFunctionDeclaration(node) && node.name?.text === 'renderReportActions') declarations.push(node.getText(parsed));
  if (ts.isFunctionDeclaration(node) && ['selectedReportRunId', 'useScopedReportActions'].includes(node.name?.text)) {
    scopedDeclarations.push(node.getText(parsed));
  }
  ts.forEachChild(node, visit);
}
visit(parsed);
assert.equal(declarations.length, 1);
const actionSource = fs.readFileSync(path.join(root, 'apps/web/app/assessment/useReportActionState.ts'), 'utf8');
const actionParsed = ts.createSourceFile('actions.ts', actionSource, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
const actionDeclarations = [];
function visitAction(node) {
  if (ts.isFunctionDeclaration(node) && node.name?.text === 'chooseEnglishReport') actionDeclarations.push(node.getText(actionParsed));
  ts.forEachChild(node, visitAction);
}
visitAction(actionParsed);
assert.equal(actionDeclarations.length, 1);
const baseline = fs.readFileSync(path.join(__dirname, 'report_actions_before.txt'), 'utf8');
const compiled = ts.transpileModule(actionDeclarations[0] + '\n' + declarations[0] + '\n' + baseline.replace('function renderReportActions()', 'function beforeReportActions()'), {
  compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX},
}).outputText;

test('complete rendered trees and callback identities match the pre-change renderer across 30,720 states', () => {
  const calls = [];
  const callbacks = Object.fromEntries(['copyMarkdown', 'downloadApprovedPdf', 'downloadPdf', 'persistReportLocale'].map(name => [name, (...args) => calls.push({name, args})]));
  const scope = {
    ...callbacks, exports: {}, workspaceStyles: {reportActionBar: 'fixture'}, immutableCommit: 'a'.repeat(40),
    reportLocaleError: '',
    scopedReportLanguage: undefined,
    setReportLocaleError(value) { scope.reportLocaleError = value; },
    report: {canonical_truth_sha256: 'b'.repeat(64)},
    copy: {copy: 'Copy', copied: 'Copied', downloadReviewPdf: 'Review PDF', downloadApprovedPdf: 'Approved PDF', newApprovalRequired: 'Approval required'},
    reportLanguageLabel: value => `label:${value}`,
    canonicalReportLanguage: value => value === 'es-MX' ? 'es-MX' : 'en',
    require(name) {
      assert.equal(name, 'react/jsx-runtime');
      return {jsx: (type, props) => ({type, props}), jsxs: (type, props) => ({type, props})};
    },
  };
  vm.runInNewContext(compiled, scope);
  function normalize(value) {
    if (typeof value === 'function') return Object.entries(callbacks).find(([, callback]) => callback === value)?.[0] || 'localeFallback';
    if (Array.isArray(value)) return value.map(normalize);
    if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, normalize(item)]));
    return value;
  }
  function buttons(node, output = []) {
    if (!node || typeof node !== 'object') return output;
    if (Array.isArray(node)) {node.forEach(child => buttons(child, output)); return output;}
    if (node.type === 'button') output.push(node);
    buttons(node.props?.children, output);
    return output;
  }
  let count = 0;
  for (const locale of ['en', 'es-MX'])
  for (const requestedReportLanguage of ['en', 'es-MX'])
  for (const result of [null, {run_id: ''}, {run_id: 'run /?&ñ', report_language: 'en'}, {run_id: 'run /?&ñ', report_language: 'es-MX'}])
  for (const acceptedPdfIdentity of [null, {reportLanguage: 'en'}, {reportLanguage: 'es-MX'}])
  for (const artifactAction of [null, 'pdf', 'markdown', '', undefined])
  for (const artifactStatus of ['', 'Preparing report'])
  for (let mask = 0; mask < 64; mask++) {
    const booleans = Object.fromEntries(['reportReady', 'pdfAvailable', 'markdownAvailable', 'exactApprovedPdfAvailable', 'approvedLocaleMismatch', 'copied'].map((key, bit) => [key, !!(mask & (1 << bit))]));
    Object.assign(scope, booleans, {locale, requestedReportLanguage, result, acceptedPdfIdentity, artifactAction, artifactStatus});
    calls.length = 0;
    const before = scope.beforeReportActions();
    const after = scope.renderReportActions();
    assert.equal(calls.length, 0, 'Rendering must not invoke action callbacks');
    assert.deepStrictEqual(normalize(after), normalize(before), `Complete output mismatch at case ${count}`);
    for (const button of buttons(after)) {
      const kind = button.props['data-assessment-pdf-kind'];
      const name = button.props['data-assessment-markdown-kind'] ? 'copyMarkdown'
        : kind === 'accepted-edition' ? 'downloadApprovedPdf'
        : kind === 'localized-draft-pending-approval' ? 'downloadPdf' : null;
      const event = {case: count}, second = {argument: 2};
      calls.length = 0;
      if (name) {
        assert.equal(button.props.onClick, callbacks[name], 'Direct callback identity must remain intact');
        button.props.onClick(event, second);
        assert.equal(calls.length, 1);
        assert.equal(calls[0].name, name);
        assert.equal(calls[0].args.length, 2);
        assert.equal(calls[0].args[0], event);
        assert.equal(calls[0].args[1], second);
      } else {
        assert.equal(button.props.onClick, scope.chooseEnglishReport, 'Fallback must use the extracted locale handler');
        scope.reportLocaleError = 'previous failure';
        button.props.onClick(event, second);
        assert.equal(calls.length, 1);
        assert.equal(calls[0].name, 'persistReportLocale');
        assert.deepStrictEqual(calls[0].args, ['en-US']);
        assert.equal(scope.reportLocaleError, '');
      }
    }
    count++;
  }
  assert.equal(count, 30720);
});

test('the opted-in report language control belongs only to the selected exact run', () => {
  assert.equal(scopedDeclarations.length, 2, 'Use the actual scoped selector and URL identity reader');
  const bridgePath = path.join(root, 'apps/web/app/AssessmentMarkdownCopyBridge.tsx');
  const bridge = ts.createSourceFile(bridgePath, fs.readFileSync(bridgePath, 'utf8'), ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const bridgeLocale = bridge.statements.find(node => ts.isFunctionDeclaration(node) && node.name?.text === 'activeReportLanguage');
  assert.ok(bridgeLocale, 'Use the actual Markdown action locale resolver');
  const fixture = ts.transpileModule([...scopedDeclarations, bridgeLocale.getText(bridge)].join('\n'), {
    compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX},
  }).outputText;
  const first = 'comprun_' + 'a'.repeat(32), next = 'comprun_' + 'b'.repeat(32);
  const forbidden = () => { throw Error('Choosing a report language must not change global preferences or start network work'); };
  const window = {
    location: {search: '?run_id=' + first + '&report_locale=en-US'},
    get localStorage() {return forbidden();},
    get history() {return forbidden();},
    dispatchEvent: forbidden,
    fetch: forbidden,
  };
  const slots = [];
  let cursor = 0, busy = false;
  const scope = {
    exports: {}, window, URLSearchParams, process: {env: {}}, fetch: forbidden,
    useReportActionState: () => ({requestedReportLanguage: 'en', artifactAction: null}),
    useState(initial) {
      const i = cursor++;
      if (!(i in slots)) slots[i] = initial;
      return [slots[i], value => {slots[i] = value;}];
    },
    reportLanguageForRequest: value => value,
    spanish: () => false,
    require(name) {
      assert.equal(name, 'react/jsx-runtime');
      const jsx = (type, props) => ({type, props});
      return {jsx, jsxs: jsx};
    },
  };
  vm.runInNewContext(fixture, scope);
  const render = (id, locale = 'en') => {
    cursor = 0;
    return scope.useScopedReportActions({
      locale, copy: {languageEnglish: 'English', languageMexicanSpanish: 'español de México'},
      hydrated: true, reportReady: true, running: false, phase: 'review_required',
      protectedRunId: id, reportedRunId: id,
    });
  };
  const actions = {
    getAttribute: name => name === 'data-run-id' ? first : name === 'data-run-report-language' ? 'es-MX' : null,
    querySelector: () => busy ? {} : null,
  };
  const selectIn = state => state.renderReportLanguagePicker().props.children[0].props.children[1];
  assert.equal(render(first).requestedReportLanguage, 'en');
  const spanishLabel = render(first, 'es-MX').renderReportLanguagePicker().props.children[0].props.children[0];
  assert.equal([spanishLabel.props.children].flat().join('').trim(), 'Idioma del informe');
  const select = selectIn(render(first));
  const selection = {value: 'es-MX', closest: () => ({querySelector: () => actions})};
  busy = true;
  select.props.onChange({currentTarget: selection});
  assert.equal(selection.value, 'en');
  assert.equal(render(first).requestedReportLanguage, 'en');
  busy = false;
  selection.value = 'es-MX';
  select.props.onChange({currentTarget: selection});
  assert.equal(render(first).scopedReportLanguage, 'es-MX');
  assert.equal(scope.activeReportLanguage(actions), 'es-MX');
  assert.equal(window.location.search, '?run_id=' + first + '&report_locale=en-US');
  window.location.search = '?run_id=' + next;
  assert.equal(render(next).scopedReportLanguage, undefined);
  assert.equal(render(next).requestedReportLanguage, 'en');
  assert.equal(scope.activeReportLanguage(actions), 'en');
  window.location.search = '';
  assert.equal(render('').renderReportLanguagePicker(), null);
  assert.equal(render(first).renderReportLanguagePicker(), null);
  window.location.search = '?run_id=' + first;
  scope.process.env.NEXT_PUBLIC_NICO_REVIEW_PDF_CANARY_RUN_ID = first;
  assert.equal(render(first).renderReportLanguagePicker(), null);
});
