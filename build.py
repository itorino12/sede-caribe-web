#!/usr/bin/env python3
"""Compila el sitio web de la Universidad de Costa Rica, Sede del Caribe.

Uso:
    python3 build.py              # genera ./dist
    python3 build.py --servir     # genera y sirve en http://localhost:8000
    python3 build.py --ejemplos   # agrega contenido de ejemplo marcado (solo para vistas previas)
    python3 build.py --vista-previa   # vista previa pública sin ejemplos, fuera de buscadores

De dónde sale el contenido:
    contenido/   lo que trae sincronizar_drive.py desde Google Drive (tiene prioridad)
    src/data/    respaldo con el contenido migrado del sitio anterior (si no hay Drive)
    src/paginas/ textos largos de respaldo (en Drive son Documentos de Google)

Reglas que se aplican al compilar (las mismas que se explican a quienes editan el Drive):
    - Solo se publica una fila si la columna «publicar» dice sí.
    - Una noticia con fecha futura queda programada: aparece el día de su fecha.
    - Un aviso solo se muestra entre su fecha «desde» y su fecha «hasta».
    - La agenda muestra lo que está en curso, lo próximo y, plegado, lo anterior. En «Esta semana», un plazo de
      más de una semana aparece solo el día que abre y el día que cierra.
"""
import os
import calendar, hashlib, html, json, re, shutil, sys, unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import markdown
import nh3
from jinja2 import Environment, FileSystemLoader, select_autoescape

from congo_catalogos import catalogos as catalogos_congo
from horarios_sitio import armar as armar_horarios

CICLOS_HORARIO = ["iic-2026", "iiic-2026"]  # guías de Registro, la más vieja primero; la primera va en horarios.html

RAIZ = Path(__file__).resolve().parent
SRC, DIST, CONT = RAIZ / "src", RAIZ / "dist", RAIZ / "contenido"
CR = timezone(timedelta(hours=-6))  # Costa Rica no usa horario de verano
HOY = datetime.now(CR).date()
AHORA = datetime.now(CR)
EJEMPLOS = "--ejemplos" in sys.argv
# Vista previa pública (GitHub Pages): fuera de buscadores, con o sin ejemplos
VISTA_PREVIA = EJEMPLOS or "--vista-previa" in sys.argv

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
TABLAS = ["config", "avisos", "noticias", "eventos", "carreras", "unidades", "directorio", "enlaces", "hitos", "cifras", "proyectos"]

# Modalidades de los proyectos de acción social (secciones de la Vicerrectoría de Acción Social).
# La columna «modalidad» de la pestaña «proyectos» usa estos identificadores; cada una tiene su página
# accion-social/<id>.html, con el texto del documento «modalidad-<id>» de la carpeta Páginas.
MODALIDADES = [
    {"id": "tcu", "nombre": "Trabajo Comunal Universitario",
     "resumen": "Estudiantes de distintas carreras trabajan 300 horas con comunidades e instituciones. Es requisito de graduación."},
    {"id": "extension-cultural", "nombre": "Extensión Cultural",
     "resumen": "Música, danza, lengua, cocina, memoria y tradiciones de los pueblos de la provincia."},
    {"id": "extension-docente", "nombre": "Extensión Docente",
     "resumen": "Cursos libres, educación continua, capacitación y acompañamiento técnico para la comunidad."},
]
SI = {"sí", "si", "x", "true", "verdadero", "1", "publicar", "yes"}

# Qué grupo del directorio corresponde a cada unidad (para listar sus extensiones en su página)
DIRECTORIO_DE = {"direccion": "Dirección", "docencia": "Docencia", "investigacion": "Investigación",
                 "accion-social": "Acción Social",
                 "administracion": "Administración", "siquirres": "Siquirres"}
# Vida Estudiantil tiene una página por oficina: cada una lista solo sus extensiones (las del grupo «Vida Estudiantil»
# del directorio cuya oficina empieza con este texto)
OFICINA_VIDA = {"vida-estudiantil": "Coordinación", "registro": "Registro", "becas": "Becas"}


# --------------------------------------------------------------------------- utilidades
def fecha(txt):
    """Acepta 2026-11-05, 05/11/2026 o 5/11/2026 (como las escribe Google Sheets en es-CR)."""
    txt = (txt or "").strip()
    if not txt:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(txt[:10], fmt).date()
        except ValueError:
            pass
    print(f"  ! fecha no reconocida: {txt!r}")
    return None


def slug(txt):
    txt = unicodedata.normalize("NFKD", txt).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", txt).strip("-")[:70]


def publicable(fila):
    return str(fila.get("publicar", "sí")).strip().lower() in SI


ETIQUETAS = ["p", "h2", "h3", "h4", "ul", "ol", "li", "strong", "em", "b", "i", "a", "blockquote", "br",
             "table", "thead", "tbody", "tr", "th", "td", "hr", "img", "figure", "figcaption"]


def md(texto):
    """Markdown → HTML seguro. Quien edita el Drive no puede inyectar scripts ni estilos."""
    if not texto:
        return ""
    crudo = markdown.markdown(texto.replace("\r\n", "\n"), extensions=["tables", "sane_lists"])
    limpio = nh3.clean(crudo, tags=set(ETIQUETAS),
                       attributes={"a": {"href", "title"}, "img": {"src", "alt"}, "th": {"scope"}},
                       url_schemes={"http", "https", "mailto", "tel"}, link_rel="noopener")
    # Los documentos de Google exportan el título como # o ##; el título ya lo pone la plantilla
    limpio = re.sub(r"<(h[2-4])><strong>(.*?)</strong></\1>", r"<\1>\2</\1>", limpio)  # Drive exporta títulos en negrita
    return re.sub(r"<h1>.*?</h1>", "", limpio, count=1)


def parrafos(texto):
    """Texto plano de una celda → párrafos (una línea en blanco separa párrafos)."""
    return md(texto)


