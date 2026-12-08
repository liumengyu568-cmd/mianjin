"""Detached worker for a single web-requested competitor operation."""
import _bootstrap
import os
import subprocess
import signal
import sys
from pathlib import Path
from infra.competitor_runner import JamService, atomic, read_json
from infra.settings import llm_config

service = JamService(Path(sys.argv[1]))
with service.lock():
    job = read_json(service.root / 'state/web-job.json')
config = llm_config()
env = {**os.environ, 'LLM_BASE_URL': config['base_url'], 'LLM_MODEL': config['model'], 'LLM_API_KEY': config['api_key'],
       'PYTHONPATH': str(service.root / 'scanner/src'), 'COMPETITOR_WORKSPACE': str(service.root)}
args = ['node', '--import', 'tsx', 'orchestrator/src/web.ts', job['command']]
if job.get('run_id'): args.append(job['run_id'])
if job.get('force'): args.append('--force')
try:
    proc = subprocess.Popen(args, cwd=service.root, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    try:
        stdout, stderr = proc.communicate(timeout=7200)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGTERM)
        try:
            proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
        raise RuntimeError('任务超过两小时，已停止，可稍后继续')
    # Logs stay local. Only actionable, bounded errors are sent to the UI.
    print(stdout, flush=True)
    print(stderr, file=sys.stderr, flush=True)
    if proc.returncode: raise RuntimeError((stderr.strip() or stdout.strip())[-1500:])
    job.update(status='done', error='')
except Exception as exc:
    job.update(status='failed', error=str(exc))
with service.lock():
    atomic(service.root / 'state/web-job.json', job)
