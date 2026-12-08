"""Back up SQLite, validate every image, then migrate paths in a single transaction."""
import _bootstrap  # noqa: F401
import argparse
import sqlite3
from datetime import datetime
from pathlib import Path
from infra import settings


def migrate(db: Path, root: Path) -> dict:
    root = root.resolve()
    if not db.is_file():
        raise FileNotFoundError(db)
    with sqlite3.connect(db, timeout=30) as conn:
        rows = conn.execute('SELECT post_id, idx, path FROM images').fetchall()
        changes = []
        for pid, idx, value in rows:
            if not value:
                continue
            path = Path(value)
            path = (path if path.is_absolute() else root / path).resolve()
            if not path.is_relative_to(root):
                raise ValueError(f'图片不在项目内，未修改数据库：{path}')
            if not path.is_file():
                raise FileNotFoundError(f'图片缺失，未修改数据库：{path}')
            relative = path.relative_to(root).as_posix()
            if relative != value:
                changes.append((relative, pid, idx, value))
        if not changes:
            return {'checked': len(rows), 'changed': 0, 'backup': None}
        backup_dir = db.parent / 'backups'
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup = backup_dir / ('mianjin-before-image-paths-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '.db')
        with sqlite3.connect(backup) as target:
            conn.backup(target)
            if target.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise RuntimeError('数据库备份完整性检查未通过')
        conn.execute('BEGIN IMMEDIATE')
        # Refuse a stale migration if another process wrote image records after our checks.
        if conn.execute('SELECT post_id, idx, path FROM images').fetchall() != rows:
            raise RuntimeError('图片记录已变化，请停止抓取后重试')
        conn.executemany('UPDATE images SET path=? WHERE post_id=? AND idx=? AND path=?', changes)
        if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise RuntimeError('数据库完整性检查未通过，已回滚')
        conn.commit()
    return {'checked': len(rows), 'changed': len(changes), 'backup': str(backup)}


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--db', type=Path, default=settings.db_path())
    args = ap.parse_args()
    print(migrate(args.db, settings.ROOT))
