import test from 'node:test';
import assert from 'node:assert/strict';
import { aiGate, autoInstallTools, setupSummary, toolStatus } from './setupStatus.js';

test('aiGate blocks the audit before it starts when no AI CLI is installed', () => {
  const blocked = aiGate([], false);
  assert.equal(blocked.blocked, true);
  assert.match(blocked.message, /Claude/);
  assert.match(blocked.message, /Codex/);
  assert.equal(aiGate([{ id: 'claude', installed: true }], false).blocked, false);
  assert.equal(aiGate([{ id: 'codex', installed: false }], false).blocked, true);
  assert.equal(aiGate([], true).blocked, false); // still detecting: do not flash a false warning
});

test('setupSummary lists the AI CLIs that can still be installed', () => {
  const summary = setupSummary({ items: [
    { id: 'java', required: true, installed: true },
    { id: 'claude', ai: true, installed: false },
    { id: 'codex', ai: true, installed: false },
  ] });
  assert.equal(summary.aiMissing, true);
  assert.deepEqual(summary.aiChoices, ['claude', 'codex']);
  assert.equal(setupSummary({ items: [{ id: 'codex', ai: true, installed: true }] }).aiMissing, false);
});

test('toolStatus marks missing required, optional and login-needed tools', () => {
  assert.equal(toolStatus({ installed: false, required: true }), 'missing');
  assert.equal(toolStatus({ installed: false, required: false }), 'optional');
  assert.equal(toolStatus({ installed: true, ai: true, logged_in: false }), 'login');
  assert.equal(toolStatus({ installed: true, ai: true, logged_in: null }), 'ok');
});

test('setupSummary installs Claude with the required tools when no AI is present', () => {
  const summary = setupSummary({ ready: false, items: [
    { id: 'java', required: true, installed: false },
    { id: 'jadx', required: true, installed: true },
    { id: 'claude', ai: true, installed: false },
    { id: 'codex', ai: true, installed: false },
  ] });
  assert.deepEqual(summary.installAll, ['java', 'claude']);
  assert.equal(summary.ready, false);
});

test('setupSummary skips AI install when one AI CLI exists', () => {
  const summary = setupSummary({ ready: true, items: [
    { id: 'java', required: true, installed: true },
    { id: 'codex', ai: true, installed: true, logged_in: true },
    { id: 'claude', ai: true, installed: false },
  ] });
  assert.deepEqual(summary.installAll, []);
  assert.equal(summary.needsLoginHint, false);
});

test('autoInstallTools installs Java and JADX without a click, but never picks an AI', () => {
  const status = { items: [
    { id: 'java', required: true, installed: false },
    { id: 'jadx', required: true, installed: false },
    { id: 'claude', ai: true, installed: false },
  ] };
  assert.deepEqual(autoInstallTools(status), ['java', 'jadx']);
  assert.deepEqual(autoInstallTools({ items: [{ id: 'jadx', required: true, installed: true }] }), []);
  assert.deepEqual(autoInstallTools(null), []);
});

test('a Gemini key counts as an AI but is never offered as a CLI install', () => {
  const items = [
    { id: 'claude', ai: true, installed: false },
    { id: 'gemini', ai: true, key: true, installed: false },
  ];
  assert.deepEqual(setupSummary({ items }).aiChoices, ['claude']);
  assert.equal(setupSummary({ items }).cliMissing, true);
  const withKey = setupSummary({ items: [items[0], { ...items[1], installed: true, logged_in: true }] });
  assert.equal(withKey.aiMissing, false);
  assert.equal(withKey.cliMissing, true);
  assert.deepEqual(withKey.installAll, []);
  assert.match(aiGate([], false).message, /Gemini/);
});
