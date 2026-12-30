"""KeyShot DAL024 texture manifest inspection and conservative copy-only relinking."""
from dataclasses import dataclass
from pathlib import Path
import hashlib
import mmap
import re
import os
import struct
import tempfile
import zstandard as zstd

import bip_cleaner as bc

FORMATS = set('.png .jpg .jpeg .tif .tiff .bmp .webp .gif .tga .psd .hdr .exr .dds .jp2 .hdz'.split())
MARK = b'lux_paths\x82'
TAIL = b'lux_assets'
END = b'\x89\x00'
MAX_BLOCK = 256 * 1024**2


@dataclass(frozen=True)
class Inventory:
    source: Path
    original: tuple
    paths: tuple
    extra: tuple = ()
    material_scan: bool = True


def _table(d):
    # Resource list in the first uncompressed block, no geometry decompression.
    if (len(d) < 146 or d[:len(bc.HEADER)] != bc.HEADER or d[23:28] != b' \x02\0\0\0'
            or struct.unpack_from('<QI', d, 32) != (len(d), 14)
            or d[128:130] != bc.COMPRESSED or d[138:146] != struct.pack('<Q', 262144)):
        raise bc.Unsupported('仅支持可识别的 KeyShot Studio 2025.1 DAL024 工程资源表。')
    bound = 146 + struct.unpack_from('<Q', d, 130)[0]
    if bound > len(d) or d[bound:bound+2] != END:
        raise bc.Unsupported('资源块长度不符，无法处理。')
    pos = d.find(MARK, 146, min(bound, 16 * 1024**2))
    if pos < 0:
        raise bc.Unsupported('未找到已验证的资源表。')
    a = pos + len(MARK)
    size, count = struct.unpack_from('<II', d, a)
    end = a + 4 + size
    if end > bound or size > 64*1024**2 or count > 200000 or d[end-10:end] != TAIL:
        raise bc.Unsupported('资源表结构不符。')
    cur = a+8
    paths = []
    for _ in range(count):
        length = struct.unpack_from('<I', d, cur)[0]
        cur += 4
        if length > 32768 or cur+length > end-10:
            raise bc.Unsupported('引用路径长度异常。')
        value = d[cur:cur+length].decode('utf8')
        if '\0' in value:
            raise bc.Unsupported('发现异常引用路径。')
        paths.append(value)
        cur += length
    if cur != end-10:
        raise bc.Unsupported('资源表未完整读取。')
    return a, end, tuple(paths)


def _additional(mat, listed):
    result = {}
    for m in re.finditer(rb'(?=/([\x0c-\xff])(.{4}))',mat,re.S):
        length = int.from_bytes(m[2],'little')
        if length + 11 != m[1][0]:
            continue
        pos = m.end(2)+length
        if mat[pos:pos+7]!=b'texture':
            continue
        try:
            value = mat[m.end(2):pos].decode('utf8')
        except UnicodeDecodeError:
            continue
        if value not in listed and value.isprintable() and Path(value).suffix.lower() in FORMATS:
            result[value]=1
    return tuple(result)


def inspect(source):
    p = Path(source).resolve(strict=True)
    if p.suffix.lower() != '.bip':
        raise bc.Unsupported('贴图体检仅处理 BIP，请在 KeyShot 中将 KSP 另存为 BIP。')
    before = bc.fingerprint(p.stat())
    with p.open('rb') as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        _, _, paths = _table(data)
        extra = ()
        scanned = False
        try:
            scene = bc.find_scene(data)
            _, _, mat = _material(data,scene)
            extra = _additional(mat,set(paths))
            scanned = True
        except (bc.Unsupported,zstd.ZstdError,struct.error):
            pass
    if before != bc.fingerprint(p.stat()):
        raise ValueError('工程已变化，请重新体检。')
    return Inventory(p, before, tuple(dict.fromkeys(v for v in paths if Path(v).suffix.lower() in FORMATS))+extra,extra,scanned)


def digest(path, check=lambda: None):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        stamp = bc.fingerprint(os.fstat(f.fileno()))
        while chunk := f.read(bc.CHUNK):
            check()
            h.update(chunk)
        if stamp != bc.fingerprint(Path(path).stat()):
            raise ValueError('贴图已变化，请重新选择。')
    return h.hexdigest()


def _material(d, scene):
    a = scene.end + len(END + bc.AFTER_SCENE + b'\xab\0')
    if not scene.compressed or d[a:a+2] != bc.COMPRESSED or d[a+10:a+18] != bc.EMPTY_FRAME_HEADER:
        raise bc.Unsupported('此材质块仅支持体检，无法安全写入。')
    length = struct.unpack_from('<Q', d, a+2)[0]
    end = a+18+length
    if length > MAX_BLOCK or d[end:end+2] != END or not bc.valid_zstd_frame(d, a+18, end):
        raise bc.Unsupported('材质块过大或边界不符，停止写入。')
    with zstd.ZstdDecompressor(max_window_size=64*1024*1024).stream_reader(d[a+18:end]) as reader:
        mat = reader.read(MAX_BLOCK+1)
    if len(mat) > MAX_BLOCK:
        raise bc.Unsupported('材质块展开后超过 256 MiB，仅支持体检。')
    return a, end, mat


