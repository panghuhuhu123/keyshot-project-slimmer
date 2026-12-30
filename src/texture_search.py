"""Local, cancellable directory index. File content is read on demand only."""
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
import ctypes
import json
import os
import re
import sqlite3
import stat
import time
import unicodedata

from texture_bip import FORMATS, digest


def normal(name):
    return re.sub(r'[\s_-]+','',unicodedata.normalize('NFKC',name).casefold())


def remote(path):
    if str(path).startswith(('\\\\','//')):
        return True
    return bool(os.name=='nt' and path.drive and ctypes.windll.kernel32.GetDriveTypeW(path.anchor)==4)


def fixed_disks():
    return [Path(f'{c}:/') for c in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
            if ctypes.windll.kernel32.GetDriveTypeW(c+':\\')==3]


def locate(inv, network=False, check=lambda: None):
    states={}
    for ref in inv.paths:
        check()
        p=Path(ref)
        if not p.is_absolute():
            p=inv.source.parent/p
        if remote(p) and not network:
            states[ref]='共享未查'
            continue
        try:
            s=p.stat()
            if getattr(s,'st_file_attributes',0) & (0x400|0x1000):
                states[ref]='链接或离线'
            else:
                states[ref]='路径正常' if stat.S_ISREG(s.st_mode) and s.st_size else '文件异常'
        except FileNotFoundError:
            states[ref]='缺失'
        except (ValueError,OSError):
            states[ref]='无法访问'
    return states


@dataclass(frozen=True)
class Candidate:
    path: Path
    size: int
    mtime: int
    exact: bool
    level: int
    verified: bool=False
    baseline: str=''


def connect(db):
    db.parent.mkdir(exist_ok=True,parents=True)
    con=sqlite3.connect(db,timeout=5)
    con.execute('CREATE TABLE IF NOT EXISTS dirs (path TEXT PRIMARY KEY, stamp INTEGER, entries TEXT)')
    con.execute('CREATE TABLE IF NOT EXISTS history (origin TEXT, ref TEXT, hash TEXT, PRIMARY KEY(origin,ref))')
    con.execute('CREATE TABLE IF NOT EXISTS previews (path TEXT PRIMARY KEY, size INTEGER, stamp INTEGER, dimensions TEXT, hash TEXT)')
    return con


def manual_candidate(inv, ref, path, db):
    path=Path(path)
    info=path.lstat()
    if (path.suffix.casefold()!=Path(ref).suffix.casefold() or not stat.S_ISREG(info.st_mode)
            or not info.st_size or getattr(info,'st_file_attributes',0)&(0x400|0x1000)):
        raise ValueError('请选择本地可读的同格式图片，跳过链接、离线或空文件。')
    with closing(connect(db)) as con:
        row=con.execute('SELECT hash FROM history WHERE origin=? AND ref=?',(str(inv.source),ref)).fetchone()
    return Candidate(path,info.st_size,info.st_mtime_ns,path.name.casefold()==Path(ref).name.casefold(),
                     -1,baseline=row[0] if row else '')


def cache_preview(db,candidate,size,sha):
    # Informational only. Confirming a file always reads its current contents.
    with closing(connect(db)) as con, con:
        con.execute('INSERT OR REPLACE INTO previews VALUES (?,?,?,?,?)',
                    (str(candidate.path),candidate.size,candidate.mtime,size,sha))


def remember(inv, db, network=False, check=lambda: None, progress=lambda s: None):
    paths=[r for r,state in locate(inv,network,check).items() if state=='路径正常']
    with closing(connect(db)) as con, con:
        for i,ref in enumerate(paths,1):
            check()
            progress(f'记录原贴图指纹 {i} / {len(paths)}')
            sha=digest(inv.source.parent/Path(ref),check)
            con.execute('INSERT OR REPLACE INTO history VALUES (?,?,?)',(str(inv.source),ref,sha))
        check()
    return len(paths)


