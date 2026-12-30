"""Texture inspection dialog. All filesystem work runs outside the Tk event loop."""
from datetime import datetime
from pathlib import Path
import os
import queue
import threading
import sqlite3
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from PIL import Image, ImageTk

import bip_cleaner as bc
import texture_bip as bip
import texture_search as index
import queue_panel

BLUE, INK, BG, MUTED, EDGE = '#1458cf','#192436','#f5f7fa','#566579','#dce3eb'
DB = Path(os.getenv('LOCALAPPDATA',Path.home()))/'KeyShot工程瘦身'/'textures.sqlite3'


def show(app):
    row=app.selected_row()
    if not row or app.busy:
        return
    if row.path.suffix.lower()!='.bip':
        messagebox.showinfo('贴图体检','当前仅支持 BIP。请在 KeyShot 中将 KSP 另存为 BIP 后添加。',parent=app.root)
        return
    app.texture_panel=Panel(app,row.path)


def preview(candidate,check):
    p=candidate.path
    stamp=p.stat()
    if (stamp.st_size,stamp.st_mtime_ns)!=(candidate.size,candidate.mtime):
        raise ValueError('文件已变化，请重新搜索。')
    sha=bip.digest(p,check)
    try:
        with Image.open(p) as image:
            size='%d × %d'%image.size
            if image.width*image.height>64000000:
                return None,size,sha
            image.thumbnail((226,124))
            thumb=image.convert('RGBA')
    except (OSError,ValueError,Image.DecompressionBombError):
        if p.suffix.lower() not in ('.hdr','.exr','.hdz','.psd','.dds','.tga'):
            raise ValueError('图像无法解码或过大')
        thumb,size=None,'无预览'
    if bc.fingerprint(stamp)!=bc.fingerprint(p.stat()):
        raise ValueError('文件已变化，请重新搜索。')
    try:
        index.cache_preview(DB,candidate,size,sha)
    except (OSError,sqlite3.Error):
        pass
    return thumb,size,sha