def texto_plano(h):
    h = re.sub(r"<(script|style|svg|nav|header|footer)[^>]*>.*?</\1>", " ", h, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", h))).strip()


AGENDA_DE_PAGINA = re.compile(r'<h2[^>]*>\s*Próximas actividades\s*</h2>\s*<ul class="agenda">.*?</ul>', re.S)
TITULO_H2 = re.compile(r"<h2\b[^>]*>(.*?)</h2>", re.S)


def secciones_congo(h):
    """Texto completo de una página para el congo, partido por sus <h2>: [{"h": encabezado, "x": texto}].
    Sin el bloque «Próximas actividades»: la agenda ya es un documento aparte y aquí solo mete ruido."""
    partes = TITULO_H2.split(AGENDA_DE_PAGINA.sub(" ", h))
    salida = [{"h": "", "x": texto_plano(partes[0])}]
    salida += [{"h": texto_plano(partes[i]), "x": texto_plano(partes[i + 1])} for i in range(1, len(partes) - 1, 2)]
    return [s for s in salida if s["x"]]


def titular_portada(n, maximo=10):
    """Titular corto de la portada: la columna «titular_portada» (máximo 10 palabras, unos 70 caracteres); si falta o se pasa, el título recortado."""
    t = (n.get("titular_portada") or "").strip()
    if t and len(t.split()) <= maximo:
        return t
    palabras = (t or n["titulo"]).split()
    print(f"  ! titular de portada sin definir o de más de {maximo} palabras: «{n['titulo'][:50]}»")
    return " ".join(palabras[:maximo]).rstrip(",:;.") + ("…" if len(palabras) > maximo else "")


def fecha_larga(d):
    return f"{d.day} de {MESES[d.month - 1]} de {d.year}" if d else ""


def fecha_corta(d):
    return f"{d.day} {MESES[d.month - 1][:3]}." if d else ""


def dia_semana(d):
    return DIAS[d.weekday()] if d else ""


def mes(d):
    return MESES[d.month - 1] if d else ""


# --------------------------------------------------------------------------- carga
def leer_tabla(nombre):
    for base in ([CONT / "datos"] if CONT.exists() else []) + [SRC / "data"]:
        f = base / f"{nombre}.json"
        if f.exists():
            return json.loads(f.read_text(encoding="utf-8")), base
    return [], None


def lugares_campus():
    """Lugares de la maqueta 3D (pestaña «lugares»). El número es el del croquis oficial y une cada fila con su edificio."""
    filas = leer_tabla("lugares")[0] or json.loads((SRC / "data" / "lugares.json").read_text(encoding="utf-8"))
    salida = []
    for l in filas:
        try:
            # «fotos»: nombres de archivo separados por comas; «fotos_alt»: descripción de cada una, separadas por «|»
            nombres = [x.strip() for x in (l.get("fotos") or l.get("foto") or "").split(",") if x.strip()]
            # más las fotos de la carpeta Imágenes/Recorrido/<número> - <nombre> del Drive, en orden de nombre
            carpeta = CONT / "imagenes" / "recorrido" / str(int(l["id"]))
            if carpeta.is_dir():
                nombres += [f"recorrido/{int(l['id'])}/{p.name}" for p in sorted(carpeta.iterdir(), key=lambda p: p.name.lower())
                            if p.is_file() and not p.name.startswith(".") and f"recorrido/{int(l['id'])}/{p.name}" not in nombres]
            alts = [x.strip() for x in (l.get("fotos_alt") or l.get("foto_alt") or "").split("|")]
            fotos = []
            for i, nombre in enumerate(nombres):
                f = imagen(nombre)
                if f:
                    fotos.append({"s": f[640], "i": f[960], "m": f[1280], "g": f[1920], "alt": alts[i] if i < len(alts) and alts[i] else f"{l['nombre']}, foto {i + 1}"})
            video = (medios_de(f"lugar-{int(l['id'])}") or {}).get("video")  # el afiche y demás van solo en la página
            salida.append({**l, "id": int(l["id"]), "zona": int(l.get("zona") or 0), "fotos": fotos, **({"video": video} if video else {})})
        except (KeyError, ValueError):
            continue
    return sorted(salida, key=lambda l: l["id"])


def medios_de(clave):
    """Video y afiche de un lugar o proyecto (src/data/videos.json). El video va en src/assets/video/ y se copia tal cual;
    la portada y el afiche pasan por imagen(). Devuelve None si la clave no tiene medios."""
    m = json.loads((SRC / "data" / "videos.json").read_text(encoding="utf-8")).get(clave)
    if not m:
        return None
    salida = {}
    if m.get("archivo") and (SRC / "assets" / "video" / m["archivo"]).exists():
        poster = imagen(m.get("poster"))
        salida["video"] = {"src": f"assets/video/{m['archivo']}", "poster": poster[1280] if poster else "", "descripcion": m.get("descripcion", "")}
        v = m.get("vertical")   # versión 9:16 opcional, para pantallas angostas
        if v and (SRC / "assets" / "video" / v["archivo"]).exists():
            p = imagen(v.get("poster"))
            salida["video"]["vertical"] = {"src": f"assets/video/{v['archivo']}", "poster": p[1280] if p else ""}
    if m.get("portada") and salida.get("video"):
        salida["video"]["portada"] = True   # en las noticias, el video va arriba en lugar de la imagen
    if m.get("afiche"):
        f = imagen(m["afiche"])
        if f:
            salida["afiche"] = {**f, "alt": m.get("afiche_alt", ""), "nota": m.get("afiche_nota", "")}
    return salida or None


def fotos_de(fila, carpeta):
    """Fotos de una fila: la columna «fotos» (nombres separados por comas, de la carpeta Imágenes) y, además,
    las de Imágenes/<carpeta>/<id>/ del Drive, en orden de nombre. «fotos_alt» describe cada una, separadas por «|»."""
    nombres = [x.strip() for x in (fila.get("fotos") or "").split(",") if x.strip()]
    sub = CONT / "imagenes" / carpeta / fila["id"]
    if sub.is_dir():
        nombres += [f"{carpeta}/{fila['id']}/{f.name}" for f in sorted(sub.iterdir(), key=lambda f: f.name.lower())
                    if f.is_file() and not f.name.startswith(".")]
    alts = [x.strip() for x in (fila.get("fotos_alt") or "").split("|")]
    fotos = []
    for i, nombre in enumerate(nombres):
        f = imagen(nombre)
        if f:
            fotos.append({**f, "alt": alts[i] if i < len(alts) and alts[i] else f"{fila.get('nombre') or fila.get('titulo')}, foto {i + 1}"})
    return fotos


def leer_pagina(nombre):
    if not nombre:
        return ""
    for base in ([CONT / "paginas"] if CONT.exists() else []) + [SRC / "paginas"]:
        f = base / f"{nombre}.md"
        if f.exists():
            return f.read_text(encoding="utf-8")
    return ""


ANCHOS = (640, 960, 1280, 1920, 2560)   # 960: en celulares comunes (DPR ~2) la de 640 se queda corta y la de 1280 sobra


def srcset(f, raiz="", hasta=2560):
    """«media/x-640.webp 640w, media/x-960.webp 960w, …» con las medidas de la imagen hasta «hasta»."""
    return ", ".join(f"{raiz}{f[a]} {a}w" for a in ANCHOS if a <= hasta and f.get(a))


def imagen(nombre, ancho_max=1600):
    """Una imagen subida a la carpeta «Imágenes» del Drive → dos versiones WebP en dist/media.
    Devuelve None si no existe, para que la plantilla simplemente no muestre imagen."""
    if not nombre:
        return None
    origen = next((p for p in [CONT / "imagenes" / nombre, SRC / "assets" / "fotos" / nombre, SRC / "assets" / "img" / nombre] if p.exists()), None)
    if not origen:
        print(f"  ! imagen no encontrada: {nombre}")
        return None
    from PIL import Image, ImageOps
    # el nombre lleva una huella del archivo: si alguien cambia la foto en el Drive, cambia la dirección
    # y ni el navegador ni la caché muestran la vieja
    huella = hashlib.sha1(origen.read_bytes()).hexdigest()[:8]
    base = f"{slug(Path(nombre).stem)}-{huella}"
    # caché fuera de dist (que se borra en cada compilación): convertir 4 tamaños en WebP es lento.
    # Se guarda por contenido, así que renombrar una foto no obliga a convertirla de nuevo.
    cache = RAIZ / ".cache" / "media"
    cache.mkdir(parents=True, exist_ok=True)
    medidas = cache / f"{huella}.json"
    salida = {}
    (DIST / "media").mkdir(parents=True, exist_ok=True)
    viejas = {a: next(iter(cache.glob(f"*-{huella}-{a}.webp")), None) for a in ANCHOS}
    for ancho, f in viejas.items():   # cachés guardadas con el nombre anterior
        if f and not (cache / f"{huella}-{ancho}.webp").exists():
            f.rename(cache / f"{huella}-{ancho}.webp")
    viejo_json = next(iter(cache.glob(f"*-{huella}.json")), None)
    if viejo_json and not medidas.exists():
        viejo_json.rename(medidas)
    if medidas.exists() and all((cache / f"{huella}-{a}.webp").exists() for a in ANCHOS):
        for ancho in ANCHOS:
            shutil.copy2(cache / f"{huella}-{ancho}.webp", DIST / "media" / f"{base}-{ancho}.webp")
            salida[ancho] = f"media/{base}-{ancho}.webp"
        salida.update(json.loads(medidas.read_text()))
        return salida
    with Image.open(origen) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        # 2560 px para pantallas grandes o de alta densidad (portada a todo lo ancho en PC)
        for ancho in ANCHOS:
            copia = im.copy()
            if copia.width > ancho:
                copia = copia.resize((ancho, round(copia.height * ancho / copia.width)), Image.LANCZOS)
            guardada = cache / f"{huella}-{ancho}.webp"
            if not guardada.exists():
                copia.save(guardada, "WEBP", quality=86 if ancho >= 1920 else 82, method=6)
            shutil.copy2(guardada, DIST / "media" / f"{base}-{ancho}.webp")
            salida[ancho] = f"media/{base}-{ancho}.webp"
        salida["w"], salida["h"] = im.width, im.height
    medidas.write_text(json.dumps({"w": salida["w"], "h": salida["h"]}))
    return salida


def cargar():
    datos, origen = {}, set()
    for t in TABLAS:
        filas, base = leer_tabla(t)
        datos[t] = filas
        if base:
            origen.add("Drive" if base.parent == CONT else "respaldo")
    if EJEMPLOS:
        ej = json.loads((SRC / "data" / "ejemplos.json").read_text(encoding="utf-8"))
        for t, filas in ej.items():
            datos[t] = filas + datos[t]
    sitio = {f["clave"]: f["valor"] for f in datos.pop("config")}
    return sitio, datos, "Drive" if origen == {"Drive"} else ("respaldo" if origen == {"respaldo"} else "mixto")


def meses_agenda(lista, todos, prefijo="mes"):
    """Agrupa por año y mes de inicio. Cada mes lleva su minicalendario: semanas de lunes a domingo y,
    por día, las actividades de «todos» que empiezan ese día (el enlace va a la primera)."""
    inicios = {}
    for e in todos:
        inicios.setdefault(e["f"], []).append(e)
    meses = {}
    for e in lista:
        meses.setdefault((e["f"].year, e["f"].month), []).append(e)
    salida = []
    for (a, m), evs in meses.items():
        semanas = [[{"d": x, "fuera": x.month != m, "hoy": x == HOY, "ev": inicios.get(x, []) if x.month == m else []} for x in s]
                   for s in calendar.Calendar(0).monthdatescalendar(a, m)]
        salida.append({"anio": a, "mes": m, "id": f"{prefijo}-{a}-{m:02d}", "eventos": evs, "semanas": semanas})
    return salida


def normal(t):
    return unicodedata.normalize("NFD", t.lower()).encode("ascii", "ignore").decode()


def preparar(sitio, d):
    """Filtra lo no publicable y convierte texto en fechas, HTML e imágenes."""
    avisos = []
    for a in filter(publicable, d["avisos"]):
        desde, hasta = fecha(a.get("desde")), fecha(a.get("hasta"))
        if (desde is None or desde <= HOY) and (hasta is None or HOY <= hasta):
            avisos.append({**a, "urgente": a.get("tipo", "").strip().lower() == "urgente"})
    avisos.sort(key=lambda a: not a["urgente"])

    noticias = []
    for n in filter(publicable, d["noticias"]):
        f = fecha(n.get("fecha"))
        if not f or f > HOY:          # sin fecha válida o programada para después
            continue
        cuerpo = leer_pagina(n.get("documento")) or n.get("cuerpo", "")
        noticias.append({**n, "id": n.get("id") or slug(n["titulo"]), "f": f, "html": md(cuerpo),
                         "img": imagen(n.get("imagen")), "fotos": fotos_de({**n, "id": n.get("id") or slug(n["titulo"])}, "noticias"), "medios": medios_de(f"noticia-{n.get('id') or slug(n['titulo'])}"), "destacada": str(n.get("destacada", "")).lower() in SI})
    noticias.sort(key=lambda n: (n["f"], n["destacada"]), reverse=True)

    eventos, pasados = [], []
    for e in filter(publicable, d["eventos"]):
        ini = fecha(e.get("fecha"))
        if not ini:
            continue
        fin = max(fecha(e.get("fecha_fin")) or ini, ini)
        ev = {**e, "id": e.get("id") or slug(f"{ini}-{e['titulo']}"), "f": ini, "fin": fin, "html": parrafos(e.get("descripcion", ""))}
        (eventos if fin >= HOY else pasados).append(ev)
    eventos.sort(key=lambda e: (e["f"], e.get("hora", "")))
    pasados.sort(key=lambda e: (e["f"], e.get("hora", "")))
    recientes = [e for e in reversed(pasados) if e["fin"] >= HOY - timedelta(days=30)]
    agenda = {"en_curso": sorted((e for e in eventos if e["f"] < HOY), key=lambda e: e["fin"]),
              "proximos": meses_agenda([e for e in eventos if e["f"] >= HOY], eventos),
              "pasados": meses_agenda(pasados, pasados, "antes")[::-1],
              "categorias": sorted({e["categoria"] for e in eventos + pasados if e.get("categoria")}, key=normal)}

    carreras = []
    for c in filter(publicable, d["carreras"]):
        # src/data/carreras/<id>.json (opcional): mallas en PDF, malla interactiva, actualización del plan,
        # acreditación, historia y cifras por recinto. Es el molde para que cada carrera complete su página.
        ficha = SRC / "data" / "carreras" / f"{c['id']}.json"
        carreras.append({**c, "html": md(leer_pagina(c.get("documento")) or c.get("resumen", "")),
                         "ficha": json.loads(ficha.read_text(encoding="utf-8")) if ficha.exists() else {}})

    unidades = []
    for u in filter(publicable, d["unidades"]):
        if u["id"] in OFICINA_VIDA:
            ext = [f for f in d["directorio"] if f["unidad"] == "Vida Estudiantil" and f["oficina"].startswith(OFICINA_VIDA[u["id"]])]
        else:
            ext = [f for f in d["directorio"] if f["unidad"] == DIRECTORIO_DE.get(u["id"])]
        # «cifras-<id>»: datos destacados opcionales; el documento los ubica con un párrafo que diga solo [[cifras]]
        html = md(leer_pagina(u.get("documento")))
        antes, _, despues = html.partition("<p>[[cifras]]</p>")
        # oferta del periodo: afiches y cursos (src/data/oferta-educacion-continua.json); el video, en videos.json
        oferta = leer_tabla(f"oferta-{u['id']}")[0] or None
        if oferta:
            afiches = [{**f, "alt": a["alt"]} for a in oferta["afiches"] if (f := imagen(a["archivo"]))]
            oferta = {**oferta, "afiches": afiches, "video": (medios_de(f"oferta-{u['id']}") or {}).get("video")}
        unidades.append({**u, "oferta": oferta, "html": antes, "html_despues": despues, "extensiones": ext, "fotos": fotos_de(u, "unidades"),
                         "cifras": leer_tabla(f"cifras-{u['id']}")[0]})

    proyectos = []
    for p in filter(publicable, d["proyectos"]):
        if p.get("modalidad") not in {m["id"] for m in MODALIDADES} or not p.get("id"):
            print(f"  ! proyecto sin modalidad válida: {p.get('nombre')!r}")
            continue
        proyectos.append({**p, "html": md(leer_pagina(p.get("documento"))), "fotos": fotos_de(p, "proyectos"), "medios": medios_de(f"proyecto-{p['id']}")})
    # Un servicio que también es proyecto de Acción Social (mismo nombre) no tiene página propia: «Campus y servicios»
    # y el resto del sitio apuntan a la del proyecto, que es la más completa, y la unidad deja solo un aviso de redirección.
    por_nombre = {normal(p["nombre"]): p for p in proyectos if not p.get("enlace")}
    for u in unidades:
        p = por_nombre.get(normal(u["nombre"]))
        if p and u.get("grupo") == "Servicios":
            u["enlace"] = f"accion-social/proyectos/{p['id']}.html"

    modalidades = [{**m, "html": md(leer_pagina(f"modalidad-{m['id']}")), "proyectos": [p for p in proyectos if p["modalidad"] == m["id"]]}
                   for m in MODALIDADES]
    for m in modalidades:  # entrada del menú «Acción social»: la agrupación y, dentro, sus proyectos
        m["menu"] = (m["nombre"], f"accion-social/{m['id']}.html",
                     [(p["nombre"], p.get("enlace") or f"accion-social/proyectos/{p['id']}.html") for p in m["proyectos"]])

    # Investigación: programas y proyectos (src/data/proyectos-investigacion.json, solo en el repositorio).
    inv = json.loads((SRC / "data" / "proyectos-investigacion.json").read_text(encoding="utf-8"))
    programas_inv = []
    for pr in inv["programas"]:
        pr = {**pr, "proyectos": [{**p, "nombre": f"{p['codigo']}: {p['corto']}"} for p in inv["proyectos"] if p["programa"] == pr["id"]]}
        pr["menu"] = (pr["nombre"], f"investigacion/{pr['id']}.html", [(p["nombre"], f"investigacion/proyectos/{p['id']}.html") for p in pr["proyectos"]], "Proyectos")
        programas_inv.append(pr)

    grupos_dir = {}
    for f in d["directorio"]:
        grupos_dir.setdefault(f["unidad"], []).append(f)

    enlaces = {}
    for e in d["enlaces"]:
        enlaces.setdefault(e["grupo"], []).append(e)

    # «Esta semana en la Sede»: lunes a viernes de la semana en curso (el fin de semana, la siguiente)
    lunes = HOY - timedelta(days=HOY.weekday()) + (timedelta(days=7) if HOY.weekday() >= 5 else timedelta())
    # Un plazo de más de una semana (p. ej. la interrupción de estudios) sale solo el día que abre y el día que cierra.
    def del_dia(x):
        salida = []
        for e in eventos + recientes:
            if not e["f"] <= x <= e["fin"]:
                continue
            largo = (e["fin"] - e["f"]).days >= 7
            if not largo or x in (e["f"], e["fin"]):
                salida.append({**e, "marca": ("abre" if x == e["f"] else "cierra") if largo else ""})
        return salida
    semana = [{"f": lunes + timedelta(days=i), "hoy": lunes + timedelta(days=i) == HOY, "pasado": lunes + timedelta(days=i) < HOY,
               "eventos": del_dia(lunes + timedelta(days=i))} for i in range(5)]

    # Fotos de la portada y de las páginas: se cambian en la pestaña config del Drive
    fotos = {k: imagen(sitio.get(f"foto_{k}") or por_defecto) for k, por_defecto in
             [("portada", "entrada.jpg"), ("portada_noche", "entrada-noche.jpg"), ("carreras", "auditorio-escenario.jpg"), ("historia", "edificio-aulas.jpg")]}

    aulas = json.loads((SRC / "data" / "aulas.json").read_text(encoding="utf-8"))
    vida = json.loads((SRC / "data" / "vida-estudiantil.json").read_text(encoding="utf-8"))
    ids_unidad = {u["id"] for u in unidades}
    # Páginas de Investigación: mismo sistema de bloques que Vida estudiantil, en su propio archivo.
    for archivo in ("investigacion.json", "secciones.json"):
        extra = json.loads((SRC / "data" / archivo).read_text(encoding="utf-8"))
        for pid in extra["paginas"]:
            if pid in vida["paginas"]:
                print(f"  ! {archivo}: la página {pid!r} ya existe en otro archivo de bloques")
        vida["paginas"].update(extra["paginas"])
    for s in vida["servicios"]:
        if s.get("unidad") and s["unidad"] not in ids_unidad:
            print(f"  ! vida-estudiantil.json: unidad inexistente {s['unidad']!r}")
        if s["categoria"] not in vida["categorias"]:
            print(f"  ! vida-estudiantil.json: categoría desconocida {s['categoria']!r}")
    # Las fechas de cada página salen de la agenda (el Calendario Estudiantil), no se escriben a mano: así no se desactualizan.
    def fechas_para(cfg):
        cats, pal, tope = set(cfg.get("categorias", [])), [normal(p) for p in cfg.get("palabras", [])], timedelta(days=cfg.get("duracion_max", 120))
        sel = [e for e in eventos if (not cats or e.get("categoria") in cats) and (not pal or any(p in normal(e["titulo"]) for p in pal))
               and e["fin"] - e["f"] <= tope and not e.get("ejemplo")]
        return sel[: cfg.get("max", 8)]
    for pid, pag in vida["paginas"].items():
        if pid not in ids_unidad:
            print(f"  ! vida-estudiantil.json: página para una unidad inexistente {pid!r}")
        for bl in pag["bloques"]:
            if bl.get("fotos"):  # fotos del bloque (nombres de la carpeta Imágenes o de src/assets/fotos)
                alts = bl.get("fotos_alt", [])
                bl["galeria"] = [{**f, "alt": alts[i] if i < len(alts) else bl.get("titulo", "")}
                                 for i, f in ((i, imagen(n)) for i, n in enumerate(bl["fotos"])) if f]
            if bl["tipo"] == "fechas":
                bl["items"] = fechas_para(bl)
            elif bl["tipo"] == "plazos":  # fechas escritas en el bloque (fondos, convocatorias): se muestran como las de la agenda
                bl["tipo"], bl["sin_agenda"] = "fechas", True
                bl["items"] = [{**x, "id": x.get("id") or slug(x["titulo"]), "f": fecha(x["desde"]), "fin": fecha(x.get("hasta") or x["desde"]),
                                "categoria": x.get("categoria", "Fondos"), "descripcion": x.get("texto", "")} for x in bl["plazos"]]
    horarios_ciclos = [{**armar_horarios(json.loads((SRC / "data" / f"horarios-{k}.json").read_text(encoding="utf-8")), carreras, aulas),
                        "clave": k, "pagina": "horarios.html" if i == 0 else f"horarios-{k}.html"} for i, k in enumerate(CICLOS_HORARIO)]
    horarios = horarios_ciclos[0]

    return {"semana": semana, "fotos": fotos, "avisos": avisos, "noticias": noticias, "eventos": eventos, "recientes": recientes, "agenda": agenda,
            "carreras": carreras, "unidades": unidades, "aulas": aulas, "vida": vida, "horarios": horarios, "horarios_ciclos": horarios_ciclos, "unidad": {u["id"]: u for u in unidades},
            "directorio": grupos_dir, "enlaces": enlaces, "hitos": d["hitos"], "cifras": d["cifras"], "modalidades": modalidades, "programas_inv": programas_inv,
            "categorias": sorted({n["categoria"] for n in noticias if n.get("categoria")}),
            "areas": list(dict.fromkeys(c["area"] for c in carreras)),
            "orientador": json.loads((SRC / "data" / "orientador.json").read_text(encoding="utf-8"))}


# --------------------------------------------------------------------------- salida
def ics(eventos, sitio):
    """Agenda en formato iCalendar: se puede suscribir desde Google Calendar u Outlook."""
    esc = lambda t: (t or "").replace("\\", "\\\\").replace(";", r"\;").replace(",", r"\,").replace("\n", r"\n")
    lineas = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//UCR Sede del Caribe//Agenda//ES",
              "X-WR-CALNAME:Agenda UCR Sede del Caribe", "X-WR-TIMEZONE:America/Costa_Rica"]
    for e in eventos:
        lineas += ["BEGIN:VEVENT", f"UID:{e['id']}@{sitio['base_url'].split('//')[-1]}",
                   f"DTSTAMP:{AHORA.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}"]
        h = re.match(r"(\d{1,2}):(\d{2})", e.get("hora", ""))
        if h:
            inicio = datetime.combine(e["f"], datetime.min.time()).replace(hour=int(h[1]), minute=int(h[2]))
            lineas += [f"DTSTART;TZID=America/Costa_Rica:{inicio:%Y%m%dT%H%M%S}",
                       f"DTEND;TZID=America/Costa_Rica:{inicio + timedelta(hours=2):%Y%m%dT%H%M%S}"]
        else:
            lineas += [f"DTSTART;VALUE=DATE:{e['f']:%Y%m%d}", f"DTEND;VALUE=DATE:{e['fin'] + timedelta(days=1):%Y%m%d}"]
        lineas += [f"SUMMARY:{esc(e['titulo'])}", f"LOCATION:{esc(e.get('lugar'))}",
                   f"DESCRIPTION:{esc(e.get('descripcion'))}", f"URL:{sitio['base_url']}/agenda.html#{e['id']}", "END:VEVENT"]
    lineas.append("END:VCALENDAR")
    return "\r\n".join(lineas) + "\r\n"


