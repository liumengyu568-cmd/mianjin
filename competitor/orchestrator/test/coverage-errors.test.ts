import assert from 'node:assert/strict';
import test from 'node:test';
import { DEFAULT_CONFIG } from '../src/pipeline/config.js';
import { coverageReport, describeCoverage } from '../src/pipeline/stages/coverage.js';

test('different X account URLs share the same network failure group', () => {
  const sources = Array.from({length:20},(_,i)=>({source_id:`x-${i}`,
    error:`Page.goto: net::ERR_HTTP_RESPONSE_CODE_FAILURE at https://x.com/account${i}`}));
  const scan = {summary:{source_count:57,unconfirmed_source_count:21},
    unconfirmed_sources:[...sources,{source_id:'website',error:'HTTP 403'}]};
  const report=coverageReport(scan as never,DEFAULT_CONFIG);
  assert.equal(report.error_groups[0].count,20);
  assert.equal(report.level,'block');
  assert.match(describeCoverage(report),/20 个来源：X 页面访问失败/);
  assert.equal(report.error_groups[1].error,'HTTP 403');
});
