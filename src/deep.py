"""DAL024 deep-copy experiment. Only top-level leaf records are eligible."""
import hashlib
import re
import numpy as np
import zstandard as zstd
import health

SIZE = health.SIZE
RUN = re.compile(b'(?:' + health.PATTERN.pattern + b'){1,16384}', re.S)
BLOCK = 2**20
MAX_EXTERNAL = 24 * 1024**3
ZSTD = b'\x28\xb5\x2f\xfd'


class ReferenceIndex:
    """Exact bitmap of overlapping little-endian 32-bit values, including unaligned ones."""
    def __init__(self):
        self.bits = np.zeros(1 << 29, dtype=np.uint8)
        self.tail = b''

    def add(self, data):
        b = self.tail + data
        self.tail = b[-3:]
        if len(b) >= 4:
            ids = np.ndarray((len(b)-3,), '<u4', b, strides=(1,))
            masks = (1 << (ids & 7)).astype(np.uint8)
            np.bitwise_or.at(self.bits, ids >> 3, masks)

    def has(self, ids):
        return (self.bits[ids >> 3] & (1 << (ids & 7))) != 0


# Only numeric arrays in a verified triangles node are exempt from ID matching.
# The source geometry bytes are always copied verbatim.
MESH_FIELDS = {
    116: {b'vertices': 12, b'normals': 12},
    120: {b'uv_tex': 8},
    126: {b'triangles': 12, b'triangles_norm': 12, b'triangles_uv': 12},
}


def mesh_metadata(chunks, check):
    """Stream DAL fields, keeping unknown fields and all possible references."""
    pending = b''
    remaining = 0
    numerical = False
    state = 'outside'
    for chunk in chunks:
        check()
        data = pending + chunk
        pos = 0
        while pos < len(data):
            if remaining:
                take = min(remaining, len(data)-pos)
                if not numerical:
                    yield data[pos:pos+take]
                remaining -= take
                pos += take
                continue
            tag = data[pos]
            head = 2 if tag & 1 else 5
            if pos+head > len(data):
                break
            n = int.from_bytes(data[pos+1:pos+head], 'little')
            val = pos+head
            if val+min(n, 32) > len(data):
                break
            if tag == 77:
                if state != 'outside':
                    raise ValueError('几何分组嵌套异常')
                state = 'name'
            elif tag == 57 and state == 'name' and n == 4:
                state = 'id'
            elif tag == 91:
                state = 'mesh' if state == 'id' and n == 9 and data[val:val+9] == b'triangles' else 'other'
            elif tag == 79:
                state = 'outside'
            elif tag == 93:
                state = 'closed'
            skip = 0
            if state == 'mesh' and tag in MESH_FIELDS and n >= 4:
                size = int.from_bytes(data[val:val+4], 'little')
                if 0 < size <= min(n-4, 28):
                    name = data[val+4:val+4+size]
                    stride = MESH_FIELDS[tag].get(name)
                    if stride and (n-4-size) % stride == 0:
                        skip = n-4-size
            if skip:
                yield data[pos:val+n-skip]
                yield None  # Do not create artificial IDs across an omitted array.
                remaining = skip
            else:
                yield data[pos:val]
                remaining = n
            numerical = bool(skip)
            pos = val
            if skip:
                pos += n-skip
        pending = data[pos:]
    if pending or remaining or state != 'outside':
        raise ValueError('几何字段不完整，取消极限筛选')


def kept_chunks(data, start, end, cuts, check):
    """Skip exactly the fields approved by the normal preview pass."""
    cursor = start
    for left, right in cuts:
        if left < cursor or not left < right <= end:
            raise ValueError('预览区域与镶嵌区域重叠')
        for i in range(cursor, left, BLOCK):
            check()
            yield data[i:min(left,i+BLOCK)]
        cursor = right
    for i in range(cursor, end, BLOCK):
        check()
        yield data[i:min(end,i+BLOCK)]


