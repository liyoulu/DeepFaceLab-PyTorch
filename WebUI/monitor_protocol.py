"""Small, model-free contract shared by embedded and standalone monitors."""
import os
import subprocess
import sys

VERSION = '2026.10.19'
SECRET_FLAGS = {'--webui-password', '--password', '--auth', '--token', '--control-token'}


def public_command(argv):
    """Never put authentication values into HTML, logs, or copied commands."""
    result, redact = [], False
    for arg in map(str, argv):
        key = arg.split('=', 1)[0].lower()
        if redact:
            result.append('<redacted>')
            redact = False
        elif key in SECRET_FLAGS:
            result.append(key + '=<redacted>' if '=' in arg else arg)
            redact = '=' not in arg
        else:
            result.append(arg)
    return subprocess.list2cmdline(result)


def embedded_runtime(training=True):
    return {
        'service_id': 'dfl-monitor', 'version': VERSION,
        'mode': 'training' if training else 'archive',
        'label': '实时训练' if training else '独立查看',
        'command': public_command([sys.executable, *sys.argv]),
        'command_source': '当前进程', 'cwd': os.getcwd(),
        'capabilities': {'preview': training, 'save': training, 'quit': training,
                         'edit': training, 'trash': training},
    }
