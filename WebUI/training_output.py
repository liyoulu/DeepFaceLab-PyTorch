"""Read bounded output tails from files already held open by a verified trainer.

No model imports, process injection, console input, or arbitrary file requests.
"""
from pathlib import Path
import math
import re
import threading
import time
from difflib import SequenceMatcher
from datetime import datetime, timedelta

from WebUI.monitor_protocol import SECRET_FLAGS
from WebUI.save_progress import save_progress

ROOT = Path(__file__).resolve().parents[1]
_run_starts = {}
RUN_HEADER = re.compile(rb'(?:' + re.escape('当前迭代'.encode('utf-8')) + rb'|'
                        + re.escape('当前迭代'.encode('gb18030'))
                        + rb'|CURRENT ITER(?:ATION)?)\s*[:=]\s*(\d+)', re.I)


def run_start(path):
    stat = path.stat()
    key = (str(path), getattr(stat, 'st_birthtime', stat.st_ctime))
    if key not in _run_starts:
        # Loader progress precedes the model header by several MB. Cache only
        # successful reads, so opening the UI during model loading still works.
        with path.open('rb') as stream:
            match = RUN_HEADER.search(stream.read(8 * 1024 * 1024))
        if match:
            if len(_run_starts) >= 16:
                _run_starts.clear()
            _run_starts[key] = int(match[1])
    return _run_starts.get(key)


class TerminalFeed:
    """Merge observed tail changes, preserving updates to a CR progress line.

    Old split logs have no common clock: initial tails are shown in source order;
    subsequent changes follow observation order, never invented timestamps.
    """
    def __init__(self):
        self.pid = None
        self.snapshots = {}
        self.rows = []
        self.lock = threading.Lock()

    def update(self, data):
        with self.lock:
            if data.get('status') != 'ready':
                return '\n'.join(row[1] for row in self.rows)
            if self.pid != data.get('pid'):
                self.pid = data.get('pid')
                self.snapshots.clear()
                self.rows.clear()
            for stream in data.get('streams', []):
                name, text = stream['name'], stream.get('text', '')
                previous = self.snapshots.get(name)
                if text == previous:
                    continue
                lines = text.splitlines()
                old = previous.splitlines() if previous is not None else []
                if old:
                    match = SequenceMatcher(None, old, lines, autojunk=False).find_longest_match()
                    new = lines[match.b + match.size:] if match.size else lines
                    if not match.size:
                        self.rows[:] = [row for row in self.rows if row[0] != name]
                    # A changed, unterminated last line overwrites that stream's progress.
                    if previous and not previous.endswith('\n') and new:
                        for index in range(len(self.rows)-1, -1, -1):
                            if self.rows[index][0] == name:
                                del self.rows[index]
                                break
                else:
                    new = lines
                self.rows.extend((name, line) for line in new)
                self.snapshots[name] = text
            del self.rows[:-180]
            return '\n'.join(line for _, line in self.rows)
ANSI = re.compile(r'\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))')
SAVED_LOSS = re.compile(rb'^\[(?P<time>\d\d:\d\d:\d\d)\]\[#(?P<iter>\d+)\]'
                        rb'\[[^\]]+\](?:\[lr:[^\]]+\])?'
                        rb'(?P<losses>(?:\[-?[0-9.]+(?:[eE][+-]?\d+)?\]){2,10})$')
TRAINING_STEP_CR = re.compile(
    r'(?<![^\r\n])(' + SAVED_LOSS.pattern.decode('ascii')[1:-1] + r')\r(?!\n)')


STEP_TIMING = re.compile(r'\[#(\d+)\]\[(?:(\d+)ms|([0-9.]+)s)\]')


