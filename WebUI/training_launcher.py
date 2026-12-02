"""Resume a local saved model through the existing training CLI; never unpickle DAT."""
import json
import os
from pathlib import Path
import subprocess
import threading
import time

from WebUI.training_output import find_training_process

ROOT = Path(__file__).resolve().parents[1]
_lock = threading.Lock()
_child = None
FLAGS = ('--training-data-src-dir', '--training-data-dst-dir', '--model-dir',
         '--model', '--force-model-name', '--pretraining-data-dir',
         '--pretrained-model-dir', '--force-gpu-idxs')


def training_activity(process, port, now=None):
    """An existing PID alone does not prove training: exited trainers can linger."""
    if process is None:
        return {'running':False,'process_present':False,'state':'stopped'}
    import psutil
    now=time.time() if now is None else now
    latest=0
    try:
        for entry in process.open_files():
            path=Path(entry.path)
            if path.suffix.lower() in ('.log','.out','.err') and any(path.is_relative_to(ROOT/f) for f in ('workspace','logs')):
                latest=max(latest,path.stat().st_mtime)
    except (OSError,TypeError,psutil.Error):
        pass
    try:
        listening=any(c.status=='LISTEN' and c.laddr and c.laddr.port==port for c in process.net_connections(kind='tcp'))
    except (OSError,TypeError,psutil.Error):
        listening=False
    try:recent_start=now-float(process.create_time())<600
    except (OSError,TypeError,ValueError,psutil.Error):recent_start=False
    recent_output=bool(latest and now-latest<600)
    active=listening or recent_output or recent_start
    return {'running':active,'process_present':True,
            'state':'running' if listening or recent_output else 'starting' if recent_start else 'stopped',
            'last_output_at':latest or None,
            'activity_reason':'' if active else '旧进程尚未退出，训练端口离线且超过 10 分钟没有日志更新'}


def gallery_context(root, info):
    current = os.path.normcase(os.path.realpath(root))
    bound = any(info.get(key) and current == os.path.normcase(os.path.realpath(info[key]))
                for key in ('src_dir', 'dst_dir'))
    return {'title': info['model'] if bound and info.get('model') else 'Face id groups',
            'mode': 'training-set' if bound else 'groups'}


def record_start(model_dir, src_dir='', dst_dir='', cpu_only=False, model='', name=''):
    """把这次训练的恢复参数记进 `<model_dir>/.last-training.json`。

    `resume_info()` 只认这个文件；从控制台启动的训练以前不留痕，于是
    看板「启动训练 / ?autostart=1」永远报"没有可恢复的模型"。
    只记目录与模型标识，不记密码类参数。
    """
    directory = Path(model_dir).resolve()
    record = directory / '.last-training.json'
    options = {'--model-dir': str(directory)}
    if src_dir:
        options['--training-data-src-dir'] = str(src_dir)
    if dst_dir:
        options['--training-data-dst-dir'] = str(dst_dir)
    if cpu_only:
        options['cpu_only'] = True
    if model:
        options['--model'] = str(model)
    if name:
        options['--force-model-name'] = str(name)
    try:
        directory.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(options, ensure_ascii=False)
        if record.is_file() and record.read_text(encoding='utf-8') == payload:
            return record
        temp = record.with_suffix('.tmp')
        temp.write_text(payload, encoding='utf-8')
        temp.replace(record)
    except OSError:
        return None
    return record


def recent_models():
    """List checkpoints in workspace model directories, newest first."""
    workspace = ROOT / 'workspace'
    rows = []
    try:
        directories = [entry for entry in workspace.iterdir() if entry.is_dir()]
    except OSError:
        return rows
    for directory in directories:
        for checkpoint in directory.glob('*_data.dat'):
            try:
                stem = checkpoint.name[:-len('_data.dat')]
                name, kind = stem.rsplit('_', 1)
                if name and (ROOT / 'models' / ('Model_' + kind)).is_dir():
                    rows.append({'id': str(checkpoint.resolve()), 'label': stem,
                                 'directory': directory.name, 'modified': checkpoint.stat().st_mtime})
            except (OSError, ValueError):
                continue
    return sorted(rows, key=lambda row: row['modified'], reverse=True)


