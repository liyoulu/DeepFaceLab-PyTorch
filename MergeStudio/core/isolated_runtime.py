"""Redirect mutable browser-test state before constructing the isolated app."""
from pathlib import Path


def configure(root):
    from MergeStudio.api import routes_preview, media_library
    from . import project_document, merge_diagnostics, alignment_corrections, library_directories
    root=Path(root).resolve();root.mkdir(parents=True,exist_ok=True)
    original=routes_preview._get_config_path()
    config=root/'last_config.json'
    if original.is_file() and not config.exists():config.write_bytes(original.read_bytes())
    routes_preview._CONFIG_PATH=config
    routes_preview._cache_dir=root/'preview_cache'
    routes_preview._cache_dir.mkdir(exist_ok=True)
    project_document.STORE=root/'projects'
    merge_diagnostics.ROOT=root/'diagnostics'
    alignment_corrections.ROOT=root/'alignment_corrections'
    media_library.IMPORTS=root/'imports'
    media_library.EXTERNAL=media_library.IMPORTS/'.external.json'
    media_library.MODEL_FACES=root/'model_faces'
    library_directories.SETTINGS=root/'library-directories.json'
    (root/'.mergestudio-isolated').write_text(str(root),encoding='utf8')
    return root
