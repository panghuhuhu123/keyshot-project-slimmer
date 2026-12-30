"""Queue-specific review. The normal relink selection stays independent."""
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox
import queue_audit as audit


def start(panel):
    if panel.busy or not panel.inv:
        return
    inv=panel.inv
    def ready(rows):
        if not rows:
            panel.status.set('未发现本地缺失路径。共享路径和无法访问的资源不参与清理。')
            return
        panel.status.set('队列排查完成。可见零件和无法确认的引用请在贴图体检中修复。')
        panel.queue_dialog=Review(panel,rows)
    panel.run('正在核对材质连接与零件可见性…',lambda:audit.review(inv,panel.check),ready)


class Review:
    def __init__(self,panel,rows):
        self.panel=panel
        self.rows=rows
        self.keys=sorted(rows,key=lambda k:((audit.DISABLED,audit.HIDDEN,audit.VISIBLE,audit.UNKNOWN,audit.RESOURCE).index(rows[k].status),k))
        self.chosen=set()
        self.hidden=tk.BooleanVar(value=False)
        self.w=w=tk.Toplevel(panel.w,bg='#f5f7fa')
        w.transient(panel.w)
        w.title('队列排查  ·  '+panel.source.name)
        w.geometry('960x650')
        w.minsize(900,600)
        w.protocol('WM_DELETE_WINDOW',self.close)
        w.grab_set()
        def line(side='top'):
            f=tk.Frame(w,bg='white',padx=14,pady=10)
            f.pack(side=side,fill='x',padx=14,pady=5)
            return f
        f=line()
        panel.label(f,'队列排查',size=16,bold=True).pack(side='left')
        self.info=panel.label(f,'',fg='#1458cf',bold=True)
        self.info.pack(side='left',padx=16)
        f=line()
        self.allow=ttk.Checkbutton(f,text='允许清空仅隐藏零件的缺图路径',variable=self.hidden,command=self.change)
        self.allow.pack(side='left')
        self.all=ttk.Button(f,text='选中可处理项',command=self.select_all)
        self.all.pack(side='left',padx=10)
        ttk.Button(f,text='取消全选',command=self.unselect).pack(side='left')
        panel.label(f,'双击行或按空格切换选择',fg='#566579',size=9).pack(side='right')
        f=line('bottom')
        self.make=ttk.Button(f,text='生成队列渲染副本（实验）',style='Primary.TButton',command=self.build)
        self.make.pack(side='right')
        ttk.Button(f,text='返回贴图体检',command=self.close).pack(side='right',padx=8)
        panel.label(f,'只清空所选路径，不删除图片或零件。',fg='#566579',size=9).pack(side='left')
        f=line('bottom')
        panel.label(f,'仅供当前显示状态渲染。切换模型集、恢复隐藏零件或重新启用连接时，请用原工程。',fg='#9b4900',bold=True).pack(anchor='w')
        panel.label(f,'仅检查本地缺失路径。共享路径、资源表、可见关联及未知引用受保护。此操作不包含已选的替换图。',fg='#566579',size=9).pack(anchor='w')
        self.detail=tk.StringVar()
        e=ttk.Entry(f,textvariable=self.detail,state='readonly')
        e.pack(fill='x',pady=(6,0))
        f=line('bottom')
        f.pack_configure(expand=True,fill='both')
        self.tree=tree=ttk.Treeview(f,columns=('pick','name','type','count','material'),show='headings',selectmode='browse')
        for col,title,width in zip(tree['columns'],('处理','贴图文件名','当前状态','节点','关联材质'),(78,246,142,65,300)):
            tree.heading(col,text=title,anchor='w')
            tree.column(col,width=width,stretch=col in ('name','material'),minwidth=45)
        tree.tag_configure('blocked',foreground='#677489',background='#f5f7fa')
        tree.tag_configure('on',foreground='#1458cf',background='#e9f2ff')
        scroll=ttk.Scrollbar(f,orient='vertical',command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y')
        tree.pack(fill='both',expand=True)
        tree.bind('<Double-1>',lambda e:self.toggle(tree.identify_row(e.y)))
        tree.bind('<space>',lambda e:self.toggle(tree.focus()))
        tree.bind('<<TreeviewSelect>>',self.details)
        for idx in range(len(self.keys)):
            tree.insert('','end',iid=str(idx))
        self.change()
        tree.selection_set('0')
        tree.focus('0')

    def details(self,*_):
        ids=self.tree.selection()
        if ids:
            k=self.keys[int(ids[0])]
            self.detail.set(k+'   |   '+'、'.join(self.rows[k].materials))

    def change(self):
        self.allowed={k for k in self.keys if self.rows[k].status==audit.DISABLED or
                      (self.hidden.get() and self.rows[k].status==audit.HIDDEN)}
        self.chosen.intersection_update(self.allowed)
        self.draw()

    def toggle(self,idx):
        if not idx:return
        k=self.keys[int(idx)]
        if k in self.allowed:
            self.chosen.symmetric_difference_update({k})
            self.draw()

    def select_all(self):
        self.chosen=self.allowed.copy()
        self.draw()

    def unselect(self):
        self.chosen.clear()
        self.draw()

    def draw(self):
        n=sum(v.status==audit.HIDDEN for v in self.rows.values())
        d=sum(v.status==audit.DISABLED for v in self.rows.values())
        self.info.configure(text=f'本地缺失 {len(self.keys)}   ·   连接停用 {d}   ·   仅隐藏 {n}   ·   已选 {len(self.chosen)}')
        for idx,k in enumerate(self.keys):
            v=self.rows[k]
            mark,tag=('已选','on') if k in self.chosen else ('可选','') if k in self.allowed else ('保护','blocked')
            self.tree.item(str(idx),values=(mark,Path(k).name,v.status,v.count or '—','、'.join(v.materials) or '保留原路径'),tags=(tag,))
        self.make.state(['!disabled' if self.chosen else 'disabled'])
        self.all.state(['!disabled' if self.allowed else 'disabled'])

    def close(self):
        self.w.destroy()
        self.panel.w.grab_set()
        self.panel.queue_dialog=None

    def build(self):
        panel=self.panel
        choices=self.chosen.copy()
        if not choices:return
        hidden=sum(self.rows[k].status==audit.HIDDEN for k in choices)
        if not messagebox.askokcancel('确认生成队列渲染副本',
            f'清空 {len(choices)} 条缺图路径，其中 {hidden} 条关联隐藏零件。保留 {len(self.keys)-len(choices)} 条本地缺失路径。\n\n'
            '仅用于当前显示状态。重新显示零件或启用连接可能缺图。请保留原件并试渲。\n\n'
            f'输出位置  {panel.destination}',parent=self.w,default='cancel'):
            return
        self.close()
        def done(result):
            panel.status.set('已生成队列副本  ·  '+result.name)
            panel.app.log('队列渲染副本  ·  '+str(result))
            if messagebox.askyesno('队列渲染副本已生成',f'{result}\n\n请打开新副本添加任务。原工程和已有队列保持不变。\n打开所在文件夹？',parent=panel.w):
                panel.app.explore(result)
        panel.run('正在生成队列渲染副本…',lambda:audit.generate(panel.inv,choices,panel.destination,bool(hidden),panel.check,panel.progress),done)