def check_outer(index, disk, scene, check, extreme=False):
    """Walk observed header, options, geometry, materials and scene tree containers."""
    expanded = 0

    def counted(chunks):
        nonlocal expanded
        for chunk in chunks:
            check()
            expanded += len(chunk)
            if expanded > MAX_EXTERNAL:
                raise ValueError('外部段过大，跳过深度处理')
            yield chunk

    def mark(chunk):
        check()
        index.add(chunk)

    def consume(chunks, geometry):
        chunks = counted(chunks)
        if not (extreme and geometry):
            for chunk in chunks:
                mark(chunk)
            return
        buf = bytearray()
        for field in mesh_metadata(chunks, check):
            if field is None:
                if buf:
                    mark(bytes(buf))
                    buf.clear()
                index.tail = b''
                continue
            buf.extend(field)
            if len(buf) >= BLOCK:
                mark(bytes(buf))
                buf.clear()
        if buf:
            mark(bytes(buf))

    def segment(pos, end, geometry=False):
        if disk[pos:pos+2] != b'\x87\x10':
            raise ValueError('未识别的外部数据段')
        start = pos+18
        stop = start + int.from_bytes(disk[pos+2:pos+10], 'little')
        if stop+2 > end or disk[stop:stop+2] != b'\x89\0':
            raise ValueError('外部数据段长度异常')
        mark(disk[pos:start])
        if disk[start:start+4] == ZSTD:
            from bip_cleaner import valid_zstd_frame
            if not valid_zstd_frame(disk, start, stop):
                raise ValueError('外部数据段不完整')
            with memoryview(disk)[start:stop] as view:
                with zstd.ZstdDecompressor(max_window_size=64*1024**2).stream_reader(view) as stream:
                    consume(iter(lambda: stream.read(BLOCK), b""), geometry)
        else:
            consume((disk[i:min(stop,i+BLOCK)] for i in range(start,stop,BLOCK)), geometry)
        mark(b'\x89\0')
        return stop+2

    # write_bip rewrites two length fields. Their bytes can accidentally
    # match real node IDs, so normalize them on both passes.
    mark(disk[:32] + bytes(8) + disk[40:128])
    pos = segment(128,scene.header_at)
    pos = segment(pos,scene.header_at, geometry=True)
    if disk[pos:pos+2] != b'\x13\0' or scene.header_at-pos != 135:
        raise ValueError('不支持此场景前置结构，已跳过深度处理')
    mark(disk[pos:scene.header_at] + b'\x87\x10' + bytes(8) + b'\x08' + bytes(7))
    pos = scene.end + (2 if scene.compressed else 0) + 28
    if disk[pos-2:pos] != b'\xab\0':
        raise ValueError('场景结束标记异常')
    mark(b'\x89\0' + disk[pos-28:pos])
    if disk[pos:pos+2] == b'\x87\x10':
        pos = segment(pos,len(disk))
        pos = segment(pos,len(disk))
        if pos != len(disk):
            raise ValueError('发现额外数据段，已跳过深度处理')
    elif disk[pos:pos+1] in (b'\x07',b'\x9d') and disk.find(ZSTD,pos) == -1:
        consume((disk[i:i+BLOCK] for i in range(pos,len(disk),BLOCK)), False)
    else:
        raise ValueError('不支持此材质或模型结构，已跳过深度处理')


def records(data, start, end, check):
    """Jump over complete fields. Never search for a leaf inside a value."""
    pos = start
    while pos < end:
        check()
        m = RUN.match(data,pos,end)
        if m:
            yield pos,m.end(),True
            pos = m.end()
            continue
        left = pos
        first = True
        while pos < end:
            tag = data[pos]
            head = 2 if tag & 1 else 5
            if pos + head > end or (first != (tag in (62,63))):
                raise ValueError('场景节点边界异常，已跳过深度处理')
            n = int.from_bytes(data[pos+1:pos+head],'little')
            if pos+head+n > end:
                raise ValueError('场景字段长度异常')
            if first:
                if n < 8 or data[pos+head+8:pos+head+12] != b'lux.':
                    raise ValueError('未知场景节点类型')
                if b'lux.tesselation' in data[pos+head:pos+head+n]:
                    raise ValueError('镶嵌记录结构尚未验证，已保留原文件')
            first = False
            pos += head+n
            if tag == 65:
                if n:
                    raise ValueError('场景节点终止符异常')
                break
        else:
            raise ValueError('场景节点不完整')
        yield left,pos,False