class Panel:
    def __init__(self,app,source):
        self.app,self.source=app,source
        self.destination=Path(app.output.get() or source.parent)
        self.w=w=tk.Toplevel(app.root,bg=BG)
        app.texture_window=w
        w.title('贴图体检  ·  '+source.name)
        w.geometry('1160x770')
        w.minsize(1040,715)
        w.transient(app.root)
        w.grab_set()
        w.protocol('WM_DELETE_WINDOW',self.close)
        self.tasks=queue.Queue()
        self.busy=False
        self.token=0
        self.cancel=threading.Event()
        self.stop_preview=threading.Event()
        self.inputs=[]
        self.extra=[]
        self.approved={}
        self.matches={}
        self.states={}
        self.inv=None
        self.sub=tk.BooleanVar(value=True)
        self.network=tk.BooleanVar()
        self.all_disks=tk.BooleanVar()
        self.include=tk.BooleanVar()
        self.status=tk.StringVar(value='正在读取资源表…')
        self.summary=tk.StringVar()
        self.filter=tk.StringVar()
        self.path=tk.StringVar()
        self.folders=tk.StringVar(value='未指定额外目录')
        self.photos=[]
        self.current=None
        self.keys=[]
        self.page=0
        self.build()
        self.w.after(45,self.poll)
        self.inspect()

    def line(self,side='top'):
        f=tk.Frame(self.w,bg='white',padx=14,pady=9)
        f.pack(fill='x',side=side,padx=14,pady=5)
        return f

    def label(self,frame,text='',**kw):
        return self.app.label(frame,text,bg='white',**kw)

    def btn(self,parent,title,fn,side='right',style='TButton'):
        b=ttk.Button(parent,text=title,command=fn,style=style,width=0)
        b.pack(side=side,padx=3)
        self.inputs.append(b)
        return b

    def build(self):
        f=self.line()
        self.label(f,'贴图体检',size=16,bold=True).pack(side='left')
        self.label(f,textvariable=self.summary,fg=BLUE,bold=True,size=11).pack(side='left',padx=16)
        self.btn(f,'重新体检',self.inspect)
        self.btn(f,'记录原图指纹',self.remember)
        self.queue_button=self.btn(f,'队列排查',lambda:queue_panel.start(self),style='Analyze.TButton')
        f=self.line()
        for title,var in [('工程子文件夹',self.sub),('所有本地硬盘',self.all_disks),('允许共享路径',self.network)]:
            box=ttk.Checkbutton(f,text=title,variable=var,command=self.options)
            box.pack(side='left',padx=(0,12))
            self.inputs.append(box)
        self.btn(f,'指定目录…',self.choose,'left')
        self.btn(f,'清空目录',self.clear,'left')
        self.btn(f,'开始搜索',self.search,style='Primary.TButton')
        self.btn(f,'更新索引',lambda:self.search(True))
        f=tk.Frame(self.w,bg=BG)
        f.pack(fill='x',padx=26,pady=3)
        self.app.label(f,'搜索范围  ·  工程所在目录  +  ',fg=MUTED,size=9).pack(side='left')
        ttk.Entry(f,textvariable=self.folders,state='readonly').pack(side='left',fill='x',expand=True)
        self.abort=ttk.Button(f,text='停止',command=self.cancel.set,width=6)
        self.abort.pack(side='right',padx=(8,0))
        bottom=self.line('bottom')
        self.make=self.btn(bottom,'生成修复副本（实验）',self.generate,style='Primary.TButton')
        self.undo=self.btn(bottom,'取消此项选择',self.unselect)
        self.manual=self.btn(bottom,'手动指定文件…',self.manual_file)
        self.label(bottom,textvariable=self.status,fg=BLUE,size=9,wraplength=500).pack(side='left',fill='x',expand=True)
        f=self.line('bottom')
        self.label(f,'原引用',size=9,fg=MUTED).pack(side='left',padx=(0,10))
        ttk.Entry(f,textvariable=self.path,state='readonly').pack(fill='x',expand=True)
        body=tk.Frame(self.w,bg=BG)
        body.pack(fill='both',expand=True,padx=14,pady=(6,0))
        left=tk.Frame(body,bg='white',padx=10,pady=8)
        left.pack(side='left',fill='both',expand=True)
        right=tk.Frame(body,bg='white',padx=10,pady=8,width=570)
        right.pack(side='right',fill='y',padx=(10,0))
        right.pack_propagate(False)
        self.right=right
        tools=tk.Frame(left,bg='white')
        tools.pack(fill='x',pady=(0,8))
        self.label(tools,'工程资源',bold=True).pack(side='left')
        self.inputs.append(ttk.Checkbutton(tools,text='显示正常路径',variable=self.include,command=self.refresh))
        self.inputs[-1].pack(side='right')
        self.label(tools,'筛选',fg=MUTED,size=9).pack(side='left',padx=(12,0))
        ttk.Entry(tools,textvariable=self.filter,width=12).pack(side='right',padx=8)
        self.filter.trace_add('write',lambda *_:self.refresh())
        self.tree=ttk.Treeview(left,columns=('name','status','candidates'),show='headings',selectmode='browse')
        for key,title,width in [('name','贴图文件名',196),('status','路径状态',94),('candidates','匹配情况',115)]:
            self.tree.heading(key,text=title,anchor='w')
            self.tree.column(key,width=width,minwidth=70,stretch=(key=='name'))
        for tag,bg,fg in [('warn','#fff5ea','#8b4900'),('ok','#ecf7ef','#157245'),('off','#f4f7fb',MUTED)]:
            self.tree.tag_configure(tag,background=bg,foreground=fg)
        scroll=ttk.Scrollbar(left,orient='vertical',command=self.tree.yview)
        scroll.pack(side='right',fill='y')
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(fill='both',expand=True)
        self.tree.bind('<<TreeviewSelect>>',self.select)
        row=tk.Frame(right,bg='white')
        row.pack(fill='x')
        self.title=self.label(row,'候选对比',bold=True)
        self.title.pack(side='left')
        self.next=self.btn(row,'下一页',lambda:self.move(1))
        self.prev=self.btn(row,'上一页',lambda:self.move(-1))
        self.cards=tk.Frame(right,bg='white')
        self.cards.pack(fill='both',expand=True,pady=6)
        self.label(right,'「材质待核」仅见于材质记录，可能已停用。请核实后再选用。',fg=MUTED,size=9).pack(anchor='w')

    def close(self):
        if self.busy:
            self.cancel.set()
            self.status.set('操作结束后可关闭窗口')
            return
        self.stop_preview.set()
        self.w.destroy()
        self.app.texture_panel=None

    def check(self):
        if self.cancel.is_set():
            raise bc.Cancelled()

    def progress(self,msg):
        self.tasks.put(('status',msg))

    def run(self,message,work,done):
        if self.busy:
            return
        self.busy=True
        self.cancel.clear()
        self.status.set(message)
        self.stop_preview.set()
        self.token+=1
        for widget in self.cards.winfo_children():
            widget.destroy()
        self.update()
        def worker():
            try:
                self.tasks.put(('done',done,work()))
            except bc.Cancelled:
                self.tasks.put(('cancel',))
            except Exception as e:
                self.tasks.put(('error',str(e)))
        threading.Thread(target=worker,daemon=True).start()

    def poll(self):
        if not self.w.winfo_exists():
            return
        for _ in range(100):
            try:
                event,*args=self.tasks.get_nowait()
            except queue.Empty:
                break
            if event=='status':
                self.status.set(args[0])
            elif event=='preview':
                if self.token==args[0]:
                    self.card(*args[1:])
            else:
                self.busy=False
                if event=='done':
                    args[0](args[1])
                elif event=='error':
                    self.status.set('未完成  ·  '+args[0][:48])
                    messagebox.showwarning('操作未完成',args[0],parent=self.w)
                else:
                    self.status.set('已停止，未写入工程。')
                self.refresh()
                if self.current:
                    self.display()
                self.update()
        if self.w.winfo_exists():self.w.after(60,self.poll)

    def update(self):
        for b in self.inputs:
            b.state(['disabled' if self.busy else '!disabled'])
        self.abort.state(['!disabled' if self.busy else 'disabled'])
        if not self.busy:
            if not self.approved or not self.inv or not self.inv.material_scan:self.make.state(['disabled'])
            if not self.inv or not self.inv.material_scan:self.queue_button.state(['disabled'])
            if not self.current:self.manual.state(['disabled'])
            if self.current not in self.approved:self.undo.state(['disabled'])
            if self.page==0:self.prev.state(['disabled'])
            if (self.page+1)*2>=len(self.matches.get(self.current,())):self.next.state(['disabled'])
        self.summary.set(f'图片 {len(self.states)}  ·  路径异常或未查 {sum(v!="路径正常" for v in self.states.values())}  ·  已确认 {len(self.approved)}')

    def inspect(self):
        if self.approved and not messagebox.askokcancel('重新体检','重新体检将清空已确认的选择。继续？',parent=self.w):
            return
        network=self.network.get()
        def read():
            inv=bip.inspect(self.source)
            return inv,index.locate(inv,network,self.check)
        def ready(result):
            self.inv,self.states=result
            self.matches.clear()
            self.approved.clear()
            self.status.set('请选定搜索范围，再点「开始搜索」。' if any(s!='路径正常' for s in self.states.values()) else '资源表中未发现异常路径。可勾选「显示正常路径」查看。')
            if not self.inv.material_scan:self.status.set('仅解析资源清单，当前材质块无法修复。')
        self.run('正在读取工程资源表…',read,ready)

    def options(self):
        if not self.network.get():
            self.extra=[p for p in self.extra if not index.remote(p)]
            self.approved={k:v for k,v in self.approved.items() if not index.remote(v[0])}
        self.folders.set('  |  '.join(map(str,self.extra)) or '未指定额外目录')
        self.matches.clear()
        self.refresh()
        self.display()
        self.status.set('范围已变化，请重新搜索。已确认的本地选项会保留。')

    def choose(self):
        p=filedialog.askdirectory(parent=self.w,title='添加搜索目录（可多次添加）')
        if p and Path(p) not in self.extra:
            if index.remote(Path(p)) and not self.network.get():
                return messagebox.showinfo('共享目录','请先勾选「允许共享路径」。',parent=self.w)
            self.extra.append(Path(p))
            self.options()

    def clear(self):
        self.extra.clear()
        self.options()

    def search(self,refresh=False):
        if not self.inv:return
        network=self.network.get()
        if index.remote(self.source.parent) and not network and not self.extra and not self.all_disks.get():
            return messagebox.showinfo('选择范围','工程位于共享目录。请添加本地目录，或勾选「允许共享路径」。',parent=self.w)
        roots=[(self.source.parent,self.sub.get())]+[(p,True) for p in self.extra]
        if self.all_disks.get():
            if not messagebox.askokcancel('搜索所有本地硬盘','将在本机建立文件名和目录索引。首次可能较慢，可随时停止。继续？',parent=self.w):
                return
            roots.extend((p,True) for p in index.fixed_disks())
        inv=self.inv
        def scan():
            states=index.locate(inv,network,self.check)
            wanted=[key for key in states if states[key]!='路径正常']
            return states,index.search(inv,wanted,roots,DB,network,refresh,self.check,self.progress)
        def ready(result):
            self.states,(self.matches,s)=result
            self.status.set(f"已查 {s['dirs']:,} 个目录 · 命中缓存 {s['hits']:,} · 跳过 {s['skip']:,} · 有候选 {sum(map(bool,self.matches.values()))} 项")
        self.run('正在搜索…',scan,ready)

    def remember(self):
        if not self.inv:return
        if messagebox.askokcancel('记录原图指纹','将当前工程可读贴图的 SHA-256 记录到本机，更新已有基准。请先确认这些原图正确。',parent=self.w):
            network=self.network.get()
            self.run('正在计算原图指纹…',lambda:index.remember(self.inv,DB,network,self.check,self.progress),
                     lambda n:self.status.set(f'已记录 {n} 个指纹。重新搜索可检查与原图是否一致。'))

    def refresh(self):
        old=self.current
        needle=self.filter.get().strip().casefold()
        self.tree.delete(*self.tree.get_children())
        self.keys=[]
        for ref,state in self.states.items():
            if state=='路径正常' and not self.include.get() and ref not in self.approved:
                continue
            if needle not in ref.casefold():
                continue
            name=Path(ref).name
            group=self.matches.get(ref,[])
            tag=''
            if ref in self.approved:
                status,tag='已确认','ok'
            elif any(c.verified for c in group):
                status,tag='指纹一致','ok'
            elif len(group)>1:
                status,tag=f'{len(group)} 个候选','warn'
            elif group and group[0].level<0:
                status='手动待核对'
            elif group:
                status='同名待核对' if group[0].exact else '相似待核对'
            else:
                status='未找到' if ref in self.matches else '—'
                tag='off'
            if state=='缺失' and ref in self.inv.extra:
                state='材质待核'
            self.tree.insert('','end',iid=str(len(self.keys)),values=(name,state,status),tags=(tag,))
            self.keys.append(ref)
        if self.keys:
            key=str(self.keys.index(old)) if old in self.keys else '0'
            self.tree.selection_set(key)
            self.tree.see(key)
        self.select()
        self.update()

    def select(self,*_):
        sel=self.tree.selection()
        ref=self.keys[int(sel[0])] if sel else None
        if self.current!=ref:
            self.current=ref
            self.path.set(ref or '')
            self.page=0
            self.display()

    def move(self,inc):
        self.page+=inc
        self.display()

    def display(self):
        self.stop_preview.set()
        self.stop_preview=threading.Event()
        self.token+=1
        self.photos=[]
        for w in self.cards.winfo_children():
            w.destroy()
        self.update()
        if self.busy:
            return
        ref=self.current
        candidates=self.matches.get(ref,[])
        if self.page*2>=len(candidates):
            self.page=0
        self.title.configure(text='候选对比'+(f'   {self.page+1} / {(len(candidates)+1)//2} 页' if candidates else ''))
        self.update()
        if not candidates:
            text=('当前列表为空。可勾选「显示正常路径」查看其他引用。' if not ref else
                  '该项未找到候选，可扩大搜索范围或手动指定文件。' if ref in self.matches else
                  '选中异常项后，点击「开始搜索」。\n也可以手动指定一张同格式的图片。')
            self.label(self.cards,text,fg=MUTED,justify='center').place(relx=.5,rely=.5,anchor='center')
            return
        self.placeholders=[]
        view=candidates[self.page*2:self.page*2+2]
        if len(view)==1 and len(candidates)==1:
            self.label(self.cards,'只找到一张候选图。\n\n请核对名称、尺寸和目录。\n需要更多候选时，可添加\n其他目录后重新搜索。',fg=MUTED,justify='left').place(relx=.55,rely=.25)
        for idx,candidate in enumerate(view):
            box=tk.Frame(self.cards,bg='white',highlightthickness=1,highlightbackground=EDGE,padx=10,pady=6)
            box.place(relx=.505*idx,rely=0,relwidth=.49,relheight=1)
            self.placeholders.append(box)
        token=self.token
        stopped=self.stop_preview
        def check():
            if stopped.is_set():
                raise bc.Cancelled()
        def work():
            for slot,candidate in enumerate(view):
                if stopped.is_set():return
                try:
                    result=preview(candidate,check)
                except bc.Cancelled:return
                except Exception as e:result=str(e)
                self.tasks.put(('preview',token,slot,candidate,result))
        threading.Thread(target=work,daemon=True).start()

    def card(self,slot,candidate,result):
        box=self.placeholders[slot]
        p=candidate.path
        self.label(box,p.name,bold=True,size=9).pack(fill='x')
        if isinstance(result,str):
            self.label(box,result,fg='#a83225',wraplength=220).pack(pady=20)
            return
        thumb,dimensions,sha=result
        picked=self.approved.get(self.current)==(p,sha)
        box.configure(highlightbackground=BLUE if picked else EDGE)
        mismatch=bool(candidate.baseline and candidate.baseline!=sha)
        verified=bool(candidate.baseline and not mismatch)
        kind=('与历史指纹不同' if mismatch else '指纹一致' if verified else
              '手动指定' if candidate.level<0 else '同名待核对' if candidate.exact else '相似文件名')
        self.label(box,kind,fg='#ae2727' if mismatch else BLUE if verified else '#925204',size=9).pack(anchor='w')
        img=tk.Frame(box,bg=BG,height=100)
        img.pack(fill='x',pady=4)
        if thumb is not None:
            thumb.thumbnail((226,98))
            photo=ImageTk.PhotoImage(thumb)
            self.photos.append(photo)
            tk.Label(img,image=photo,bg=BG).place(relx=.5,rely=.5,anchor='center')
        else:
            self.app.label(img,'此格式或尺寸无预览',fg=MUTED).place(relx=.5,rely=.5,anchor='center')
        self.label(box,f'{dimensions}   ·   {candidate.size/1024**2:.2f} MiB',size=9).pack(anchor='w')
        self.label(box,datetime.fromtimestamp(candidate.mtime/1e9).strftime('%Y-%m-%d  %H:%M')+'   ·   '+sha[:10],size=9,fg=MUTED).pack(anchor='w')
        ref=self.current
        def accept():
            if self.busy or ref!=self.current:return
            if mismatch and not messagebox.askokcancel('指纹不同','候选与之前记录的原图内容不同。仍要选用？',default='cancel',parent=self.w):return
            if thumb is None and not messagebox.askokcancel('无预览','已在其他软件核实贴图内容？',parent=self.w):return
            self.approved[ref]=(p,sha)
            self.status.set('已确认  ·  '+p.name)
            self.refresh()
            self.display()
        ttk.Button(box,text='已选此图' if picked else '选用此图',command=accept,
                   style='Primary.TButton' if picked else 'Analyze.TButton').pack(side='bottom',fill='x',pady=4)
        path=ttk.Entry(box,font=('Microsoft YaHei UI',9))
        path.insert(0,str(p))
        path.configure(state='readonly')
        path.pack(fill='x',pady=2)
        path.xview_moveto(1)
        path.bind('<Double-1>',lambda e:messagebox.showinfo('候选文件路径',str(p),parent=self.w))

    def manual_file(self):
        ref=self.current
        if not ref:return
        file=filedialog.askopenfilename(parent=self.w,title='选择候选后，请核对预览并点「选用此图」',
                                        filetypes=[('同格式图片','*'+Path(ref).suffix)])
        if not file:return
        p=Path(file)
        if index.remote(p) and not self.network.get():
            return messagebox.showinfo('共享路径','请先允许共享路径。',parent=self.w)
        if p.suffix.lower()!=Path(ref).suffix.lower():
            return messagebox.showwarning('格式不同','请选择同一文件扩展名的贴图。',parent=self.w)
        inv=self.inv
        def ready(candidate):
            self.matches[ref]=[candidate]+[x for x in self.matches.get(ref,[]) if x.path!=p]
            self.page=0
            self.status.set('已添加手动候选，请核对后点「选用此图」。')
        self.run('正在检查指定图片…',lambda:index.manual_candidate(inv,ref,p,DB),ready)

    def unselect(self):
        self.approved.pop(self.current,None)
        self.status.set('已取消当前贴图的选择。')
        self.refresh()
        self.display()

    def generate(self):
        if not self.approved:return
        choices=self.approved.copy()
        remaining=sum(v!='路径正常' and k not in choices for k,v in self.states.items())
        if not messagebox.askokcancel('生成修复副本（实验）',
                f'复制并重新关联 {len(choices)} 张已确认贴图，另有 {remaining} 项异常或未检查的引用将保留原样。\n\n'
                f'输出位置  {self.destination}\n\n使用绝对路径，请勿移动修复文件夹。请保留原件，在 KeyShot 中复开并对照试渲。',parent=self.w,default='cancel'):
            return
        def done(result):
            self.status.set('已生成  ·  '+result.name)
            self.app.log('贴图修复副本  ·  '+str(result))
            if messagebox.askyesno('修复副本已生成',f'{result}\n\n打开所在文件夹？',parent=self.w):
                self.app.explore(result)
        self.run('正在生成副本…',lambda:bip.generate(self.inv,choices,self.destination,self.check,self.progress),done)
