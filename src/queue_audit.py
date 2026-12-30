"""Restricted DAL024 material graph + scene visibility check for render-only copies."""
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
import io
import mmap
import os
import tempfile
import json

import bip_cleaner as bc
import geometry
import texture_bip as bip
import texture_search as lookup

DISABLED='连接停用'
HIDDEN='仅隐藏零件'
VISIBLE='可见关联'
UNKNOWN='无法确认'
RESOURCE='资源表保护'


@dataclass(frozen=True)
class Item:
    status: str
    materials: tuple = ()
    count: int = 0


def require(condition):
    if not condition:
        raise bc.Unsupported('此工程的材质连接或可见性未验证，保留所有引用。')


def number(data):
    require(len(data)>=4)
    return int.from_bytes(data[:4],'little')


def assignments(tree,check):
    stack=[]
    part=False
    used=defaultdict(set)
    bound=False
    for tag,j,a,b in geometry.fields(tree):
        if tag==85:
            check()
            require(not part)
            stack.append(None)
        elif tag==89:
            require(stack and not part and stack.pop() is not None)
        elif tag==75:
            require(stack and not part and None not in stack)
            part=True
            bound=False
        elif tag==79:
            require(part and bound)
            part=False
        elif tag==59 and stack and not part:
            require(stack[-1] is None and b-a==4)
            stack[-1]=number(tree[a:b])
        elif tag==111:
            require(part and not bound and b-a==4)
            # Only ancestor group flags qualify. Do not infer invisibility
            # from a leaf alone, camera angle or a missing asset-table entry.
            used[number(tree[a:b])].add(any(f & 0x4000 for f in stack))
            bound=True
    require(not part and not stack and used)
    return used


def graph(mat,check):
    nodes={}
    bindings=defaultdict(list)
    edges=defaultdict(set)
    textures=defaultdict(list)
    names={}
    parents=defaultdict(set)
    node=name=root=mid=None
    known={b'lux_const_color_extended',b'lux_plastic_simple',b'texture2_rgb',b'texture2_rgba',
           b'lux_constant',b'lux_ray_mask',b'lux_edge_mask',b'lux_label',b'lux_composite',
           b'edgeshader_disabled'}
    for tag,j,a,b in geometry.fields(mat):
        v=mat[a:b]
        require(tag in {7,9,11,15,17,23,29,37,39,41,45,46,47,49,51,57,59,61,127,155,157,159,161})
        if tag==7:
            check()
            require(node is None and name is None and v[4:] in known)
            node=number(v)
            require(node and node not in nodes)
            nodes[node]=v[4:]
        elif tag==9:
            require(node is not None)
            node=None
        elif tag==11:
            require(node is None and name is None)
            name=v.decode('utf8')
            members=[]
        elif tag==17:
            require(name is not None and len(v)==8 and number(v)==1 and root is None)
            root=number(v[4:])
        elif tag==57 and name is not None:
            require(root and mid is None and len(v)==4)
            mid=number(v)
        elif tag==15:
            require(mid and mid not in names and root in nodes)
            names[mid]=name
            bindings[root].append(mid)
            for child in members:
                require(child in names)
                parents[child].add(mid)
            name=root=mid=None
        elif tag==127:
            size=number(v)
            key=v[4:4+size]
            rest=v[4+size:]
            require(rest and len(rest)%4==0)
            ids=[number(rest[k:k+4]) for k in range(0,len(rest),4)]
            if key==b'materials':
                require(name is not None and node is None)
                members.extend(ids)
            else:
                require(key==b'shaders' and node in nodes)
                for child in ids:
                    require(child in nodes and child<node)
                    edges[child].add(node)
        elif tag in (49,51,155):
            child=number(v)
            require(node in nodes and child in nodes and child<node)
            edges[child].add(node)
        elif tag in (46,47) and v.endswith(b'texture') and number(v)==len(v)-11:
            require(nodes.get(node) in (b'texture2_rgb',b'texture2_rgba'))
            textures[v[4:-7].decode('utf8')].append(node)
    require(node is None and name is None and names)
    return nodes,bindings,edges,textures,names,parents


