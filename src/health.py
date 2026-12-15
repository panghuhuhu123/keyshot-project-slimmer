"""Read-only DAL024 tessellation statistics. No object or reference editing."""
from collections import Counter
from dataclasses import dataclass
import re
import struct

NODE = b'lux.tesselationtesselation_node'
FIELDS = ('quality', 'chordHeight', 'angleTolerance', 'aspectRatio',
          'uvRatio', 'max3DEdgeLength', 'min3DEdgeLength')
LABELS = ('质量', '弦高', '角度容差', '长宽比', 'UV 比例', '最大边长', '最小边长')
PREFIX = rb"\?'....\x0f\0\0\0" + re.escape(NODE) + rb"9\x04....;\x04\0\0\0\0"
BODY = b''.join(re.escape(bytes([23, 4 + len(name)])) + b'....' + name.encode()
                for name in FIELDS)
PATTERN = re.compile(PREFIX + b'(' + BODY + rb')A\0', re.S)
SIZE = 177
MAX_GROUPS = 100_000


def values(body):
    offset = 0
    for name in FIELDS:
        yield struct.unpack_from('<f', body, offset + 2)[0]
        offset += 6 + len(name)


@dataclass(frozen=True)
class Health:
    expanded: int
    groups: tuple
    unknown: int = 0

    @property
    def count(self):
        return sum(n for _, n in self.groups)

    @property
    def repeated(self):
        return self.count - len(self.groups)

    @property
    def size(self):
        return self.count * SIZE

    @property
    def ratio(self):
        return self.size / self.expanded if self.expanded else 0

    @property
    def severity(self):
        # Product thresholds for triage, not KeyShot limits.
        if self.size >= 1_000_000_000 or (self.size >= 100_000_000 and self.ratio >= .9):
            return 2
        if self.unknown or self.size >= 100_000_000 or self.expanded >= 2_000_000_000:
            return 1
        return 0

    @property
    def summary(self):
        if self.severity == 2:
            return '镶嵌占用高'
        if self.unknown:
            return '部分未识别'
        if self.size >= 100_000_000:
            return '镶嵌较多'
        if self.severity:
            return '场景较大'
        return '未见异常'


class Scanner:
    """Count exact seven-field bodies, ignoring both per-instance identifiers."""
    def __init__(self):
        self.total = 0
        self.groups = Counter()
        self.tail = b''
        self.markers = 0
        self.limited = False

    def feed(self, chunk):
        self.total += len(chunk)
        # Keep incomplete starts. Each processed window owns only records ending
        # in the new bytes. The same rule counts marker endings across reads.
        data = self.tail + chunk
        start = max(0, len(self.tail) - len(NODE) + 1)
        hits = data.count(NODE, start)
        self.markers += hits
        self.tail = data[-(SIZE-1):]
        if not self.limited and (hits or NODE in data[:2*SIZE]):
            matches = PATTERN.findall(data)
            self.groups.update(matches)
            if len(self.groups) > MAX_GROUPS:
                self.limited = True
            # A dense, contiguous run cannot contain a studio or a preview.
            # Only compact the diagnostic index. Never use its offsets to write.
            if len(matches) >= 1024:
                first = PATTERN.search(data).start()
                last = data.rfind(NODE, 0, len(data)-SIZE+41)-10
                if (last-first+SIZE == len(matches)*SIZE
                        and PATTERN.match(data, last)
                        and first < SIZE and len(data)-last < 2*SIZE):
                    return True
        return False

    def result(self):
        return Health(self.total, tuple(self.groups.most_common()),
                      max(0, self.markers - self.groups.total()))


def inspect_scene(data, start, end, chunk_size, check, progress):
    scanner = Scanner()
    for position in range(start, end, chunk_size):
        check()
        if (position - start) % (128 * 1024**2) == 0:
            progress(f'统计镶嵌参数 {(position-start)/(end-start):.0%}')
        scanner.feed(data[position:min(end, position+chunk_size)])
    return scanner.result()
