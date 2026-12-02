from fastapi.testclient import TestClient

from MergeStudio.api.server import create_app


def test_serve_ui_blocks_path_traversal():
    app = create_app()
    with TestClient(app, base_url='http://localhost') as client:
        encoded = client.get('/%2e%2e/api/server.py')
        assert encoded.status_code == 404
        assert 'create_app' not in encoded.text
        backslash = client.get('/..%5capi%5cserver.py')
        assert backslash.status_code == 404
        assert 'create_app' not in backslash.text


def test_sequence_media_rejects_non_video_files(tmp_path):
    secret = tmp_path / 'secret.txt'
    secret.write_text('top-secret', encoding='utf-8')
    app = create_app()
    with TestClient(app, base_url='http://localhost') as client:
        for url in (
            f'/api/sequence/media?path={secret}',
            f'/api/sequence/waveform?path={secret}',
            f'/api/preview/frame/0?path={secret}',
        ):
            resp = client.get(url)
            assert resp.status_code == 403


def test_cors_and_csrf_block_cross_site_mutations():
    app = create_app()
    with TestClient(app, base_url='http://localhost') as client:
        preflight = client.options(
            '/api/projects',
            headers={
                'Origin': 'https://evil.example',
                'Access-Control-Request-Method': 'POST',
            },
        )
        assert preflight.headers.get('access-control-allow-origin') != 'https://evil.example'
        assert preflight.headers.get('access-control-allow-origin') != '*'

        cross_origin = client.post(
            '/api/projects',
            json={'name': 'csrf'},
            headers={'Origin': 'https://evil.example'},
        )
        assert cross_origin.status_code == 403

        cross_site = client.post(
            '/api/projects',
            json={'name': 'csrf'},
            headers={'Sec-Fetch-Site': 'cross-site'},
        )
        assert cross_site.status_code == 403