def classify(mat,tree,refs,check=lambda:None):
    used=assignments(tree,check)
    nodes,bindings,edges,textures,names,parents=graph(mat,check)
    require(used.keys()<=names.keys())
    result={}
    for ref in refs:
        check()
        owners=set()
        kinds=set()
        starts=textures.get(ref,[])
        if not starts or len(ref.encode('utf8'))>244 or len(starts)!=mat.count(bip._field(ref)):
            result[ref]=Item(UNKNOWN)
            continue
        todo=[(node,False) for node in starts]
        seen=set()
        while todo:
            node,off=todo.pop()
            if (node,off) in seen:
                continue
            seen.add((node,off))
            off=off or nodes[node]==b'edgeshader_disabled'
            todo.extend((child,off) for child in edges[node])
            if not edges[node] and not bindings[node]:
                kinds.add(UNKNOWN)
            pending=list(bindings[node])
            visited=set()
            while pending:
                mid=pending.pop()
                if mid in visited:
                    continue
                visited.add(mid)
                pending.extend(parents[mid])
                if mid in used:
                    owners.add(names[mid])
                    kinds.add(DISABLED if off else VISIBLE if False in used[mid] else HIDDEN)
                elif not parents[mid]:
                    kinds.add(UNKNOWN)
        status=next((k for k in (VISIBLE,UNKNOWN,HIDDEN,DISABLED) if k in kinds),UNKNOWN)
        result[ref]=Item(status,tuple(sorted(owners)),len(starts))
    return result


def review(inv,check=lambda:None):
    require(inv.material_scan)
    states=lookup.locate(inv,False,check)
    missing={k for k,v in states.items() if v=='缺失'}
    protected={k:Item(RESOURCE) for k in inv.paths if k in missing and k not in inv.extra}
    refs=[r for r in inv.extra if r in missing and Path(r).is_absolute() and not lookup.remote(Path(r))]
    if refs:
        with inv.source.open('rb') as f, mmap.mmap(f.fileno(),0,access=mmap.ACCESS_READ) as d:
            require(bc.fingerprint(os.fstat(f.fileno()))==inv.original)
            ranges=geometry.segments(d)
            _,_,mat=bip._material(d,bc.find_scene(d))
            stream=io.BytesIO()
            geometry.unpack(d,*ranges[4],stream,64*1024**2,check)
            result=classify(mat,stream.getvalue(),refs,check)
        require(bc.fingerprint(inv.source.stat())==inv.original)
    else:
        result={}
    for k in inv.extra:
        if k in missing and k not in result:
            result[k]=Item(UNKNOWN)
    return {**result,**protected}

def generate(inv,selected,base,allow_hidden=False,check=lambda:None,progress=lambda msg:None):
    """Recheck before publishing. Never write to the original or to a texture."""
    selected=set(selected)
    if not selected:
        raise ValueError('请选择需要清空的失效路径。')
    progress('复查文件、材质连接和场景可见性…')
    fresh=bip.inspect(inv.source)
    if fresh!=inv:
        raise ValueError('工程已变化，请重新体检。')
    rows=review(fresh,check)
    allowed={DISABLED,HIDDEN} if allow_hidden else {DISABLED}
    if any(k not in rows or rows[k].status not in allowed for k in selected):
        raise ValueError('选择包含已恢复、未授权或受保护的路径。请重新体检。')
    base=Path(base).resolve(strict=True)
    name=inv.source.stem+'_队列渲染'
    with tempfile.TemporaryDirectory(prefix='.ks-queue-',dir=base) as tmp:
        stage=Path(tmp)
        dest=stage/(name+'.bip')
        mapping={r:'' for r in inv.extra if r in selected}
        check()
        progress('写入渲染副本并校验未改动的数据…')
        bip._rewrite(fresh,mapping,dest,check)
        after=bip.inspect(dest)
        require(after.material_scan and after.paths==tuple(r for r in fresh.paths if r not in selected))
        report={'原工程':str(inv.source),'提示':'仅用于当前可见状态，切换模型集或显示隐藏零件请使用原工程。',
                '清空路径':[dict(原路径=r,分类=rows[r].status,材质=rows[r].materials,节点数=rows[r].count) for r in mapping],
                '保留的本地缺失路径':[r for r in rows if r not in selected]}
        (stage/'原路径清单.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
        check()
        states=lookup.locate(fresh,False,check)
        require(all(states[r]=='缺失' for r in selected) and bc.fingerprint(inv.source.stat())==inv.original)
        for seq in range(1,10001):
            target=base/(name+(f'_{seq}' if seq>1 else ''))
            if target.exists():
                continue
            check()
            stage.rename(target)
            return target/dest.name
        raise FileExistsError('请更换输出目录。')
