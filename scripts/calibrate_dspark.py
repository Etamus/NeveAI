"""Measure DSpark on this device without changing chat history or starting a chat server in Neve."""
import argparse
import errno
import json
import os
import socket
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from neveai.utils import dspark


def request(url, body=None, timeout=10):
    data = None if body is None else json.dumps(body).encode()
    with urllib.request.urlopen(urllib.request.Request(url, data, headers={'Content-Type':'application/json'}),
                                timeout=timeout) as response:
        return json.load(response)


def require_idle():
    base = 'http://127.0.0.1:8080'
    try:
        media = request(base + '/llamacpp/media-state', timeout=3)
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, OSError) and exc.reason.errno in (errno.ECONNREFUSED, 10061):
            return  # Offline calibration is supported.
        raise RuntimeError('Não foi possível confirmar que a Neve está ociosa.') from exc
    if (media['busy'] or media['standalone_media_active'] or media['loaded_models']
            or request(base + '/api/tasks', timeout=3)['tasks']):
        raise RuntimeError('Descarregue a LLM e aguarde as tarefas da Neve antes de medir.')


def measure(binary, pair, ctx, cache, draft_args, prompt):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    url = f'http://127.0.0.1:{port}'
    cmd = [str(binary), '-m', str(pair.target), '--host', '127.0.0.1', '--port', str(port),
           '-ngl', 'all', '-np', '1', '-c', str(ctx), '-ctk', cache, '-ctv', cache, '-fa', 'auto',
           '--no-webui', *draft_args]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    try:
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline and proc.poll() is None:
            try:
                if request(url+'/health', timeout=1).get('status') == 'ok':
                    break
            except OSError:
                pass
            time.sleep(.25)
        else:
            raise RuntimeError(f'Falha ao iniciar o servidor de medição (código {proc.poll()}).')
        for text, length in [('Era uma vez', 16), (prompt, 128)]:
            result = request(url+'/completion', dict(prompt=text, temperature=0, seed=42,
                             n_predict=length, ignore_eos=True, cache_prompt=False), timeout=180)
        timings = result['timings']
        if timings['predicted_n'] != 128 or (draft_args and not timings.get('draft_n')):
            raise RuntimeError('Medição incompleta ou sem rascunhos; resultado não salvo.')
        return timings['predicted_per_second']
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('model', type=Path)
    parser.add_argument('--directory', type=Path, default=ROOT/'components/dspark')
    parser.add_argument('--ctx', type=int, default=8192)
    parser.add_argument('--cache', choices=['f16','q8_0','q4_0'], default='f16')
    args = parser.parse_args()
    binary = ROOT/'llamacpp-server/bin'/('llama-server.exe' if os.name == 'nt' else 'llama-server')
    directory = args.directory.resolve()
    pair = dspark.find_pair(args.model.resolve(strict=True), directory)
    build, backend, device, _ = dspark.runtime_device(binary)
    if not build or not backend.startswith('CUDA') or args.ctx < 1024:
        parser.error('Este calibrador requer um build identificado, uma GPU CUDA e contexto >= 1024.')
    require_idle()
    draft = dspark.plan_draft(pair, binary, args.ctx, -1, False, args.cache, False)
    profile = dict(target=pair.target.name, draft=pair.draft.name, build=build, device=device,
                   n_ctx=args.ctx, cache_type=args.cache, depth=pair.depth)
    prompts = ['Explique como funciona um motor elétrico:', 'Implemente uma ordenação estável em Python:\n',
               'Conte uma história sobre uma viagem inesperada:\n']
    rates = {False:[], True:[]}
    for i, prompt in enumerate(prompts):
        for enabled in ((False, True) if i % 2 == 0 else (True, False)):
            require_idle()
            rate = measure(binary, pair, args.ctx, args.cache, draft if enabled else [], prompt)
            rates[enabled].append(rate)
            print(f'{"DSpark" if enabled else "Normal"}: {rate:.1f} tokens/s', flush=True)
    row = dict(profile, runs=len(prompts), baseline_tps=statistics.median(rates[False]),
               dspark_tps=statistics.median(rates[True]))
    path = directory/'benchmarks.json'
    temp = directory/f'.benchmarks-{os.getpid()}.tmp'
    with (directory/'.benchmarks.lock').open('x') as lock:
        try:
            rows = dspark._json(path, [])
            if not isinstance(rows,list):
                raise ValueError('benchmarks.json inválido; nenhuma alteração salva.')
            rows = [r for r in rows if not all(r.get(k) == v for k,v in profile.items())]
            temp.write_text(json.dumps([*rows,row], indent=2), encoding='utf-8')
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)
            lock.close()
            Path(lock.name).unlink()
    print(json.dumps(row, ensure_ascii=False))


if __name__ == '__main__':
    main()
