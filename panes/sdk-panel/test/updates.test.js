// @ts-check
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { explainFailure, isPackageName, isUpdateAvailable, latestCommand, updateCommand } from '../core/updates.js';

test('an update is there when the newest version is later than the one installed', () => {
  assert.equal(isUpdateAvailable('4.15.0', '4.14.0'), true);
  assert.equal(isUpdateAvailable('4.14.0', '4.14.0'), false);
  assert.equal(isUpdateAvailable('4.13.9', '4.14.0'), false);
  assert.equal(isUpdateAvailable('', '4.14.0'), false);
  assert.equal(isUpdateAvailable('4.15.0', undefined), false);
  assert.equal(isUpdateAvailable('not a version', '4.14.0'), false);
});

test('the commands that ask for and install the newest version', () => {
  assert.deepEqual(latestCommand('@servicenow/sdk'), { program: 'npm', argv: ['view', '@servicenow/sdk', 'version'] });
  assert.deepEqual(updateCommand({ kind: 'sdk' }), { program: 'npm', argv: ['install', '--global', '@servicenow/sdk@latest'] });
  assert.deepEqual(updateCommand({ kind: 'project', name: '@servicenow/aiux', manager: 'pnpm' }), {
    program: 'pnpm',
    argv: ['update', '@servicenow/aiux', '--latest'],
  });
  assert.deepEqual(updateCommand({ kind: 'project', name: '@servicenow/aiux', manager: 'npm' }), {
    program: 'npm',
    argv: ['install', '@servicenow/aiux@latest'],
  });
});

test('a name that is not a package name is refused, so a file cannot slip in an option', () => {
  for (const name of ['--global', '../x', '@servicenow/aiux --registry=http://x', '', 'A b']) {
    assert.equal(isPackageName(name), false);
    assert.throws(() => latestCommand(name));
    assert.throws(() => updateCommand({ kind: 'project', name, manager: 'npm' }));
  }
});

test('an update that pnpm ended over build scripts is explained, with the packages it names', () => {
  // As pnpm 12 prints it.
  const output = [
    'dependencies:',
    '+ core-js-pure 3.52.0',
    '',
    'Error: ERR_PNPM_IGNORED_BUILDS',
    '',
    '  \u00d7 updating dependencies',
    '  \u2570\u2500\u25b6 Ignored build scripts: core-js-pure@3.52.0, @scope/native@1.0.0-rc.1,',
    '      esbuild@0.25.0',
    '  help: Run "pnpm approve-builds" to pick which dependencies should be allowed',
    '        to run scripts.',
  ].join('\n');
  const said = explainFailure(output) ?? '';
  assert.match(said, /^The packages are installed, but pnpm skipped the build scripts of core-js-pure@3\.52\.0, @scope\/native@1\.0\.0-rc\.1, esbuild@0\.25\.0 and stopped there\./);
  assert.match(said, /pnpm approve-builds/);
  assert.match(said, /pnpm install/);
  // On one line, as earlier versions print it, and with no list at all.
  assert.match(explainFailure('ERR_PNPM_IGNORED_BUILDS  Ignored build scripts: esbuild@0.25.0. Run "pnpm approve-builds" to pick') ?? '', /scripts of esbuild@0\.25\.0 and/);
  assert.match(explainFailure('ERR_PNPM_IGNORED_BUILDS') ?? '', /scripts of some packages and/);
});

test('a failure the panel does not know is not explained', () => {
  assert.equal(explainFailure(''), undefined);
  assert.equal(explainFailure('ERR_PNPM_NO_MATCHING_VERSION  No matching version found'), undefined);
});
