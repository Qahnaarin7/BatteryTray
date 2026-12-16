"""BatteryTray device catalogue. All glyphs use normalized coordinates."""
from PIL import Image, ImageDraw

DEVICE_TYPES = {
    "mouse":"Миша", "keyboard":"Клавіатура", "touchpad":"Тачпад", "pen":"Стилус",
    "controller":"Геймпад", "joystick":"Джойстик", "wheel":"Кермо", "vr":"VR-окуляри",
    "earbuds":"TWS-навушники", "headphones":"Навушники", "headset":"Гарнітура",
    "microphone":"Мікрофон", "speaker":"Колонка", "soundbar":"Саундбар",
    "hearing":"Слуховий апарат", "case":"Футляр",
    "phone":"Телефон", "tablet":"Планшет", "laptop":"Ноутбук", "computer":"Комп’ютер",
    "monitor":"Монітор", "tv":"Телевізор", "projector":"Проєктор", "remote":"Пульт",
    "watch":"Годинник", "band":"Фітнес-браслет", "ring":"Смарткільце", "glasses":"Окуляри",
    "camera":"Камера", "printer":"Принтер", "scanner":"Сканер", "reader":"Кардридер",
    "tracker":"Мітка", "sensor":"Сенсор", "thermometer":"Термометр", "heart":"Пульсометр",
    "light":"Лампа", "lock":"Замок", "car":"Автомобіль", "bike":"Велосипед",
    "power":"Джерело живлення", "battery":"Акумулятор", "powerbank":"Павербанк", "ups":"ДБЖ",
    "fan":"Вентилятор", "usb":"USB-пристрій", "bluetooth":"Bluetooth-пристрій", "other":"Інший пристрій",
}

# Specific product families precede broad Windows categories.
HINTS = (
    ("case",("charging case","футляр")),
    ("earbuds",("buds","airpods","tws","earphones","in-ear","вкладиші")),
    ("soundbar",("soundbar","саундбар")),
    ("hearing",("hearing aid","hearingaid","слуховий апарат")),
    ("vr",("vr headset","vr glasses","meta quest","oculus","virtualreality")),
    ("wheel",("steering wheel","racing wheel","кермо")),
    ("joystick",("joystick","джойстик")),
    ("touchpad",("touchpad","trackpad","тачпад")),
    ("pen",("digitalpen","digital pen","surface pen","s pen","stylus","pencil","стилус")),
    ("microphone",("microphone","мікрофон")),
    ("headset",("headset","гарнітур")),
    ("headphones",("headphone","навушник")),
    ("speaker",("speaker","колонка","emberton")),
    ("mouse",("mouse","basilisk","миша","мишка")),
    ("keyboard",("keyboard","клавіатур")),
    ("remote",("remote","presenter","пульт")),
    ("controller",("gamepad","game controller","gamecontroller","dualsense","dualshock","xbox wireless controller","геймпад")),
    ("band",("fitness band","smart band","smartband","mi band","fitbit","фітнес-браслет")),
    ("watch",("watch","годинник")), ("ring",("smart ring","galaxy ring","oura ring")),
    ("glasses",("glasses","окуляри")), ("tracker",("smarttag","airtag","tracker","мітка")),
    ("heart",("heart rate","heartrate","пульсометр")),
    ("thermometer",("thermometer","термометр")), ("sensor",("sensor","датчик")),
    ("tablet",("tablet","ipad","galaxy tab","планшет")),
    ("laptop",("laptop","notebook","macbook","ноутбук")),
    ("computer",("computer","desktop","комп’ютер")),
    ("phone",("phone","телефон")), ("projector",("projector","проєктор")),
    ("tv",("television","smart tv","телевізор")), ("monitor",("monitor","монітор")),
    ("camera",("camera","webcam","камера")), ("printer",("printer","принтер")),
    ("scanner",("scanner","сканер")), ("reader",("card reader","cardreader","кардридер")),
    ("fan",("smart fan","вентилятор")), ("light",("lightbulb","light bulb","lamp","лампа")), ("lock",("smart lock","замок")),
    ("bike",("bicycle","bike","велосипед")), ("car",("car audio","carkit","car kit")),
    ("powerbank",("power bank","powerbank","павербанк")), ("ups",("uninterruptible","дбж")),
    ("battery",("battery","акумулятор")),
)

