import type { PipelineConfig, ScanSummary } from "../types.js";

export interface CoverageReport {
  source_count: number;
  confirmed: number;
  unconfirmed: number;
  coverage: number;
  level: "ok" | "warn" | "block";
  /** Same error text across sources usually means one systemic failure (e.g. all X accounts). */
  error_groups: Array<{ error: string; count: number; sources: string[] }>;
}

export function coverageReport(scan: ScanSummary, config: PipelineConfig): CoverageReport {
  const total = scan.summary.source_count;
  const unconfirmed = scan.summary.unconfirmed_source_count;
  const coverage = total > 0 ? (total - unconfirmed) / total : 0;
  const groups = new Map<string, string[]>();
  for (const source of scan.unconfirmed_sources) {
    // Account URLs differ, but one browser/network error can affect every X source.
    // Group by the error code so the main cause is not hidden below the top three.
    const raw = (source.error ?? "未知错误").split("\n")[0];
    const networkCode = raw.match(/net::(ERR_[A-Z_]+)/)?.[1];
    const error = source.source_id.startsWith('x-') && networkCode
      ? `X 页面访问失败（${networkCode}）；请检查扫描浏览器的网络与登录状态`
      : raw.slice(0, 160);
    groups.set(error, [...(groups.get(error) ?? []), source.source_id]);
  }
  const level = coverage < config.coverage.blockBelow ? "block" : coverage < config.coverage.warnBelow ? "warn" : "ok";
  return {
    source_count: total,
    confirmed: total - unconfirmed,
    unconfirmed,
    coverage: Math.round(coverage * 1000) / 1000,
    level,
    error_groups: [...groups.entries()]
      .map(([error, sources]) => ({ error, count: sources.length, sources }))
      .sort((a, b) => b.count - a.count),
  };
}

export function describeCoverage(report: CoverageReport): string {
  const percent = `${Math.round(report.coverage * 100)}%`;
  const lines = [`信息源覆盖率 ${percent}（${report.confirmed}/${report.source_count}）`];
  for (const group of report.error_groups.slice(0, 3)) {
    lines.push(`  · ${group.count} 个来源：${group.error}`);
  }
  return lines.join("\n");
}
