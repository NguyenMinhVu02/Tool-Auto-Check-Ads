import test from 'node:test';
import assert from 'node:assert/strict';
import { REQUIREMENT_ICONS, REQUIREMENT_LEGEND } from './requirementLegend.js';

test('legend explains every requirement status shown on screen cards, in display order', () => {
  assert.deepEqual(REQUIREMENT_LEGEND.map((item) => item.status), ['ok', 'issue', 'unknown', 'na']);
  assert.deepEqual(REQUIREMENT_LEGEND.map((item) => item.icon), ['✅', '❌', '❔', '➖']);
  for (const item of REQUIREMENT_LEGEND) {
    assert.equal(REQUIREMENT_ICONS[item.status], item.icon);
    assert.ok(item.label.length > 0);
  }
  assert.match(REQUIREMENT_LEGEND[2].label, /chưa kiểm/i);
});
