#!/usr/bin/env python3
"""Silent Hill 3 Restored: graphical installer (Tkinter, part of Python on Windows and macOS).

    python3 SH3-Restored-Installer.py

Same installer as sh3_mod_install.py, with a window: pick the game folder, tick the features, point at your discs,
press Install. Linux needs Tk for Python (Arch: tk, Debian/Ubuntu: python3-tk, Fedora: python3-tkinter).
"""
import argparse
import os
import queue
import sys
import threading

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError as e:                                   # pragma: no cover - depends on the system
    sys.exit(f'Tk for Python is not available ({e}).\nInstall it (Arch: tk, Debian/Ubuntu: python3-tk, '
             'Fedora: python3-tkinter) or use the text installer: python3 sh3_mod_install.py')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import sh3_mod_install as core  # noqa: E402

TITLE = 'Silent Hill 3 Restored'


class Writer:
    """File-like object that sends printed text to the GUI log."""
    def __init__(self, q):
        self.q = q

    def write(self, s):
        if s:
            self.q.put(('log', s))

    def flush(self):
        pass


class App:
    def __init__(self, root):
        self.root = root
        root.title(TITLE + ' — installer')
        root.minsize(640, 560)
        self.q = queue.Queue()
        self.busy = False
        self.game = tk.StringVar()
        self.ps2 = tk.StringVar()
        self.ps3 = tk.StringVar()
        self.audio = tk.BooleanVar(value=True)
        self.twod = tk.BooleanVar(value=True)
        self.movies = tk.BooleanVar(value=False)       # not recommended: some HD movies are stretched
        self.movie_audio = tk.StringVar(value='pc')
        self.state = tk.StringVar(value='Choose your Silent Hill 3 folder.')
        self.hint = tk.StringVar()
        self.want = {'audio': True, '2d': True, 'movies': False}     # the user's own ticks

        f = ttk.Frame(root, padding=12)
        f.pack(fill='both', expand=True)
        f.columnconfigure(1, weight=1)
        row = 0
        ttk.Label(f, text=TITLE, font=('TkDefaultFont', 14, 'bold')).grid(row=row, column=0, columnspan=3, sticky='w')
        row += 1
        ttk.Label(f, text='Everything is built from your own discs; nothing from Konami ships with this tool.'
                  ).grid(row=row, column=0, columnspan=3, sticky='w', pady=(0, 8))
        row += 1
        row = self.path_row(f, row, 'Game folder (sh3.exe)', self.game, folder=True)
        self.state_label = ttk.Label(f, textvariable=self.state, foreground='#555', wraplength=520)
        self.state_label.grid(row=row, column=0, columnspan=2, sticky='w')
        self.suggestion = None
        self.b_use = ttk.Button(f, text='Use this folder', command=self.use_suggestion)
        self.b_use.grid(row=row, column=2, sticky='e', padx=(6, 0))
        self.b_use.grid_remove()
        row += 1

        box = ttk.LabelFrame(f, text='Features', padding=8)
        box.grid(row=row, column=0, columnspan=3, sticky='ew', pady=8)
        row += 1
        self.cb_audio = ttk.Checkbutton(box, text='PS2 audio — sound effects, reverb and volume as on the PS2 '
                                        '(needs the PS2 disc)', variable=self.audio, command=lambda: self.tick('audio', self.audio))
        self.cb_2d = ttk.Checkbutton(box, text='HD 2D — 16:9 pictures, warning screen, Konami logo '
                                     "(needs the PS3 disc and Steam006's fix)", variable=self.twod, command=lambda: self.tick('2d', self.twod))
        self.cb_mov = ttk.Checkbutton(box, text='HD movies — 1280x720 with the original soundtrack '
                                      "(needs the PS3 disc and Steam006's fix)\n    Not recommended: several "
                                      'HD Collection movies are just the 4:3 originals stretched to 16:9',
                                      variable=self.movies,
                                      command=lambda: self.tick('movies', self.movies))
        for i, w in enumerate((self.cb_audio, self.cb_2d, self.cb_mov)):
            w.grid(row=i, column=0, columnspan=2, sticky='w')
        ttk.Label(box, text='Movie soundtrack:').grid(row=3, column=0, sticky='w', padx=(24, 4))
        sub = ttk.Frame(box)
        sub.grid(row=3, column=1, sticky='w')
        self.rb_pc = ttk.Radiobutton(sub, text='from the PC files', value='pc', variable=self.movie_audio,
                                     command=self.refresh)
        self.rb_ps2 = ttk.Radiobutton(sub, text='uncompressed from the PS2 disc', value='ps2',
                                      variable=self.movie_audio, command=self.refresh)
        ttk.Label(box, textvariable=self.hint, foreground='#a00', wraplength=560).grid(row=4, column=0, columnspan=2,
                                                                                   sticky='w', pady=(4, 0))
        self.rb_pc.pack(side='left')
        self.rb_ps2.pack(side='left', padx=8)

        row = self.path_row(f, row, 'PS2 disc: Silent Hill 3 ISO (SLUS-20622)', self.ps2, types=[('ISO', '*.iso')])
        self.ps2_widgets = self.last
        row = self.path_row(f, row, 'PS3 disc: HD Collection (BLUS-30810), ISO or folder', self.ps3,
                            types=[('ISO', '*.iso')], folder_too=True)
        self.ps3_widgets = self.last

        bk = ttk.LabelFrame(f, text='Backup', padding=8)
        bk.grid(row=row, column=0, columnspan=3, sticky='ew', pady=(8, 0))
        bk.columnconfigure(0, weight=1)
        row += 1
        self.keep = tk.BooleanVar(value=True)
        self.bdir = tk.StringVar()
        self.bdir_auto = True                            # follow the game folder until the user picks a folder
        self.cb_keep = ttk.Checkbutton(bk, text='Keep a backup of the original files, so Uninstall can restore the '
                                       'game (recommended)', variable=self.keep, command=self.refresh)
        self.cb_keep.grid(row=0, column=0, columnspan=2, sticky='w')
        self.e_bdir = ttk.Entry(bk, textvariable=self.bdir)
        self.e_bdir.grid(row=1, column=0, sticky='ew', pady=(4, 0))
        self.b_bdir = ttk.Button(bk, text='Folder…', command=self.pick_backup)
        self.b_bdir.grid(row=1, column=1, sticky='e', padx=(6, 0), pady=(4, 0))
        self.bhint = tk.StringVar()
        ttk.Label(bk, textvariable=self.bhint, foreground='#a00', wraplength=600).grid(row=2, column=0, columnspan=2,
                                                                                    sticky='w')
        self.e_bdir.bind('<Key>', lambda e: setattr(self, 'bdir_auto', False))

        btns = ttk.Frame(f)
        btns.grid(row=row, column=0, columnspan=3, sticky='ew', pady=8)
        row += 1
        self.b_install = ttk.Button(btns, text='Install', command=self.install)
        self.b_uninstall = ttk.Button(btns, text='Uninstall', command=self.uninstall)
        self.b_install.pack(side='left')
        self.b_uninstall.pack(side='left', padx=8)
        self.bar = ttk.Progressbar(btns, mode='determinate', value=0)
        self.bar.pack(side='left', fill='x', expand=True, padx=8)

        self.log = tk.Text(f, height=12, wrap='word', state='disabled')
        self.log.grid(row=row, column=0, columnspan=3, sticky='nsew')
        f.rowconfigure(row, weight=1)
        sb = ttk.Scrollbar(f, command=self.log.yview)
        sb.grid(row=row, column=3, sticky='ns')
        self.log['yscrollcommand'] = sb.set

        self.game.trace_add('write', lambda *_: self.refresh())
        self.refresh()
        root.after(100, self.poll)
        root.protocol('WM_DELETE_WINDOW', self.close)

    def path_row(self, f, row, label, var, folder=False, types=None, folder_too=False):
        lab = ttk.Label(f, text=label)
        lab.grid(row=row, column=0, columnspan=3, sticky='w', pady=(6, 0))
        ent = ttk.Entry(f, textvariable=var)
        ent.grid(row=row + 1, column=0, columnspan=2, sticky='ew')
        bf = ttk.Frame(f)
        bf.grid(row=row + 1, column=2, sticky='e', padx=(6, 0))
        widgets = [lab, ent]
        if folder or folder_too:
            b = ttk.Button(bf, text='Folder…', command=lambda: self.pick(var, True))
            b.pack(side='left')
            widgets.append(b)
        if not folder:
            b = ttk.Button(bf, text='File…', command=lambda: self.pick(var, False, types))
            b.pack(side='left', padx=(4, 0))
            widgets.append(b)
        self.last = widgets
        return row + 2

    def pick(self, var, folder, types=None):
        start = os.path.dirname(var.get()) if var.get() else os.path.expanduser('~')
        p = filedialog.askdirectory(initialdir=start) if folder else \
            filedialog.askopenfilename(initialdir=start, filetypes=(types or []) + [('All files', '*')])
        if p:
            var.set(p)

    # ---------- state ----------
    def installed(self):
        g = self.game.get().strip()
        return bool(g) and core.Backup(g).m

    def pick_backup(self):
        start = os.path.dirname(self.bdir.get()) if self.bdir.get() else os.path.expanduser('~')
        p = filedialog.askdirectory(initialdir=start, title='Folder to keep the backup in')
        if p:
            name = os.path.basename(core.default_backup_dir(self.game.get().strip() or 'game'))
            self.bdir.set(os.path.join(p, name))
            self.bdir_auto = False

    def use_suggestion(self):
        if self.suggestion:
            self.game.set(self.suggestion)

    def tick(self, key, var):
        self.want[key] = var.get()
        self.refresh()

    def refresh(self):
        g = self.game.get().strip()
        valid = bool(g) and os.path.isfile(os.path.join(g, 'sh3.exe'))
        steam006 = valid and core.has_steam006(g)
        bk = core.Backup(g) if valid else None
        m = bk.m if bk else None
        problem = bk.problem if bk else None
        inst = bool(m) or bool(problem)
        if not g:
            msg = 'Choose your Silent Hill 3 folder.'
        elif not valid:
            msg = core.folder_problem(g)
            self.suggestion = core.suggest_game(g)
            if self.suggestion:
                msg += f'\nFound the game in: {self.suggestion}'
        elif problem:
            msg = 'Cannot continue: see the red note.'
        elif inst:
            msg = 'Installed: ' + ', '.join(m['features']) + '. Uninstall to change features.'
        else:
            msg = "Steam006's fix found." if steam006 else "Steam006's fix not found in this folder."
        self.state.set(msg)
        bad = bool(g) and not valid
        self.state_label.configure(foreground='#a00' if bad else '#555')
        if bad and self.suggestion:
            self.b_use.grid()
        else:
            self.suggestion = None
            self.b_use.grid_remove()
        if problem:
            hint = problem
        elif inst:                                 # show what is installed
            self.audio.set('audio' in m['features'])
            self.twod.set('2d' in m['features'])
            self.movies.set('movies' in m['features'])
            hint = ('The mod was installed here without a backup, so it cannot be uninstalled; reinstall '
                    'Silent Hill 3 to remove it.' if m.get('nobackup') else
                    'The mod is installed in this folder: press Uninstall first to change features.')
        elif valid and not steam006:
            self.twod.set(False)
            self.movies.set(False)
            hint = ("HD 2D and HD movies need Steam006's fix (Silent_Hill_3_PC_Fix) in the game folder. "
                    'Install it, then choose the folder again.')
        else:
            hint = ''
            self.audio.set(self.want['audio'])
            self.twod.set(self.want['2d'])
            self.movies.set(self.want['movies'])
        self.hint.set(hint)
        hd_ok = (steam006 or not valid) and not inst          # before a folder is chosen, everything can be ticked
        for cb in (self.cb_2d, self.cb_mov):
            cb.state(['!disabled'] if hd_ok else ['disabled'])
        self.cb_audio.state(['disabled'] if inst else ['!disabled'])
        for rb in (self.rb_pc, self.rb_ps2):
            rb.state(['!disabled'] if self.movies.get() and hd_ok else ['disabled'])
        need_ps2 = self.audio.get() or (self.movies.get() and self.movie_audio.get() == 'ps2')
        need_ps3 = self.twod.get() or self.movies.get()
        for widgets, need in ((self.ps2_widgets, need_ps2), (self.ps3_widgets, need_ps3)):
            for w in widgets:
                w.state(['!disabled'] if need and not inst else ['disabled'])
        if self.bdir_auto:
            self.bdir.set(core.default_backup_dir(g) if valid else '')
        editable = not inst and not self.busy
        self.cb_keep.state(['!disabled'] if editable else ['disabled'])
        for w in (self.e_bdir, self.b_bdir):
            w.state(['!disabled'] if editable and self.keep.get() else ['disabled'])
        self.bhint.set('' if self.keep.get() or inst else
                       'Without a backup, Uninstall cannot restore the game: to remove the mod you would have to '
                       'reinstall Silent Hill 3.')
        busy = ['disabled'] if self.busy else ['!disabled']
        self.b_install.state(['disabled'] if self.busy or inst or (g and not valid) else ['!disabled'])
        self.b_uninstall.state(busy if inst and not problem and not (m or {}).get('nobackup') else ['disabled'])

    # ---------- work ----------
    def run(self, fn, args, done, title):
        self.log.configure(state='normal')               # the pane shows only the current action
        self.log.delete('1.0', 'end')
        self.log.insert('end', title + '\n\n')
        self.log.configure(state='disabled')
        self.busy = True
        self.refresh()
        self.bar.configure(mode='indeterminate')
        self.bar.start(12)

        def work():
            out, err = sys.stdout, sys.stderr
            sys.stdout = sys.stderr = Writer(self.q)
            try:
                fn(args)
                self.q.put(('done', done))
            except core.Abort as e:
                self.q.put(('error', str(e)))
            except SystemExit as e:                      # a disc reader reports a wrong disc this way
                self.q.put(('error', str(e.code)))
            except BaseException as e:                   # keep the window alive; the installer has undone itself
                self.q.put(('error', f'{type(e).__name__}: {e}'))
            finally:
                sys.stdout, sys.stderr = out, err
        threading.Thread(target=work, daemon=True).start()

    def close(self):
        if self.busy:                                   # closing now would stop the install halfway
            messagebox.showwarning(TITLE, 'Please wait until the installer has finished.')
            return
        self.root.destroy()

    def poll(self):
        try:
            while True:
                kind, text = self.q.get_nowait()
                if kind == 'log':
                    self.log.configure(state='normal')
                    self.log.insert('end', text)
                    self.log.see('end')
                    self.log.configure(state='disabled')
                else:
                    self.log.configure(state='normal')
                    self.log.insert('end', ('\nDone: ' if kind == 'done' else '\nFailed: ') + text + '\n')
                    self.log.see('end')
                    self.log.configure(state='disabled')
                    self.busy = False
                    self.bar.stop()
                    self.bar.configure(mode='determinate', value=0)
                    self.refresh()
                    (messagebox.showinfo if kind == 'done' else messagebox.showerror)(TITLE, text)
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def install(self):
        a = argparse.Namespace(cmd='install', game=self.game.get().strip(), audio=self.audio.get(),
                               twod=self.twod.get(), movies=self.movies.get(), movie_audio=self.movie_audio.get(),
                               ps2_iso=self.ps2.get().strip() or None, ps3=self.ps3.get().strip() or None,
                               no_backup=not self.keep.get(), backup_dir=self.bdir.get().strip() or None)
        if not (a.audio or a.twod or a.movies):
            messagebox.showwarning(TITLE, 'Tick at least one feature.')
            return
        self.run(core.install, a, 'Installed. Start the game as usual.', 'Installing ...')

    def uninstall(self):
        if messagebox.askyesno(TITLE, 'Remove the mod and put back the original files?'):
            self.run(core.uninstall, argparse.Namespace(game=self.game.get().strip()), title='Uninstalling ...', done=
                     'Uninstalled. The game is as it was before.')


def main():
    if len(sys.argv) > 1:                # e.g. SH3-Restored-Installer install --game ... (same as sh3_mod_install.py)
        sys.exit(core.main(sys.argv[1:]))
    root = tk.Tk()
    style = ttk.Style(root)
    if style.theme_use() == 'default' and 'clam' in style.theme_names():   # Linux: nicer than Tk's default
        style.theme_use('clam')
    App(root)
    root.mainloop()


if __name__ == '__main__':
    main()