def resume_info(model_dir, port=6789, selected_dat=None):
    directory = Path(model_dir).resolve()
    record = directory / '.last-training.json'
    process = find_training_process(port)
    options = {}
    if record.is_file():
        try:
            options = json.loads(record.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            pass
    if process:
        args = process.cmdline()
        active_options = {flag: args[i+1] for i, flag in enumerate(args[:-1]) if flag in FLAGS}
        active_options['cpu_only'] = '--cpu-only' in args
        if active_options.get('--model-dir') and Path(active_options['--model-dir']).resolve() == directory:
            options = active_options
        # Remember dataset/model identity while a verified training process exists.
        if options.get('--model-dir') and Path(options['--model-dir']).resolve() == directory:
            text = json.dumps(options, ensure_ascii=False)
            if not record.is_file() or record.read_text(encoding='utf-8') != text:
                temp = record.with_suffix('.tmp')
                temp.write_text(text, encoding='utf-8')
                temp.replace(record)
    files = sorted(directory.glob('*_data.dat'), key=lambda p:p.stat().st_mtime, reverse=True)
    selected = None
    if selected_dat is not None:
        selected = Path(selected_dat).resolve()
        if selected.parent != directory or not selected.is_file() or not selected.name.endswith('_data.dat'):
            raise ValueError('选择的模型已不存在，请刷新列表')
    elif options.get('--model') and options.get('--force-model-name'):
        selected = directory / (options['--force-model-name']+'_'+options['--model']+'_data.dat')
        if not selected.is_file():
            selected = None
    if selected is None and files:
        selected = files[0]
    result = {**training_activity(process,port), 'pid':process.pid if process else None,
              'process_started_at':process.create_time() if process else None,
              'available':False, 'model':'', 'reason':'没有可恢复的模型 DAT'}
    if selected is None:
        return result, []
    stem = selected.name[:-len('_data.dat')]
    try:
        name, kind = stem.rsplit('_', 1)
    except ValueError:
        return result, []
    if not (ROOT/'models'/('Model_'+kind)).is_dir():
        return result, []
    options.update({'--model-dir':str(directory), '--force-model-name':name, '--model':kind})
    options.setdefault('--training-data-src-dir', str(ROOT/'workspace/data_src/aligned'))
    options.setdefault('--training-data-dst-dir', str(ROOT/'workspace/data_dst/aligned'))
    argv = [str(ROOT/'python/python.exe'), str(ROOT/'main.py'), 'train']
    for flag in FLAGS:
        if options.get(flag):
            argv += [flag, str(options[flag])]
    argv += ['--silent-start', '--no-preview', '--webui-port', str(port)]
    if options.get('cpu_only'):
        argv.append('--cpu-only')
    valid = all(Path(options[f]).is_dir() for f in ('--training-data-src-dir','--training-data-dst-dir'))
    result.update(available=valid, model=stem, dat=str(selected),
                  src_dir=os.path.realpath(options['--training-data-src-dir']),
                  dst_dir=os.path.realpath(options['--training-data-dst-dir']),
                  reason='' if valid else '上次训练数据目录不存在')
    return result, argv


def _child_env():
    """训练子进程的环境：补齐 APPDATA。

    从服务/受限 shell 拉起训练时 `APPDATA` 可能缺失，`core/leras/device.py` 的
    GPU 枚举子进程会因此 KeyError 崩掉，父进程一直等设备队列 -> 训练停在"启动中"、
    6789 永远不服务（实测 2026-10-22 01:5x 的 pid 11232 就是这样）。
    """
    env = dict(os.environ, PYTHONUNBUFFERED='1')
    if not env.get('APPDATA') and os.name == 'nt':
        env['APPDATA'] = str(Path.home() / 'AppData' / 'Roaming')
    return env


def resume(model_dir, port=6789, selected_dat=None):
    global _child
    with _lock:
        info, argv = resume_info(model_dir, port, selected_dat=selected_dat)
        if info['process_present']:
            if not info['running']:
                raise ValueError('旧训练进程尚未退出，不能重复启动；请先处理旧进程')
            if selected_dat is not None:
                process = find_training_process(port)
                args = process.cmdline() if process else []
                active = {flag: args[i+1] for i, flag in enumerate(args[:-1]) if flag in FLAGS}
                active_name = active.get('--force-model-name', '') + '_' + active.get('--model', '') + '_data.dat'
                if not active.get('--model-dir') or (Path(active['--model-dir']) / active_name).resolve() != Path(selected_dat).resolve():
                    raise ValueError('已有其他模型正在训练，请先结束当前训练')
            return dict(info, started=False, running=True)
        if _child is not None and _child.poll() is None:
            if selected_dat is not None:
                raise ValueError('训练正在启动，请稍后再选择模型')
            return dict(info,started=False,running=True,state='starting',process_present=True,pid=_child.pid)
        if not info['available']:
            raise ValueError(info['reason'])
        log = ROOT/'logs'/'training-resume.log'
        log.parent.mkdir(exist_ok=True)
        with log.open('ab') as output:
            _child = subprocess.Popen(argv, cwd=ROOT, stdin=subprocess.DEVNULL,
                stdout=output, stderr=subprocess.STDOUT,
                env=_child_env(),
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        return dict(info, started=True, running=True, pid=_child.pid)


def force_stop(pid, started_at, port=6789):
    """Stop only the verified trainer shown at confirmation, including its children.

    No save is attempted: this is the escape hatch for an unresponsive trainer.
    The birth time prevents a stale browser action from targeting a reused PID.
    """
    import psutil
    if (type(pid) is not int or pid <= 0 or type(started_at) not in (int, float)
            or not started_at > 0):
        raise ValueError('训练进程信息无效，请刷新看板后重试')
    with _lock:
        process = find_training_process(port)
        if process is None:
            raise ValueError('没有可验证的训练进程，请刷新看板')
        try:
            if process.pid != pid or process.create_time() != started_at:
                raise ValueError('训练进程已变化，请刷新看板并重新确认')
            # Snapshot descendants before stopping the parent, so it cannot
            # respawn workers. psutil checks identity again before kill().
            children = process.children(recursive=True)
        except psutil.Error as error:
            raise ValueError('无法核对训练进程：'+type(error).__name__) from error
        errors = {}
        try:
            process.kill()
        except psutil.NoSuchProcess:
            pass
        except psutil.Error as error:
            raise ValueError('无法中止训练进程：'+type(error).__name__) from error
        for child in reversed(children):
            try:
                child.kill()
            except psutil.NoSuchProcess:
                pass
            except psutil.Error as error:
                errors[child.pid] = type(error).__name__
        gone, alive = psutil.wait_procs([process, *children], timeout=5)
        remaining = [{'pid':p.pid, 'error':errors.get(p.pid, '等待退出超时')} for p in alive]
        return {'ok':not remaining, 'terminated':[p.pid for p in gone], 'remaining':remaining,
                'message':'已强制中止训练，未保存的进度不会保留' if not remaining else '部分进程未退出，请检查权限后重试'}