def iterations_per_hour(text, limit: int = 400):
    """从终端每行的 `[#iter][1512ms]` 估"每小时多少迭代"（中位数，抗抖动）。"""
    matches = STEP_TIMING.findall(text or '')[-limit:]
    values = []
    for _iter, milliseconds, seconds in matches:
        try:
            value = float(milliseconds) if milliseconds else float(seconds) * 1000.0
        except (TypeError, ValueError):
            continue
        if value > 0:
            values.append(value)
    if len(values) < 5:
        return None
    values.sort()
    median = values[len(values) // 2]
    return 3600000.0 / median if median > 0 else None


def estimated_rate(streams, model_dir):
    """还没攒够保存均值时的估算：检查点斜率 × 实测速度。

    两个输入都是真实数据（`loss_history` 的最小二乘 / 终端里的每迭代耗时），
    输出标 `estimated=True`，前端显示成 `≈`，不冒充"保存均值的每小时斜率"。
    """
    try:
        from core import checkpoint_stats
        slope = checkpoint_stats.trend(model_dir)
    except Exception:
        slope = None
    if not slope:
        return None
    speed = None
    for stream in streams or []:
        speed = iterations_per_hour(stream.get('text', ''))
        if speed:
            break
    if not speed:
        return None
    return {'status': 'ready', 'estimated': True,
            'src_per_hour': slope['src_per_iter'] * speed,
            'dst_per_hour': slope['dst_per_iter'] * speed,
            'iters_per_hour': speed, 'rows': slope['rows'],
            'note': '估算 · 检查点最近 %d 次迭代的斜率 × 实测 %.2f it/s'
                    % (slope['rows'], speed / 3600.0)}


def summary_from_records(records):
    """保存摘要：最后一条 + 与上一条的区间步数。"""
    if not records:
        return {'status': 'pending', 'message': '等待模型保存后的区间均值'}
    latest = dict(records[-1])
    latest['status'] = 'ready'
    previous = records[-2] if len(records) > 1 else None
    latest['start_iter'] = previous['iter'] + 1 if previous else None
    latest['count'] = latest['iter'] - previous['iter'] if previous else None
    return latest


def _slope_result(points):
    """points = [(ts, src, dst)] 升序；返回每小时变化率（最小二乘）。"""
    span = points[-1][0] - points[0][0]
    times = [(point[0] - points[0][0]) / 3600 for point in points]
    mean_time = sum(times) / len(times)
    denominator = sum((value - mean_time) ** 2 for value in times)
    if not denominator:
        return None
    result = {'status': 'ready', 'span_minutes': round(span / 60), 'count': len(points)}
    for index, side in ((1, 'src'), (2, 'dst')):
        mean_loss = sum(point[index] for point in points) / len(points)
        result[side + '_per_hour'] = sum((t - mean_time) * (point[index] - mean_loss)
                                         for t, point in zip(times, points)) / denominator
    return result


def rate_from_records(records, updated_at):
    """保存均值的每小时斜率：只要最近 1 小时内 >=3 条、且跨度 >=30 分钟。"""
    pending = {'status': 'pending', 'message': '等待至少 3 条保存均值，时间跨度需达到 30 分钟'}
    points = []
    for record in records:
        timestamp = record.get('ts')
        if timestamp is None:
            try:
                hour, minute, second = map(int, record['time'].split(':'))
            except (KeyError, ValueError):
                continue
            cursor = datetime.fromtimestamp(updated_at)
            timestamp = cursor.replace(hour=hour, minute=minute, second=second, microsecond=0).timestamp()
            if timestamp > updated_at + 1:
                timestamp -= 86400
        if 0 <= updated_at - timestamp <= 3600:
            points.append((timestamp, record['src'], record['dst']))
    points.sort()
    if len(points) < 3 or points[-1][0] - points[0][0] < 1800:
        return pending
    return _slope_result(points) or pending


def model_dir_from_args(args):
    """从训练进程的命令行里拿 --model-dir（相对路径按仓库根解析）。"""
    try:
        index = list(args).index('--model-dir')
        value = str(args[index + 1])
    except (ValueError, IndexError, TypeError):
        return None
    path = Path(value)
    return path if path.is_absolute() else (ROOT / path)


def model_name_from_args(args):
    """--force-model-name 给的模型名（没有就返回 None，按整个目录看）。"""
    try:
        return str(list(args)[list(args).index('--force-model-name') + 1])
    except (ValueError, IndexError, TypeError):
        return None


def saved_records(data):
    """Trainer emits save-interval means with LF; live steps end with CR.

    Keep this distinction before normalizing terminal control characters.
    See Trainer.py shared_state['after_save'] / mean(loss_history[save_iter:iter]).
    """
    records = []
    for raw in data.split(b'\n')[:-1]:
        line = raw.removesuffix(b'\r').rsplit(b'\r', 1)[-1]
        match = SAVED_LOSS.fullmatch(line)
        if not match:
            continue
        try:
            values = [float(v) for v in re.findall(rb'\[([^\]]+)\]', match['losses'])]
        except ValueError:
            continue
        if not all(math.isfinite(v) for v in values):
            continue
        record = {'status': 'ready', 'iter': int(match['iter']),
                  'time': match['time'].decode('ascii'), 'src': values[0], 'dst': values[1]}
        if not records or record['iter'] > records[-1]['iter']:
            records.append(record)
    return records


def parse_saved_summary(data):
    records = saved_records(data)
    if not records:
        return {'status': 'pending', 'message': '等待模型保存后的区间均值'}
    latest = records[-1]
    latest['start_iter'] = records[-2]['iter'] + 1 if len(records) > 1 else None
    latest['count'] = latest['iter'] - records[-2]['iter'] if len(records) > 1 else None
    return latest


def parse_loss_rate(data, updated_at):
    """Observed hourly slope of saved means, using actual save timestamps."""
    pending = {'status': 'pending', 'message': '等待至少 3 条保存均值，时间跨度需达到 30 分钟'}
    cursor = datetime.fromtimestamp(updated_at)
    points = []
    for record in reversed(saved_records(data)):
        hour, minute, second = map(int, record['time'].split(':'))
        timestamp = cursor.replace(hour=hour, minute=minute, second=second, microsecond=0)
        if timestamp > cursor + timedelta(seconds=1):
            timestamp -= timedelta(days=1)
        cursor = timestamp
        age = updated_at - timestamp.timestamp()
        if 0 <= age <= 3600:
            points.append((timestamp.timestamp(), record['src'], record['dst']))
    if len(points) < 3:
        return pending
    points.reverse()
    span = points[-1][0] - points[0][0]
    if span < 1800:
        return pending
    times = [(point[0]-points[0][0])/3600 for point in points]
    mean_time = sum(times)/len(times)
    denominator = sum((value-mean_time)**2 for value in times)
    result = {'status': 'ready', 'span_minutes': round(span/60), 'count': len(points)}
    for index, side in ((1, 'src'), (2, 'dst')):
        mean_loss = sum(point[index] for point in points)/len(points)
        result[side+'_per_hour'] = sum((t-mean_time)*(point[index]-mean_loss)
                                      for t, point in zip(times, points))/denominator
    return result


def saved_statistics(path):
    with path.open('rb') as stream:
        stream.seek(0, 2)
        stream.seek(max(0, stream.tell()-1048576))
        data = stream.read(1048576)
    if len(data) == 1048576:
        data = data.split(b'\n', 1)[-1]
    return parse_saved_summary(data), parse_loss_rate(data, path.stat().st_mtime)



def find_training_process(port):
    try:
        import psutil
    except ImportError:
        return None
    expected = (ROOT / 'python/python.exe').resolve()

    def verified(process):
        try:
            args = process.cmdline()
            if Path(process.exe()).resolve() != expected:
                return False
            if not any(Path(arg).name.lower() == 'main.py' for arg in args) or 'train' not in args:
                return False
            return any(arg == '--webui-port=' + str(port) or
                       (arg == '--webui-port' and i + 1 < len(args) and args[i+1] == str(port))
                       for i, arg in enumerate(args))
        except (psutil.Error, OSError, ValueError):
            return False

    try:
        owners = {c.pid for c in psutil.net_connections(kind='tcp')
                  if c.laddr and c.laddr.port == port and c.pid
                  and c.status in (psutil.CONN_LISTEN, psutil.CONN_ESTABLISHED)}
        found = []
        for pid in owners:
            try:
                process = psutil.Process(pid)
                if verified(process):
                    found.append(process)
            except psutil.Error:
                pass
        if not found:
            found = [p for p in psutil.process_iter(['name'])
                     if (p.info.get('name') or '').lower() == 'python.exe' and verified(p)]
        return found[0] if len(found) == 1 else None
    except (psutil.Error, OSError):
        return None


def sanitize_output(text, argv=()):
    text = ANSI.sub('', text)
    secrets = []
    args = list(map(str, argv))
    for index, arg in enumerate(args):
        key, separator, value = arg.partition('=')
        if key.lower() in SECRET_FLAGS:
            value = value if separator else args[index+1] if index+1 < len(args) else ''
            if value:
                secrets.append(value)
    for value in sorted(secrets, key=len, reverse=True):
        text = text.replace(value, '<redacted>')
    text = re.sub(r'(?i)(--(?:webui-password|password|auth|token|control-token)(?:=|\s+))\S+',
                  r'\1<redacted>', text)
    # Retain completed iterations as history in the dashboard. Other CR output
    # still behaves like a terminal progress bar. Summary parsing uses raw bytes.
    text = TRAINING_STEP_CR.sub(lambda match: match[1] + '\n', text)
    # A carriage return overwrites the same terminal line (progress bars).
    return '\n'.join(line.rstrip('\r').rsplit('\r', 1)[-1]
                     for line in text.replace('\r\n', '\n').split('\n'))


def tail_file(path, argv=(), limit=49152):
    with path.open('rb') as stream:
        stream.seek(0, 2)
        size = stream.tell()
        stream.seek(max(0, size-limit))
        data = stream.read(limit)
    if size > limit:
        # Skip the potentially partial first line/UTF-8 character.
        data = re.split(rb'\r\n|\r|\n', data, maxsplit=1)[-1]
    try:
        decoded = data.decode('utf-8')
    except UnicodeDecodeError:
        # Existing Windows launchers can redirect legacy GBK console output.
        decoded = data.decode('gb18030', errors='replace')
    text = sanitize_output(decoded, argv)
    return '\n'.join(text.split('\n')[-180:])


def training_output(port, process=None):
    process = process if process is not None else find_training_process(port)
    if process is None:
        return {'status': 'unavailable', 'message': '未找到可验证的训练进程输出', 'streams': [],
                'save': {'status': 'idle'}}
    try:
        import psutil
        args = process.cmdline()
        candidates = []
        for entry in process.open_files():
            path = Path(entry.path).resolve()
            if path.suffix.lower() not in ('.log', '.out', '.err'):
                continue
            if not any(path.is_relative_to(ROOT / folder) for folder in ('workspace', 'logs')):
                continue
            if path not in candidates:
                candidates.append(path)
        streams = []
        summaries = []
        rates = []
        starts = []
        for path in sorted(candidates, key=lambda p: ('.err' in p.name, p.name))[:4]:
            streams.append({'name': path.name, 'text': tail_file(path, args)})
            summary, rate = saved_statistics(path)
            start = run_start(path)
            if start is not None:
                starts.append(start)
            if summary['status'] == 'ready':
                summaries.append(summary)
            if rate['status'] == 'ready':
                rates.append((path.stat().st_mtime, rate))
        # 从控制台启动的训练没有日志文件（stdout 没落盘）→ streams 为空，
        # 这时读训练保存时自己写的摘要文件，四个字段才不至于全「—」。
        records = []
        if not summaries or not rates:
            try:
                from core import train_summary
                model_dir = model_dir_from_args(args)
                if model_dir is not None:
                    records = train_summary.read(model_dir)
            except Exception:
                records = []
        if records:
            if not summaries:
                summaries.append(summary_from_records(records))
            if not rates:
                fallback_rate = rate_from_records(records, time.time())
                if fallback_rate.get('status') == 'ready':
                    rates.append((time.time(), fallback_rate))
        if not summaries:
            # 还没有过保存（日志里没有那行 `[src dst]` 摘要）：退回读检查点的 loss 窗口，
            # 至少让 SRC/DST MEAN 有数（标注来源是 checkpoint，不冒充"保存区间均值"）。
            try:
                from core import checkpoint_stats
                directory = model_dir_from_args(args) or (ROOT / 'workspace' / 'model')
                fallback = checkpoint_stats.summary(checkpoint_stats.resolve_model_dir(directory))
                if fallback.get('status') == 'ready':
                    summaries.append(fallback)
            except Exception:
                pass
        iterations = [int(value) for stream in streams for value in re.findall(r'\[#(\d+)\]', stream['text'])]
        session = {'status': 'pending'}
        if starts and iterations and max(iterations) >= min(starts):
            session = {'status': 'ready', 'start_iter': min(starts), 'current_iter': max(iterations),
                       'steps': max(iterations) - min(starts)}
        if not rates:
            try:
                guess = estimated_rate(streams, model_dir_from_args(args) or (ROOT / 'workspace' / 'model'))
                if guess:
                    rates.append((time.time(), guess))
            except Exception:
                pass
        return {'status': 'ready' if streams else 'unavailable', 'pid': process.pid, 'session': session,
                'message': '实时读取训练 stdout / stderr，原进程继续运行' if streams else
                           '此训练未把终端输出写入日志；当前进程无法无损追溯标准输出',
                'streams': streams,
                # 保存进度来自模型目录里的 .tmp 写入量（不注入训练进程，见 WebUI/save_progress.py）。
                # 退出训练时这是唯一还在动的反馈：训练侧只打一行 \r，终端来不及显示就结束了。
                'save': save_progress(model_dir_from_args(args),
                                      model_name_from_args(args)),
                'summary': max(summaries, key=lambda item: item['iter']) if summaries else
                           {'status': 'pending', 'message': '等待模型保存后的区间均值'},
                'loss_rate': max(rates, key=lambda item: item[0])[1] if rates else
                             {'status': 'pending', 'message': '等待至少 3 条保存均值，时间跨度需达到 30 分钟'}}
    except (psutil.Error, OSError, ValueError):
        return {'status': 'unavailable', 'message': '训练输出暂不可读，可稍后重试', 'streams': []}