def hint(text):
    text = text.casefold()
    for kind,tokens in HINTS:
        if any(token in text for token in tokens):
            return kind
    if text in ("ups","tv","pen","vr","controller","контролер","gaming"):
        return {"gaming":"controller","контролер":"controller"}.get(text,text)


def classify(name, categories, appearance, subcategory, major, minor):
    # Bluetooth SIG Assigned Numbers, Appearance and Class of Device.
    family = hint(name)
    category = hint(" ".join(categories or ()))
    specific = {
        2:{3:"laptop",7:"tablet"},
        15:{1:"keyboard",2:"mouse",3:"joystick",4:"controller",5:"tablet",6:"reader",
            7:"pen",8:"scanner",9:"touchpad",10:"remote"},
        0x25:{1:"earbuds",2:"headset",3:"headphones"},
        0x28:{1:"tv",2:"monitor",3:"projector"},
    }.get(appearance,{}).get(subcategory)
    if family in ("earbuds","case","soundbar","vr","wheel","band","ring","touchpad","pen","headset"):
        return family
    if specific:
        return specific
    generic = {1:"phone",2:"computer",3:"watch",4:"watch",5:"monitor",6:"remote",7:"glasses",
               8:"tracker",9:"tracker",11:"scanner",12:"thermometer",13:"heart",18:"bike",
               0x15:"sensor",0x16:"light",0x17:"fan",0x21:"speaker",0x25:"headphones",
               0x28:"monitor",0x29:"hearing"}.get(appearance)
    if family is None and category is None and ("controller" in name.casefold() or "контролер" in name.casefold()):
        return "controller"
    if family or category:
        return family or category
    if generic:
        return generic
    if major == 5 and minor is not None:
        if minor & 32:
            return "mouse"
        if minor & 16:
            return "keyboard"
        return {1:"joystick",2:"controller",3:"remote",5:"tablet",8:"scanner"}.get(minor & 15,"bluetooth")
    if major == 4:
        return {1:"headset",2:"headset",4:"microphone",5:"speaker",6:"headphones",
                8:"car",12:"camera",13:"camera",14:"monitor"}.get(minor,"bluetooth")
    if major == 1:
        return {3:"laptop",7:"tablet"}.get(minor,"computer")
    return {2:"phone",7:"watch"}.get(major,"bluetooth")


