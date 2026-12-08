import { existsSync, readdirSync, readFileSync, renameSync, statSync, writeFileSync } from "node:fs";
import { basename, join } from "node:path";

import { fileVersions } from "./config.js";
import { STAGES, type Manifest, type PipelineConfig, type ScanSummary, type StageName, type StageRecord } from "./types.js";

/** Fixed file names inside one run directory. */
export const FILES = {
  manifest: "manifest.json",
  scan: "scan.json",
  coverage: "coverage.json",
  candidates: "candidates.json",
  index: "index.txt",
  triage: "triage.json",
  judgments: "judgments.json",
  decisions: "decisions.json",
  review: "review.json",
  draft: "draft.md",
  checks: "checks.json",
  final: "final.md",
  metrics: "metrics.json",
} as const;

export function readJson<T>(path: string): T {
  return JSON.parse(readFileSync(path, "utf8")) as T;
}

export function writeJson(path: string, value: unknown): void {
  const temporary = `${path}.tmp`;
  writeFileSync(temporary, `${JSON.stringify(value, null, 2)}\n`, "utf8");
  renameSync(temporary, path);
}

export function runsDir(root: string): string {
  return join(root, "runs");
}

/** Resolve a run argument: a run id, a unique id prefix/suffix, a path, or "latest". */
export function resolveRunDir(root: string, ref: string | undefined): string {
  const dir = runsDir(root);
  const runs = existsSync(dir)
    ? readdirSync(dir).filter((name) => existsSync(join(dir, name, FILES.manifest))).sort()
    : [];
  if (!ref || ref === "latest") {
    const latest = runs.sort((a, b) => statSync(join(dir, a)).mtimeMs - statSync(join(dir, b)).mtimeMs).at(-1);
    if (!latest) throw new Error(`${dir} 下还没有运行记录`);
    return join(dir, latest);
  }
  if (existsSync(join(ref, FILES.manifest))) return ref;
  const matches = runs.filter((name) => name === ref || name.startsWith(ref) || name.endsWith(ref));
  if (matches.length !== 1) {
    throw new Error(matches.length ? `运行 "${ref}" 不唯一：${matches.join(", ")}` : `找不到运行 "${ref}"`);
  }
  return join(dir, matches[0]);
}

export class RunStore {
  readonly dir: string;
  readonly id: string;
  manifest: Manifest;

  private constructor(dir: string, manifest: Manifest) {
    this.dir = dir;
    this.id = basename(dir);
    this.manifest = manifest;
  }

  static create(root: string, scan: ScanSummary, config: PipelineConfig, phoenixProject: string): RunStore {
    const dir = scan.run_dir;
    const runId = basename(dir);
    const manifest: Manifest = {
      run_id: runId,
      date: scan.target_date ?? scan.generated_at.slice(0, 10),
      ...(scan.target_date ? { target_date: scan.target_date } : {}),
      window_hours: scan.window_hours,
      scan_id: scan.scan_id,
      created_at: new Date().toISOString(),
      versions: fileVersions(root),
      models: { ...config.models },
      trace: { session_id: runId, phoenix_project: phoenixProject },
      stages: Object.fromEntries(STAGES.map((stage) => [stage, { status: "pending" }])) as Manifest["stages"],
      warnings: [],
    };
    const store = new RunStore(dir, manifest);
    store.save();
    return store;
  }

  static open(dir: string): RunStore {
    return new RunStore(dir, readJson<Manifest>(join(dir, FILES.manifest)));
  }

  path(name: keyof typeof FILES): string {
    return join(this.dir, FILES[name]);
  }

  has(name: keyof typeof FILES): boolean {
    return existsSync(this.path(name));
  }

  read<T>(name: keyof typeof FILES): T {
    return readJson<T>(this.path(name));
  }

  write(name: keyof typeof FILES, value: unknown): void {
    if (typeof value === "string") writeFileSync(this.path(name), value, "utf8");
    else writeJson(this.path(name), value);
  }

  stage(name: StageName): StageRecord {
    return (this.manifest.stages[name] ??= { status: "pending" });
  }

  updateStage(name: StageName, patch: Partial<StageRecord>): void {
    this.manifest.stages[name] = { ...this.stage(name), ...patch };
    this.save();
  }

  warn(message: string): void {
    if (!this.manifest.warnings.includes(message)) this.manifest.warnings.push(message);
    this.save();
  }

  /** First stage that is not done, or undefined when the run is complete. */
  nextStage(): StageName | undefined {
    return STAGES.find((stage) => this.stage(stage).status !== "done");
  }

  save(): void {
    writeJson(join(this.dir, FILES.manifest), this.manifest);
  }
}
