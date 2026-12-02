"""Per-frame face-coverage evidence, cached by source fingerprint and evidence version.

One SQLite file per source. Rows are written as the scan goes, so an interrupted scan
continues from the first frame that has no row instead of decoding the file again.
"""
import sqlite3
from pathlib import Path

from . import merge_diagnostics as diag

VERSION = 1          # bump when detector thresholds or semantics change
KEEP = 16            # completed or partial stores kept per machine


def root():
    return diag.ROOT / 'scan-evidence'


def path_for(fingerprint, base=None):
    return Path(base) if base is not None and str(base).endswith('.sqlite') else Path(base or root()) / (fingerprint + '.sqlite')


class Evidence:
    def __init__(self, fingerprint, base=None):
        self.path = path_for(fingerprint, base)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), timeout=30)
        # WAL: commits do not wait for the disk, so the scan can keep writing as it goes.
        self.conn.execute('PRAGMA journal_mode=WAL')
        self.conn.execute('PRAGMA synchronous=NORMAL')
        self.conn.execute('''CREATE TABLE IF NOT EXISTS frames(
            version INTEGER, frame INTEGER, decode INTEGER, light INTEGER, weak INTEGER,
            cut INTEGER, strong INTEGER, PRIMARY KEY(version, frame))''')
        self.conn.execute('CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        self.conn.commit()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        try:
            self.conn.commit()
        finally:
            self.conn.close()

    def note(self, key, value=None):
        if value is None:
            row = self.conn.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
            return row[0] if row else None
        self.conn.execute('INSERT OR REPLACE INTO meta VALUES(?,?)', (key, str(value)))
        self.conn.commit()

    def add(self, rows):
        """rows: [(frame, decode, light, weak, cut, strong or None)]"""
        self.conn.executemany('INSERT OR REPLACE INTO frames VALUES(?,?,?,?,?,?,?)',
                              [(VERSION, frame, int(decode), int(light), int(weak), int(cut),
                                None if strong is None else int(strong))
                               for frame, decode, light, weak, cut, strong in rows])
        self.conn.commit()

    def frames(self, total):
        """Tuples for every frame, None where the scan has not arrived yet."""
        found = {frame: (decode, light, weak, cut, strong) for _, frame, decode, light, weak, cut, strong in
                 self.conn.execute('SELECT version,frame,decode,light,weak,cut,strong FROM frames WHERE version=?',
                                   (VERSION,))}
        return [found.get(index) for index in range(total)]

    def clear(self):
        """Clear frame coverage and the checkpoints needed to resume it."""
        with self.conn:
            removed = self.conn.execute('DELETE FROM frames').rowcount
            removed += self.conn.execute('DELETE FROM meta').rowcount
        return bool(removed)

    def prune(self):
        """Keep the newest stores; a source that was replaced or moved never comes back."""
        stores = sorted(self.path.parent.glob('*.sqlite'), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in stores[KEEP:]:
            for suffix in ('', '-wal', '-shm'):
                Path(str(old) + suffix).unlink(missing_ok=True)
