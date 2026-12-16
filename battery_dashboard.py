"""On-demand device list and settings for BatteryTray."""

import ctypes as ct
from contextlib import contextmanager
import tkinter as tk
from tkinter import font as tkfont, ttk

from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFilter, ImageTk

from battery_alerts import valid_thresholds, charge_color


def rounded(canvas, box, radius, **style):
    x, y, right, bottom = box
    canvas.create_polygon(
        x + radius, y, right - radius, y, right, y, right, y + radius,
        right, bottom - radius, right, bottom, right - radius, bottom,
        x + radius, bottom, x, bottom, x, bottom - radius, x, y + radius, x, y,
        smooth=True, splinesteps=16, **style,
    )


def mix(base, tint, amount):
    a, b = ImageColor.getrgb(base), ImageColor.getrgb(tint)
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * amount) for x, y in zip(a, b))


@contextmanager
def dashboard_dpi():
    set_context = ct.WinDLL("user32").SetThreadDpiAwarenessContext
    set_context.argtypes = [ct.c_void_p]
    set_context.restype = ct.c_void_p
    previous = set_context(ct.c_void_p(-2))  # DPI_AWARENESS_CONTEXT_SYSTEM_AWARE
    try:
        yield
    finally:
        if previous:
            set_context(previous)


class Card(tk.Canvas):
    def __init__(self, parent, padding, pixels):
        super().__init__(parent, highlightthickness=0, borderwidth=0, width=1, height=1)
        self.margin = pixels(8)
        self.radius = pixels(25)
        self.inner = ttk.Frame(self, style="Card.TFrame", padding=tuple(map(pixels, padding)))
        self.slot = self.create_window(self.margin, self.margin, anchor="nw", window=self.inner)
        self.colors = None
        self.bind("<Configure>", self.paint)

    def skin(self, background, surface, line):
        self.colors = surface, line
        self.configure(background=background)
        self.paint()

    def paint(self, _=None):
        self.delete("surface")
        w, h = self.winfo_width(), self.winfo_height()
        inset = self.margin * 2
        if self.colors and w > inset and h > inset:
            surface, line = self.colors
            rounded(self, (1, 1, w - 2, h - 2), self.radius, fill=surface, outline=line, tags="surface")
            self.tag_lower("surface")
            self.itemconfigure(self.slot, width=w - inset, height=h - inset)


def logo():
    img = Image.new("RGBA",(256,256))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((4,4,251,251),60, fill="#08796e")
    d.rounded_rectangle((45,77,197,179),24,outline="white",width=15)
    d.rounded_rectangle((206,107,219,149),6,fill="white")
    d.polygon([(131,90),(93,135),(120,135),(110,167),(151,120),(125,120)],fill="#a4ffe4")
    return img