def entries(con,folder,refresh,check,stats):
    info=folder.lstat()
    if getattr(info,'st_file_attributes',0)&(0x400|0x1000) or folder.is_symlink():
        stats['skip']+=1
        return [],[]
    key=os.path.normcase(str(folder))
    if not refresh:
        cached=con.execute('SELECT entries FROM dirs WHERE path=? AND stamp=?',(key,info.st_mtime_ns)).fetchone()
        if cached:
            values=json.loads(cached[0])
            if (isinstance(values,list) and len(values)==2 and all(isinstance(v,list) for v in values)
                    and all(isinstance(n,str) and n not in ('','.','..') and Path(n).name==n
                            for group in values for n in group)):
                stats['hits']+=1
                return values
    children,images=[],[]
    with os.scandir(folder) as it:
        for idx,item in enumerate(it):
            if idx%128==0:
                check()
            if item.name.lower() in {'system volume information','$recycle.bin','.git','__pycache__'}:
                continue
            try:
                if item.is_symlink() or (hasattr(item,'is_junction') and item.is_junction()):
                    continue
                if item.is_dir(follow_symlinks=False):
                    children.append(item.name)
                elif os.path.splitext(item.name)[1].lower() in FORMATS and item.is_file(follow_symlinks=False):
                    images.append(item.name)
            except OSError:
                stats['skip']+=1
    con.execute('INSERT OR REPLACE INTO dirs VALUES(?,?,?)',
                (key,info.st_mtime_ns,json.dumps([children,images],ensure_ascii=True)))
    return children,images


def search(inv,refs,roots,db,network=False,refresh=False,check=lambda: None,progress=lambda s:None):
    """roots contains (path, recursive), in priority order. Never expand scope implicitly."""
    by_name={}
    found={ref:[] for ref in refs}
    stats=dict(dirs=0,hits=0,skip=0,files=0)
    for ref in found:
        by_name.setdefault(normal(Path(ref).name),[]).append(ref)
    visited={}
    emitted=set()
    last=0
    with closing(connect(db)) as con, con:
        known=dict(con.execute('SELECT ref,hash FROM history WHERE origin=?',(str(inv.source),)))
        for level,(root,recursive) in enumerate(roots):
            todo=[Path(root).absolute()]
            while todo and found:
                check()
                folder=todo.pop()
                if folder in visited and (visited[folder] or not recursive):
                    continue
                if not network and remote(folder):
                    stats['skip']+=1
                    continue
                visited[folder]=recursive
                try:
                    children,images=entries(con,folder,refresh,check,stats)
                except (OSError,ValueError):
                    stats['skip']+=1
                    continue
                stats['dirs']+=1
                stats['files']+=len(images)
                if stats['dirs']%300==0:
                    con.commit()
                if time.monotonic()-last>.18:
                    last=time.monotonic()
                    progress(f"已查 {stats['dirs']:,} 个目录 · {stats['files']:,} 张图 · {folder.name or folder.drive}")
                if recursive:
                    todo.extend(folder/sub for sub in children)
                for i,name in enumerate(images):
                    if i%128==0:
                        check()
                    group=by_name.get(normal(name))
                    if not group:
                        continue
                    path=folder/name
                    if path in emitted:
                        continue
                    emitted.add(path)
                    try:
                        info=path.lstat()
                        if (not stat.S_ISREG(info.st_mode) or not info.st_size
                            or getattr(info,'st_file_attributes',0)&(0x400|0x1000)):
                            continue
                        sha=digest(path,check) if any(ref in known for ref in group) else None
                    except OSError:
                        stats['skip']+=1
                        continue
                    for ref in group:
                        if path.suffix.lower()==Path(ref).suffix.lower():
                            found[ref].append(Candidate(path,info.st_size,info.st_mtime_ns,
                                name.casefold()==Path(ref).name.casefold(),level,bool(sha and known.get(ref)==sha),known.get(ref,'')))
    for group in found.values():
        group.sort(key=lambda c:(not c.verified,not c.exact,c.level,len(c.path.parts),str(c.path)))
    return found,stats
