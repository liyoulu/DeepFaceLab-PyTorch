"""侧边栏自己拉起界面的协议：同源校验、未知服务、相册缺目录、闲置开关。

不起真实服务（那会真的 spawn 进程），只测路由层的判定。
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from WebUI import service_launcher as launcher


GOOD = {'Host': '127.0.0.1:8104'}


def test_trusted_accepts_same_origin_and_rejects_others():
    assert launcher._trusted(GOOD)
    assert launcher._trusted({**GOOD, 'Origin': 'http://127.0.0.1:8104'})
    assert not launcher._trusted({**GOOD, 'Origin': 'http://127.0.0.1:9999'})   # 别的端口
    assert not launcher._trusted({**GOOD, 'Origin': 'https://evil.example'})
    assert not launcher._trusted({**GOOD, 'Sec-Fetch-Site': 'cross-site'})
    assert not launcher._trusted({'Host': '10.0.0.5:8104'})                     # 非 loopback
    assert not launcher._trusted({})


def test_status_is_same_origin_only():
    code, payload = launcher.http_route('/api/ui-status', 'GET', {'Host': 'evil:1'})
    assert code == 403 and 'error' in payload
    code, payload = launcher.http_route('/api/ui-status', 'GET', GOOD)
    assert code == 200 and 'services' in payload


def test_status_covers_every_known_service():
    _, payload = launcher.http_route('/api/ui-status', 'GET', GOOD)
    assert set(payload['services']) == set(launcher.registry.DEFAULT_PORTS)
    for row in payload['services'].values():
        assert set(row) == {'running', 'url'}


def test_unknown_service_is_rejected_not_spawned():
    code, payload = launcher.http_route('/api/ui-launch/teleporter', 'POST', GOOD, b'{}')
    assert code == 409 and 'teleporter' in payload['error']


def test_gallery_without_a_directory_is_refused():
    # 不能让测试真的 spawn 服务：把"已经在跑"伪装掉，逼它走到目录校验
    original = launcher.status
    try:
        launcher.status = lambda: {key: {'running': False, 'url': ''} for key in launcher.registry.DEFAULT_PORTS}
        code, payload = launcher.http_route('/api/ui-launch/gallery', 'POST', GOOD,
                                            json.dumps({'root': 'Z:/nope-does-not-exist'}).encode())
    finally:
        launcher.status = original
    assert code == 409 and '目录' in payload['error']


def test_launch_requires_same_origin():
    code, payload = launcher.http_route('/api/ui-launch/merge', 'POST', {'Host': 'evil:1'}, b'{}')
    assert code == 403 and 'error' in payload


def test_unknown_paths_fall_through_to_the_host_app():
    assert launcher.http_route('/api/groups', 'GET', GOOD) is None
    assert launcher.http_route('/api/ui-status', 'POST', GOOD) is None


def test_idle_reaper_can_be_disabled_and_is_daemon():
    original = launcher.idle_seconds
    try:
        launcher.idle_seconds = lambda: 0
        assert launcher.idle_reaper({'t': time.time()}, lambda: False, lambda: None) is None
        launcher.idle_seconds = lambda: 60
        thread = launcher.idle_reaper({'t': time.time()}, lambda: True, lambda: None, 'gallery')
        assert thread is not None and thread.daemon and thread.is_alive()
    finally:
        launcher.idle_seconds = original


def test_merge_idle_guard_covers_background_work_without_browser_requests(monkeypatch):
    from MergeStudio.api import routes_export
    from MergeStudio.core import analysis_jobs, no_face_scan, project_analysis, sequence_preview
    from WebUI.service_host import merge_has_work

    monkeypatch.setattr(routes_export, '_export_job', {'running': False})
    activities = [
        (routes_export, '_job_alive'),
        (analysis_jobs, 'has_active_work'),
        (no_face_scan.scanner, 'running'),
        (project_analysis.scanner, 'running'),
        (sequence_preview, 'preview_busy'),
    ]
    for owner, name in activities:
        monkeypatch.setattr(owner, name, lambda: False)
    assert not merge_has_work()

    for owner, name in activities:
        with monkeypatch.context() as active:
            active.setattr(owner, name, lambda: True)
            assert merge_has_work()

    routes_export._export_job['running'] = True
    assert merge_has_work()


def test_ensure_reports_the_backend_port_without_a_registry_entry():
    """已经在跑但没登记（登记表被临时实例挤掉）：ensure 也要给出后端端口。

    2026-10-21 相册进不去的根因之一：网关拿到 ensure 的公共地址后仍然去读登记表，
    读不到就回 503。现在 ensure 直接把后端端口带回来。
    """
    from unittest.mock import patch
    original_status, original_read = launcher.status, launcher.registry.read
    try:
        launcher.status = lambda: {key: {'running': key in ('gallery', 'mask'),
                                         'url': f'http://{key}.localhost:8080/'}
                                   for key in launcher.registry.DEFAULT_PORTS}
        launcher.registry.read = lambda *a, **k: {}
        with patch.object(launcher, '_service_ready', return_value=True):
            result = launcher.ensure('gallery')
    finally:
        launcher.status, launcher.registry.read = original_status, original_read
    assert result['started'] is False
    assert result['port'] == launcher.registry.DEFAULT_PORTS['gallery']
    assert result['url'].endswith('.localhost:8080/')


def test_monitor_upstream_strips_the_public_path():
    """独立看板的 --upstream 必须是 loopback 且不带 /Trainer，否则看板永远起不来。"""
    from unittest.mock import patch
    from WebUI import service_registry
    with patch.object(service_registry, 'lookup', return_value='http://127.0.0.1:6789/Trainer'):
        assert launcher._monitor_upstream() == 'http://127.0.0.1:6789'
    # 训练没起时也要给默认端口：留空会让 6791 永远 archive（看板连不上训练）
    with patch.object(service_registry, 'lookup', return_value=''):
        assert launcher._monitor_upstream() == 'http://127.0.0.1:%d' % \
            service_registry.DEFAULT_PORTS['trainer']
    with patch.object(service_registry, 'lookup', return_value=''), \
            patch.object(service_registry, 'DEFAULT_PORTS', {}):
        assert launcher._monitor_upstream() == ''


def test_exited_process_does_not_wait_for_full_timeout():
    from unittest.mock import patch
    class Exited:
        def poll(self):
            return 1
    with patch.object(launcher.registry, 'port_open', return_value=False), \
            patch.object(launcher.time, 'sleep', side_effect=AssertionError('should not sleep')):
        assert not launcher._wait_ready('merge', 8002, 120, Exited())


def test_pending_process_is_reused_without_spawning():
    from unittest.mock import patch
    pending = {'merge': {'pid': 123, 'port': 8002, 'port_ok': False, 'started_at': time.time()}}
    with patch.object(launcher, 'status', return_value={'merge': {'running': False}}), \
            patch.object(launcher.registry, 'read', return_value=pending), \
            patch.object(launcher, '_wait_ready', return_value=True), \
            patch.object(launcher.registry, 'public_url', return_value='http://merge.localhost:8080/'), \
            patch.object(launcher.subprocess, 'Popen', side_effect=AssertionError('duplicate spawn')):
        result = launcher.ensure('merge')
    assert result['pid'] == 123 and not result['started']


def test_stale_merge_registration_is_replaced_without_waiting_on_the_old_process():
    from tempfile import TemporaryDirectory
    from unittest.mock import Mock, patch

    pending = {'merge': {'pid': 123, 'port': 8002, 'port_ok': False,
                         'started_at': time.time() - 1800}}
    process = Mock(pid=456)
    with TemporaryDirectory() as log_dir, \
            patch.object(launcher, 'LOG_DIR', Path(log_dir)), \
            patch.object(launcher, 'status', return_value={'merge': {'running': False}}), \
            patch.object(launcher.registry, 'read', return_value=pending), \
            patch.object(launcher, '_service_ready', return_value=False), \
            patch.object(launcher.registry, 'choose_port', return_value=8002), \
            patch.object(launcher.registry, 'forget') as forget, \
            patch.object(launcher.registry, 'record'), \
            patch.object(launcher.registry, 'public_url', return_value='http://merge.localhost:8080/'), \
            patch.object(launcher, '_wait_ready', return_value=True) as wait, \
            patch.object(launcher.subprocess, 'Popen', return_value=process):
        result = launcher.ensure('merge')
    forget.assert_called_once_with('merge', owner_pid=123)
    wait.assert_called_once_with('merge', 8002, launcher.SPEC['merge']['ready'], process)
    assert result['started'] and result['pid'] == 456


def test_ready_probe_rejects_another_service_and_accepts_the_expected_identity():
    from unittest.mock import patch
    with patch('WebUI.monitor_server.fetch_json', return_value={'service_id': 'mask'}):
        assert not launcher._service_ready('merge', 8002)
    with patch('WebUI.monitor_server.fetch_json', return_value={'service_id': 'merge'}):
        assert launcher._service_ready('merge', 8002)


if __name__ == '__main__':
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith('test_') and callable(fn):
            try:
                fn()
                print(f'ok   {name}')
            except AssertionError as error:
                failures += 1
                print(f'FAIL {name}: {error}')
    print(f'\n{len([n for n in globals() if n.startswith("test_")]) - failures} passed, {failures} failed')
    sys.exit(1 if failures else 0)
