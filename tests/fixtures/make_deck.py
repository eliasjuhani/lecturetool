import sys, math, base64, io
from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright
out = sys.argv[1]
# a raster "photo": a gradient with circles
im = Image.new("RGB", (480, 320)); d = ImageDraw.Draw(im)
for y in range(320):
    d.line([(0, y), (480, y)], fill=(40 + y // 3, 90, 160 - y // 4))
for k in range(6):
    d.ellipse([40 + k * 70, 120, 100 + k * 70, 180], fill=(230, 200 - k * 20, 60))
buf = io.BytesIO(); im.save(buf, "PNG"); photo = base64.b64encode(buf.getvalue()).decode()
logo = Image.new("RGB", (60, 60), (90, 40, 140)); b2 = io.BytesIO(); logo.save(b2, "PNG"); logo = base64.b64encode(b2.getvalue()).decode()
pts = " ".join(f"{40 + i * 4},{150 - 100 * math.sin(i / 8) * math.exp(-i / 60)}" for i in range(120))
slides = [
  "<h1>Signaalit ja järjestelmät</h1><p>Luento 3</p>",
  f"""<h2>Vaimeneva värähtely</h2><svg width="560" height="300" viewBox="0 0 560 300">
     <line x1="40" y1="150" x2="530" y2="150" stroke="#333"/><line x1="40" y1="20" x2="40" y2="280" stroke="#333"/>
     <polyline points="{pts}" fill="none" stroke="#c22" stroke-width="2"/>
     <text x="500" y="170" font-size="14">t (s)</text><text x="48" y="30" font-size="14">x(t)</text></svg>""",
  f"""<h2>Kuva mittauksesta</h2><img src="data:image/png;base64,{photo}" width="480" height="320"><p>Mittausjärjestely laboratoriossa.</p>""",
  "<h2>Pelkkää tekstiä</h2><ul><li>Lineaarisuus</li><li>Aikainvarianssi</li><li>Kausaalisuus</li></ul><div style='border:2px solid #36c;padding:10px;width:60%'>Määritelmä: järjestelmä on LTI, jos se on lineaarinen ja aikainvariantti.</div>",
  """<h2>Lohkokaavio</h2><svg width="620" height="160"><rect x="10" y="50" width="120" height="60" fill="#eef" stroke="#33a"/><text x="30" y="85">x(n)</text>
     <line x1="130" y1="80" x2="230" y2="80" stroke="#000"/><rect x="230" y="50" width="140" height="60" fill="#efe" stroke="#3a3"/><text x="260" y="85">H(z)</text>
     <line x1="370" y1="80" x2="470" y2="80" stroke="#000"/><rect x="470" y="50" width="120" height="60" fill="#fee" stroke="#a33"/><text x="500" y="85">y(n)</text></svg>""",
]
html = """<html><head><style>@page{size:960px 540px;margin:0} body{margin:0;font-family:sans-serif}
.s{width:960px;height:540px;position:relative;page-break-after:always;box-sizing:border-box;padding:70px 60px 20px}
.bar{position:absolute;top:0;left:0;right:0;height:40px;background:#4b2a8a}
.logo{position:absolute;right:16px;bottom:12px}</style></head><body>""" + "".join(
  f'<div class="s"><div class="bar"></div><img class="logo" src="data:image/png;base64,{logo}" width="40" height="40">{c}</div>' for c in slides) + "</body></html>"
with sync_playwright() as p:
    b = p.chromium.launch(executable_path='/opt/pw-browsers/chromium'); pg = b.new_page()
    pg.set_content(html); pg.pdf(path=out, width="960px", height="540px", print_background=True); b.close()