def filter_scene(disk, scene, data, start, end, report, output, check, progress, cuts=(), extreme=False):
    if report.unknown or len(report.groups) > health.MAX_GROUPS:
        raise ValueError('存在未识别的镶嵌记录，已跳过深度处理')
    if not report.repeated and not cuts:
        return 0
    progress('极限筛选 · 核对网格字段和引用' if extreme else '深度筛选 · 核对模型与材质中的标识')
    index = ReferenceIndex()
    check_outer(index,disk,scene,check,extreme)
    cut_index = 0
    runs = []
    count = 0
    cursor = start
    next_tick = start
    for left,right,leaf in records(data,start,end,check):
        if left >= next_tick:
            progress(f'核对引用 {(left-start)/(end-start):.0%}')
            next_tick = left+256*BLOCK
        if not leaf:
            continue
        first = cut_index
        while cut_index < len(cuts) and cuts[cut_index][0] < left:
            cut_index += 1
        section = cuts[first:cut_index]
        for chunk in kept_chunks(data,cursor,left,section,check):
            index.add(chunk)
        runs.append((left,right,section))
        if len(runs)>500000:
            raise ValueError('镶嵌分段过多，已跳过深度处理')
        count += (right-left)//SIZE
        cursor = right
    tail = cuts[cut_index:]
    for chunk in kept_chunks(data,cursor,end,tail,check):
        index.add(chunk)
    if count != report.count:
        raise ValueError('两次识别的镶嵌数量不同，已跳过')
    expected = hashlib.sha256()
    remaining = set(k for k,n in report.groups)
    removed = 0
    next_tick = start
    with output.open('xb') as out, zstd.ZstdCompressor(level=6,write_content_size=False).stream_writer(out,closefd=False) as writer:
        def emit(chunk):
            check()
            writer.write(chunk)
            expected.update(chunk)

        cursor = start
        for left,right,section in runs:
            check()
            if left >= next_tick:
                progress(f'生成实验副本 {(left-start)/(end-start):.0%}')
                next_tick = left+256*BLOCK
            for chunk in kept_chunks(data,cursor,left,section,check):
                emit(chunk)
            block = data[left:right]
            n = len(block)//SIZE
            ids = np.ndarray((n,),'<u4',block,2,(SIZE,))
            uids = np.ndarray((n,),'<u4',block,43,(SIZE,))
            keep = index.has(ids) | index.has(uids)
            keep |= (ids==0) | (uids==0) | (ids==0xffffffff) | (uids==0xffffffff)
            if remaining:
                for j in range(n):
                    key = block[j*SIZE+53:(j+1)*SIZE-2]
                    if key in remaining:
                        remaining.remove(key)
                        keep[j] = True
                        if not remaining:
                            break
            removed += n-int(np.count_nonzero(keep))
            emit(np.frombuffer(block,dtype='V177')[keep].tobytes())
            cursor = right
        for chunk in kept_chunks(data,cursor,end,tail,check):
            emit(chunk)
    if remaining:
        raise ValueError('未能保留所有参数组合')
    progress('回读核验镶嵌记录')
    actual = hashlib.sha256()
    scan = health.Scanner()
    with output.open('rb') as f,zstd.ZstdDecompressor().stream_reader(f) as stream:
        while b := stream.read(BLOCK):
            check()
            actual.update(b)
            scan.feed(b)
    result = scan.result()
    before = dict(report.groups)
    after = dict(result.groups)
    if (expected.digest()!=actual.digest() or result.unknown or result.expanded!=end-start-removed*SIZE-sum(b-a for a,b in cuts)
            or result.count!=report.count-removed or before.keys()!=after.keys()
            or any(after[k]>before[k] for k in before)):
        raise ValueError('深度副本回读校验未通过')
    return removed