def _field(path):
    raw = path.encode('utf8')
    if len(raw)+11 > 255:
        raise bc.Unsupported('路径过长，请换用较短的输出目录。')
    return b'/' + bytes([len(raw)+11]) + struct.pack('<I',len(raw)) + raw + b'texture'


def _rewrite(inv, mapping, output, check):
    # Only observed short texture records. Preserve each byte of the scene,
    # geometry and remaining data, including the original search paths.
    if not inv.material_scan or not mapping or not mapping.keys() <= set(inv.paths):
        raise ValueError('请选择资源表中的贴图。')
    with inv.source.open('rb') as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as d:
        if bc.fingerprint(os.fstat(f.fileno())) != inv.original:
            raise ValueError('工程已变化，请重新体检。')
        a, b, original = _table(d)
        scene = bc.find_scene(d)
        m, end, mat = _material(d, scene)
        changes = []
        for old, new in mapping.items():
            check()
            before, after = _field(old), _field(new)
            if not new and old not in inv.extra:
                raise bc.Unsupported('资源表中的路径不能清空。')
            count = mat.count(before)
            if (not count or count != mat.count(old.encode()) or original.count(old) != int(old not in inv.extra)
                    or (new and (new in original or mat.count(after))) or d.find(old.encode(), b) != -1):
                raise bc.Unsupported(f'无法确认全部材质引用，请取消选择此项后重试：{Path(old).name}')
            changes.append((before, after, count))
        paths = tuple(mapping.get(p,p) for p in original)
        # Material-only references stay material-only. Do not create a new binding.
        items = [v.encode() for v in paths]
        payload = struct.pack('<I', len(items)) + b''.join(struct.pack('<I',len(v))+v for v in items) + TAIL
        table = struct.pack('<I',len(payload)) + payload
        delta = len(table)-(b-a)
        for before, after, _ in changes:
            check()
            mat = mat.replace(before, after)
        block = zstd.ZstdCompressor(level=5).compress(mat)
        frame = bc.COMPRESSED + struct.pack('<Q',len(block)) + bc.EMPTY_FRAME_HEADER + block
        size = len(d)+delta+len(frame)-(end-m)
        head = bytearray(d[:146])
        struct.pack_into('<Q', head, 32, size)
        struct.pack_into('<Q', head, 130, struct.unpack_from('<Q',head,130)[0]+delta)
        with output.open('xb') as dst:
            dst.write(head)
            for left, right, insert in [(146,a,table),(b,m,frame),(end,len(d),b'')]:
                f.seek(left)
                bc.copy_bytes(f, dst, right-left, check)
                dst.write(insert)
        with output.open('rb') as g, mmap.mmap(g.fileno(),0,access=mmap.ACCESS_READ) as out:
            s = bc.find_scene(out)
            if (_table(out)[2] != paths or s.start != scene.start+delta or s.end != scene.end+delta
                    or _material(out,s)[2] != mat or len(out) != size):
                raise ValueError('写入后资源表或材质校验失败。')
            for left, right, shift in [(146,a,0),(b,m,delta),(end,len(d),size-len(d))]:
                for i in range(left,right,bc.CHUNK):
                    check()
                    j = min(i+bc.CHUNK,right)
                    if d[i:j] != out[i+shift:j+shift]:
                        raise ValueError('未修改的工程数据校验失败。')
        if bc.fingerprint(inv.source.stat()) != inv.original:
            raise ValueError('工程发生变化，请重新体检。')


def generate(inv, approved, base, check=lambda: None, progress=lambda s: None):
    """approved maps original reference to (confirmed local file, reviewed SHA256)."""
    base = Path(base).resolve(strict=True)
    if not approved or not approved.keys() <= set(inv.paths):
        raise ValueError('还没有确认贴图。')
    for num in range(1,10001):
        folder = base / (inv.source.stem+'_贴图修复'+(f'_{num}' if num>1 else ''))
        if not folder.exists():
            break
    else:
        raise ValueError('请更换输出位置。')
    # Stage on the same volume. Windows rename refuses an existing destination.
    with tempfile.TemporaryDirectory(prefix='.ks-texture-',dir=base) as tmp:
        stage = Path(tmp)
        (stage/'贴图').mkdir()
        mapping = {}
        for i,(old,(path,sha)) in enumerate(approved.items(),1):
            check()
            progress(f'复制并校验贴图 {i} / {len(approved)}')
            if path.suffix.lower() != Path(old).suffix.lower() or not path.stat().st_size:
                raise ValueError('贴图格式不匹配或文件为空。')
            rel = Path('贴图')/f'{i:03d}_{path.name}'
            with path.open('rb') as src, (stage/rel).open('xb') as dst:
                bc.copy_bytes(src,dst,os.fstat(src.fileno()).st_size,check)
            if digest(stage/rel,check) != sha or digest(path,check) != sha:
                raise ValueError(f'确认后贴图已变化，请重新选择：{path.name}')
            mapping[old] = (folder/rel).as_posix()
        check()
        progress('更新副本并校验资源、材质与场景…')
        name = inv.source.stem+'_修复.bip'
        _rewrite(inv, mapping, stage/name, check)
        check()
        if folder.exists():
            raise FileExistsError('目标目录已存在，请重试。')
        stage.rename(folder)
    return folder/name