def rss(noticias, sitio):
    """Noticias en RSS 2.0, con la foto de cada una (enclosure) y la dirección propia del canal (atom:link)."""
    base = sitio["base_url"]
    def foto(n):
        f = (n.get("img") or {}).get(1280) or (n.get("img") or {}).get(640)
        if not f or not (DIST / f).exists():
            return ""
        return f'<enclosure url="{base}/{f}" length="{(DIST / f).stat().st_size}" type="image/webp"/>'
    fecha_rss = lambda d: f"{datetime.combine(d, datetime.min.time(), CR):%a, %d %b %Y %H:%M:%S %z}"
    items = "".join(
        f"<item><title>{html.escape(n['titulo'])}</title><link>{base}/noticias/{n['id']}.html</link>"
        f"<guid isPermaLink=\"true\">{base}/noticias/{n['id']}.html</guid><pubDate>{fecha_rss(n['f'])}</pubDate>"
        + (f"<category>{html.escape(n['categoria'])}</category>" if n.get("categoria") else "")
        + f"<description>{html.escape(n.get('resumen', ''))}</description>{foto(n)}</item>" for n in noticias[:30])
    ultima = f"<lastBuildDate>{fecha_rss(noticias[0]['f'])}</lastBuildDate>" if noticias else ""
    return (f'<?xml version="1.0" encoding="UTF-8"?><?xml-stylesheet type="text/xsl" href="noticias.xsl"?><rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom"><channel>'
            f"<title>Noticias de la UCR, Sede del Caribe</title><link>{base}/noticias.html</link>"
            f'<atom:link href="{base}/noticias.xml" rel="self" type="application/rss+xml"/>'
            f"<description>{html.escape(sitio['descripcion'])}</description><language>es-CR</language>{ultima}{items}</channel></rss>")


