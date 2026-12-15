#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
out="$PWD/run"
archive="$PWD/results.zip"
unset STENCIL_GPU_KERNEL STENCIL_GPU_BZ STENCIL_GPU_PAD STENCIL_GPU_REFERENCE_FP64 STENCIL_GPU_REPORT_DISPATCH
status() {
    if [[ -s "$out/controller.pid" ]]; then
        ps -p "$(cat "$out/controller.pid")" -o pid,stat,etime,cmd || true
    fi
    squeue -u "$USER" || true
    tail -n 12 "$out/controller.log"
    if [[ -f "$out/verdict.json" ]]; then cat "$out/verdict.json"; fi
}
case "${1:-status}" in
    start|resume)
        if [[ "$1" == start ]]; then
            mkdir "$out"
            scratch=$(mktemp -d /tmp/stencil3d-final.XXXXXXXX)
            printf '%s\n' "$scratch" > "$out/scratch.path"
            args=(run --final-matrix --scratch-dir "$scratch" --node gpu4 --repeat 7)
        else
            test -s "$out/plan.json"
            args=(resume)
            if [[ "${2:-}" == --retry-build ]]; then args+=(--retry-build); fi
        fi
        if [[ -s "$out/controller.pid" ]] && kill -0 "$(cat "$out/controller.pid")" 2>/dev/null; then
            echo 'Controller PID is still active. Check status first.' >&2
            exit 1
        fi
        nohup python3 -u benchmark/gpu4_campaign.py "${args[@]}" --out "$out" >> "$out/controller.log" 2>&1 </dev/null &
        printf '%s\n' "$!" > "$out/controller.pid"
        sleep 2
        status
        kill -0 "$(cat "$out/controller.pid")" 2>/dev/null || test -s "$out/verdict.json"
        ;;
    status) status ;;
    watch) exec watch -n 5 bash benchmark/gpu4_final.sh status ;;
    pack)
        python3 - "$out" "$archive" <<'PY'
import json, sys, zipfile
from pathlib import Path
out, archive = map(Path, sys.argv[1:])
v = out/'verdict.json'
if not v.exists():
    raise SystemExit('No verdict yet. Check controller.log and status.')
verdict = json.loads(v.read_text())
print(verdict)
if verdict['passed'] != 540 or verdict['total'] != 540:
    print('WARNING: incomplete scan. Packaging diagnostics.')
with zipfile.ZipFile(archive, 'x', zipfile.ZIP_DEFLATED) as z:
    for p in sorted(out.rglob('*')):
        if p.is_file() and not p.is_symlink() and p.suffix in ('.csv','.log','.json','.pid','.path'):
            z.write(p, p.relative_to(out))
with zipfile.ZipFile(archive) as z:
    if z.testzip() is not None:
        raise SystemExit('ZIP integrity failure')
print(archive)
PY
        sha256sum "$archive"
        ;;
    clean)
        python3 - "$out" "$archive" "${2:-}" <<'PY'
import hashlib, json, sys
from pathlib import Path
out, archive = map(Path, sys.argv[1:3])
if not archive.is_file() or hashlib.sha256(archive.read_bytes()).hexdigest() != sys.argv[3]:
    raise SystemExit('Supply the SHA256 of the verified local results.zip')
v = json.loads((out/'verdict.json').read_text())
if v['passed'] != 540 or v['total'] != 540:
    raise SystemExit('Incomplete run, retaining files.')
root = Path((out/'scratch.path').read_text().strip())
if root.parent != Path('/tmp') or not root.name.startswith('stencil3d-final.') or root.is_symlink():
    raise SystemExit('Unexpected scratch path')
if root.exists():
    marker = root/'.stencil3d-owner'
    if marker.is_symlink() or marker.read_text() != str(out) or list(root.iterdir()) != [marker]:
        raise SystemExit('Scratch is not empty or ownership differs, retaining files.')
    marker.unlink()
    root.rmdir()
archive.unlink()
print('Removed verified remote results.zip and empty scratch. Source, logs and checkpoints retained.')
PY
        ;;
    *) echo 'Use start, status, watch, resume, pack or clean' >&2; exit 2 ;;
esac