def extra_glyph(kind, ink, width, height):
    s = max(6, (max(width,height)+19)//20*3)
    im = Image.new("RGBA",(24*s,24*s))
    d = ImageDraw.Draw(im)
    def pts(*a):
        return tuple(round(x*s) for x in a)
    def line(*a):
        d.line(pts(*a),fill=ink,width=2*s,joint="curve")
        for x,y in (a[:2],a[-2:]):
            d.ellipse(pts(x-1,y-1,x+1,y+1),fill=ink)
    def box(x,y,u,v,r=2,solid=False):
        d.rounded_rectangle(pts(x,y,u,v),r*s,outline=ink,width=2*s,fill=ink if solid else None)
    def dot(x,y,r=1):
        d.ellipse(pts(x-r,y-r,x+r,y+r),fill=ink)
    def circle(x,y,r):
        d.ellipse(pts(x-r,y-r,x+r,y+r),outline=ink,width=2*s)
    def arc(a,b,start,end):
        d.arc(pts(a,a,b,b),start,end,fill=ink,width=2*s)
    if kind=="earbuds":
        for x in (6,18):
            box(x-4,2,x+4,12,4,True)
            box(x-2,9,x+2,22,2,True)
            d.ellipse(pts(x-1.5,5,x+1.5,8),fill=(0,0,0,0))
    elif kind=="headset":
        arc(2,22,180,360)
        for x in (2,17): box(x,10,x+5,17,2,True)
        line(20,15,19,20,12,21)
    elif kind=="case":
        box(1,4,23,20,5); line(2,10,22,10); dot(12,15,1.5)
    elif kind=="microphone":
        box(8,1,16,15,4,True); arc(3,21,0,180); line(12,20,12,23)
    elif kind=="hearing":
        arc(3,19,145,385); line(18,14,15,18,14,21,10,21); circle(11,11,4)
    elif kind=="soundbar":
        box(1,8,23,16,3); dot(6,12,1.4); dot(18,12,1.4)
    elif kind=="pen":
        line(3,21,4,16,17,3,21,7,8,20,3,21); line(14,6,18,10)
    elif kind=="touchpad":
        box(1,3,23,21); line(2,15,22,15); line(12,15,12,20)
    elif kind=="joystick":
        box(2,15,22,22); line(12,16,12,8); dot(12,5,4); dot(6,12)
    elif kind=="wheel":
        circle(12,12,11); line(3,10,12,13,21,10); line(12,13,12,21); dot(12,13,3)
    elif kind=="vr":
        box(1,5,23,19,4); line(8,18,12,14,16,18); dot(6,10); dot(18,10)
    elif kind=="glasses":
        circle(6,13,5); circle(18,13,5); line(10,12,14,12); line(2,12,4,6); line(22,12,20,6)
    elif kind=="remote":
        box(6,1,18,23,4); circle(12,8,4); line(10,16,14,16)
    elif kind=="tablet":
        box(3,1,21,23,3); line(10,19,14,19)
    elif kind=="laptop":
        box(3,3,21,17); box(1,18,23,21,1,True)
    elif kind=="computer":
        box(5,1,19,23); line(9,6,15,6); dot(12,17,1.6)
    elif kind in ("tv","monitor"):
        box(1,3,23,18)
        if kind=="tv":
            line(5,18,3,21); line(19,18,21,21)
        else:
            line(12,18,12,22); line(7,22,17,22)
    elif kind=="projector":
        box(1,5,23,19,3); circle(16,12,5); line(5,12,8,12)
    elif kind=="band":
        box(8,1,16,23,3); box(5,5,19,19,6,True)
        d.ellipse(pts(10,10,14,14),fill=(0,0,0,0))
    elif kind=="ring":
        circle(12,12,11); circle(12,12,7)
    elif kind=="camera":
        box(1,6,23,21,3); circle(12,13,5); box(7,3,17,7,2,True)
    elif kind=="printer":
        box(5,2,19,9); box(1,8,23,17); box(5,14,19,22)
    elif kind=="scanner":
        for x in (2,7,11,14,20): box(x,4,x+2,16,0,True)
        line(3,20,21,20)
    elif kind=="reader":
        box(2,4,22,20); line(3,10,21,10); line(6,15,10,15)
    elif kind=="tracker":
        arc(3,21,145,395); line(5,17,12,23,19,17); dot(12,11,3)
    elif kind=="sensor":
        dot(12,12,3)
        for n in (1,5):
            arc(n,24-n,-50,50); arc(n,24-n,130,230)
    elif kind=="thermometer":
        box(9,1,15,17,3); dot(12,17,6); line(18,5,21,5); line(18,10,20,10)
    elif kind=="heart":
        d.polygon(pts(1,10,12,22,23,10,18,5,6,5),fill=ink)
        dot(7,9,6); dot(17,9,6)
    elif kind=="fan":
        dot(12,12,2)
        for x,y in ((9,5),(19,9),(15,19),(5,15)):
            dot(x,y,4)
            line(12,12,x,y)
    elif kind=="light":
        circle(12,9,8); line(9,18,15,18); line(10,22,14,22)
    elif kind=="lock":
        box(6,1,18,14,6); box(3,9,21,22,3,True)
        d.ellipse(pts(10,13,14,17),fill=(0,0,0,0))
    elif kind=="car":
        box(1,10,23,19,3); line(3,11,6,4,18,4,21,11)
        for x in (6,18): dot(x,14.5,1.5); line(x,19,x,21)
    elif kind=="bike":
        circle(5,16,4); circle(19,16,4); line(5,16,10,8,16,8,19,16); line(8,5,12,15,16,8); line(15,4,19,4)
    elif kind=="battery":
        box(1,5,20,19); line(22,10,22,14); box(5,9,11,15,1,True)
    elif kind=="powerbank":
        box(4,1,20,23,3); line(9,5,15,5); line(13,10,10,14,14,14,11,19)
    elif kind=="ups":
        box(3,1,21,23,3); circle(12,9,5); line(8,18,16,18)
    else:
        for x in (2,13):
            for y in (2,13): box(x,y,x+9,y+9,2)
    im=im.crop(im.getbbox())
    im.thumbnail((width,height),Image.Resampling.LANCZOS)
    return im