class Dashboard:
    def __init__(self, app, types, connection_label, status, transport_mark, transport_accent, glyph):
        self.app = app
        self.types = types
        self.connection_label = connection_label
        self.status = status
        self.transport_mark = transport_mark
        self.transport_accent = transport_accent
        self.glyph = glyph
        self.devices = None
        self.ink = None
        self.primary = ""
        self.active_id = None
        self.images = {}
        self.button_images = {}
        self.hero_device = None
        self.closing = False
        self.root = tk.Tk()
        self.root.withdraw()
        self.logo = ImageTk.PhotoImage(logo().resize((64,64), Image.Resampling.LANCZOS),master=self.root)
        self.root.iconphoto(True,self.logo)
        self.digits = tk.BooleanVar(self.root, value=getattr(app,"digits",False))
        self.scale = self.root.winfo_fpixels("1i") / 96
        px = self.px
        self.root.title("BatteryTray")
        self.root.geometry(f"{px(862)}x{px(598)}")
        self.root.minsize(px(742), px(572))
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.bind("<Escape>", self.close)
        self.style = ttk.Style(self.root)
        self.style.theme_use("clam")
        self.heading_font = tkfont.Font(self.root, family="Segoe UI Semibold", size=-px(22))
        self.chip_font = tkfont.Font(self.root, family="Segoe UI Semibold", size=-px(12))
        self.name, self.device_type, self.connection = (tk.StringVar(self.root) for _ in range(3))
        self.level, self.components, self.message = (tk.StringVar(self.root) for _ in range(3))
        self.low, self.critical = (tk.StringVar(self.root) for _ in range(2))
        self.startup = tk.BooleanVar(self.root)
        self.make_layout()

    def px(self, value):
        return round(value * self.scale)

    def make_layout(self):
        root = self.root
        px = self.px
        root.columnconfigure(0, weight=1)
        root.rowconfigure(1, weight=1)
        header = ttk.Frame(root, padding=tuple(map(px, (26, 19, 26, 17))))
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)
        ttk.Label(header, text="Заряд пристроїв", style="Title.TLabel").grid(row=0, column=0, sticky="w")
        self.refresh_button = ttk.Button(header, text="Оновити", style="Header.TButton", command=self.refresh)
        self.refresh_button.grid(row=0, column=1, sticky="e")

        body = ttk.Frame(root, padding=(px(24), 0, px(24), 0))
        body.grid(row=1, column=0, sticky="nsew")
        body.columnconfigure(0, weight=3, minsize=px(255))
        body.columnconfigure(1, weight=5, minsize=px(382))
        body.rowconfigure(0, weight=1)
        self.sidebar = Card(body, (9, 6), px)
        self.sidebar.grid(row=0, column=0, sticky="nsew", padx=(0, px(13)))
        sidebar = self.sidebar.inner
        sidebar.columnconfigure(0, weight=1)
        sidebar.rowconfigure(1, weight=1)
        ttk.Label(sidebar, text="Пристрої", style="CardTitle.TLabel").grid(row=0, column=0, sticky="w", pady=(0, px(8)))
        self.list = ttk.Treeview(sidebar, show="tree", columns=("level",), selectmode="browse", height=5)
        self.list.column("#0", width=px(178), minwidth=px(105), stretch=True)
        self.list.column("level", width=px(53), minwidth=px(53), stretch=False, anchor="e")
        self.list.grid(row=1, column=0, sticky="nsew")
        self.list.bind("<<TreeviewSelect>>", self.select)
        self.list.bind("<Configure>",self.fit_names)
        self.scrollbar = ttk.Scrollbar(sidebar, orient="vertical", command=self.list.yview)
        self.scrollbar.grid(row=1, column=1, sticky="ns", padx=(px(5), 0))
        self.list.configure(yscrollcommand=self.scroll)

        right = ttk.Frame(body)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        right.rowconfigure(1, weight=1)
        self.hero = tk.Canvas(right, height=px(227), width=1, borderwidth=0, highlightthickness=0)
        self.hero.grid(row=0, column=0, sticky="ew", pady=(0, px(10)))
        self.hero.bind("<Configure>", self.draw_hero)
        self.choose_icon = ttk.Button(self.hero, text="Змінити значок", cursor="hand2", command=self.pick_icon)
        self.hero.tag_bind("device_icon", "<Button-1>", self.pick_icon)
        self.hero.tag_bind("device_icon", "<Enter>", lambda _: self.hero.configure(cursor="hand2"))
        self.hero.tag_bind("device_icon", "<Leave>", lambda _: self.hero.configure(cursor=""))
        self.controls = Card(right, (11, 9), px)
        self.controls.grid(row=1, column=0, sticky="nsew")
        detail = self.controls.inner
        detail.columnconfigure(0, weight=1, uniform="settings")
        detail.columnconfigure(1, weight=1, uniform="settings")
        ttk.Label(detail, text="Сповіщення про заряд", style="CardTitle.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, px(6)),
        )
        self.entries = []
        for column, (label, variable) in enumerate(zip(("Низький заряд, %", "Критичний заряд, %"), (self.low, self.critical))):
            ttk.Label(detail, text=label, style="Muted.TLabel").grid(
                row=1, column=column, sticky="w", pady=(px(4), px(3)),
            )
            entry = ttk.Entry(detail, width=12, font=("Segoe UI Semibold", 11), textvariable=variable)
            entry.grid(row=2, column=column, sticky="w")
            entry.bind("<Return>", lambda _: self.save())
            self.entries.append(entry)
        ttk.Label(detail, text="Порожнє поле вимикає цей поріг.", style="Muted.TLabel").grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(px(5), px(11)),
        )
        self.pin_button = ttk.Button(detail, width=17, command=self.toggle_primary)
        self.pin_button.grid(row=4, column=0, sticky="w", padx=(0, px(6)))
        self.save_button = ttk.Button(detail, text="Зберегти", style="Accent.TButton", command=self.save)
        self.save_button.grid(row=4, column=1, sticky="e")

        footer = ttk.Frame(root, padding=tuple(map(px, (24, 9, 24, 12))))
        footer.grid(row=2, column=0, sticky="ew")
        footer.columnconfigure(1, weight=1)
        footer.columnconfigure(1, weight=0)
        footer.columnconfigure(2, weight=1)
        for i,(title,var,command) in enumerate((("Автозапуск",self.startup,self.toggle_startup),
                                                 ("Цифри в треї",self.digits,self.toggle_digits))):
            ttk.Checkbutton(footer,text=title,variable=var,command=command,cursor="hand2").grid(
                row=0,column=i,sticky="w",padx=(0,px(20)))
        ttk.Label(footer, textvariable=self.message, style="Feedback.TLabel", wraplength=px(365)).grid(
            row=0, column=2, sticky="e", padx=(px(8), 0),
        )

    def theme(self, ink):
        dark = ink != "#161616"
        background, panel, edge, fg, muted, accent, selection = (
            ("#131719","#1e2426","#30393b","#f4f8f8","#aebbbc","#79e2cb","#243f3c") if dark
            else ("#f1f5f5","#ffffff","#dce4e4","#172426","#536569","#006f61","#dcf4ee")
        )
        self.palette = {"dark": dark, "background": background, "panel": panel, "edge": edge, "text": fg,
                        "muted": muted, "accent": accent, "selection": selection}
        self.root.configure(background=background)
        self.sidebar.skin(background, panel, edge)
        self.controls.skin(background, panel, edge)
        self.hero.configure(background=background)
        style = self.style
        style.configure(".", background=background, foreground=fg, font=("Segoe UI", 10))
        style.configure("TFrame", background=background)
        style.configure("TLabel", background=background, foreground=fg)
        style.configure("Title.TLabel", font=("Segoe UI Semibold", 18))
        style.configure("Card.TFrame", background=panel)
        for name in ("CardTitle", "Muted"):
            style.configure(f"{name}.TLabel", background=panel, foreground=muted if name == "Muted" else fg)
        style.configure("CardTitle.TLabel", font=("Segoe UI Semibold", 11))
        style.configure("Feedback.TLabel", foreground=accent)
        self.button_skin("Header.TButton", background, panel, selection, edge, fg, muted, accent)
        self.button_skin("TButton", panel, panel, selection, edge, fg, muted, accent)
        self.button_skin("Accent.TButton", panel, accent, mix(accent, fg, .12), accent,
                         "#102337" if dark else "#ffffff", muted, fg)
        style.configure("TEntry", fieldbackground=panel, foreground=fg, insertcolor=fg,
                        bordercolor=edge, padding=self.px(6), lightcolor=panel, darkcolor=panel)
        style.configure("Treeview", fieldbackground=panel, background=panel, foreground=fg, borderwidth=0,
                        lightcolor=panel, darkcolor=panel, bordercolor=panel, font=("Segoe UI",10), rowheight=self.px(51))
        style.map("Treeview", background=[("selected", selection)], foreground=[("selected", fg)])
        style.configure("Vertical.TScrollbar", background=edge, troughcolor=panel, arrowcolor=fg,
                        bordercolor=panel, lightcolor=edge, darkcolor=edge, arrowsize=self.px(11))
        style.configure("TCheckbutton", background=background, foreground=fg)
        style.map("TCheckbutton", background=[("active", background)])
        style.map("TEntry",bordercolor=[("focus",accent)],fieldbackground=[("disabled",background)])
        style.layout("Treeview.Item",[("Treeitem.image",{"side":"left"}),("Treeitem.text",{"side":"left","sticky":"w"})])
        first = not hasattr(self,"switch")
        if first:
            self.switch = []
        for i in range(2):
            img=Image.new("RGBA",(120,60))
            d=ImageDraw.Draw(img)
            d.rounded_rectangle((0,0,107,59),30,fill=accent if i else muted)
            x=57 if i else 9
            d.ellipse((x,9,x+41,50),fill=background if dark else "#ffffff")
            img=img.resize((self.px(40),self.px(20)),Image.Resampling.LANCZOS)
            if first:
                self.switch.append(ImageTk.PhotoImage(img,master=self.root))
            else:
                self.switch[i].paste(img)
        if first:
            style.element_create("Switch.indicator","image",self.switch[0],("selected",self.switch[1]))
            style.layout("TCheckbutton",[("Switch.indicator",{"side":"left"}),("Checkbutton.focus",{"side":"left","children":[("Checkbutton.label",{})]})])
        self.root.update_idletasks()
        user = ct.WinDLL("user32")
        user.GetParent.argtypes = [ct.c_void_p]
        user.GetParent.restype = ct.c_void_p
        dwm = ct.WinDLL("dwmapi").DwmSetWindowAttribute
        dwm.argtypes = [ct.c_void_p, ct.c_uint, ct.c_void_p, ct.c_uint]
        hwnd = user.GetParent(self.root.winfo_id())
        for attribute, value in ((20, int(dark)), (33, 2), (38, 2)):
            parameter = ct.c_int(value)
            dwm(hwnd, attribute, ct.byref(parameter), ct.sizeof(parameter))

    def button_skin(self, name, back, surface, hover, edge, foreground, muted, focus):
        first = name not in self.button_images
        skin = self.button_images.setdefault(name, [])
        side, radius = self.px(20), self.px(9)
        oversampled = side * 3
        for index, (fill, line) in enumerate(((surface, edge), (hover, edge), (hover, focus), (surface, focus))):
            asset = Image.new("RGB", (oversampled, oversampled), back)
            ImageDraw.Draw(asset).rounded_rectangle(
                (0, 0, oversampled - 1, oversampled - 1), radius=radius * 3,
                fill=fill, outline=line, width=3,
            )
            asset = asset.resize((side, side), Image.Resampling.LANCZOS)
            if first:
                skin.append(ImageTk.PhotoImage(asset, master=self.root))
            else:
                skin[index].paste(asset)
        if first:
            surface_name = name + ".surface"
            self.style.element_create(surface_name, "image", skin[0], ("active", "focus", skin[2]),
                                      ("active", skin[1]), ("focus", skin[3]), border=self.px(7), sticky="nsew")
            self.style.layout(name, [(surface_name, {"sticky": "nsew", "children": [
                ("Button.padding", {"sticky": "nsew", "children": [("Button.label", {"sticky": "nsew"})]}),
            ]})])
        self.style.configure(name, background=back, foreground=foreground, padding=(self.px(12), self.px(4)))
        self.style.map(name, foreground=[("disabled", muted)])

    def toggle_digits(self):
        try:
            self.app.set_digits(self.digits.get())
        except OSError:
            self.digits.set(self.app.digits)
            self.message.set("Не вдалося змінити вигляд значків.")

    def pick_icon(self, _=None):
        device = self.hero_device
        if not device:
            return
        root = self.root
        win = tk.Toplevel(root)
        win.withdraw()
        win.title("Значок · " + device.name)
        win.transient(root)
        win.resizable(False, False)
        win.bind("<Escape>", lambda e: win.destroy())
        win.configure(background=self.palette["background"])
        win.images = []
        caption = tk.StringVar(win, value="Вибери тип пристрою")
        ttk.Label(win,textvariable=caption).grid(row=0,column=0,columnspan=8,pady=self.px(9))
        def choose(kind):
            try:
                self.app.set_device_kind(device.identity,kind)
            except OSError:
                caption.set("Не вдалося зберегти значок")
                return
            win.destroy()
            self.message.set("Значок змінено" if kind else "Автовизначення ввімкнено")
        current = self.app.overrides.get(device.identity)
        side = min(self.px(55), (win.winfo_screenheight()-self.px(148))//6,
                   (win.winfo_screenwidth()-self.px(30))//8)
        size = max(12,round(side*.49))
        selected = None
        for i,(kind,title) in enumerate(self.types.items()):
            active = kind == current
            color = ("#102337" if self.palette["dark"] else "#ffffff") if active else self.palette["text"]
            icon = ImageTk.PhotoImage(self.glyph(kind,color,width=size,height=size),master=root)
            win.images.append(icon)
            button = ttk.Button(win,image=icon,style="Accent.TButton" if active else "Header.TButton",
                                cursor="hand2",command=lambda k=kind: choose(k),padding=0)
            button.grid(row=1+i//8,column=i%8,padx=2,pady=2,sticky="nsew")
            win.columnconfigure(i%8,minsize=side)
            win.rowconfigure(1+i//8,minsize=side)
            for event in ("<Enter>","<FocusIn>"):
                button.bind(event,lambda e,t=title: caption.set(t))
            if active:
                selected = button
        auto = ttk.Button(win,text="Визначати автоматично",command=lambda:choose(None),
                          style="Header.TButton" if current else "Accent.TButton")
        auto.grid(row=2+(len(self.types)-1)//8,column=0,columnspan=8,pady=self.px(10))
        win.update_idletasks()
        w,h = win.winfo_reqwidth(),win.winfo_reqheight()
        x = root.winfo_rootx()+(root.winfo_width()-w)//2
        y = root.winfo_rooty()+(root.winfo_height()-h)//2
        win.geometry(f"+{max(0,x)}+{max(0,y)}")
        win.deiconify()
        win.grab_set()
        (selected or auto).focus_set()

    def draw_hero(self, _=None):
        c, px, p = self.hero, self.px, self.palette
        w,h = c.winfo_width(),c.winfo_height()
        if w < px(160):
            return
        c.delete("all")
        rounded(c,(1,1,w-2,h-2),px(25),fill=p["panel"],outline=p["edge"])
        def label(x,y,text,size=13,color="text",bold=False,anchor="w",limit=None):
            font = tkfont.Font(self.root,family="Segoe UI Semibold" if bold else "Segoe UI",size=-px(size))
            if limit and font.measure(text)>limit:
                while text and font.measure(text+"…")>limit:
                    text=text[:-1]
                text+="…"
            c.create_text(x,px(y),text=text,font=font,fill=p[color],anchor=anchor)
        device=self.hero_device
        if not device:
            label(w//2,112,self.name.get(),19,"muted",True,"center")
            return

        thresholds=self.app.get_alerts(device.identity)
        level=device.level if device.connected else None
        color=charge_color(level,self.ink,thresholds) if level is not None else p["muted"]
        left=px(23)
        ring=px(126)
        cx=w-left-ring//2
        cy=px(87)
        room=w-3*left-ring
        glyph=self.glyph(device.kind,color,width=px(42),height=px(35))
        self.hero_image=ImageTk.PhotoImage(glyph,master=self.root)
        c.create_image(left,px(42),image=self.hero_image,anchor="w",tags="device_icon")
        c.create_window(left+px(51),px(42),window=self.choose_icon,anchor="w",width=min(room-px(49),px(139)))
        label(left,88,self.name.get(),20,"text",True,limit=room)
        label(left,117,self.device_type.get(),14,"muted",limit=room)
        label(left,141,self.connection.get(),13,"muted",limit=room)
        n=ring*4
        im=Image.new("RGBA",(n,n))
        d=ImageDraw.Draw(im)
        box=(2,2,n-3,n-3)
        thick=px(9)*4
        d.ellipse(box,outline=p["edge"],width=thick)
        if level:
            import math
            angle=level*3.6-90
            d.arc(box,-90,angle,fill=color,width=thick)
            for a in (-90,angle):
                r=(n-thick-4)/2
                x=n/2+math.cos(math.radians(a))*r
                y=n/2+math.sin(math.radians(a))*r
                b=thick/2
                d.ellipse((x-b,y-b,x+b,y+b),fill=color)
        self.ring=ImageTk.PhotoImage(im.resize((ring,ring),Image.Resampling.LANCZOS),master=self.root)
        c.create_image(cx,cy,image=self.ring)
        label(cx,86,self.level.get() if level is not None else "—",30,"text",True,"center")
        c.create_line(left,px(168),w-left,px(168),fill=p["edge"])
        if device.batteries and device.connected:
            count=len(device.batteries)
            for i,(name,value,charging) in enumerate(device.batteries):
                width=(w-2*left)/count
                x=left+width*(i+.5)
                label(x,183,name.capitalize(),12,"muted",anchor="center",limit=width)
                label(x,204,f"{value}%" + (" ↑" if charging else ""),15,"text",True,"center")
        else:
            note=self.components.get() or "Підключено"
            if not device.connected:
                note="Немає з’єднання"
            elif level is not None and "заряджається" not in note.lower():
                low,critical=thresholds
                if critical and level<=critical:
                    note="Критичний заряд"
                elif low and level<=low:
                    note="Низький заряд"
            c.create_oval(left,px(193),left+px(8),px(201),fill=color,outline="")
            label(left+px(17),196,note,14,"text",True,limit=w-2*left-px(17))


    def refresh(self):
        self.message.set("Оновлюю заряд…")
        self.app.wake.set()
        self.root.after(5500, lambda: self.message.set("") if self.message.get() == "Оновлюю заряд…" else None)

    def scroll(self, start, end):
        self.scrollbar.set(start, end)
        if float(start) <= 0.0 and float(end) >= 1.0:
            self.scrollbar.grid_remove()
        else:
            self.scrollbar.grid()

    def toggle_startup(self):
        self.app.toggle_startup()
        self.startup.set(self.app.startup_enabled(None))
        self.app.icon.update_menu()

    def rows(self):
        entries = self.list.get_children()
        if entries:
            self.list.delete(*entries)
        self.images.clear()
        for identity, device in self.devices.items():
            mark = self.transport_mark(device.connection, device.usb_receiver)
            accent = self.palette["accent" if device.connected else "muted"]
            w, h = self.px(36), self.px(51)
            glyph = self.glyph(device.kind, accent, width=self.px(21), height=self.px(21))
            stamp = Image.new("RGBA", (w, h))
            stamp.alpha_composite(glyph, ((w - glyph.width) // 2, (h - glyph.height) // 2))
            image = self.images[identity] = ImageTk.PhotoImage(stamp, master=self.root)
            level = f"{device.level}%" if device.connected and device.level is not None else "—"
            self.list.insert("", "end", iid=identity, image=image, values=(level,))
        self.fit_names()
        identity = self.active_id if self.active_id in self.devices else next(iter(self.devices), None)
        if identity:
            self.list.selection_set(identity)
            self.list.focus(identity)

    def fit_names(self, _=None):
        if not self.devices:
            return
        font=tkfont.Font(self.root,family="Segoe UI",size=10)
        limit=self.list.column("#0","width")-self.px(39)
        for identity,device in self.devices.items():
            if not self.list.exists(identity):
                continue
            name=("★ " if identity==self.primary else "")+device.name
            if font.measure(name)>limit:
                while name and font.measure(name+"…")>limit:
                    name=name[:-1]
                name+="…"
            self.list.item(identity,text=name)

    def select(self, _=None):
        selection = self.list.selection()
        identity = selection[0] if selection else None
        changed = identity != self.active_id
        self.active_id = identity
        device = (self.devices or {}).get(identity)
        self.hero_device = device
        if not device:
            self.name.set("Пристроїв не знайдено" if self.devices is not None else "Шукаю пристрої…")
            self.device_type.set("")
            self.connection.set("")
            self.level.set("—")
            self.components.set("")
        else:
            self.name.set(device.name)
            self.device_type.set(self.types.get(device.kind, "Пристрій") + ("" if device.connected else " · від’єднано"))
            self.connection.set(self.connection_label(device))
            self.level.set(f"{device.level}%" if device.level is not None else "—")
            parts = "    ".join(f"{name.capitalize()} {level}%" + (" ↑" if charging else "")
                               for name, level, charging in device.batteries)
            reading_note = self.status(device) if device.level is None else (
                "Заряджається" if "заряджається" in device.detail else ""
            )
            self.components.set(parts or reading_note)
        if changed and device:
            low, critical = self.app.get_alerts(device.identity)
            self.low.set(str(low) if low else "")
            self.critical.set(str(critical) if critical else "")
            self.message.set("")
        elif not device:
            self.low.set("")
            self.critical.set("")
        enabled = "normal" if device else "disabled"
        for control in (*self.entries, self.save_button, self.pin_button):
            control.configure(state=enabled)
        self.pin_button.configure(text="Автовибір" if self.primary and self.primary == identity else "Основний у треї")
        self.draw_hero()

    def toggle_primary(self):
        if self.active_id is None:
            return
        desired = "" if self.primary == self.active_id else self.active_id
        try:
            self.app.set_primary(desired)
        except OSError:
            self.message.set("Не вдалося змінити основний значок.")
            return
        self.primary = desired
        self.rows()
        self.select()

    def save(self):
        if self.active_id is None:
            return
        try:
            values = tuple(int(field.get().strip() or "0") for field in (self.low, self.critical))
        except ValueError:
            values = ()
        if not valid_thresholds(values):
            self.message.set("Введи 1–99%. Критичний поріг має бути нижчим за низький.")
            return
        try:
            self.app.save_alerts(self.active_id, values)
        except OSError:
            self.message.set("Не вдалося зберегти пороги.")
            return
        self.message.set("Пороги збережено")
        self.draw_hero()

    def poll(self):
        if self.app.stop.is_set():
            self.close()
            return
        devices, ink, primary = self.app.dashboard_state()
        models = {device.identity: device for device in devices} if devices is not None else None
        changed = ink != self.ink or models != self.devices or primary != self.primary
        if ink != self.ink:
            self.theme(ink)
        self.ink, self.devices, self.primary = ink, models, primary
        if changed:
            if models is not None:
                self.rows()
            self.select()
        self.startup.set(self.app.startup_enabled(None))
        if self.app.dashboard_focus.is_set():
            self.app.dashboard_focus.clear()
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
        self.root.after(650, self.poll)

    def close(self, _=None):
        if not self.closing:
            self.closing = True
            self.images.clear()
            self.button_images.clear()
            self.hero_image = None
            self.root.destroy()

    def run(self):
        try:
            self.poll()
            if not self.closing:
                self.root.deiconify()
                self.root.mainloop()
        finally:
            self.close()

