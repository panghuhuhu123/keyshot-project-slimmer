"""Read-only geometry inventory for verified DAL024 containers."""
from dataclasses import dataclass
from collections import defaultdict, Counter
from contextlib import contextmanager
from pathlib import Path
import csv, hashlib, mmap, tempfile, zipfile
import bip_cleaner as bc

@dataclass
class Part:
    uid: bytes
    name: str
    kind: str
    paths: tuple
    faces: int
    start: int
    end: int
    digest: str
    disk: float = 0
    copies: int = 1

    @property
    def warning(self):
        labels = []
        if self.faces >= 1000000:
            labels.append('百万面')
        if self.copies > 1:
            labels.append(f'重复 ×{self.copies}')
        if len(self.paths) > 1:
            labels.append(f'共享 ×{len(self.paths)}')
        if not self.paths:
            labels.append('路径未知')
        return ' · '.join(labels) or '—'

@dataclass
class Report:
    source: Path
    stamp: tuple
    size: int
    parts: list

    @property
    def total(self):
        return sum(p.faces for p in self.parts)

def require(ok, message='几何数据结构未验证'):
    if not ok:
        raise bc.Unsupported(message)

def segments(d):
    scene = bc.find_scene(d)
    pos = 128
    result = []
    for i in range(5):
        if i == 2:
            require(scene.header_at-pos == 135 and scene.compressed, '模型体检暂支持压缩场景 DAL024 工程')
            pos = scene.header_at
        require(d[pos:pos+2]==bc.COMPRESSED)
        a = pos+18
        b = a+int.from_bytes(d[pos+2:pos+10],'little')
        require(a<b and d[b:b+2]==b'\x89\0')
        result.append((a,b))
        pos = b+2+(28 if i==2 else 0)
    require(pos==len(d))
    return result

def unpack(d,a,b,stream,limit,check):
    blocks = []
    if d[a:a+4] != bc.ZSTD:
        require(b-a<=limit)
        for i in range(a,b,bc.CHUNK):
            check()
            stream.write(d[i:min(i+bc.CHUNK,b)])
        return [(0,b-a,b-a)]
    require(bc.valid_zstd_frame(d,a,b))
    z=bc.zstd
    reader=z.ZstdDecompressor(max_window_size=64*1024**2).decompressobj()
    pos=a+z.frame_header_size(d[a:a+18])
    reader.decompress(d[a:pos])
    while pos<b:
        check()
        head=int.from_bytes(d[pos:pos+3],'little')
        size=3+(1 if (head>>1)&3==1 else head>>3)+(4 if head&1 and d[a+4]&4 else 0)
        data=reader.decompress(d[pos:pos+size])
        start=stream.tell()
        require(start+len(data)<=limit,'模型展开体积超限')
        if data:
            stream.write(data)
            blocks.append((start,start+len(data),size))
        pos+=size
    require(pos==b and reader.eof and blocks)
    return blocks

def fields(data,start=0,end=None):
    end=len(data) if end is None else end
    i=start
    while i<end:
        tag=data[i]
        a=i+(2 if tag&1 else 5)
        b=a+int.from_bytes(data[i+1:a],'little')
        require(a<=b<=end,'字段长度异常')
        yield tag,i,a,b
        i=b

def paths(tree,check):
    stack=[]
    refs=defaultdict(list)
    name=None
    for tag,i,a,b in fields(tree):
        if tag in (75,85):
            check()
            text=tree[a:b].decode('utf8','replace')
            if tag==85:
                stack.append(text)
            else:
                name=text
        elif tag==89:
            require(stack)
            stack.pop()
        elif tag==79:
            name=None
        elif tag==29 and b-a==6 and tree[a+4:b]==b'id' and name is not None:
            refs[tree[a:a+4]].append(' / '.join(stack+[name]))
    require(not stack)
    return refs

def inventory(data,refs,blocks,check):
    parts=[]
    seen=set()
    start=None
    for tag,i,a,b in fields(data):
        if tag==77:
            check()
            require(start is None)
            start=i
            name=data[a:b].decode('utf8','replace')
            uid=kind=None
            faces=0
        elif start is not None:
            if tag==57:
                require(b-a==4 and uid is None)
                uid=data[a:b]
                body=b
            elif tag==91:
                kind=data[a:b].decode('ascii','replace')
            elif tag in (126,127) and data[a:a+13]==b'\x09\0\0\0triangles':
                require((b-a-13)%12==0)
                faces=(b-a-13)//12
            elif tag==79:
                require(uid and uid not in seen and kind and b==a)
                seen.add(uid)
                sig=hashlib.sha256(memoryview(data)[body:b]).hexdigest()
                parts.append(Part(uid,name,kind,tuple(refs.get(uid,())),faces,start,b,sig))
                start=None
    require(start is None and parts,'没有找到可识别的几何记录')
    counts=Counter(p.digest for p in parts)
    k=0
    for part in parts:
        part.copies=counts[part.digest]
        while blocks[k][1]<=part.start:
            k+=1
        for j in range(k,len(blocks)):
            left,right,weight=blocks[j]
            if left>=part.end:
                break
            part.disk+=weight*(min(right,part.end)-max(left,part.start))/(right-left)
    return parts

@contextmanager
def opened(path,check,progress,folder=None):
    path=Path(path).resolve(strict=True)
    stamp=bc.fingerprint(path.stat())
    with tempfile.TemporaryDirectory(dir=folder) as td:
        file=path
        if path.suffix.lower()=='.ksp':
            file=Path(td)/'input.bip'
            with zipfile.ZipFile(path) as package:
                entries=[x for x in package.infolist() if x.filename.lower().endswith('.bip')]
                require(len(entries)==1 and entries[0].file_size<=bc.MAX_EXPANDED,'需要仅含一个 BIP 的工程包')
                with package.open(entries[0]) as src,file.open('xb') as dest:
                    bc.copy_bytes(src,dest,entries[0].file_size,check)
        with file.open('rb') as f,mmap.mmap(f.fileno(),0,access=mmap.ACCESS_READ) as d:
            seg=segments(d)
            progress('读取场景树')
            with tempfile.TemporaryFile(dir=td) as tree:
                unpack(d,*seg[4],tree,512*1024**2,check)
                tree.flush()
                with mmap.mmap(tree.fileno(),0,access=mmap.ACCESS_READ) as m:
                    refs=paths(m,check)
            progress('读取几何数据')
            with tempfile.TemporaryFile(dir=td) as raw:
                blocks=unpack(d,*seg[1],raw,bc.MAX_EXPANDED,check)
                raw.flush()
                with mmap.mmap(raw.fileno(),0,access=mmap.ACCESS_READ) as m:
                    progress('统计面数、体积和重复几何')
                    parts=inventory(m,refs,blocks,check)
                    require(stamp==bc.fingerprint(path.stat()),'工程已变化，请重新体检')
                    yield Report(path,stamp,seg[1][1]-seg[1][0],parts),d,seg[1],m

def scan(path,check=lambda:None,progress=lambda msg:None,folder=None):
    with opened(path,check,progress,folder) as (r,*_):
        return r

def export(report,path):
    def safe(s):
        return "'"+s if s.lstrip().startswith(('=','+','-','@')) else s
    with Path(path).open('x',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f)
        w.writerow(['零件','类型','三角面','磁盘估算 MiB','展开字节','提示','编号','路径'])
        for p in sorted(report.parts,key=lambda p:-p.faces):
            w.writerow([safe(p.name),safe(p.kind),p.faces,round(p.disk/1048576,4),p.end-p.start,p.warning,
                        p.uid.hex(),safe('\n'.join(p.paths))])