# Lo que guarda el botón de sin-conexion.html: las páginas de más uso y lo que necesitan para verse (sin PDF, videos ni
# audio). Las fotos (la medida de 640 px) van en una lista aparte, opcional, porque pesan más que todo lo demás.
SIN_CONEXION = ["index.html", "recorrido.html", "horarios.html", "directorio.html", "agenda.html", "contacto.html",
                "carreras.html", "estudiar.html", "sin-conexion.html"]


def paquete_sin_conexion(version):
    paginas = [p for p in SIN_CONEXION if (DIST / p).exists()] + sorted(
        p.name for p in DIST.glob("horarios-*.html"))
    patron = re.compile(r"((?:assets|media)/[\w./-]+?\.(?:css|json|js|webp|png|jpg|svg|woff2))(?![\w])")
    rutas = set()
    for p in paginas:
        rutas.update(m.group(1) for m in patron.finditer((DIST / p).read_text(encoding="utf-8")))
    cola = [r for r in rutas if r.endswith(".js")]
    while cola:   # los módulos que se importan entre sí
        j = DIST / cola.pop()
        if j.exists():
            for m in re.finditer(r"[\"']\./((?:vendor/)?[\w.-]+\.js)", j.read_text(encoding="utf-8")):
                r = Path(os.path.normpath(j.parent / m.group(1))).relative_to(DIST).as_posix()
                if r not in rutas:
                    rutas.add(r); cola.append(r)
    for m in re.finditer(r"url\([\"']?\.\./((?:fonts|img)/[^\"')]+)", (DIST / "assets/css/sede.css").read_text(encoding="utf-8")):
        rutas.add("assets/" + m.group(1))
    rutas = {r for r in rutas if (DIST / r).exists() and "/og-" not in r}
    fotos = sorted(r for r in rutas if r.startswith("media/") and r.endswith("-640.webp"))
    recursos = sorted(r for r in rutas if not r.startswith("media/"))
    tam = lambda lista: sum((DIST / r).stat().st_size for r in lista)
    con_v = lambda r: f"{r}?v={version}" if re.match(r"assets/(css|js)/", r) else r
    return {"version": version, "paginas": paginas, "recursos": [con_v(r) for r in recursos], "fotos": fotos,
            "bytes": tam(paginas) + tam(recursos), "bytes_fotos": tam(fotos)}


