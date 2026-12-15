import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import threading,queue
import geometry as geo
import lighten
import bip_cleaner as bc

def show(app):
    row=app.selected_row()
    if not row or app.busy:
        return
    w=tk.Toplevel(app.root)
    app.model_window=w
    w.title('模型体检  ·  '+row.path.name)
    w.geometry('1100x760')
    w.minsize(940,590)
    w.configure(bg='#f5f7fa')
    w.transient(app.root)
    w.grab_set()
    def line():
        f=tk.Frame(w,bg='white',padx=14,pady=9)
        f.pack(fill='x',padx=15,pady=(10,0))
        return f
    def button(parent,text,fn,primary=False):
        b=ttk.Button(parent,text=text,command=fn,style='Primary.TButton' if primary else 'TButton',width=0)
        b.pack(side='right',padx=(6,0))
        return b
    top=line()
    app.label(top,'模型体检',size=16,bold=True,bg='white').pack(side='left')
    summary=app.label(top,'正在分析…',size=11,bold=True,fg='#1458cf',bg='white')
    summary.pack(side='left',padx=16)
    def export():
        path=filedialog.asksaveasfilename(parent=w,defaultextension='.csv',initialfile=row.path.stem+'_模型体检.csv',filetypes=[('CSV','*.csv')])
        if path:
            try:
                geo.export(report,path)
                status.set('已导出完整报告  ·  '+path)
            except FileExistsError:
                messagebox.showwarning('文件已存在','请换一个新文件名。',parent=w)
            except OSError as e:
                messagebox.showerror('无法导出',str(e),parent=w)
    download=button(top,'导出全部 CSV',export)
    download.state(['disabled'])
    bar=line()
    search=tk.StringVar()
    pick=tk.StringVar(value='全部几何')
    sort=tk.StringVar(value='面数优先')
    app.label(bar,'名称或路径',bg='white').pack(side='left')
    is_bip=row.path.suffix.lower()=='.bip'
    filters=['全部几何','百万面','重复几何','共享实例','三角网格','NURBS']
    if is_bip:filters.append('减面候选')
    query=ttk.Entry(bar,textvariable=search,width=22)
    query.pack(side='left',padx=8)
    for var,values in [(pick,filters), (sort,['面数优先','占用优先'])]:
        ttk.Combobox(bar,textvariable=var,values=values,state='readonly',width=11).pack(side='left',padx=4)
    frame=tk.Frame(w,bg='white')
    frame.pack(fill='both',expand=True,padx=15,pady=(8,0))
    tree=ttk.Treeview(frame,height=3,columns=('name','faces','disk','flag','path'),show='headings',selectmode='extended')
    for k,t,n in zip(tree['columns'],['零件','三角面','估算 MiB','提示','场景路径'],[150,115,105,162,360]):
        tree.heading(k,text=t)
        tree.column(k,width=n,stretch=k=='path',anchor='e' if k in ('faces','disk') else 'w')
    sb=ttk.Scrollbar(frame,command=tree.yview)
    tree.configure(yscrollcommand=sb.set)
    sb.pack(side='right',fill='y')
    tree.pack(fill='both',expand=True)
    tree.tag_configure('high',foreground='#b02e25',background='#fff6f2')
    tree.tag_configure('even',background='#f6f9ff')
    details=line()
    path=tk.StringVar()
    def copy():
        if path.get():
            w.clipboard_clear()
            w.clipboard_append(path.get())
            status.set('已复制所选零件路径')
    button(details,'复制路径',copy)
    ttk.Entry(details,state='readonly',textvariable=path).pack(fill='x',expand=True,side='left')
    tools=line()
    keep=tk.StringVar(value='75%')
    def reduce_selected():
        if busy:return
        parts=chosen()
        if not parts or not is_bip or not all(map(lighten.eligible,parts)):return
        folder=app.output.get() or row.path.parent
        ratio=int(keep.get()[:-1])/100
        msg=(f'已选 {len(parts)} 个网格，共 {sum(p.faces for p in parts):,} 面。目标保留 {keep.get()}，实际比例受边界和误差限制。\n\n'
             '有损减面可能改变轮廓、高光、贴图和后续编辑效果。仅处理当前所选网格，不执行其他瘦身步骤。请保留原件并对照试渲。\n\n'
             f'将新建副本，不覆盖原件。\n输出到 {folder}\n\n继续轻量化吗？')
        if messagebox.askyesno('模型轻量化（实验）',msg,icon='warning',default='no',parent=w):
            launch(lambda:lighten.generate(report,parts,ratio,folder,check,progress,app.cache.name))
    reduce_btn=button(tools,'选中轻量化（实验）',reduce_selected,True)
    reduce_btn.state(['disabled'])
    ratio_box=ttk.Combobox(tools,textvariable=keep,values=['75%','50%','30%'],width=6,state='readonly')
    ratio_box.pack(side='right',padx=(8,4))
    app.label(tools,'目标保留',bg='white').pack(side='right')
    hint=tk.StringVar()
    app.label(tools,textvariable=hint,bg='white',fg='#566579',width=1).pack(side='left',fill='x',expand=True)
    footer=line()
    status=tk.StringVar(value='准备读取')
    app.label(footer,textvariable=status,bg='white',width=1).pack(side='left',expand=True,fill='x')
    page_label=tk.StringVar()
    report=None
    page=0
    items=[]
    def chosen():
        return [report.parts[int(k)] for k in tree.selection()] if report else []
    def selected(event=None):
        if busy:return
        parts=chosen()
        allowed=bool(is_bip and parts and all(map(lighten.eligible,parts)))
        reduce_btn.state(['!disabled' if allowed else 'disabled'])
        if not is_bip:
            hint.set('KSP 仅支持体检。请先另存为 BIP 再减面。')
        elif not parts:
            hint.set('Ctrl / Shift 多选同页零件，切换页面会清空选择。可筛选「减面候选」。')
        elif not allowed:
            hint.set('仅支持单路径三角网格，每项 1,000 至 10,000,000 面。请排除共享实例与曲面。')
        else:
            hint.set('有损减面，仅生成副本。写入前会核对网格属性，建议先试 75%。')
        path.set('  |  '.join(parts[0].paths) if parts else '')
        if not parts:
            status.set(f'匹配 {len(items):,} 项')
        if parts:
            status.set(f'已选 {len(parts)} 项  ·  {sum(p.faces for p in parts):,} 面  ·  约 {sum(p.disk for p in parts)/1048576:.2f} MiB')
    tree.bind('<<TreeviewSelect>>',selected)
    def display(n):
        nonlocal page
        page=max(0,min(n,(len(items)-1)//200))
        tree.delete(*tree.get_children())
        selected()
        for j,i in enumerate(items[page*200:page*200+200]):
            p=report.parts[i]
            tree.insert('','end',iid=str(i),values=(p.name,f'{p.faces:,}',f'{p.disk/1048576:.2f}',p.warning,
                        p.paths[0] if p.paths else p.kind),tags=('high' if p.faces>=1000000 else 'even' if j%2 else 'odd',))
        tree.yview_moveto(0)
        page_label.set(f'{page+1} / {max(1,(len(items)+199)//200)}')
        status.set(f'匹配 {len(items):,} 项  ·  {sum(report.parts[i].faces for i in items):,} 面  ·  约 {sum(report.parts[i].disk for i in items)/1048576:.2f} MiB')
    def refresh(*args):
        if not report or busy:return
        key=search.get().strip().casefold()
        items.clear()
        for i,p in enumerate(report.parts):
            if key and key not in (p.name+' '+' '.join(p.paths)).casefold():continue
            if not [True,p.faces>=1000000,p.copies>1,len(p.paths)>1,p.kind=='triangles',p.kind=='nurbs',lighten.eligible(p)][filters.index(pick.get())]:continue
            items.append(i)
        items.sort(key=lambda i:-(report.parts[i].faces if sort.get()=='面数优先' else report.parts[i].disk))
        display(0)
    for var in (search,sort,pick):var.trace_add('write',refresh)
    button(bar,'下一页',lambda:display(page+1) if report else None)
    app.label(bar,textvariable=page_label,bg='white').pack(side='right',padx=6)
    button(bar,'上一页',lambda:display(page-1) if report else None)
    app.label(w,'按存储的几何统计，实例不重复计面。占用按压缩块分摊，重复几何仅作提示。',size=9,fg='#566579').pack(pady=8)
    cancel=threading.Event()
    events=queue.Queue()
    busy=False
    def set_controls(locked):
        for control in [*bar.winfo_children(),*details.winfo_children(),tree,ratio_box,download]:
            if isinstance(control,ttk.Widget):
                control.state(['disabled' if locked else '!disabled'])
        if not is_bip:ratio_box.state(['disabled'])
        if locked:reduce_btn.state(['disabled'])
        elif report:selected()
        else:download.state(['disabled'])
    def close():
        if busy:
            cancel.set()
            status.set('正在结束，请稍候…')
        else:w.destroy()
    w.protocol('WM_DELETE_WINDOW',close)
    exit_btn=button(footer,'取消',close)
    def check():
        if cancel.is_set():raise bc.Cancelled()
    def progress(msg):events.put(('stage',msg))
    def launch(fn):
        nonlocal busy
        if busy:return
        busy=True
        set_controls(True)
        status.set('正在准备…')
        exit_btn.configure(text='取消')
        cancel.clear()
        def work():
            try:events.put(('result',fn()))
            except bc.Cancelled:events.put(('cancel',None))
            except Exception as e:events.put(('error',str(e) or type(e).__name__))
        threading.Thread(target=work,daemon=True).start()
        w.after(80,poll)
    def poll():
        nonlocal report,busy
        while not events.empty():
            action,value=events.get()
            if action=='stage':
                if not cancel.is_set():status.set(value)
                continue
            busy=False
            set_controls(False)
            exit_btn.configure(text='关闭')
            if action=='cancel':
                if report:
                    status.set('已取消，未生成副本')
                else:w.destroy()
                return
            if action=='error':
                status.set('处理未完成')
                if not report:summary.configure(text='未能读取模型')
                messagebox.showwarning('模型体检',value,parent=w)
                return
            if isinstance(value,geo.Report):
                report=value
                summary.configure(text=f'{report.total:,} 三角面    ·    {report.size/1048576:.2f} MiB 几何    ·    {sum(p.faces>=1000000 for p in report.parts)} 个百万面零件')
                download.state(['!disabled'])
                refresh()
            else:
                dest,before,after=value
                try:
                    size=f'{dest.stat().st_size/1e6:.1f} MB'
                except OSError:
                    size='请检查输出文件位置'
                msg=(f'选中网格 {before:,} → {after:,} 面，减少 {1-after/before:.1%}。'
                     f'\n工程 {report.stamp[2]/1e6:.1f} → {size}')
                status.set('已生成副本，当前列表仍显示来源工程')
                app.log(f'{row.path.name} · 轻量化实验 · {msg} · {dest}')
                if messagebox.askyesno('已生成轻量化副本',msg+f'\n\n{dest}\n\n请在 KeyShot 中复开并试渲。定位副本吗？',parent=w):
                    app.explore(dest)
            return
        w.after(80,poll)
    launch(lambda:geo.scan(row.path,check,progress,app.cache.name))
