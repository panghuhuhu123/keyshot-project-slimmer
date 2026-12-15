"""Selected static triangle mesh simplification. Never rewrite a source file."""
import ctypes as ct
import os, struct, tempfile, hashlib
from pathlib import Path
import numpy as np
import geometry as geo
from geometry import bc, require

def eligible(p):
    return p.kind=='triangles' and 1000<=p.faces<=10000000 and len(p.paths)==1

def simplify(arr,ratio):
    v=arr[b'vertices']
    ix=arr[b'triangles'].ravel()
    n=len(v)
    require(3<=n<=10000000 and 3<=ix.size<=30000000 and ix.max()<n,'三角面索引越界或超出规模限制')
    require(all(len(a)==n and np.isfinite(a).all() and np.abs(a).max()<1e12
                for k,a in arr.items() if k!=b'triangles'),'坐标、法线或 UV 数组异常')
    attr=np.ascontiguousarray(np.column_stack([arr[b'normals'],arr[b'uv_tex']]),dtype=np.float32)
    weights=np.array([.12,.12,.12,.2,.2],dtype=np.float32)
    dest=np.empty_like(ix)
    fn=load_engine()
    err=ct.c_float()
    count=fn(dest.ctypes.data,ix.ctypes.data,ix.size,v.ctypes.data,n,12,attr.ctypes.data,20,
             weights.ctypes.data,5,None,int(ix.size//3*ratio)*3,.005,1,ct.byref(err))
    require(0<count<ix.size and count%3==0 and dest[:count].max()<n and 0<=err.value<=.00501,
            '在边界和误差限制内没有获得有效减面结果')
    mask=np.zeros(n,dtype=bool)
    mask[dest[:count]]=True
    remap=mask.cumsum(dtype=np.uint32)-1
    out={k:a[mask] for k,a in arr.items() if k!=b'triangles'}
    out[b'triangles']=remap[dest[:count]].reshape(-1,3)
    return out

def arrays(blob):
    fmt={b'vertices':(116,'<f4',3), b'normals':(116,'<f4',3),
         b'uv_tex':(120,'<f4',2), b'triangles':(126,'<u4',3)}
    info={}
    arr={}
    tags=[]
    for tag,i,a,b in geo.fields(blob):
        tags.append(tag)
        if tag==91:require(blob[a:b]==b'triangles')
        if tag in (93,79):require(a==b)
        if tag in (77,57,91,93,79):continue
        if tag==23 and blob[a+4:b]==b'rounded_edge_angle':continue
        require(tag in (116,120,126),'该网格含独立索引或未支持属性，无法安全减面')
        l=int.from_bytes(blob[a:a+4],'little')
        k=blob[a+4:a+4+l]
        require(k in fmt and k not in arr and tag==fmt[k][0],'未支持的网格属性')
        _,dtype,cols=fmt[k]
        start=a+4+l
        require(b>start and (b-start)%(cols*4)==0)
        arr[k]=np.frombuffer(blob,dtype=dtype,count=(b-start)//4,offset=start).reshape(-1,cols)
        info[k]=(i,a,start,b)
    require(tags in ([77,57,91,23,116,126,116,120,93,79],[77,57,91,116,126,116,120,93,79])
            and tuple(arr)==(b'vertices',b'triangles',b'normals',b'uv_tex'),'仅支持带顶点法线和 UV 的标准三角网格')
    return arr,info

def pack(blob,ratio):
    arr,info=arrays(blob)
    result=simplify(arr,ratio)
    pos=0
    chunks=[]
    for k,(i,a,start,b) in info.items():
        payload=result[k].tobytes()
        chunks.extend([blob[pos:i+1],struct.pack('<I',start-a+len(payload)),blob[a:start],payload])
        pos=b
    chunks.append(blob[pos:])
    return b''.join(chunks),len(result[b'triangles'])

def generate(report,selection,ratio,folder=None,check=lambda:None,progress=lambda s:None,work=None):
    src=report.source
    require(src.suffix.lower()=='.bip','轻量化仅支持 BIP 副本')
    require(ratio in (.75,.5,.3) and selection and all(eligible(p) for p in selection),
            '请选择独立三角网格，每项限制为 1,000 至 10,000,000 面')
    chosen={p.uid:p.digest for p in selection}
    require(len(chosen)==len(selection))
    target=Path(folder or src.parent).resolve(strict=True)
    tmp=None
    try:
        with geo.opened(src,check,progress,work) as (current,d,(a,b),m):
            require(current.stamp==report.stamp,'工程已更改，请重新体检')
            require(d[a:a+4]==bc.ZSTD and d[a-8:a]==b'\x08\0\x01'+bytes(5),'未验证的几何段布局')
            expected=hashlib.sha256()
            counts={}
            with tempfile.NamedTemporaryFile(dir=target,suffix='.bip',prefix='.processing-',delete=False) as f:
                tmp=Path(f.name)
                f.write(d[:a])
                with bc.zstd.ZstdCompressor(level=4,write_content_size=False).stream_writer(f,closefd=False) as stream:
                    def emit(data):
                        check()
                        expected.update(data)
                        stream.write(data)
                    def copy(left,right):
                        for i in range(left,right,bc.CHUNK):
                            emit(m[i:min(i+bc.CHUNK,right)])
                    pos=0
                    for p in current.parts:
                        if p.uid not in chosen:continue
                        check()
                        require(p.digest==chosen[p.uid] and eligible(p),'所选零件已变化')
                        copy(pos,p.start)
                        progress(f'轻量化 {len(counts)+1}/{len(chosen)} · {p.name} · {p.faces:,} 面')
                        try:
                            buf,counts[p.uid]=pack(m[p.start:p.end],ratio)
                        except bc.Unsupported as exc:
                            raise bc.Unsupported(f'{p.paths[0]}\n{exc}。请取消选择该项后重试。') from exc
                        emit(buf)
                        del buf
                        pos=p.end
                    require(counts.keys()==chosen.keys(),'零件核对失败')
                    copy(pos,len(m))
                size=f.tell()-a
                for i in range(b,len(d),bc.CHUNK):
                    check()
                    f.write(d[i:min(i+bc.CHUNK,len(d))])
                length=f.tell()
                require(length<len(d),'副本未缩小，请调整选择或保留比例')
                f.seek(32)
                f.write(struct.pack('<Q',length))
                f.seek(a-16)
                f.write(struct.pack('<Q',size))
                f.flush()
                os.fsync(f.fileno())
            progress('复查几何与场景')
            with geo.opened(tmp,check,lambda msg:None,work) as (res,d2,(aa,bb),raw):
                require(a==aa and d[:32]==d2[:32] and d[40:a-16]==d2[40:a-16] and d[a-8:a]==d2[a-8:a])
                require(len(d)-b==len(d2)-bb)
                for i in range(0,len(d)-b,bc.CHUNK):
                    check()
                    require(d[b+i:b+i+bc.CHUNK]==d2[bb+i:bb+i+bc.CHUNK],'场景或材质段校验失败')
                require(hashlib.sha256(raw).digest()==expected.digest() and len(res.parts)==len(current.parts))
                for p,q in zip(current.parts,res.parts):
                    require((p.uid,p.name,p.kind,p.paths)==(q.uid,q.name,q.kind,q.paths))
                    if p.uid in chosen:
                        require(q.faces==counts[p.uid] and 0<q.faces<p.faces)
                        arr,_=arrays(raw[q.start:q.end])
                        require(arr[b'triangles'].max()<len(arr[b'vertices']))
                        del arr
                    else:
                        require(p.digest==q.digest,'未选零件发生变化')
        check()
        require(report.stamp==bc.fingerprint(src.stat()),'原件有变化，请重新分析')
        for k in range(1,10000):
            suffix='' if k==1 else f' ({k})'
            path=target/f'{src.stem}_轻量化_保留{int(100*ratio)}%_实验{suffix}.bip'
            try:
                if os.name=='nt':
                    os.rename(tmp,path)
                    tmp=None
                else:os.link(tmp,path)
                return path,sum(p.faces for p in selection),sum(counts.values())
            except FileExistsError:continue
        raise ValueError('输出位置同名文件过多')
    finally:
        if tmp is not None:tmp.unlink(missing_ok=True)

def load_engine():
    lib=ct.CDLL(str(Path(__file__).parent/'native/meshopt.dll'))
    fn=lib.meshopt_simplifyWithAttributes
    ptr,size=ct.c_void_p,ct.c_size_t
    fn.argtypes=[ptr,ptr,size,ptr,size,size,ptr,size,ptr,size,ptr,size,ct.c_float,ct.c_uint,ptr]
    fn.restype=size
    return fn