def main():
    sitio, crudos, origen = cargar()
    if DIST.exists():
        shutil.rmtree(DIST)
    shutil.copytree(SRC / "assets", DIST / "assets", ignore=shutil.ignore_patterns("fotos"))  # las fotos originales solo se publican convertidas a WebP
    for f in sorted((SRC / "raiz").glob("*")):   # archivos que deben quedar en la raíz del sitio (p. ej. verificación de Google Search Console)
        if f.is_file():
            shutil.copy2(f, DIST / f.name)
    c = preparar(sitio, crudos)

    huella = hashlib.sha1()
    for f in sorted((SRC / "assets").rglob("*")):
        if f.is_file():
            huella.update(f.read_bytes())
    version = huella.hexdigest()[:10]
    # los scripts que se cargan entre sí también llevan la versión: si no, el navegador puede juntar un script
    # nuevo con otro viejo guardado en caché y la maqueta 3D no arranca
    for js in (DIST / "assets" / "js").rglob("*.js"):
        texto_js = js.read_text(encoding="utf-8")
        nuevo_js = re.sub(r'(["\'])(\./(?:vendor/)?[\w.-]+\.js)\1', rf'\1\2?v={version}\1', texto_js)
        if nuevo_js != texto_js:
            js.write_text(nuevo_js, encoding="utf-8")

    env = Environment(loader=FileSystemLoader(SRC / "templates"), autoescape=select_autoescape(["html"]),
                      trim_blocks=True, lstrip_blocks=True)
    env.filters.update(titular_portada=titular_portada, srcset=srcset, fecha_larga=fecha_larga, fecha_corta=fecha_corta, dia_semana=dia_semana, mes=mes,
                       tel=lambda t: "tel:+506" + re.sub(r"\D", "", t or ""))
    env.globals.update(sitio=sitio, hoy=HOY, MESES=MESES, ahora=AHORA, ejemplos=EJEMPLOS, vista_previa=VISTA_PREVIA, origen=origen,
                       unidades_publicadas={u["id"] for u in c["unidades"]})  # el menú omite las que no tienen página

    # datos de la maqueta 3D: van dentro de recorrido.html y, aparte, en un archivo que la portada pide después de cargar
    recorrido = {"campus": json.loads((SRC / "data" / "campus3d.json").read_text(encoding="utf-8")), "lugares": lugares_campus()}
    # las aulas y dependencias de cada edificio (según el croquis) van con su lugar, para la ficha
    dependencias = {e["id"]: e["dependencias"] for e in recorrido["campus"]["edificios"] if e.get("dependencias")}
    for l in recorrido["lugares"]:
        if l["id"] in dependencias:
            l["dependencias"] = dependencias[l["id"]]
    (DIST / "assets" / "datos-recorrido.json").write_text(json.dumps(recorrido, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    # (archivo de salida, plantilla, título, descripción, variables extra)
    paginas = [
        ("index.html", "index.html", "Inicio", sitio["descripcion"], {}),
        ("estudiar.html", "estudiar.html", "¿Qué carrera es para usted?", "Actividad para descubrir cuáles carreras de la Sede del Caribe se acercan más a sus gustos y habilidades.", {}),
        ("carreras.html", "carreras.html", "Carreras y planes de estudio", "Carreras de grado y posgrado de la UCR en Limón y Siquirres, con sus planes de estudio.", {}),
        ("admision.html", "admision.html", "Cómo ingresar", "Pasos para entrar a la Universidad de Costa Rica en la Sede del Caribe.", {"html": md(leer_pagina("admision"))}),
        ("la-sede.html", "la-sede.html", "La Sede", "Historia, misión, visión, coordinaciones y recintos de la Sede del Caribe.",
         {"historia": md(leer_pagina("historia")), "mision": md(leer_pagina("mision-vision"))}),
        ("noticias.html", "noticias.html", "Noticias", "Noticias de la comunidad universitaria de la Sede del Caribe.", {}),
        ("agenda.html", "agenda.html", "Agenda", "Actividades, cursos, plazos y eventos de la Sede del Caribe.", {}),
        ("directorio.html", "directorio.html", "Directorio", "Extensiones telefónicas y correos de las oficinas de la Sede del Caribe.", {}),
        ("enlaces.html", "enlaces.html", "Enlaces y trámites", "Accesos a los sistemas universitarios para estudiantes y personal.", {}),
        ("contacto.html", "contacto.html", "Contacto", "Cómo comunicarse con la Sede del Caribe.", {}),
        ("recorrido.html", "recorrido.html", "Recorrido por la Sede", "Maqueta 3D del campus de la Sede del Caribe: edificios, aulas, laboratorios y servicios.",
         {"lugares": recorrido["lugares"], "campus3d": recorrido["campus"]}),
        ("accesibilidad.html", "accesibilidad.html", "Accesibilidad", "Compromiso de accesibilidad del sitio.", {}),
        ("declaracion-jurada.html", "declaracion.html", "Declaración Jurada de Horario y Jornada", "Formulario de la Declaración Jurada de Horario y Jornada de Trabajo (ORH) con revisión de jornada, traslapes y Observaciones, y descarga en PDF.", {}),
        ("sin-conexion.html", "sin-conexion.html", "Usar el sitio sin conexión", "Guardar en el teléfono las páginas de más uso para verlas sin señal ni datos.", {}),
        ("tutorial.html", "tutorial.html", "Video tutorial del sitio", "Video narrado y con subtítulos que muestra cómo usar el sitio de la UCR Sede del Caribe.", {}),
        ("404.html", "404.html", "Página no encontrada", "La página que busca no existe o cambió de dirección.", {}),
    ]
    paginas += [(f"carreras/{x['id']}.html", "carrera.html", x["nombre"], x.get("resumen") or f"{x['grados']} en {x['nombre']}, UCR Sede del Caribe.", {"carrera": x})
                for x in c["carreras"]]
    paginas += [(h["pagina"], "horarios.html", "Horario de aulas, " + h["ciclo"], f"En qué aula se imparte cada curso del {h['ciclo']} en la Sede del Caribe, por carrera y ciclo del plan, con enlace al recorrido 3D.", {"hz": h})
                for h in c["horarios_ciclos"]]
    paginas += [(f"unidades/{u['id']}.html", "unidad.html", u["nombre"], u["resumen"], {"u": u}) for u in c["unidades"] if not u.get("enlace")]
    paginas += [(f"noticias/{n['id']}.html", "noticia.html", n["titulo"], n.get("resumen", ""), {"n": n}) for n in c["noticias"]]
    paginas += [(f"accion-social/{m['id']}.html", "modalidad.html", m["nombre"], m["resumen"], {"m": m}) for m in c["modalidades"]]
    paginas += [(f"accion-social/proyectos/{p['id']}.html", "proyecto.html", p["nombre"], p["resumen"],
                 {"p": p, "m": next(m for m in c["modalidades"] if m["id"] == p["modalidad"])})
                for m in c["modalidades"] for p in m["proyectos"] if not p.get("enlace")]
    paginas += [(f"investigacion/{g['id']}.html", "programa-investigacion.html", g["nombre"], g["resumen"], {"g": g}) for g in c["programas_inv"]]
    paginas += [(f"investigacion/proyectos/{p['id']}.html", "proyecto-investigacion.html", p["nombre_oficial"], f"{p['codigo']}: proyecto de investigación de la Sede del Caribe, a cargo de {p['responsable']}.",
                 {"p": p, "g": g}) for g in c["programas_inv"] for p in g["proyectos"]]

    indice, congo = [], []
    for salida, plantilla, titulo, desc, extra in paginas:
        prof = salida.count("/")
        raiz = "../" * prof
        texto = env.get_template(plantilla).render(pagina=salida, raiz=raiz, titulo=titulo, descripcion=desc, **c, **extra)
        texto = re.sub(r'(assets/(?:css|js)/[\w.-]+\.(?:css|js))"', rf'\1?v={version}"', texto)
        destino = DIST / salida
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(texto, encoding="utf-8")
        if salida != "404.html":
            m = re.search(r"<main[^>]*>(.*)</main>", texto, re.S)
            indice.append({"t": titulo, "u": salida, "x": texto_plano(m.group(1) if m else texto)[:4000]})
            if salida not in ("index.html", "agenda.html", "directorio.html"):  # esas dos salen del índice, fila por fila
                congo.append({"t": titulo, "u": salida, "s": secciones_congo(m.group(1) if m else texto)})
    for u in c["unidades"]:  # direcciones viejas de las unidades repetidas: llevan a la página que sí existe
        if u.get("enlace"):
            destino = DIST / "unidades" / f"{u['id']}.html"
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_text(f'<!doctype html><html lang="es"><meta charset="utf-8"><title>{html.escape(u["nombre"])}</title><meta name="robots" content="noindex">'
                               f'<meta http-equiv="refresh" content="0; url=../{u["enlace"]}"><link rel="canonical" href="../{u["enlace"]}">'
                               f'<p>Esta página cambió de lugar: <a href="../{u["enlace"]}">{html.escape(u["nombre"])}</a>.</p></html>', encoding="utf-8")
    for e in c["eventos"]:
        indice.append({"t": e["titulo"], "u": f"agenda.html#{e['id']}", "x": f"{fecha_larga(e['f'])} {e.get('lugar', '')} {e.get('descripcion', '')}"})
    for g, filas in c["directorio"].items():
        for f in filas:
            indice.append({"t": f"{f['oficina']} (ext. {f['extension']})", "u": "directorio.html", "x": f"{g} {f['edificio']} {f['correo']}"})

    (DIST / "assets/js/indice.js").write_text("window.INDICE=" + json.dumps(indice, ensure_ascii=False) + ";", encoding="utf-8")
    # el congo lee las páginas completas de aquí; el índice del buscador las recorta a 4000 caracteres
    (DIST / "congo").mkdir(exist_ok=True)
    # catálogos armados desde los datos (lista de carreras, plan de estudios y cursos, unidades…): ver congo_catalogos.py
    congo += catalogos_congo(c, fecha_larga)
    (DIST / "congo/paginas.json").write_text(json.dumps(congo, ensure_ascii=False), encoding="utf-8")
    (DIST / "agenda.ics").write_text(ics(c["eventos"], sitio), encoding="utf-8")
    (DIST / "noticias.xml").write_text(rss(c["noticias"], sitio), encoding="utf-8")
    shutil.copy(SRC / "rss.xsl", DIST / "noticias.xsl")   # cómo se ve el feed al abrirlo en un navegador
    base = sitio["base_url"].rstrip("/")
    urls = "".join(f"<url><loc>{base}/{s if s != 'index.html' else ''}</loc><lastmod>{HOY}</lastmod></url>" for s, *_ in paginas if s != "404.html")
    (DIST / "sin-conexion.json").write_text(json.dumps(paquete_sin_conexion(version), ensure_ascii=False), encoding="utf-8")
    (DIST / "sw.js").write_text((SRC / "sw.js").read_text(encoding="utf-8").replace("__VERSION__", version), encoding="utf-8")
    (DIST / "sitemap.xml").write_text(f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>', encoding="utf-8")
    # La vista previa no debe aparecer en buscadores: el sitio oficial será sedecaribe.ucr.ac.cr
    robots = "User-agent: *\nDisallow: /\n" if VISTA_PREVIA else f"User-agent: *\nAllow: /\nSitemap: {base}/sitemap.xml\n"
    (DIST / "robots.txt").write_text(robots, encoding="utf-8")
    (DIST / "estado.json").write_text(json.dumps({"compilado": AHORA.isoformat(timespec="seconds"), "origen": origen,
                                                  "noticias": len(c["noticias"]), "eventos": len(c["eventos"]), "avisos": len(c["avisos"])},
                                                 ensure_ascii=False), encoding="utf-8")
    print(f"Listo: {len(paginas)} páginas, contenido desde {origen}, {len(c['noticias'])} noticias, "
          f"{len(c['eventos'])} actividades, {len(c['avisos'])} avisos activos.")

    if "--servir" in sys.argv:
        import functools, http.server, socketserver
        h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(DIST))
        with socketserver.TCPServer(("", 8000), h) as srv:
            print("Sirviendo en http://localhost:8000")
            srv.serve_forever()


if __name__ == "__main__":
    main()
