#!/usr/bin/env python3
"""Genera la maqueta 3D del campus a partir del croquis oficial «Distribución de Aulas».

Uso:
    python3 herramientas/campus3d.py croquis.pdf [satelite.png]

Con la captura satelital de Google Maps (la del celular, sin girar), los árboles se colocan donde la
foto muestra copa de árbol; sin ella, se toman los dibujos de árboles del croquis. La captura no se
guarda en el repositorio (es imagen de Google): solo las posiciones que salen de ella.

Necesita poppler (pdftoppm), OpenCV y Pillow. Produce:
    src/data/campus3d.json            edificios (contorno en metros, pisos), árboles y extensión del terreno
    src/assets/img/campus-suelo.webp  textura del terreno: zacate, calles, carretera y pista

El croquis es esquemático, no un plano a escala: la maqueta sirve para orientarse, no para medir.
Los edificios se definen a mano sobre el croquis (centro, largo, ancho y giro, en píxeles del croquis
rasterizado a 55 ppp); calles, carretera y árboles se leen de los colores del dibujo.
"""
import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

import relieve

RAIZ = Path(__file__).resolve().parent.parent
ESCALA = 0.25            # metros por píxel del croquis (aprox.: el gimnasio queda de ~49 x 38 m)
Z_CERCA_CALLE = -95.2        # cerca al borde sur de la calle interna que sale a la ruta 32 (oeste de la calle de la Biblioteca)
X_PARED_PORTON = -59.6       # pared que sostiene el portón de esa calle, junto a la calle que baja a la entrada
ORIGEN = (1200, 1500)    # píxel del croquis que queda en el centro de la maqueta
RECORTE = (0, 850, 2165, 3248)   # zona del croquis que es mapa (sin títulos ni leyendas)
PISO = 4.2               # altura de un piso, en metros
ALERO = 1.4              # vuelo del alero, en metros
PENDIENTE = 0.32         # altura del techo por metro de medio ancho (cuatro aguas)

# Elementos que no salen en el croquis, ubicados con Google Maps y las fotos (píxeles del croquis)
PICNIC = {"centro": (1688, 1598), "radio": 64}      # área de picnic y juegos frente al CIUB y las residencias
PUENTE = {"centro": (1540, 1478), "largo": 46}      # puente de la calle interna sobre la quebrada, al sur del gimnasio
# parqueo asfaltado al costado de la piscina que da al gimnasio (fotos), entre la malla y la calle
# Medidas tomadas de la vista satelital (en metros, en el marco de la piscina: u al este, v al sur);
# el borde este se recorta para que no se meta en la calle del croquis
PARQUEO = {"u": (14.5, 37.0), "v": (-21.0, 15.0), "divisor": -8.0}   # (anotaciones) más largo hacia el sur y hacia la piscina
# (anotaciones) la piscina con su deck, malla, baños y vestidores va 5 m al este y 1,5 m al sur de donde estaba,
# para dejar espacio libre (con mesas) entre ella y las aulas, y entre la malla y el adoquín del norte
PISCINA_RECT = (1453, 1310, 60, 109, 15)


def piscina_a_px(u, v):
    cx, cy, _, _, g = PISCINA_RECT
    c, s_ = math.cos(math.radians(g)), math.sin(math.radians(g))
    return cx + (c * u - s_ * v) / ESCALA, cy + (s_ * u + c * v) / ESCALA
PLANTA = {"centro": (1523, 1573), "giro": -68.7}        # planta de tratamiento, al oeste de la calle, pasando el puente
# (anotaciones) más cerca de la calle de residencias, en el zacate entre la calle y donde estaba
PLANTA_ARBOLES = {"centro": (1486, 1566)}            # donde estaba: el despeje de árboles sigue ahí (ver arriba)

# Numeración publicada (por zonas, edificios primero). Aquí adentro los edificios conservan el número del
# croquis oficial (1–18) y los lugares agregados, el número con que se crearon (19–37); al escribir
# campus3d.json se pasa a la numeración publicada, la misma de la pestaña «lugares» y de las carpetas de Drive.
NUMERACION = {"1": 1, "2": 2, "3": 3, "4": 4, "24": 5, "25": 6, "27": 7, "34": 8, "35": 9, "36": 10, "37": 11, "5": 12, "6": 13, "7": 14, "8": 15, "9": 16, "10": 17, "26": 18, "28": 19, "29": 20, "30": 21, "31": 22, "33": 23, "11": 24, "12": 25, "13": 26, "14": 27, "15": 28, "32": 29, "16": 30, "17": 31, "18": 32, "20": 33, "21": 34, "22": 35, "23": 36, "19": 37}
NUMERACION = {int(k): v for k, v in NUMERACION.items()}

# Aulas y dependencias de cada edificio, tal como las detalla el croquis oficial o la Sede (número del croquis). Cada grupo
# es un piso (sin nombre si el edificio es de uno); cada espacio, [nombre, uso o detalle].
DEPENDENCIAS = {
    1: [{"piso": None, "espacios": [["Aula 1", None], ["Aula 2", None], ["Aula 3", None], ["Aula 4", None],
                                    ["Aula 5", "Laboratorio de Cómputo 1"], ["Aula 6", None], ["Aula 7", None], ["Servicios sanitarios", None]]}],
    2: [{"piso": None, "espacios": [["Recepción", None], ["Registro", None], ["Becas", None], ["OAF", None], ["Acción Social", None],
                                    ["Vida Estudiantil", None], ["Oficinas", "Psicología y Trabajo Social"],
                                    ["Coordinación de Administración", None], ["Dirección", None]]}],
    # (la Sede) Coordinación de Docencia: el croquis no la detalla
    4: [{"piso": None, "espacios": [["Coordinación de Docencia", None], ["Audiovisuales", None], ["Tecnologías de la Información", None],
                                    ["Sala de Profesores", None]]}],
    7: [{"piso": None, "espacios": [["Aula 8", None], ["Aula 9", None], ["Aula 10", None], ["Aula 11", None], ["Aula 12", None]]}],
    8: [{"piso": None, "espacios": [["Aula 13", "Coordinaciones de carrera"], ["Aula 14", "Laboratorio de Química"], ["Aula 15", "Laboratorio de Cómputo 2"],
                                    ["Aula 16", None], ["Aula 17", None]]}],
    9: [{"piso": None, "espacios": [["Oficinas administrativas", None], ["Consultorio Médico", None], ["Consultorio Odontológico", None]]}],
    12: [{"piso": "Piso 1", "espacios": [["Aula 18", None], ["Aula 19", None], ["Aula 20", "Laboratorio de Cómputo 3"]]},
         {"piso": "Piso 2", "espacios": [["Aula 21", None], ["Aula 22", None], ["Aula 23", None]]}],
    13: [{"piso": "Piso 1", "espacios": [["Laboratorio de Ingeniería Química", None], ["Simulador de Navegación", None]]},
         {"piso": "Piso 2", "espacios": [["Orientación", None], ["Aula 24", "Laboratorio de Cómputo 4"], ["Laboratorio de Física", None], ["Otros simuladores", None]]}],
}

# Edificios: número del croquis, forma y pisos. rect = (cx, cy, largo, ancho, giro en grados, horario)
EDIFICIOS = [
    # 1 y 2 (anotaciones de la Sede): los baños ocupan el extremo noroeste de cada uno; el 1 queda más alto
    # que el 2, y entre los dos hay una escalera y una rampa para sillas de ruedas que suben hacia el 1
    # 1 y 2 (fotos): un piso, alero ancho verde lima, techo de lámina verde agua, corredor con columnas celestes.
    # El 1 queda en lo alto de un talud, unos 3,5 m sobre el 2; los une una escalera larga techada y una rampa
    # techada (Ley 7600) que bajan por el talud. Los baños están en el extremo noroeste de cada uno.
    {"id": 1, "rect": (466, 1759, 175, 56, 49), "pisos": 1,
     "estilo": {"banos": {"extremo": -1, "fraccion": 0.21}, "loma": 3.5, "techo": "#7fae9f", "fascia": "#9acd3c",
                "alero": 2.6, "pendiente": 0.16, "columnas": "#8ec3e6"}},
    {"id": 2, "rect": (601, 1753, 215, 52, 51), "pisos": 1,
     # (talud_suelo) terreno emparejado solo bajo su huella real (no la caja alineada a los ejes) y con talud corto: si no,
     # tapaba el bajo de la soda y la escalera
     "estilo": {"talud_suelo": 5.0, "banos": {"extremo": -1, "fraccion": 0.2}, "techo": "#7fae9f", "fascia": "#9acd3c",
                "alero": 2.6, "pendiente": 0.16, "columnas": "#8ec3e6"}},
    # Soda y comedor: más al este de lo que marca el croquis, pasando la punta sureste del 2 (anotaciones)
    # Soda (fotos): columnas de concreto a la vista, celosías celestes, techo verde agua a cuatro aguas; está en
    # un bajo, con un talud de zacate alrededor
    # (anotaciones, nov. 2026) 6 m más corta del lado del edificio 2, que no choque con él (la punta noreste queda igual)
    # (anotaciones, nov. 2026) corrida 2 m hacia la isla (al noreste), con la escalera, el lastre y el techito de la entrada
    {"id": 3, "rect": (760.54, 1813.42, 66, 70, -39), "pisos": 1,
     # (fotos, nov. 2026) entrada donde llega el pasillo 10 (cara noroeste) y puerta hacia el comedor (cara noreste)
     "estilo": {"techo": "#7fae9f", "ventanas": "celeste", "alero": 1.6, "hundido": 1.6,
                "soda": {"entrada": [-0.63, -0.78], "p_entrada": [-116.2, 72.11], "puerta": [0.78, -0.63]}}},
    # Coordinación de Docencia (fotos): hexágono con corredor perimetral de columnas azules y alero celeste,
    # techo verde agua en pirámide con una linternilla de ventanas arriba
    # (anotaciones) más atrás de lo que marca el croquis, lejos del pasillo 27, con su propio pasillo techado
    # (fotos, nov. 2026) paredes blancas con ventanas de reja negra (sin la banda de celosía), columnas cuadradas
    # celestes y corredor de concreto con guía táctil amarilla. `docencia`: la puerta de vidrio con su rótulo y el
    # Punto Verde donde llega el pasillo techado, y en la cara de la ventanilla el ventanal de reja con la
    # ventanilla de atención, avisos, dispensador de agua, mueble de madera y banca (ver docencia() en recorrido.js)
    {"id": 4, "hex": (672, 1490, 36), "pisos": 1,
     "estilo": {"techo": "#6fa596", "fascia": "#a9d4ef", "alero": 2.8, "columnas": "#4a8cc4", "columnas_cuadradas": True,
                "sin_columnas": [[-125.24, -10.3]],   # (anotaciones) la que quedaba frente a la banca de la cara noreste
                "linterna_hex": True, "ventanas": "ninguna", "piso_corredor": "#c4c3bd",
                "docencia": {"puerta": [0.5, 0.87], "ventanilla": [1, 0], "casilleros": [0.5, -0.87]}}},
    # Auditorio (fotos): blanco, franja alta de paneles grises, losa de techo muy volada sobre columnas de
    # acero en V, mural de cerámica hacia la calle y parasoles celestes junto a la puerta lateral
    # (fotos y anotaciones) más atrás que en el croquis: entre la fachada del mural y la calle hay una plaza
    {"id": 5, "rect": (989, 1292, 100, 100, 34), "pisos": 1, "alto": 7.5,
     "estilo": {"forma_techo": "plano", "techo": "#d9dcdf", "ventanas": "ninguna", "moderno": True}},
    # Entrada (fotos de la portada): pórtico blanco de losa delgada, caseta, rótulo de concreto y astas
    {"id": 6, "rect": (1049, 1131, 97, 20, -3), "pisos": 1, "alto": 3.4,
     "estilo": {"forma_techo": "plano", "techo": "#f4f5f6", "entrada": True}},
    # 7, 8 y 9: entre uno y otro hay zonas verdes con mesas de picnic, más anchas que en el croquis
    # 7, 8 y 9 (fotos): alineados entre sí (mismos extremos) y sin que el alero del 9 se meta en la calle; un piso, paredes blancas, ventanas corridas con rejas, techo bajo a dos aguas con alero
    # ancho (verde oscuro en 8 y 9, verde lima en 7) y corredores con columnas celestes
    # (anotaciones) entre el camino de la entrada y las puntas oeste de 7, 8 y 9 hay una zona verde: las aulas
    # se acortan 7 m de ese lado (28 px; el centro se corre 14 px a lo largo) y el extremo este queda igual
    {"id": 7, "rect": (1281.94, 1364.34, 139, 55, 5.5), "pisos": 1,
     "estilo": {"forma_techo": "dos_aguas", "pendiente": 0.14, "alero": 2.6, "techo": "#5d8a72", "fascia": "#9acd3c", "columnas": "#8ec3e6"}},
    {"id": 8, "rect": (1281.94, 1265.34, 139, 55, 5.5), "pisos": 1,
     "estilo": {"forma_techo": "dos_aguas", "pendiente": 0.14, "alero": 2.6, "techo": "#4f7d63", "fascia": "#1f6b4a", "columnas": "#8ec3e6"}},
    {"id": 9, "rect": (1281.94, 1166.34, 139, 55, 5.5), "pisos": 1,
     "estilo": {"forma_techo": "dos_aguas", "pendiente": 0.14, "alero": 2.6, "techo": "#4f7d63", "fascia": "#1f6b4a", "columnas": "#8ec3e6"}},
    {"id": 10, "rect": (1453, 1310, 60, 109, 15), "pisos": 0, "tipo": "piscina"},
    # Biblioteca (fotos): un piso, lámina verde, cuerpo central más alto, torrecita de ventilación,
    # ventanales corridos y zócalo azul claro
    # (anotaciones) la biblioteca es más grande: un cuerpo ancho hacia la ruta 32 y otro más angosto hacia la calle
    {"id": 11, "rect": (1510, 1113, 128, 78, -6), "rect_arboles": (1510, 1113, 128, 78, -6),
     "alas": [(1516.6, 1061.5, 174.9, 81.8, -6), (1523.2, 1120.6, 86.2, 53.6, -6)], "pisos": 1, "linterna": 0.55,
     # (anotaciones y fotos) la puerta de entrada va en la esquina entre los dos cuerpos, bajo un alero blanco, y el
     # mural de mosaico en la pared del cuerpo ancho que da al oeste
     "estilo": {"techo": "#5f9a58", "zocalo": "#a9d4ef", "ventanas": "vidrio", "cupula": True,
                "puerta_biblioteca": {"cerca": [88.5, -98.0], "frente": [0, 1]}, "mural_mosaico": {"frente": [-1, 0]}}},
    # 12 y 13 (fotos): el edificio nuevo de dos pisos. Aulas con losa plana volada, galerías y escaleras
    # exteriores; laboratorios con techo de una sola agua, ventanales verdes y parasoles curvos blancos.
    # (anotaciones) las aulas 18 a 23 siguen hacia el oeste hasta cerca de la biblioteca
    # (anotaciones) corrido unos 7 m al norte, hacia la cerca de la ruta 32
    # (anotaciones) 25 y 26 corridos 2,4 m al norte, hacia la cerca de la ruta 32
    {"id": 12, "rect": (1703.5, 1035.2, 173, 39, -2), "rect_arboles": (1726, 1072, 128, 39, -2), "pisos": 2,
     # (anotaciones) balcones con baranda en la punta este, la que da a los laboratorios, en los dos pisos
     # (anotaciones y foto) pasillo con baranda de tubos en los dos pisos del frente sur, abierto donde llega la
     # pasarela que lo une con 26
     "estilo": {"forma_techo": "plano", "galeria": {"aberturas": [[168.0, -111.9, 3.2]], "cerrar_oeste": True, "barandas_abajo": [127.6, 134.6],
                                                   # (anotaciones) la segunda y tercera columna desde el oeste, corridas
                                                   "mover_postes": [[132.2, 133.9], [137.0, 140.4]],
                                                   # (anotaciones) sin la columna junto a la escalera
                                                   "quitar_postes": [141.9, 151.1],
                                                   # (anotaciones) sin baranda abajo donde llega la entrada asfaltada
                                                   "abrir_abajo": [[126.5, 134.5]],
                                                   # (anotaciones y fotos) escalera en U del primer al segundo piso
                                                   "escalera": 138.6}, "techo": "#dcdfe2",
                "balcones": {"frente": [1, 0], "unir_galeria": True}}},
    # (anotaciones) recto (sin giro) y algo más grande, donde lo marcó la Sede
    # (anotaciones) corrido 3,4 m al oeste, donde lo marcó la Sede, y unido a 25 por una pasarela en cada piso
    # (anotaciones) 26 m de largo: el lado oeste queda donde estaba y el este se recorta
    {"id": 13, "rect": (1768.4, 1122.4, 104, 60, 0), "rect_arboles": (1786, 1130, 113, 51, -10), "pisos": 2,
     # (anotaciones) los parasoles van en la punta este: tres paneles anchos, casi de suelo a techo
     "estilo": {"forma_techo": "una_agua", "parasoles": True, "parasoles_frente": [1, 0], "parasoles_n": 3,
                "ventanas": "vidrio_verde", "techo": "#d6dadd",
                # (anotaciones y fotos) la fachada sur, frente al gimnasio, con el paso y la torre blanca
                "fachada_26": {"frente": [0, 1], "paso_x": 168.0},
                # (anotaciones y foto) la cara oeste: velas de lamas arriba y ventanales abajo
                "oeste_26": True}},
    # Gimnasio (fotos): nave alta con techo de cuatro aguas de lámina verde y linternilla de ventilación,
    # viga perimetral de concreto sobre columnas que forma un corredor abierto, paredes blancas con franja celeste
    # (anotaciones) recto y corrido al sureste, donde lo marcó la Sede
    {"id": 14, "rect": (1703.2, 1316.0, 151, 196, 0), "rect_arboles": (1689, 1292, 151, 196, 12.5), "pisos": 1, "alto": 9, "linterna": 0.6,
     "estilo": {"techo": "#8db38a", "corredor": True, "franja": "#4fa8e8", "rotulo": [-1, 0],
                # (anotaciones y fotos, nov. 2026) el rótulo una crujía más al norte; en la punta, bajo el corredor, el
                # gimnasio de pesas (malla azul, rack, bicicletas, sacos de boxeo, banca, puerta del promotor deportivo)
                "rotulo_t": 0.26, "pesas": [0.0, 0.15],
                # (fotos) la entrada, en la punta norte de la misma fachada, con el rótulo UCR adentro
                "entrada_gim": [0.8, 1.0],
                # (anotaciones, nov. 2026) entre la entrada y las pesas, bajo el corredor: una bodeguita contra la
                # pared y otro rótulo UCR igual al de la entrada; en el zacate de enfrente, máquinas de ejercicio azules
                "bodega_gim": [0.43, 0.55], "rotulos_t": [0.375], "maquinas_gim": [0.2, 0.4, 6.5]}},
    # Bodega de Acción Social (foto): casita blanca de techo a dos aguas gris oscuro con alero blanco y portón negro
    {"id": 15, "rect": (1770, 1450, 59, 41, 0), "pisos": 1, "alto": 3.4,
     # (anotaciones) la entrada (el portón) está en la fachada oeste, la que da a la calle que viene del gimnasio
     "estilo": {"forma_techo": "dos_aguas", "techo": "#4a5056", "ventanas": "ninguna", "porton": "#2b2f33", "porton_frente": [-1, 0]}},
    # Residencias: barra doblada del croquis, en dos alas; en la foto, techo de dos niveles con linternilla
    # el ala sur del croquis llega hasta la carretera: se acorta y se corre hacia adentro para que quede
    # dentro de la cerca, como en el campus real
    {"id": 16, "alas": [(1700, 1840, 200, 74, 81), (1742, 1960, 120, 66, 46)], "pisos": 2, "linterna": 0.42,
     "estilo": {"techo": "#66756b"}},
    {"id": 17, "rect": (1816, 1795, 63, 92, -11), "pisos": 1, "estilo": {"techo": "#66756b"}},
    # Laboratorio de Investigación (fotos): un piso sobre un talud, paredes gris claro con paneles blancos,
    # ventanas verticales con marco gris, techo casi plano con alero muy ancho, escalera y rampa al frente
    # a lo largo de la calle (que aquí corre casi de norte a sur, al este), con la escalera hacia la calle
    {"id": 18, "rect": (1560, 1826, 54, 30, 82), "pisos": 1, "alto": 3.6, "frente_calle": True,
     "estilo": {"forma_techo": "una_agua", "techo": "#9ea5aa", "pared": "#d6d9dc", "ventanas": "vidrio", "talud": 1.8}},
]


# Ensanche del mapa: el croquis deja muy poco espacio entre los edificios 7-9 y la piscina (los baños no caben)
# y entre la piscina y la calle del este (el parqueo real mide unos 20 m). Se abren dos franjas verticales
# en el croquis; todo lo que queda al este se corre. Las franjas pasan por zonas sin edificios.
ENSANCHES = [(1345, 1365, 40), (1498, 1520, 52)]   # (desde x, hasta x, cuánto se abre, en píxeles del croquis)
ENSANCHE_TOTAL = sum(d for *_, d in ENSANCHES)


def _rampa(t):
    t = min(max(t, 0.0), 1.0)
    return t * t * (3 - 2 * t)


def ensanchar(x):
    """Coordenada x del croquis original → x del croquis ensanchado."""
    return x + sum(d * _rampa((x - a) / (b - a)) for a, b, d in ENSANCHES)


_TABLA = np.array([ensanchar(x) for x in np.arange(0, 2600, 0.25)])


def angostar(xw):
    """Inversa de ensanchar (la función es creciente)."""
    return float(np.interp(xw, _TABLA, np.arange(0, 2600, 0.25)))


def ensanchar_constantes():
    for e in EDIFICIOS:
        for k_ in ("rect", "rect_arboles"):
            if k_ in e:
                cx, cy, *rest = e[k_]; e[k_] = (ensanchar(cx), cy, *rest)
        if "alas" in e:
            e["alas"] = [(ensanchar(cx), cy, *rest) for cx, cy, *rest in e["alas"]]
        if "hex" in e:
            cx, cy, rr = e["hex"]; e["hex"] = (ensanchar(cx), cy, rr)
        if "poli" in e:
            e["poli"] = [(ensanchar(x), y) for x, y in e["poli"]]
    global PISCINA_RECT, RECORTE
    PISCINA_RECT = (ensanchar(PISCINA_RECT[0]), *PISCINA_RECT[1:])
    for d in (PICNIC, PUENTE, PLANTA, PLANTA_ARBOLES):
        x, y = d["centro"]; d["centro"] = (int(round(ensanchar(x))), y)
    RECORTE = (RECORTE[0], RECORTE[1], RECORTE[2] + ENSANCHE_TOTAL, RECORTE[3])


def ensanchar_imagen(img):
    h, w = img.shape[:2]
    mapa_x = np.array([angostar(xw) for xw in range(w + ENSANCHE_TOTAL)], np.float32)
    mapa_x = np.tile(mapa_x, (h, 1))
    mapa_y = np.tile(np.arange(h, dtype=np.float32)[:, None], (1, w + ENSANCHE_TOTAL))
    return cv2.remap(img.astype(np.uint8), mapa_x, mapa_y, cv2.INTER_NEAREST, borderMode=cv2.BORDER_REPLICATE)


def marco(id_, u, v):
    """Punto en el marco de un edificio: u a lo largo (sentido del giro), v hacia el lado izquierdo
    (para 1 y 2: u hacia el sureste, v hacia el noreste). En píxeles del croquis."""
    cx, cy, _, _, g = next(e for e in EDIFICIOS if e["id"] == id_)["rect"]
    c, s = math.cos(math.radians(g)), math.sin(math.radians(g))
    return (cx + c * u + s * v, cy + s * u - c * v)


# Lugares sin edificio que marcó la Sede sobre la maqueta (capturas anotadas). Píxeles del croquis original;
# los que dependen de las calles se calculan en main().
PUENTE_PEATONAL_X = 1775          # sobre la ruta 32, al norte de los edificios 12 y 13
# parqueos del administrativo (mapa de Google): zona verde (m de la maqueta) que separa el parqueo del 34, junto
# al 2, del parqueo del 25, donde llega la calle: una lengua de zacate frente a la mitad sureste de la fila del 34
# que se abre hacia afuera. Trazada sobre el mapa de Google y llevada a la maqueta con la fila del 34 y el 25.
VERDE_PARQUEOS = [(-72.5, 17.4), (-82.6, 20.9), (-87.5, 22.3), (-92.9, 23.3), (-96.9, 25.6), (-97.1, 30.4),
                  (-93.6, 35.7), (-95.0, 38.6), (-103.3, 42.2), (-108.4, 41.9), (-115.5, 34.8), (-120.0, 31.0),
                  (-123.4, 30.7), (-127.9, 32.5), (-131.3, 34.7), (-131.4, 37.5), (-123.7, 45.0), (-123.5, 48.3),
                  (-130.0, 51.9), (-136.2, 54.9), (-146.4, 59.2), (-131.8, 75.4), (-50.9, 41.3)]
CENTRO_P25 = (-106.9, 35.2)   # (mapa) los cuatro espacios están en el parqueo donde entra la calle
# isla frente a la entrada (foto): zacate hasta esta distancia (m) al norte del centro del pórtico; más allá, adoquín
ISLA_ENTRADA = {"zacate_hasta": 18.3}
CASETA_GUARDA = (1045, 1197)      # en la isla de zacate entre las calles, al sur de la entrada
BANO_MINIAUDITORIO = (925, 1361)  # al suroeste del auditorio, entre él y el sendero
# sendero techado que sube desde la calle (cerca del paso de la quebrada) hasta la explanada
# (anotaciones) el tramo de abajo sale de la calle más al este y sube derecho hasta donde el sendero da la vuelta
# Los árboles se colocan con números al azar que dependen de qué puntos quedan libres: si cambia un despeje, se
# reacomodan todos. Por eso el despeje para los árboles sigue usando la posición anterior de lo que se movió
# (SENDERO_ANTERIOR, PLANTA_ARBOLES, baño de Docencia) y lo nuevo se despeja quitando árboles al final (despejar_post).
SENDERO_ANTERIOR = [(948, 1466), (912, 1439), (883, 1417), (863, 1384), (862, 1351), (878, 1317), (908, 1283),
                    (934, 1245), (945, 1212), (925, 1188), (899, 1157), (887, 1141)]
SENDERO_EXPLANADA = [(974, 1443), (922, 1401), (868, 1339), (878, 1317), (908, 1283),
                     (934, 1245), (945, 1212), (925, 1188), (899, 1157), (887, 1141)]
# (anotaciones) la quebrada, aguas arriba de la alcantarilla de la calle de entrada (19): viene del oeste, por el sur
# de la explanada y al norte de Docencia, y baja al norte hasta la alcantarilla. En metros de la maqueta
QUEBRADA_ARRIBA = [(-170.0, -51.5), (-155.0, -47.5), (-140.0, -42.8), (-125.0, -37.4), (-112.0, -33.0), (-100.0, -31.0),
                   (-91.0, -29.6), (-84.5, -26.0), (-79.0, -18.0), (-75.5, -9.0), (-73.5, -1.0)]
# (anotaciones) zonas llanas (m de la maqueta, sobre REFERENCIA): el relieve del plano se empareja ahí. La entrada
# (calles, caseta del guarda, pórtico y el frente del auditorio), la carretera frente a la entrada, la orilla de la
# quebrada entre la piscina y el puente, el puente, y el área de picnic de residencias, al nivel de la calle
NIVEL_ENTRADA = 1.5
LLANOS = [
    {"pol": [(-20.0, -29.0), (-28.0, -28.5), (-42.0, -37.0), (-49.0, -59.0), (-57.5, -74.0), (-57.0, -87.0),
             (-52.0, -106.0), (-30.0, -112.0), (-20.0, -104.0), (-19.0, -60.0)], "nivel": NIVEL_ENTRADA, "suave": 8.0},
    {"pol": [(-60.3, -103.3), (-75.1, -93.1), (-97.7, -97.7), (-119.1, -98.1), (-109.3, -118.5), (-90.6, -129.3),
             (-67.9, -128.1), (-50.0, -124.0), (-40.0, -112.0)], "nivel": NIVEL_ENTRADA, "suave": 22.0},
    {"pol": [(82.1, -15.8), (78.1, -26.6), (87.0, -30.2), (102.7, -23.1), (108.0, -15.3), (106.7, -7.7), (96.6, -8.6)],
     "nivel": 0.0, "suave": 8.0},
    {"pol": [(103.0, -17.0), (117.0, -17.0), (118.5, 6.0), (104.0, 6.0)], "nivel": 0.0, "suave": 8.0},
    # (anotaciones) el zacate y la calle entre el parqueo de la piscina, la calle de la bodega y la orilla
    {"pol": [(88.5, -32.8), (94.8, -39.5), (105.1, -44.9), (122.2, -43.5), (129.5, -36.2), (126.8, -20.4),
             (111.6, -6.9), (101.3, -8.0), (93.2, -9.1), (83.8, -11.9), (83.4, -18.0)], "nivel": 0.0, "suave": 6.0},
    # (anotaciones) la bodega de Acción Social, su calle y el zacate de alrededor, llanos al nivel de la calle
    {"pol": [(110.0, -27.0), (178.0, -27.0), (178.0, -0.6), (164.0, 0.6), (148.0, 0.6), (132.0, -2.4), (124.0, -4.9),
             (116.0, -7.6), (110.0, -9.0)], "nivel": 0.0, "suave": 4.0},
    # (anotaciones) entre las dos mallas al este del puente la quebrada corre en su cauce, sin la cañada honda del
    # plano: las orillas quedan llanas un metro abajo de la calle y el cauce se excava ahí
    {"pol": [(117.0, -5.0), (124.0, -2.3), (132.0, 0.2), (140.0, 2.4), (148.0, 3.2), (156.0, 3.7), (164.0, 3.2),
             (172.0, 2.4), (180.0, 1.2), (188.0, 0.0), (196.0, -1.0), (209.0, -1.4), (264.0, -6.0), (264.0, 12.0),
             (209.0, 17.0), (180.0, 21.3), (169.0, 16.0), (157.8, 11.0), (144.1, 9.4), (133.7, 8.8), (122.0, 7.9),
             (117.5, 2.0), (116.5, -1.5)], "nivel": -0.3, "suave": 5.0},
    # (anotaciones) el zacate de las mesas y el toldo, entre la acera y la quebrada, llano al nivel de la acera
    {"pol": [(70.0, -24.5), (90.0, -23.0), (91.0, -16.0), (70.0, -16.0)], "nivel": 0.0, "suave": 3.0},
    # (anotaciones) frente a los edificios 25 y 26, entre ellos y la calle, todo llano (con los dos edificios)
    {"pol": [(125.5, -123.0), (182.0, -125.0), (182.0, -84.5), (125.5, -84.5)], "nivel": -0.7, "suave": 5.0},
    # (anotaciones) sin pared entre la quebrada y el picnic: el zacate sube parejo desde la malla
    {"pol": [(120.0, 18.0), (133.7, 19.0), (144.0, 19.5), (157.8, 21.0), (169.0, 26.0), (181.0, 31.5), (183.0, 33.5),
             (174.0, 42.0), (164.0, 52.0), (149.0, 54.0), (129.0, 53.0), (126.0, 40.0), (123.0, 25.0), (121.0, 20.0)],
     # (anotaciones) sube parejo hacia residencias: de la calle junto a la quebrada hasta cerca del nivel de los edificios
     "nivel": 2.2, "rampa": [(140.0, 20.0), 2.2, (148.0, 52.0), 6.0], "suave": 10.0},
    # (anotaciones, nov. 2026) la soda y el comedor van en un bajo; la escalera del final del parqueo baja a él
    # (anotaciones, nov. 2026) el asfalto del parqueo frente a la soda (techado, los tres espacios y el descanso de la
    # escalera) va llano, al nivel del parqueo; el bajo empieza a 1 m de su orilla
    {"pol": [(-148.53, 40.12), (-138.43, 55.37), (-132.86, 51.89), (-121.49, 42.10), (-129.4, 32.36), (-138.62, 32.1)], "nivel": 3.6, "suave": 0.8},   # (anotaciones) llano hasta la orilla del asfalto, al nivel del arranque de la escalera
    # (anotaciones, nov. 2026) la cuña entre los tres espacios y el parqueo 6 es asfalto, llana como el resto del parqueo
    {"pol": [(-129.4, 32.36), (-122.01, 41.49), (-109.64, 41.28), (-113.41, 36.61), (-116.5, 27.0), (-127.5, 27.5)], "nivel": 3.6, "suave": 1.0},
    # (anotaciones) desde la escalera, el pasillo hasta la soda y detrás de la soda y el comedor
    # (anotaciones, nov. 2026) 1,8 m bajo el parqueo (la altura de la escalera): todo el zacate entre el parqueo, el
    # comedor y el pasillo 10, a 1 m de la orilla del asfalto;
    # junto a la escalera la orilla pasa por su pie, para que el descanso de concreto quede a nivel del parqueo
    {"pol": [(-136.26, 60.04), (-137.2, 56.8), (-132.16, 52.74), (-119.80, 42.34), (-109.3, 42.4), (-99.6, 35.0), (-96.0, 46.0), (-87.0, 65.0), (-91.0, 82.0), (-100.0, 98.0), (-114.0, 106.0), (-130.0, 96.0), (-123.04, 76.37)],
     "nivel": 1.6, "suave": 0.4},
    # (anotaciones) junto a la escalera el asfalto llega llano hasta el último escalón y el talud cae enseguida, bajo los escalones
    # (anotaciones, nov. 2026) sin rampa bajo la escalera: en celular la malla gruesa hacía un hueco en el asfalto a su lado

    # (anotaciones, nov. 2026) el asfalto arriba de la escalera, del lado del techado, va a nivel del parqueo (ahí se
    # hundía): va al final para que el bajo no lo tape
    {"pol": [(-139.26, 50.32), (-136.3, 53.97), (-133.93, 52.05), (-136.89, 48.4)], "nivel": 3.6, "suave": 0.1},
]
# (anotaciones) al este del puente de residencias la quebrada va poco honda entre las dos mallas: sin zanja
CAUCE_SOMERO = [{"x": (112.0, 178.0), "hondo": 1.1, "rampa": 9.0}]
# explanada (anotaciones): todo el zacate abierto dentro de la vuelta del sendero, que la delimita al este
# la explanada es la cima del cerro emparejada: es parte del relieve (plataforma a nivel), sin taludes propios.
# El sendero que llega a ella sigue el terreno, que a lo largo del sendero sube parejo desde la plaza del auditorio
ALTO_EXPLANADA = 0.0
CIMA_SENDERO = (945, 1212)   # punto del sendero donde ya llegó arriba
EXPLANADA = [(910, 1240), (840, 1362), (794, 1353), (722, 1302), (676, 1254), (702, 1186), (745, 1136), (796, 1147), (885, 1201)]


def contornos_px(e):
    return [rect_contorno(*al) for al in e["alas"]] if "alas" in e else [contorno(e)]


def contornos_arboles(e):
    """Forma con que se despejan los árboles: la anterior si el edificio cambió (ver SENDERO_ANTERIOR)."""
    return [rect_contorno(*e["rect_arboles"])] if "rect_arboles" in e else contornos_px(e)


def rasterizar(pdf):
    with tempfile.TemporaryDirectory() as t:
        subprocess.run(["pdftoppm", "-r", "55", "-png", "-singlefile", str(pdf), f"{t}/c"], check=True)
        return cv2.cvtColor(cv2.imread(f"{t}/c.png"), cv2.COLOR_BGR2RGB)


def a_metros(x, y):
    return [round((x - ORIGEN[0]) * ESCALA, 2), round((y - ORIGEN[1]) * ESCALA, 2)]


def contorno(e):
    if "hex" in e:
        cx, cy, r = e["hex"]
        return [(cx + r * math.cos(math.radians(30 + 60 * i)), cy + r * math.sin(math.radians(30 + 60 * i))) for i in range(6)]
    cx, cy, l, a, g = e["rect"]
    c, s = math.cos(math.radians(g)), math.sin(math.radians(g))
    return [(cx + c * dx * l / 2 - s * dy * a / 2, cy + s * dx * l / 2 + c * dy * a / 2) for dx, dy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]


def rect_contorno(cx, cy, l, a, g):
    return contorno({"rect": (cx, cy, l, a, g)})


def a_local(cx, cz, g):
    """Convierte coordenadas locales (u a lo largo, v a lo ancho, en metros) a la maqueta."""
    c, s = math.cos(math.radians(g)), math.sin(math.radians(g))
    return lambda u, v, y: [round(cx + c * u - s * v, 2), round(y, 2), round(cz + s * u + c * v, 2)]


def techo_cuatro_aguas(cx, cz, largo, ancho, g, base, alero=ALERO, pendiente=PENDIENTE):
    """Triángulos de un techo de cuatro aguas sobre un rectángulo (en metros). Si es cuadrado, queda en pirámide."""
    a, b = largo / 2 + alero, ancho / 2 + alero
    p = a_local(cx, cz, g)
    if a >= b:
        h = b * pendiente
        r = a - b
        e = [p(-a, -b, base), p(a, -b, base), p(a, b, base), p(-a, b, base)]
        c1, c2 = p(-r, 0, base + h), p(r, 0, base + h)
        caras = [(e[0], e[1], c2), (e[0], c2, c1), (e[2], e[3], c1), (e[2], c1, c2), (e[1], e[2], c2), (e[3], e[0], c1)]
    else:
        h = a * pendiente
        r = b - a
        e = [p(-a, -b, base), p(a, -b, base), p(a, b, base), p(-a, b, base)]
        c1, c2 = p(0, -r, base + h), p(0, r, base + h)
        caras = [(e[1], e[2], c2), (e[1], c2, c1), (e[3], e[0], c1), (e[3], c1, c2), (e[0], e[1], c1), (e[2], e[3], c2)]
    return [v for t in caras for v in t], base + h


def techo_dos_aguas(cx, cz, largo, ancho, g, base, alero=1.2, pendiente=0.36):
    """Techo a dos aguas: cumbrera a lo largo del lado mayor y dos frontones."""
    a, b = largo / 2 + alero, ancho / 2 + alero
    p = a_local(cx, cz, g)
    h = b * pendiente
    e = [p(-a, -b, base), p(a, -b, base), p(a, b, base), p(-a, b, base)]
    c1, c2 = p(-a, 0, base + h), p(a, 0, base + h)
    caras = [(e[0], e[1], c2), (e[0], c2, c1), (e[2], e[3], c1), (e[2], c1, c2), (e[1], e[2], c2), (e[3], e[0], c1)]
    return [v for t in caras for v in t], base + h


def techo_una_agua(cx, cz, largo, ancho, g, base, alero=1.8, subida=None):
    """Techo de una sola agua: plano inclinado, más alto en el lado norte (−v)."""
    a, b = largo / 2 + alero, ancho / 2 + alero
    subida = subida if subida is not None else ancho * 0.14
    p = a_local(cx, cz, g)
    e = [p(-a, -b, base + subida), p(a, -b, base + subida), p(a, b, base), p(-a, b, base)]
    return [v for t in ((e[0], e[1], e[2]), (e[0], e[2], e[3])) for v in t], base + subida


def techo_piramide(cx, cz, radio, base, lados=6):
    h = radio * 0.42
    borde = [[round(cx + (radio + ALERO) * math.cos(math.radians(30 + 360 / lados * i)), 2), base,
              round(cz + (radio + ALERO) * math.sin(math.radians(30 + 360 / lados * i)), 2)] for i in range(lados)]
    cima = [cx, round(base + h, 2), cz]
    return [v for i in range(lados) for v in (borde[i], borde[(i + 1) % lados], cima)], base + h


def volumenes(e, alto):
    """Volúmenes (paredes) y techo de un edificio, en metros."""
    vol, techo, cumbre = [], [], alto
    if e.get("tipo") == "piscina":
        return [{"contorno": [a_metros(x, y) for x, y in contorno(e)], "desde": 0, "alto": 0.5}], [], 0.5
    est = e.get("estilo", {})
    if "hex" in e:
        cx, cy, rr = e["hex"]
        vol.append({"contorno": [a_metros(x, y) for x, y in contorno(e)], "desde": 0, "alto": alto})
        m = a_metros(cx, cy)
        techo, cumbre = techo_piramide(m[0], m[1], rr * ESCALA + est.get("alero", ALERO) - ALERO, alto)
        return vol, techo, cumbre
    for (cx, cy, l, a, g) in e.get("alas") or [e["rect"]]:
        vol.append({"contorno": [a_metros(x, y) for x, y in rect_contorno(cx, cy, l, a, g)], "desde": 0, "alto": alto})
        m = a_metros(cx, cy)
        L, W = l * ESCALA, a * ESCALA
        if e.get("linterna"):
            # techo bajo, y encima una linternilla con ventanas corridas y su propio techo de cuatro aguas
            t, _ = techo_cuatro_aguas(m[0], m[1], L, W, g, alto, pendiente=0.22)
            techo += t
            k = float(e["linterna"])
            lc = rect_contorno(cx, cy, l * 0.78, a * k, g)
            alto_l = W / 2 * 0.22 * 0.85 + 2.2
            vol.append({"contorno": [a_metros(x, y) for x, y in lc], "desde": alto, "alto": alto_l, "linterna": True})
            t, c = techo_cuatro_aguas(m[0], m[1], L * 0.78, W * k, g, alto + alto_l, alero=0.9)
            techo += t
            cumbre = max(cumbre, c)
        elif e.get("estilo", {}).get("forma_techo") == "plano":
            cumbre = max(cumbre, alto + 0.6)   # la losa volada la dibuja la maqueta
        elif e.get("estilo", {}).get("forma_techo") == "dos_aguas":
            t, c = techo_dos_aguas(m[0], m[1], L, W, g, alto, alero=est.get("alero", 1.2), pendiente=est.get("pendiente", 0.36))
            techo += t
            cumbre = max(cumbre, c)
        elif e.get("estilo", {}).get("forma_techo") == "una_agua":
            t, c = techo_una_agua(m[0], m[1], L, W, g, alto + 0.6, alero=2.2, subida=W * 0.05)
            techo += t
            cumbre = max(cumbre, c)
        else:
            t, c = techo_cuatro_aguas(m[0], m[1], L, W, g, alto, alero=est.get("alero", ALERO),
                                      pendiente=est.get("pendiente", 0.2 if L * W > 900 else PENDIENTE))
            techo += t
            cumbre = max(cumbre, c)
    return vol, techo, cumbre


# Captura de Google Maps (celular, 1344 px de ancho) → croquis: ajuste afín con seis puntos comunes
# (biblioteca, piscina, gimnasio, residencias, oficinas y centro de la pista), error menor a 9 m.
SAT_ANCHO = 672
SAT_A_CROQUIS = np.array([[2.5708, -0.4783, 668.36], [0.4804, 2.7018, -251.56]])
SAT_VALIDA = (440, 1240)      # franja de la captura sin la barra de búsqueda ni el panel inferior
SAT_BOTONES = [(570, 1050, 672, 1245)]   # botones de ubicación y rutas de la app


def arboles_satelitales(ruta, rng, prohibido):
    im = cv2.imread(str(ruta))
    im = cv2.resize(im, (SAT_ANCHO, round(im.shape[0] * SAT_ANCHO / im.shape[1])), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(cv2.GaussianBlur(im, (0, 0), 2), cv2.COLOR_BGR2HSV).astype(int)
    copa = (hsv[..., 2] < 85) & (hsv[..., 1] > 55) & (im[..., 1].astype(int) >= im[..., 2].astype(int))
    copa = cv2.morphologyEx(copa.astype(np.uint8), cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    valida = np.zeros_like(copa)
    valida[SAT_VALIDA[0]:SAT_VALIDA[1]] = 1
    for x0, y0, x1, y1 in SAT_BOTONES:
        valida[y0:y1, x0:x1] = 0
    inversa = cv2.invertAffineTransform(SAT_A_CROQUIS)

    def a_sat(x, y):
        return inversa @ np.array([angostar(x), y, 1.0])   # la captura satelital calza con el croquis original

    def cubre(x, y):
        sx, sy = a_sat(x, y)
        return 0 <= sx < copa.shape[1] and 0 <= sy < copa.shape[0] and valida[int(sy), int(sx)]

    x0, y0, x1, y1 = RECORTE
    paso = 54   # ≈ 13,5 m entre árboles
    salida = []
    for yy in range(y0 + 20, y1 - 20, paso):
        for xx in range(x0 + 20 + (paso // 2 if (yy // paso) % 2 else 0), x1 - 20, paso):
            x, y = xx + rng.uniform(-16, 16), yy + rng.uniform(-16, 16)
            if not (0 <= x < prohibido.shape[1] and 0 <= y < prohibido.shape[0]) or prohibido[int(y), int(x)]:
                continue
            sx, sy = a_sat(x, y)
            if not cubre(x, y) or not copa[int(sy), int(sx)]:
                continue
            salida.append({"p": a_metros(x, y), "r": round(rng.uniform(4.6, 7.2), 2), "palma": bool(rng.random() < 0.06)})
    return {"arboles": salida, "cubre": cubre}


def junto_calle(puntos, d, calles):
    """Corre cada punto hasta que quede a d píxeles del borde de la calle (para pasillos que la acompañan)."""
    D = cv2.distanceTransform((calles == 0).astype(np.uint8), cv2.DIST_L2, 5)
    gx, gy = cv2.Sobel(D, cv2.CV_32F, 1, 0, ksize=5), cv2.Sobel(D, cv2.CV_32F, 0, 1, ksize=5)
    salida = []
    for x, y in puntos:
        for _ in range(30):
            xi, yi = int(round(x)), int(round(y))
            g = np.array([gx[yi, xi], gy[yi, xi]]); n = float(np.linalg.norm(g)) or 1.0
            paso = d - float(D[yi, xi])
            x += 0.6 * paso * g[0] / n; y += 0.6 * paso * g[1] / n
        salida.append((x, y))
    return salida


def suavizar(puntos, vueltas=2):
    """Esquinas redondeadas (Chaikin) y puntos cada ~4 m, para que el techo del pasillo siga la curva."""
    p = np.array(puntos, float)
    for _ in range(vueltas):
        q = [p[0]]
        for a, b in zip(p[:-1], p[1:]):
            q += [0.75 * a + 0.25 * b, 0.25 * a + 0.75 * b]
        q.append(p[-1]); p = np.array(q)
    d = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(p, axis=0).T))])
    n = max(2, int(round(d[-1] / 16)) + 1)
    t = np.linspace(0, d[-1], n)
    return list(zip(np.interp(t, d, p[:, 0]), np.interp(t, d, p[:, 1])))


def techado34_(u, v, px=False):
    """Punto en el marco del parqueo techado 34 (metros desde su centro): u a lo largo hacia la soda, v hacia la isla."""
    cx_, cz_ = a_metros(*marco(2, -32.8, 81))
    c_, s_ = math.cos(math.radians(51)), math.sin(math.radians(51))
    x_, z_ = cx_ + c_ * u + s_ * v, cz_ + s_ * u - c_ * v
    return (x_ / ESCALA + ORIGEN[0], z_ / ESCALA + ORIGEN[1]) if px else (x_, z_)


def lugares_nuevos(calles, quebrada, lejos_carretera, y_ruta32):
    """Elementos sin edificio (pasillos techados, casetas, parqueos, etc.) y las máscaras para pintarlos
    en el suelo y para que no les caigan árboles encima. Todo sale en metros para la maqueta."""
    forma = calles.shape
    asfalto, lastre, claro, despejar, claro_plaza, calles_extra, despejar_post = (np.zeros(forma, np.uint8) for _ in range(7))
    rayas = np.zeros((forma[0] * 2, forma[1] * 2), np.uint8)   # al doble, para líneas finas
    elem = []
    M = lambda pts: [a_metros(float(x), float(y)) for x, y in pts]

    def pasillo(pts, id_=None, ancho=2.6, techo=True, cruces=(), subida=0.0, cima=None, limpiar=None, cortar_en_calle=True, baranda=True, rasante_recta=False, sin_baranda_tras_calle=False):
        pts = suavizar(pts)
        largo_ = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(np.array(pts), axis=0).T))])
        # sube parejo hasta el punto «cima» (o hasta el final) y de ahí sigue plano
        fin_ = largo_[int(np.argmin([math.dist(q, cima) for q in pts]))] if cima else largo_[-1]
        alturas = [round(float(subida * min(1.0, d / fin_)), 2) for d in largo_] if subida else []
        cv2.polylines(despejar if limpiar is None else limpiar, [np.array(pts, np.int32)], False, 1, 34)
        en_calle = [bool(calles[int(y), int(x)]) and cortar_en_calle for x, y in pts]   # donde cruza una calle no lleva losa, columnas ni techo
        elem.append({"tipo": "pasillo", "id": id_, "puntos": M(pts), "ancho": ancho, "techo": techo, "en_calle": en_calle, "alturas": alturas,
                     "cruces": [M([c])[0] for c in cruces], **({} if baranda else {"baranda": False}), **({"rasante_recta": rasante_recta} if rasante_recta else {}),
                     # baranda solo hasta donde cruza la calle (los tramos de después no tienen)
                     **({"baranda_hasta": en_calle.index(True)} if sin_baranda_tras_calle and True in en_calle else {})})
        return pts

    def caja(id_, tipo, p, giro, largo, ancho, limpiar=None, **extra):
        cv2.fillPoly(despejar if limpiar is None else limpiar, [np.array(rect_contorno(p[0], p[1], largo / ESCALA + 56, ancho / ESCALA + 56, giro), np.int32)], 1)
        elem.append({"tipo": tipo, "id": id_, "p": a_metros(*p), "giro": round(math.radians(giro), 3), "largo": largo, "ancho": ancho, **extra})

    def parqueo(id_, centro, largo, ancho, giro, filas, conexion=None, techado=False, techado_desde=0, postes=True, espacio=2.6, talud=None):
        """Parqueo asfaltado (largo x ancho en metros); filas = [(z del centro de la fila, fondo)] en metros,
        z medido hacia la izquierda del giro (como v en marco)."""
        cx, cy = centro
        cv2.fillPoly(asfalto, [np.array(rect_contorno(cx, cy, largo / ESCALA, ancho / ESCALA, giro), np.int32)], 255)
        cv2.fillPoly(despejar, [np.array(rect_contorno(cx, cy, largo / ESCALA + 24, ancho / ESCALA + 24, giro), np.int32)], 1)
        c, s = math.cos(math.radians(giro)), math.sin(math.radians(giro))
        pt = lambda u, v: (cx + (c * u + s * v) / ESCALA, cy + (s * u - c * v) / ESCALA)
        doble = lambda a, b: cv2.line(rayas, tuple(int(k * 2) for k in pt(*a)), tuple(int(k * 2) for k in pt(*b)), 255, 2)
        espacios = []
        for z, fondo in filas:
            n = int((largo - 1.5) // espacio)
            u0 = -n * espacio / 2
            for i in range(n + 1):
                doble((u0 + i * espacio, z - fondo / 2), (u0 + i * espacio, z + fondo / 2))
            espacios.append({"z": z, "fondo": fondo, "n": n})
        if conexion:   # entrada de asfalto desde la calle
            cv2.line(asfalto, tuple(int(k) for k in conexion[0]), tuple(int(k) for k in conexion[1]), 255, 22)
        elem.append({"tipo": "parqueo", "id": id_, "centro": a_metros(cx, cy), "largo": largo, "ancho": ancho,
                     "giro": round(math.radians(giro), 3), "filas": espacios, "techado": techado, "techado_desde": techado_desde, "postes": postes,
                     **({"espacio": espacio} if espacio != 2.6 else {}), **({"talud": talud} if talud else {})})

    # --- pasillos techados (anotaciones): de la entrada bajan por el lado sureste de la calle (26), cruzan la
    # quebrada junto a la calle y siguen hacia el edificio administrativo (27) hasta la punta de la calle, donde
    # arranca el pasillo que va pegado al 2 hasta la soda (36). Otro pasillo une la calle con la punta oeste del 7
    # y uno más corre por el lado este de 7, 8 y 9.
    tramo26 = junto_calle([(1150, 1250), (1132, 1305), (1100, 1358), (1064, 1410), (1012, 1462), (962, 1508)], 15, calles)
    pasillo(tramo26, 26)
    # (anotaciones) el tramo norte, junto a la calle y frente a las puntas de 7, 8 y 9, es una acera sin techo;
    # el techo empieza donde llega el pasillo del 7
    p26 = elem[-1]
    k26 = next(i for i, (x, z) in enumerate(p26["puntos"]) if z > -31)
    elem.append({"tipo": "acera", "id": None, "puntos": p26["puntos"][:k26 + 1], "ancho": 2.4})
    for clave in ("puntos", "en_calle"):
        p26[clave] = p26[clave][k26:]
    if p26["alturas"]:
        p26["alturas"] = p26["alturas"][k26:]
    # (fotos, nov. 2026) llega hasta la puerta de la soda. (anotaciones) corrido 3 m hacia el parqueo (v 47 -> 59),
    # para que entre él y el edificio 2 quepan el busto, las mesas de concreto y la entrada a Registro; sale de la
    # unión con el pasillo 7 en una curva suave (anotaciones: sin quiebres); (fotos) termina uniéndose de lado al techito
    p10 = pasillo([marco(2, -100, 47), marco(2, -93, 47.5), marco(2, -84, 51.5), marco(2, -75, 56.5), marco(2, -64, 59), marco(2, 15, 59), marco(2, 28, 61), marco(2, 40, 67), marco(2, 50, 77)], 36,
                  cortar_en_calle=False)   # la diagonal del inicio roza el asfalto del parqueo: va completa
    A2, d2, n2 = (-161.61, 38.27), (0.629, 0.777), (0.777, -0.629)   # esquina noroeste del 2, a lo largo, hacia el pasillo
    franja = lambda u, v=4.75: [round(A2[0] + d2[0] * u + n2[0] * v, 2), round(A2[1] + d2[1] * u + n2[1] * v, 2)]
    # (fotos) entrada a Registro, Becas y demás: un paso bajo el edificio 2 cerca de su punta noroeste, con un techito
    # de lámina sobre postes azules que lo une con este pasillo
    elem.append({"tipo": "entrada_registro", "id": None, "p": franja(8.0, 0.0), "giro": round(math.atan2(-d2[1], d2[0]), 3), "largo": 6.95})
    # (anotaciones) el busto y las mesas de concreto, más hacia la soda, en el zacate entre el corredor y el pasillo
    elem.append({"tipo": "busto", "id": None, "p": franja(19.0), "giro": round(math.atan2(n2[0], n2[1]), 3)})
    elem.append({"tipo": "pollitos", "id": None, "puntos": [franja(u) for u in (25.0, 31.5, 38.0)], "giro": round(math.atan2(-d2[1], d2[0]), 3)})
    a_px_ = lambda x, z: (int(round(x / ESCALA + ORIGEN[0])), int(round(z / ESCALA + ORIGEN[1])))
    for u in (8.0, 19.0, 25.0, 31.5, 38.0):
        cv2.circle(despejar, a_px_(*franja(u)), int(2.4 / ESCALA), 1, -1)
    # (anotaciones) la acera del pasillo al toldo del comedor se quitó: no existe
    # (anotaciones, nov. 2026) la escalera arranca en la orilla del asfalto y baja el talud hasta el bajo, en línea con el
    # techito, que llega hasta su pie (sin el descanso de concreto)
    # (fotos de la Sede, nov. 2026) desde el parqueo: un descanso de concreto lavado a nivel del parqueo, una escalera
    # corta que baja hacia la soda con una baranda azul en U en medio, y un camino de lastre que llega a la punta del
    # techito. El techito es un pasillo propio que va a la soda; el pasillo 10 llega en curva y se le une de lado. Del
    # lado del parqueo, el pasillo 10 lleva un muro bajo de piedra bola con lastre (el talud del parqueo)
    V_ESC = 89   # (anotaciones, nov. 2026) la escalera 1 m más lejos del parqueo preferencial (techado; en 78 quedaba pegada a él); su losa y el arranque del techito van con ella
    elem.append({"tipo": "escalera", "id": None, "p": a_metros(*marco(2, 9.6, V_ESC)), "giro": round(math.radians(51 + 180), 3),   # baja hacia la soda
                 "largo": 3.2, "ancho": 2.4, "alto": 1.3, "techado": False, "pasamanos": "celeste",   # (anotaciones) un solo pasamanos celeste, del lado del pasillo 10
                
                 "arriba_en": a_metros(*marco(2, 0.2, V_ESC)), "abajo_en": a_metros(*marco(2, 15.8, V_ESC))})   # orilla del asfalto y pie del talud
    elem.append({"tipo": "losa", "id": None, "p": a_metros(*marco(2, 18.0, V_ESC)), "giro": round(math.radians(51), 3), "largo": 1.0, "ancho": 1.8, "color": "#9a8f80"})
    pasillo([marco(2, 20, V_ESC), marco(2, 112, 82)], cortar_en_calle=False)   # el techito, hasta la entrada de la soda
    elem.append({"tipo": "muro_piedra", "id": None, "puntos": [a_metros(*marco(2, u, 66.5)) for u in (-60, -30, 0, 12)]})
    union7 = junto_calle([(1080, 1392)], 15, calles)
    pasillo([marco(7, -74, 6), marco(7, -90, 2), (1118, 1374)] + union7)
    # (anotaciones) el pasillo del lado de la piscina termina antes de la esquina sur del 7
    pasillo([marco(9, 84, 38), marco(9, 84, 0), marco(8, 84, 0), marco(7, 84, 0), marco(7, 84, -8)])
    # sendero techado que sube de la calle a la explanada (29), pasando junto al baño del auditorio (31)
    # (fotos) el sendero sube a la explanada entre muros celestes, con baranda gris, y entra a ella por el norte
    pasillo(junto_calle(SENDERO_EXPLANADA[:1], 9, calles) + SENDERO_EXPLANADA[1:] + [(856, 1170)], techo=False, ancho=2.0, subida=ALTO_EXPLANADA,
            cima=CIMA_SENDERO, limpiar=despejar_post)
    # (anotaciones) detrás del auditorio el sendero va en dos tramos rectos: de la esquina del auditorio baja en
    # diagonal hasta la vuelta y de ahí sigue derecho hasta donde dobla para entrar a la explanada
    sen_ = elem[-1]
    i_esq_ = min(range(len(sen_["puntos"])), key=lambda i: math.dist(sen_["puntos"][i], (-81.74, -40.61)))
    nuevos_ = [[-66.0, -72.5], [-80.0, -87.6], [-83.06, -85.25], [-86.0, -82.5]]
    sen_["puntos"] = sen_["puntos"][:i_esq_ + 1] + nuevos_
    sen_["en_calle"] = sen_["en_calle"][:i_esq_ + 1] + [False] * len(nuevos_)
    if sen_["alturas"]:
        sen_["alturas"] = sen_["alturas"][:i_esq_ + 1] + [sen_["alturas"][-1]] * len(nuevos_)
    cv2.polylines(despejar_post, [np.array([(x / ESCALA + ORIGEN[0], z / ESCALA + ORIGEN[1]) for x, z in sen_["puntos"]], np.int32)],
                  False, 1, 34)
    viejo_ = suavizar(junto_calle(SENDERO_ANTERIOR[:1], 9, calles) + SENDERO_ANTERIOR[1:] + [(856, 1170)])
    cv2.polylines(despejar, [np.array(viejo_, np.int32)], False, 1, 34)

    # --- explanada (29): zacate abierto y parejo, sin árboles
    cv2.fillPoly(claro, [np.array(EXPLANADA, np.int32)], 255)
    cv2.fillPoly(despejar, [np.array(EXPLANADA, np.int32)], 1)
    despejar[:] = np.maximum(despejar, cv2.dilate(claro, np.ones((25, 25), np.uint8)) // 255)
    ex = np.array(EXPLANADA, float)
    # (fotos) es una planicie en lo alto, con taludes de zacate, y en ella un higuerón enorme
    elem.append({"tipo": "explanada", "id": 29, "contorno": M(EXPLANADA), "centro": a_metros(*ex.mean(axis=0)), "alto": ALTO_EXPLANADA,
                 "arbol": a_metros(*(ex.mean(axis=0) + (-14, 6)))})

    # --- plaza frente al Auditorio (fotos): concreto con guía táctil, bancas de concreto celeste
    plaza5 = [marco(5, 52, -56), marco(5, 82, -56), marco(5, 82, 56), marco(5, 52, 56)]
    cv2.fillPoly(claro_plaza, [np.array(plaza5, np.int32)], 255)
    cv2.fillPoly(despejar, [np.array(plaza5, np.int32)], 1)
    elem.append({"tipo": "bancas", "id": None, "giro": round(math.radians(34), 3),
                 "puntos": M([marco(5, 70, v) for v in (-40, -14, 12, 38)])})

    # --- casetas y baños
    caja(30, "caseta", CASETA_GUARDA, -25, 3.6, 3.2, alto=2.7, uso="guarda")   # (anotaciones, nov. 2026) más en diagonal
    # pluma roja y blanca junto a la caseta, atravesada en el carril de entrada
    ys_, xs_ = np.nonzero(calles[CASETA_GUARDA[1] - 60:CASETA_GUARDA[1] + 60, CASETA_GUARDA[0] - 60:CASETA_GUARDA[0] + 60])
    k_ = int(np.argmin(np.hypot(xs_ - 60, ys_ - 60)))
    hx, hy = xs_[k_] - 60, ys_[k_] - 60
    elem.append({"tipo": "pluma", "id": None, "p": a_metros(CASETA_GUARDA[0] + hx * 0.8, CASETA_GUARDA[1] + hy * 0.8),
                 "giro": round(math.atan2(hx, hy), 3), "largo": 4.5})
    # baños del Auditorio (31): el ala baja del mismo edificio (fotos), pegada a su cara suroeste, con celosías
    # y entrada propia bajo el alero
    caja(31, "caseta", marco(5, -20, -74), 34, 14.0, 12.0, alto=3.4, uso="ala_moderna")
    # caseta de arriba (37, fotos): torre blanca de dos niveles, cuartos eléctricos abajo y escalera metálica azul
    caja(37, "caseta", marco(2, -157, 0), 51, 5.0, 4.0, alto=2.8, uso="torre", elevada=2.8)
    # baño de Docencia (24): casita crema de techo verde a una agua, justo detrás de la Coordinación (4)
    # (anotaciones) justo detrás de Docencia, del lado contrario a la calle
    # (anotaciones) se corre junto a la esquina noreste de Docencia, con las puertas hacia el edificio
    # (anotaciones, nov. 2026) al norte de Docencia; la cara noreste queda libre para los casilleros y las sillas
    # (anotaciones) frente a la cara noroeste, centrado en ella y paralelo (no en la punta entre dos caras), con las
    # puertas hacia el edificio y una acera que lo une al corredor
    caja(24, "caseta", (643.4, 1440.5), -30, 6.0, 4.5, alto=2.8, uso="banos_crema", limpiar=despejar_post)
    cv2.fillPoly(despejar, [np.array(rect_contorno(684, 1426, 6.0 / ESCALA + 56, 4.5 / ESCALA + 56, -20), np.int32)], 1)   # donde estaba
    # pasillo techado corto que une la puerta de Docencia con el pasillo 27 (anotaciones)
    # (anotaciones) llega hasta el piso del corredor de Docencia, sin el pedazo de zacate que quedaba en medio
    # (anotaciones) llega al corredor al mismo nivel, sin hueco ni encimarse, y sin baranda
    pasillo([(705, 1577), (698.6, 1536.0), (691.8, 1524.3)], baranda=False, rasante_recta=4)   # el último tramo, de frente a la puerta (la guía empata)   # entra medio metro bajo el piso del corredor: empatan sin hueco
    # baño del pabellón 7 (fotos y anotaciones): casita aparte con techo a dos aguas, alero celeste y un mural,
    # pasando el extremo oeste del 7, junto al pasillo techado que llega del camino de la entrada
    # (anotaciones) 2,5 m más al sur: el techo quedaba encima del pasillo que llega del camino de la entrada
    caja(None, "caseta", marco(7, -94, -31), 5.5, 9.0, 6.0, alto=3.0, uso="banos_mural")

    # --- parqueos: frente a Docencia (25) y el administrativo al final de la calle, junto al 2 (34)
    # (anotaciones y fotos) no hay calle hacia el 25: entre el final de la calle, el 25 y el 34 todo es una
    # explanada de asfalto. El 25 tiene cuatro espacios de frente hacia Docencia; el 34, tres espacios techados
    # (carport verde) y el resto del patio con rayas
    c25 = (CENTRO_P25[0] / ESCALA + ORIGEN[0], CENTRO_P25[1] / ESCALA + ORIGEN[1])
    parqueo(25, c25, 11.9, 6.0, -39, [(0.0, 5.0)])
    # (anotaciones) 4,5 m más hacia la isla de zacate, para dejar lugar al pasillo 10 corrido
    c34 = marco(2, -42, 81)
    # (anotaciones, nov. 2026) aquí solo los espacios del techado; los demás van aparte, más hacia la isla y de frente
    # al comedor. La explanada de asfalto sigue con el largo de antes (c34)
    # (anotaciones, nov. 2026) el techado son cuatro espacios amplios (4 m), corrido hacia la soda hasta la escalera
    parqueo(34, marco(2, -32.8, 81), 17.5, 9.5, 51, [(-2.25, 5.0)], techado=4, techado_desde=0, postes=False, espacio=4.0, talud=0.5)
    # (anotaciones) los carros sin techo, pegados (sin separación) a la punta del techado que da a la soda, en fila hacia la isla y de
    # frente al comedor
    # (anotaciones, nov. 2026) solo tres espacios, de frente a la escalera de la soda y a unos 4 m de la punta del techado
    # (en el marco del techado: u a lo largo, desde su centro, hacia la soda; v hacia la isla)
    parqueo(None, techado34_(5.5, 10.0, px=True), 9.5, 6.0, -39, [(0.0, 5.0)], postes="lejos", talud=0.5)   # sin el poste junto al pasillo
    esquinas_ = rect_contorno(c25[0], c25[1], 11.9 / ESCALA + 8, 6.0 / ESCALA + 8, -39) + rect_contorno(c34[0], c34[1], 25.0 / ESCALA + 4, 9.5 / ESCALA + 4, 51)
    esquinas_ += [p_ for p_ in zip(*np.nonzero(calles[1570:1625, 640:830])[::-1])]   # borde de la calle, al norte
    esquinas_ = [(x + 640, y + 1570) if i_ >= 8 else (x, y) for i_, (x, y) in enumerate(esquinas_)]
    plaza = cv2.convexHull(np.array(esquinas_, np.float32)).astype(np.int32)
    cv2.fillPoly(asfalto, [plaza], 255)
    cv2.fillPoly(despejar, [plaza], 1)
    # (mapa de Google) en realidad son dos parqueos separados por zona verde (VERDE_PARQUEOS)
    verde_ = np.array([(x / ESCALA + ORIGEN[0], z / ESCALA + ORIGEN[1]) for x, z in VERDE_PARQUEOS], np.int32)
    for m_ in (asfalto, calles):
        cv2.fillPoly(m_, [verde_], 0)
    # la 33 es el parqueo de la piscina, que ya está modelado

    # --- (fotos) el 1 está en lo alto del talud, unos 3,5 m sobre el 2. Una escalera larga y techada baja del
    # corredor del 1 al vestíbulo del 2, y a su lado una rampa techada (Ley 7600) baja por el talud en dos tramos
    # paralelos a los edificios, con un descanso en la vuelta (pendiente cercana al 8 %)
    # (anotaciones) la escalera va en el extremo noroeste, pasando la punta del 2; la rampa corre pegada al 2
    # desde el otro extremo y, al final, un tramo corto sube atravesando el talud hasta el corredor del 1
    # (anotaciones) la escalera une los dos pabellones: va entre el corredor del 2 y el del 1, en el tramo donde
    # quedan frente a frente, cerca del extremo noroeste. La rampa (Ley 7600) sube en zigzag por el resto del
    # talud: un tramo pegado al 2 hacia el noroeste, un descanso y otro tramo de vuelta pegado al 1
    caja(None, "escalera", marco(2, -97, -54), 141, 8.4, 2.8, alto=3.5, techado=True)   # sube hacia el suroeste, al 1
    for u0, u1, v, base in ((6, -76, -41, 0.0), (-76, 6, -64, 1.75)):
        r0, r1 = marco(2, u0, v), marco(2, u1, v)
        cv2.line(despejar, tuple(int(k) for k in r0), tuple(int(k) for k in r1), 1, 26)
        elem.append({"tipo": "rampa", "id": None, "desde": a_metros(*r0), "hasta": a_metros(*r1), "ancho": 1.8, "alto": 1.75, "base": base, "techado": True})
    elem.append({"tipo": "descanso", "id": None, "p": a_metros(*marco(2, -82, -52.5)), "giro": round(math.radians(51), 3), "largo": 3.0, "ancho": 7.6, "alto": 1.75})
    elem.append({"tipo": "descanso", "id": None, "p": a_metros(*marco(2, 12, -66)), "giro": round(math.radians(51), 3), "largo": 3.0, "ancho": 3.6, "alto": 3.5})

    # --- entrada al Jardín Etnobotánico (35): sendero de lastre desde la punta sureste del 1
    a35, b35 = marco(1, 90, 20), marco(1, 200, 20)
    cv2.line(lastre, tuple(int(k) for k in a35), tuple(int(k) for k in b35), 255, 15)
    cv2.line(despejar, tuple(int(k) for k in a35), tuple(int(k) for k in marco(1, 240, 20)), 1, 70)
    elem.append({"tipo": "jardin", "id": 35, "desde": a_metros(*a35), "hasta": a_metros(*b35)})

    # --- mesas de picnic en las zonas verdes entre 9, 8 y 7, y en la isla de zacate al oeste del 8 y el 9
    mesas = []
    for arriba, abajo in ((9, 8), (8, 7)):
        for u in (-54, -18, 18, 54):
            p, q = marco(arriba, u, -27.5), marco(abajo, u, 27.5)
            mesas.append(((p[0] + q[0]) / 2, (p[1] + q[1]) / 2))
    # (anotaciones) las dos mesas de la isla de zacate frente al pórtico de la entrada se quitaron
    # alrededor de Docencia (4) hay varias mesas redondas de concreto en el zacate (fotos)
    # (anotaciones) las dos mesas al norte de Docencia se quitaron; van cuatro al sur y al este del edificio (abajo)
    # (anotaciones) mesas nuevas: junto al camino de la entrada, al sur de la unión con el pasillo del 7; tres entre
    # el pasillo de las aulas y los baños de la piscina; (anotaciones) tres detrás de la acera, entre ella y la
    # quebrada, pasando el toldo de los vestidores
    nuevas = [[-22.8, -22.2], [45.6, -65.5], [45.6, -60.0], [45.6, -54.5], [85.77, -15.02], [90.04, -13.57], [94.26, -11.92]]
    a_px = lambda x, z: (int(round(x / ESCALA + ORIGEN[0])), int(round(z / ESCALA + ORIGEN[1])))
    for x, z in nuevas:   # sin árboles encima de las mesas nuevas
        cv2.circle(despejar, a_px(x, z), int(4.5 / ESCALA), 1, -1)
    # (anotaciones) las tres de la orilla de la piscina quedaban en el cauce: van en el zacate, entre la acera y la quebrada
    # (anotaciones) las tres entre el pasillo de las aulas y los baños de la piscina se corrieron 3 m al este
    # (anotaciones) las tres de la orilla, junto al toldo de los vestidores, donde la acera ya no pasa
    # (anotaciones, nov. 2026) las tres entre el pasillo y los baños de la piscina, al oeste y al norte, fuera de las
    # máquinas de ejercicio que van pegadas a la pared
    nuevas = nuevas[:1] + [[46.3, -68.5], [46.3, -63.0], [46.3, -57.5]] + [[82.6, -16.8], [87.2, -17.3], [73.2, -17.6]]
    # (anotaciones) tres más en el zacate al oeste de la Biblioteca: dos junto a la cerca y una cerca de la entrada
    nuevas += [[74.1, -118.2], [67.4, -118.5], [75.0, -91.6]]
    for x, z in nuevas[1:4]:
        cv2.circle(despejar_post, a_px(x, z), int(4.5 / ESCALA), 1, -1)
    for x, z in nuevas[4:]:
        cv2.circle(despejar_post, a_px(x, z), int(1.8 / ESCALA), 1, -1)
    # (anotaciones) mesas redondas de concreto alrededor de Docencia (4): al sur, junto al camino techado, y al este,
    # hacia la quebrada; dos quedan bajo la copa de un árbol, que se conserva
    docencia_ = [[-147.0, 20.7], [-131.3, 15.2], [-118.4, 10.7], [-112.7, -8.0]]
    # (anotaciones) mesas entre la calle de la alcantarilla (19) y la quebrada, del lado del pasillo techado
    quebrada_ = [[-27.0, -24.2], [-45.5, 2.9], [-44.8, 18.2], [-62.5, 21.2]]
    for x, z in docencia_ + quebrada_:
        cv2.circle(despejar_post, a_px(x, z), int(1.8 / ESCALA), 1, -1)
    elem.append({"tipo": "mesas", "id": None, "puntos": M(mesas) + nuevas + docencia_ + quebrada_})
    # (anotaciones y revisión) paso de cebra frente al pórtico: cruza las dos calles que rodean la isla de zacate,
    # cada una en ángulo recto (no en diagonal, que lo llevaba debajo del alero del 13), y una acera une los dos
    # cruces por la isla. Del lado oeste llega al zacate frente a la caseta del guarda, con una acera corta hasta
    # el 13; del este, a la acera que baja junto al camino de la entrada
    def cebra_en(x, z, ancho=3.0):
        cx_, cy_ = a_px(x, z)
        R = int(7 / ESCALA)
        yy, xx = np.nonzero(calles[cy_ - R:cy_ + R, cx_ - R:cx_ + R])
        _, vecs_ = np.linalg.eigh(np.cov(np.vstack([xx, yy])))
        rx_, ry_ = vecs_[:, -1]                    # dirección de la calle
        ux_, uz_ = -ry_, rx_                       # el cruce va de lado a lado, en ángulo recto
        ds = np.round(np.arange(-12.0, 12.01, 0.3), 2)
        sobre = [bool(calles[a_px(x + ux_ * d, z + uz_ * d)[::-1]]) for d in ds]
        k0 = min((k for k, s in enumerate(sobre) if s), key=lambda k: abs(ds[k]))   # el asfalto más cercano a la semilla
        ki = k0
        while ki > 0 and sobre[ki - 1]: ki -= 1
        kd = k0
        while kd < len(ds) - 1 and sobre[kd + 1]: kd += 1
        izq, der = float(ds[ki]), float(ds[kd])
        franjas = [[round(x + ux_ * d, 2), round(z + uz_ * d, 2)] for d in np.arange(izq + 0.45, der - 0.2, 0.9)]
        elem.append({"tipo": "cebra", "id": None, "franjas": franjas, "giro": round(math.atan2(ux_, uz_), 3), "ancho": ancho})
        return [round(x + ux_ * (izq - 0.6), 2), round(z + uz_ * (izq - 0.6), 2)], [round(x + ux_ * (der + 0.6), 2), round(z + uz_ * (der + 0.6), 2)]
    oeste_a, oeste_b = cebra_en(-26.1, -82.0)   # (anotaciones, nov. 2026) 2 m más hacia el campus
    este_a, este_b = cebra_en(-12.5, -76.0)
    # (anotaciones) agujas (plumas) como la de la caseta del guarda, que se levantan para dar paso a los vehículos:
    # frente al 12, a la altura de donde la acera llega al pasillo techado, con el poste del lado del 12; y en la
    # calle al este de la caseta del guarda (21), con el poste del lado de la caseta
    for sx_, sz_, ref_ in ((-33.5, -29.0, (-52.75, -52.0)), (-30.0, -78.0, (-38.75, -75.75))):
        cx_, cy_ = a_px(sx_, sz_)
        R = int(7 / ESCALA)
        yy, xx = np.nonzero(calles[cy_ - R:cy_ + R, cx_ - R:cx_ + R])
        _, vecs_ = np.linalg.eigh(np.cov(np.vstack([xx, yy])))
        rx_, ry_ = vecs_[:, -1]
        ux_, uz_ = -ry_, rx_                        # de lado a lado de la calle
        ds = np.round(np.arange(-12.0, 12.01, 0.3), 2)
        sobre = [bool(calles[a_px(sx_ + ux_ * d, sz_ + uz_ * d)[::-1]]) for d in ds]
        k0 = min((k for k, s in enumerate(sobre) if s), key=lambda k: abs(ds[k]))
        ki = k0
        while ki > 0 and sobre[ki - 1]: ki -= 1
        kd = k0
        while kd < len(ds) - 1 and sobre[kd + 1]: kd += 1
        bordes_ = [(float(ds[ki]) - 0.4, 1), (float(ds[kd]) + 0.4, -1)]   # poste 0,4 m afuera del asfalto; s = hacia la calle
        d_p, s_p = min(bordes_, key=lambda b: math.dist((sx_ + ux_ * b[0], sz_ + uz_ * b[0]), ref_))
        elem.append({"tipo": "pluma", "id": None, "p": [round(sx_ + ux_ * d_p, 2), round(sz_ + uz_ * d_p, 2)],
                     "giro": round(math.atan2(ux_ * s_p, uz_ * s_p), 3), "largo": round(float(ds[kd] - ds[ki]) + 0.2, 2)})
    lados_ = sorted([oeste_a, oeste_b], key=lambda q: q[0])        # el extremo de más al oeste llega al zacate del guarda
    isla_ = sorted([este_a, este_b], key=lambda q: q[0])
    # (anotaciones, nov. 2026) la esquina donde la acera de afuera de la malla dobla hacia la isla va redondeada
    esq_ = lados_[1]
    def hacia_(q, d):
        L_ = math.dist(esq_, q); return [esq_[0] + (q[0] - esq_[0]) * d / L_, esq_[1] + (q[1] - esq_[1]) * d / L_]
    p1_, p2_ = hacia_((-13.56, -97.24), 6.5), hacia_(isla_[0], 5.0)   # (anotaciones) curva abierta, no tan cerrada
    curva_ = [[round((1 - t) ** 2 * p1_[0] + 2 * t * (1 - t) * esq_[0] + t * t * p2_[0], 2),
               round((1 - t) ** 2 * p1_[1] + 2 * t * (1 - t) * esq_[1] + t * t * p2_[1], 2)] for t in np.linspace(0, 1, 13)]
    fin47_ = [round(p1_[0], 2), round(p1_[1], 2)]
    elem.append({"tipo": "acera", "id": None, "ancho": 1.8, "puntos": curva_ + [isla_[0]]})          # por la isla
    elem.append({"tipo": "acera", "id": None, "ancho": 1.8, "puntos": [esq_, curva_[6]]})            # del paso de cebra a la curva
    # (anotaciones, nov. 2026) del lado del campus, del portón peatonal de la parada (corrido al oeste con la punta
    # este, ver entrada() en recorrido.js) salen aceras anchas en Y: una a la caseta del guarda y otra por la orilla
    # de la calle, por detrás de la pluma; el paso de cebra llega a esta última
    pie13_ = [-36.4, -87.0]
    elem.append({"tipo": "acera", "id": None, "ancho": 2.6, "puntos": [pie13_, [-36.9, -82.0], [-37.4, -78.4]]})
    elem.append({"tipo": "acera", "id": None, "ancho": 2.2, "puntos": [pie13_, [-33.6, -84.2], [-32.6, -79.2], [-33.2, -75.0], [-33.4, -71.5]]})
    elem.append({"tipo": "acera", "id": None, "ancho": 1.8, "puntos": [lados_[0], [-33.4, -84.4]]})
    # (anotaciones) acera desde la calle del puente hasta la esquina sur del 7, donde llega el pasillo de las aulas.
    # Pasa pegada a la malla de la piscina (a unos 2,4 m), de modo que los vestidores, el toldo y las mesas quedan
    # detrás de ella, del lado de la quebrada (ver vestidores en recorrido.js)
    elem.append({"tipo": "acera", "id": None, "ancho": 1.8,
                 "puntos": [[106.1, -11.8], [103.6, -16.3], [99.8, -18.9], [95.3, -20.2], [90.1, -21.0], [85.7, -21.6],
                            [82.7, -22.5], [80.25, -23.3], [67.24, -25.07], [56.13, -28.04], [51.1, -28.55]]})
    # (anotaciones) del puente a la esquina de la piscina la acera va más al norte, pegada al parqueo
    # (anotaciones) se quitó el último tramo, de la unión con la acera de los baños hasta la esquina sur del 7
    # (anotaciones) acera en la zona verde al norte del 9: sale del pasillo de los extremos de las aulas, bordea la
    # calle de arriba hasta la esquina y baja junto al camino de la entrada hasta la acera que ya estaba; otra
    # corta llega a ella desde el extremo oeste del 9
    elem.append({"tipo": "acera", "id": None, "ancho": 1.8,
                 "puntos": [[42.3, -90.86], [41.0, -93.4], [40.0, -94.6], [31.55, -97.15], [23.1, -99.7], [14.65, -102.25],
                            [6.2, -104.8], [3.8, -103.4], [1.8, -99.5], [-1.4, -95.0], [-3.2, -90.0], [-4.8, -86.0],
                            [-6.1, -82.0], [-7.5, -78.0], [-8.9, -74.0], [-10.1, -70.0], [-11.1, -66.0], [-11.66, -62.19]]})
    elem.append({"tipo": "acera", "id": None, "ancho": 1.8, "puntos": [[2.3, -80.5], [-6.1, -82.0]]})
    # (anotaciones) aceras a los dos lados de la calle que pasa entre la piscina y la Biblioteca: la del lado de la
    # piscina va desde la esquina de la calle que baja al puente hasta la acera que ya salía del pasillo de los
    # extremos de las aulas; la del lado de la Biblioteca, desde pasando la esquina hasta frente al 16. Un paso de
    # cebra las une cerca del extremo oeste
    # (anotaciones) el parqueo de bicicletas y motos se corrió detrás de la acera (ver recorrido.js), así que la del
    # lado de la piscina va de corrido
    elem.append({"tipo": "acera", "id": None, "ancho": 1.8,
                 "puntos": [[115.78, -75.92], [111.91, -75.29], [108.0, -74.76], [104.0, -74.76], [100.0, -75.26],
                            [96.0, -75.26], [92.0, -75.26], [88.0, -75.26], [84.0, -75.26], [80.1, -75.5], [76.11, -75.61],
                            [72.99, -76.99], [69.69, -78.25], [66.41, -79.85], [62.72, -81.44], [60.82, -82.49],
                            [57.51, -84.34], [54.93, -86.06], [51.09, -88.14], [42.3, -90.86]]})
    # (anotaciones) acera corta que une esa acera, junto al paso de cebra, con el pasillo techado de los extremos
    # de las aulas, frente al 9
    elem.append({"tipo": "acera", "id": None, "ancho": 1.8, "puntos": [[56.0, -85.2], [50.0, -81.0], [43.2, -79.0]]})
    # (anotaciones) tramo corto que sigue la acera de los baños de la piscina hasta la acera que bordea la malla
    elem.append({"tipo": "acera", "id": None, "ancho": 1.6, "puntos": [[53.01, -35.32], [51.19, -28.53]]})
    # (anotaciones) la acera en diagonal desde la punta sur del 7 se quitó; un tramo une la esquina de la acera de
    # la piscina con el final del pasillo techado de las aulas
    elem.append({"tipo": "acera", "id": None, "ancho": 1.6, "puntos": [[51.1, -28.55], [42.4, -29.8]]})
    # (anotaciones) acera del lado oeste de la calle de residencias: arranca pasando el portón (33) y llega a un paso
    # de cebra que cruza a la acera del lado de las residencias
    elem.append({"tipo": "acera", "id": None, "ancho": 1.8,
                 "puntos": [[148.42, 145.81], [146.73, 141.92], [145.2, 138.04], [143.57, 133.97],
                            [141.45, 129.87], [138.72, 125.68], [136.16, 121.81], [134.02, 117.92]]})
    elem.append({"tipo": "cebra", "id": None, "giro": -0.95, "ancho": 3.0,
                 "franjas": [[138.53, 114.69], [137.8, 115.21], [137.07, 115.74],
                             [136.33, 116.26], [135.6, 116.79], [134.87, 117.31]]})
    # (anotaciones) acera por la franja de la entrada, por afuera de la malla (del lado del acceso): corre junto a
    # la cerca desde el portón, pasa a la par del portón peatonal y sigue por la isla hasta el paso de cebra del oeste
    elem.append({"tipo": "acera", "id": None, "ancho": 1.4,
                 "puntos": [[-2.93, -112.75], [-4.82, -109.35], [-7.04, -106.05], [-9.53, -102.9],
                            [-11.69, -99.52], [-13.56, -97.24], fin47_]})   # la esquina sigue en curva (arriba)
    # ruedas de tren (fotos): monumento en el zacate entre el parqueo de la piscina y la calle de la Biblioteca
    # (anotaciones) frente al parqueo, más al este y cerca de la acera
    # (anotaciones) corridas al sur y al oeste, al centro del zacate frente a la piscina
    elem.append({"tipo": "ruedas_tren", "id": None, "p": [94.0, -66.0], "giro": 2.88})
    cv2.circle(despejar, a_px(96.4, -70.5), int(6 / ESCALA), 1, -1)
    # (anotaciones) calles nuevas: entrada asfaltada del gimnasio a la Bodega de Acción Social (sin los árboles que
    # había en el camino) y, en la entrada principal, la continuación de la calle hasta el portón (antes zacate)
    def tira_(a, b, wa, wb):
        L_ = math.dist(a, b); ux_, uz_ = (b[0] - a[0]) / L_, (b[1] - a[1]) / L_; nx_, nz_ = -uz_, ux_
        return [(a[0] + nx_ * wa / 2, a[1] + nz_ * wa / 2), (b[0] + nx_ * wb / 2, b[1] + nz_ * wb / 2),
                (b[0] - nx_ * wb / 2, b[1] - nz_ * wb / 2), (a[0] - nx_ * wa / 2, a[1] - nz_ * wa / 2)]
    for pol_ in (tira_((110.5, -16.6), (158.6, -12.5), 6.4, 5.0), [(-2.6, -111.9), (4.12, -115.38), (4.75, -121.8), (-1.6, -121.8)]):
        cv2.fillPoly(calles_extra, [np.array([a_px(x, z) for x, z in pol_], np.int32)], 255)
    # (anotaciones, nov. 2026) frente a la parada techada (13) la calle era una tira angosta: se ensancha hacia el
    # zacate del rótulo, de punta a punta de la parada
    frente13_ = [(-51.0, -97.0), (-24.0, -98.5), (-17.5, -100.6), (-16.4, -103.2), (-24.3, -103.1), (-50.6, -101.6)]   # (anotaciones) sin escalón en la orilla del zacate
    cv2.fillPoly(calles_extra, [np.array([a_px(x, z) for x, z in frente13_], np.int32)], 255)
    cv2.fillPoly(despejar_post, [np.array([a_px(x, z) for x, z in frente13_], np.int32)], 1)
    # (anotaciones, nov. 2026) la calle que sale del portón del carril sigue derecho hacia el frente de la parada,
    # pegada a su punta este: se recorta la punta de la isla de zacate que la dejaba de 2 m
    c13_ = (-37.75, -92.25); d13_ = (0.998, -0.052); n13_ = (-0.052, -0.998)
    ab13_ = lambda a, b: (c13_[0] + d13_[0] * a + n13_[0] * b, c13_[1] + d13_[1] * a + n13_[1] * b)
    paso13_ = [ab13_(7.2, -6.5), ab13_(13.5, -6.5), ab13_(18.6, -1.0), ab13_(19.6, 6.5), ab13_(7.2, 6.5)]
    cv2.fillPoly(calles_extra, [np.array([a_px(x, z) for x, z in paso13_], np.int32)], 255)
    cv2.fillPoly(despejar_post, [np.array([a_px(x, z) for x, z in paso13_], np.int32)], 1)
    # (anotaciones, nov. 2026) suelo blanco (concreto) entre la caseta del guarda y la acera de la orilla de la calle
    blanco21_ = [(-33.0, -83.0), (-36.3, -78.6), (-37.2, -74.5), (-36.6, -70.5), (-32.2, -70.5), (-31.9, -79.0)]
    cv2.fillPoly(claro_plaza, [np.array([a_px(x, z) for x, z in blanco21_], np.int32)], 255)
    cv2.fillPoly(despejar_post, [np.array([a_px(x, z) for x, z in blanco21_], np.int32)], 1)
    # (anotaciones, nov. 2026) la punta de la isla de zacate entre la carretera y la calle interna, frente al portón
    # gris, no termina en escuadra: se redondea con asfalto (es parte de la calle)
    esquina_ = np.zeros_like(calles_extra)
    cv2.rectangle(esquina_, a_px(-59.5, -107.5), a_px(-54.0, -103.0), 255, -1)
    cv2.circle(esquina_, a_px(-59.5, -107.0), int(3.5 / ESCALA), 0, -1)
    cv2.rectangle(esquina_, a_px(-66.0, -110.5), a_px(-59.5, -103.0), 0, -1)
    calles_extra |= esquina_
    # (anotaciones) la calle interna que sale al oeste de la calle de la Biblioteca no terminaba en nada: sigue hasta la ruta 32
    cv2.fillPoly(calles_extra, [np.array([a_px(x, z) for x, z in [(-97.4, -107.0), (-88.5, -107.0), (-88.5, -101.0), (-97.4, -101.0)]], np.int32)], 255)
    cv2.line(despejar, a_px(110.5, -16.6), a_px(158.6, -12.5), 1, int(12 / ESCALA))
    raya_ = lambda a, b: cv2.line(rayas, tuple(int(round(k * 2)) for k in a_px(*a)), tuple(int(round(k * 2)) for k in a_px(*b)), 255, 2)
    # (anotaciones) entrada asfaltada desde la calle hasta las aulas 18 a 23 (25)
    entrada25 = [(127.6, -108.4), (133.6, -108.6), (133.6, -85.0), (127.6, -85.0)]
    cv2.fillPoly(calles_extra, [np.array([a_px(x, z) for x, z in entrada25], np.int32)], 255)
    cv2.fillPoly(despejar_post, [np.array([a_px(x, z) for x, z in entrada25], np.int32)], 1)
    # (anotaciones y fotos) parqueo techado entre la biblioteca y esa entrada: losa de asfalto desde la acera de la
    # calle, tres espacios al fondo bajo un techo de una agua sobre columnas de acero en V (recorrido.js: carport)
    g_c = -6.0
    cu_, su_ = math.cos(math.radians(g_c)), math.sin(math.radians(g_c))
    en_c = lambda u, v: (120.6 + cu_ * u - su_ * v, -93.0 + su_ * u + cu_ * v)   # u a lo largo, v hacia la calle
    losa_c = [en_c(-4.2, -7.7), en_c(4.2, -7.7), en_c(4.2, 7.9), en_c(-4.2, 7.9)]
    # (anotaciones) el parqueo se corrió hacia la calle; entre él y la biblioteca queda zacate (sin árboles nuevos)
    cv2.fillPoly(despejar_post, [np.array([a_px(x, z) for x, z in losa_c], np.int32)], 1)
    losa_c = [en_c(-4.2, -0.9), en_c(4.2, -0.9), en_c(4.2, 7.9), en_c(-4.2, 7.9)]
    cv2.fillPoly(calles_extra, [np.array([a_px(x, z) for x, z in losa_c], np.int32)], 255)
    for u in (-3.9, -1.3, 1.3, 3.9):
        raya_(en_c(u, -0.2), en_c(u, 5.3))
    c_t = en_c(0, 3.0)
    elem.append({"tipo": "carport", "id": None, "p": [round(c_t[0], 2), round(c_t[1], 2)], "giro": round(math.radians(g_c), 3),
                 "largo": 8.4, "fondo": 6.6, "espacios": 3})
    # (anotaciones) pasarela entre el pasillo de 25 y el edificio 26: una abajo y otra techada en el segundo piso,
    # las dos con baranda
    # (anotaciones) parqueo de bicicletas al pie de la escalera de 25, junto a la entrada asfaltada
    elem.append({"tipo": "bicicletas", "id": None, "p": [135.6, -98.6], "largo": 6.4, "ancho": 2.8, "n": 5})
    # (fotos y anotaciones, nov. 2026) Punto Verde UCR en el piso del pasillo techado de Docencia, a la izquierda al
    # llegar a la puerta, con los basureros de frente al centro del pasillo (antes flotaba fuera del pasillo)
    elem.append({"tipo": "punto_verde", "id": None, "p": [-125.57, 12.45], "giro": 1.752})   # (anotaciones) recto, paralelo a la guía amarilla del pasillo   # (anotaciones) dentro del pasillo, más adelante
    # (fotos y anotaciones) parqueo de motos en el asfalto, pegado al pasillo 7 frente a Docencia, de frente al pasillo
    # (fotos, nov. 2026) entre el corredor de Docencia y el baño, el pasillo de cerámica va con el baño (banos_crema)
    elem.append({"tipo": "motos", "id": None, "p": [-140.6, 28.5], "giro": 0.316, "largo": 8.0, "n": 4})
    # (fotos y anotaciones, dic. 2026) centro de acopio de reciclaje junto a la calle de entrada, del lado norte, pasando
    # la quebrada (19): jaula de malla verde con techo arqueado, losa de concreto con cordón amarillo, bolardo y conos
    elem.append({"tipo": "reciclaje", "id": None, "p": [-66.35, -9.64], "giro": 0.621})
    # (anotaciones y fotos) rampa para personas con discapacidad entre 25 y 26, pegada a la cara norte de 26: sube
    # del suelo al oeste, da la vuelta en un descanso y llega al segundo piso de 26 junto a la pasarela
    elem.append({"tipo": "rampa_doble", "id": None, "x_este": 164.6, "x_oeste": 155.0, "z_pared": -101.9, "hacia": -1,
                 "ancho": 1.4, "piso": 4.2, "nivel_de": 26})
    elem.append({"tipo": "pasarela", "id": None, "a": [168.0, -109.4], "b": [168.0, -101.8], "ancho": 3.0, "piso": 4.2,
                 "alto": 8.4, "nivel_de": 25, "abrir_oeste": [5.8, 7.6]})
    # (anotaciones) parqueo de busetas al oeste de la biblioteca, entre la calle y la cerca de la ruta 32: espacios
    # de 4,5 m de frente y 7,5 m de fondo con la trompa hacia la cerca
    t0_, t1_ = (26.0, -116.0), (60.5, -111.1)
    Lt_ = math.dist(t0_, t1_); ut_ = ((t1_[0] - t0_[0]) / Lt_, (t1_[1] - t0_[1]) / Lt_); nt_ = (-ut_[1], ut_[0])
    if nt_[1] < 0: nt_ = (-nt_[0], -nt_[1])   # hacia la calle (al sur)
    busetas = [t0_, t1_, (57.6, -93.0), (54.0, -94.5), (50.0, -96.8), (46.0, -97.5), (42.0, -98.0), (38.0, -98.8),
               (34.0, -100.8), (30.0, -102.5), (26.0, -104.5)]
    cv2.fillPoly(calles_extra, [np.array([a_px(x, z) for x, z in busetas], np.int32)], 255)
    cv2.fillPoly(despejar_post, [np.array([a_px(x, z) for x, z in busetas], np.int32)], 1)
    raya_((t0_[0] + nt_[0] * 0.4, t0_[1] + nt_[1] * 0.4), (t1_[0] + nt_[0] * 0.4 - ut_[0] * 1.5, t1_[1] + nt_[1] * 0.4 - ut_[1] * 1.5))
    for t_ in np.arange(2.0, Lt_ - 1.0, 4.5):
        a_ = (t0_[0] + ut_[0] * t_ + nt_[0] * 0.4, t0_[1] + ut_[1] * t_ + nt_[1] * 0.4)
        raya_(a_, (a_[0] + nt_[0] * 7.5, a_[1] + nt_[1] * 7.5))
    elem.append({"tipo": "acera", "id": None, "ancho": 1.8,
                 "puntos": [[127.42, -86.52], [125.48, -86.38], [121.37, -85.51], [118.17, -84.89], [114.09, -84.28],
                            [109.52, -83.53], [104.0, -83.24], [100.0, -83.24], [96.0, -83.24], [92.0, -83.24], [88.0, -83.49],
                            [84.0, -83.49], [76.38, -85.19], [72.52, -86.49], [69.42, -87.85], [64.87, -89.74],
                            [62.27, -91.82], [59.3, -93.54]]})
    elem.append({"tipo": "cebra", "id": None, "giro": 2.524, "ancho": 3.0,
                 "franjas": [[58.04, -86.15], [58.57, -86.89], [59.09, -87.62], [59.61, -88.36], [60.13, -89.09],
                             [60.65, -89.82]]})
    # (anotaciones) acera frente a las puntas oeste de 16, 15 y 14: sale de la acera corta que llega al extremo oeste
    # del 9 y corre hasta el pasillo techado que une la calle con la punta oeste del 7
    # (anotaciones) pegada a los edificios: corre junto al piso rojo del corredor de cada pabellón y cruza los patios
    elem.append({"tipo": "acera", "id": None, "ancho": 1.8,
                 "puntos": [[-0.57, -80.5], [-0.99, -76.17], [0.8, -69.88], [-0.99, -51.42], [0.8, -45.13], [0.13, -38.2]]})
    # (anotaciones) acera por el lado este de la calle que baja de la entrada por residencias (33) al puente (36),
    # del lado de las residencias; termina antes de la cerca y empata con la acera este del puente
    elem.append({"tipo": "acera", "id": None, "ancho": 1.8,
                 "puntos": [[114.77, -1.05], [116.46, 4.19], [117.91, 8.23], [119.06, 12.14], [120.41, 16.23], [121.67, 20.19],
                            [123.19, 24.21], [124.36, 28.2], [125.81, 32.33], [125.8, 36.0], [126.18, 40.14], [126.55, 44.01],
                            [127.05, 48.0], [127.43, 52.14], [127.8, 56.01], [128.3, 60.0], [129.18, 64.03], [129.39, 68.21],
                            [129.92, 72.08], [130.3, 76.0], [130.8, 80.14], [131.55, 84.0], [132.05, 88.02], [133.06, 92.32],
                            [134.07, 96.24], [135.42, 100.02], [136.39, 104.36], [137.3, 108.22], [138.97, 112.27],
                            [141.53, 116.08], [144.45, 120.09], [147.13, 124.01], [149.7, 128.22], [151.58, 132.12],
                            [153.06, 136.29], [154.68, 140.25], [156.1, 144.31]]})
    # higuerón grande en el patio entre el 8 y el 9 (fotos)
    elem.append({"tipo": "arbol_grande", "id": None, "p": a_metros(*marco(9, -36, -50)), "escala": 1.7})
    # soda (fotos): comedor abierto al costado, con techo a dos aguas sobre columnas azules, y un tanque de agua
    # azul sobre una torre de tubo
    # (fotos y anotaciones, nov. 2026) el comedor llega hasta la pared de la soda: la franja entre los dos (pared a
    # 8,24 m del centro) va techada, con mesas
    caja(None, "comedor", marco(3, 66, 0), -39, 10.0, 16.0, alto=3.2, pared=8.24)
    # (anotaciones) el tanque, en el espacio que dejó la soda más corta, fuera del paso a la entrada
    elem.append({"tipo": "tanque", "id": None, "p": a_metros(*marco(3, -36, 54))})

    # --- portón: el acceso este desde la ruta 32, junto a la entrada principal, está cerrado
    ys, xs = np.nonzero((calles > 0) & (lejos_carretera > 20) & (lejos_carretera < 28))
    sel = (xs > 1120) & (xs < 1250) & (ys < 1130)
    cerca_extra = []
    if sel.any():
        gx_, gy_ = float(xs[sel].mean()), float(ys[sel].mean())
        # el portón va sobre la línea de la cerca, paralelo a la carretera: su frente mira hacia adentro
        sx = cv2.Sobel(lejos_carretera, cv2.CV_32F, 1, 0, ksize=5)[int(gy_), int(gx_)]
        sy = cv2.Sobel(lejos_carretera, cv2.CV_32F, 0, 1, ksize=5)[int(gy_), int(gx_)]
        giro_p = math.atan2(float(sx), float(sy))
        # (revisión) el portón cierra todo el asfalto en la línea de la cerca: se mide la calle de borde a borde a
        # lo largo de las hojas y el portón se centra en ella (antes medía 8,4 m y quedaban 4,5 m de malla sobre el asfalto)
        ux_g, uy_g = math.cos(giro_p), -math.sin(giro_p)
        lado_ = lambda s: next(d for d in range(1, 80) if not calles[int(round(gy_ + s * uy_g * d)), int(round(gx_ + s * ux_g * d))])
        d1_, d2_ = lado_(1), lado_(-1)
        gx_, gy_ = gx_ + ux_g * (d1_ - d2_) / 2, gy_ + uy_g * (d1_ - d2_) / 2
        semi_g = (d1_ + d2_) / 2 * ESCALA
        elem.append({"tipo": "porton", "id": None, "p": a_metros(gx_, gy_), "giro": round(giro_p, 3), "hoja": round(semi_g, 2)})
        # postes del portón (en los bordes del asfalto, 0,3 m afuera): ahí empalma la cerca
        ex, ey = ux_g * (semi_g + 0.3) / ESCALA, uy_g * (semi_g + 0.3) / ESCALA
        postes = sorted([(gx_ + ex, gy_ + ey), (gx_ - ex, gy_ - ey)])   # oeste, este
        # (anotaciones) la cerca baja desde el poste este del portón por el borde este del acceso hasta el pórtico
        # de la entrada; ahí termina en un portón para peatones
        # (revisión) la cerca va por la franja de zacate entre el acceso y la calle interna, sin pisar asfalto: arranca
        # donde empieza esa franja (entre ella y el poste del portón hay asfalto, el de la entrada a la calle interna)
        # y en cada punto se busca el centro de la franja, lo más lejos posible de las dos calles
        lejos_c = cv2.distanceTransform((calles == 0).astype(np.uint8), cv2.DIST_L2, 5)
        # línea marcada (en metros) por la franja de zacate de 1,5 m entre el acceso y la calle interna, hasta el pórtico
        guia_ = np.array([(x / ESCALA + ORIGEN[0], z / ESCALA + ORIGEN[1]) for x, z in
                          [(-2.5, -112.5), (-5.0, -108.0), (-8.0, -103.0), (-10.5, -99.0), (-12.8, -96.2)]], float)
        largo_g = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(guia_, axis=0).T))])
        cerca_extra = []
        for s_ in np.arange(0, largo_g[-1] + 0.1, 4):
            x_, y_ = np.interp(s_, largo_g, guia_[:, 0]), np.interp(s_, largo_g, guia_[:, 1])
            k_ = min(int(np.searchsorted(largo_g, s_, side="right")) - 1, len(guia_) - 2)
            tx_, ty_ = guia_[k_ + 1] - guia_[k_]; n_ = math.hypot(tx_, ty_) or 1
            nx_, ny_ = -ty_ / n_, tx_ / n_
            mejor_ = max((lejos_c[int(round(y_ + ny_ * d)), int(round(x_ + nx_ * d))], -abs(d), d) for d in range(-10, 11))
            mejor_ = (mejor_[0], mejor_[2])
            if mejor_[0] >= 2:   # al menos 0,5 m de zacate a cada lado
                cerca_extra.append((float(x_ + nx_ * mejor_[1]), float(y_ + ny_ * mejor_[1])))
        cerca_extra = [q for i, q in enumerate(cerca_extra) if i == 0 or math.dist(q, cerca_extra[i - 1]) > 2]
        (ax_, ay_), (bx_, by_) = [(float(x), float(y)) for x, y in cerca_extra[-2:]]
        d_ = math.hypot(bx_ - ax_, by_ - ay_) or 1
        ux_, uy_ = (bx_ - ax_) / d_, (by_ - ay_) / d_
        fin_ = (bx_ + ux_ * 1.5 / ESCALA, by_ + uy_ * 1.5 / ESCALA)   # el portón ocupa 1,5 m al final de la cerca
        # (anotaciones, nov. 2026) al final de la malla ya no va el portón verde: la malla sigue junto a la acera hasta
        # el portal peatonal blanco, de frente a la acera y en línea con el portón de la parada (entrada() en recorrido.js)
        cerca_extra.append((-17.92 / ESCALA + ORIGEN[0], -89.04 / ESCALA + ORIGEN[1]))
        next(e for e in elem if e["tipo"] == "porton")["poste_este"] = postes[1]

    # --- paso de la quebrada bajo la calle (28): alcantarilla con cabezales de concreto y paso de cebra
    ys, xs = np.nonzero((calles > 0) & (cv2.dilate(quebrada, np.ones((9, 9), np.uint8)) > 0))
    sel = np.hypot(xs - 905, ys - 1525) < 70
    if sel.any():
        ax_, ay_ = float(xs[sel].mean()), float(ys[sel].mean())
        yc, xc = np.nonzero(calles[int(ay_) - 40:int(ay_) + 40, int(ax_) - 40:int(ax_) + 40])
        vals, vecs = np.linalg.eigh(np.cov(np.vstack([xc, yc])))
        dx_, dy_ = vecs[:, -1]   # dirección de la calle
        anchura = (calles[int(ay_) - 40:int(ay_) + 40, int(ax_) - 40:int(ax_) + 40] > 0).sum() / 80 * ESCALA
        # (fotos) el cruce es una plataforma de concreto rayado de lado a lado de la calle, con guía táctil
        elem.append({"tipo": "alcantarilla", "id": 28, "p": a_metros(ax_, ay_), "giro": round(math.atan2(dx_, dy_), 3), "ancho": round(float(anchura), 2)})
        # 27 (anotaciones): el pasillo de la entrada llega por el lado sureste hasta la alcantarilla, cruza la
        # calle justo encima de ella y sigue derecho por el otro lado hasta empatar con el pasillo de la soda
        nx_, ny_ = -dy_, dx_   # perpendicular a la calle
        if nx_ * 1 + ny_ * 1 < 0:
            nx_, ny_ = -nx_, -ny_   # que apunte al sureste
        lado_se, lado_no = (ax_ + 20 * nx_, ay_ + 20 * ny_), (ax_ - 20 * nx_, ay_ - 20 * ny_)
        norte27 = junto_calle([(860, 1515), (790, 1545), (720, 1570), (655, 1593), (610, 1610), (582, 1628)], 9, calles)
        # (anotaciones, dic. 2026) del cruce hacia Docencia el pasillo no tiene baranda
        pasillo([tramo26[-1], lado_se, lado_no] + norte27 + [marco(2, -100, 47)], 27, sin_baranda_tras_calle=True)
        # (anotaciones, dic. 2026) el paso rayado va en diagonal, de la punta de un pasillo a la del otro: del largo
        # del cruce de la calle, sin montarse sobre los pasillos
        en_ = elem[-1]["en_calle"]
        k0_ = en_.index(True); k1_ = k0_ + 1
        while k1_ < len(en_) and en_[k1_]: k1_ += 1
        alc_ = next(e for e in elem if e["tipo"] == "alcantarilla")
        alc_["extremos"] = [elem[-1]["puntos"][k0_ - 1], elem[-1]["puntos"][k1_]]
        alc_["cabezales"] = False   # (anotaciones, dic. 2026) sin los muros de concreto que salían junto a los pasillos
        alc_["detalles"] = True     # (fotos, dic. 2026) barandas celestes, cordón amarillo, poste de luz y matas en las orillas

    # --- puente peatonal sobre la ruta 32 (32)
    xp = ensanchar(PUENTE_PEATONAL_X)
    yp = y_ruta32(xp)
    pend = y_ruta32(xp + 50) - yp
    giro_calle = math.atan2(50, pend)   # dirección de la carretera en la maqueta (x, z)
    # medio ancho de la carretera: desde el eje, hacia el sur, hasta que se sale del asfalto
    nx_, ny_ = -pend / math.hypot(50, pend), 50 / math.hypot(50, pend)
    semi = next(d for d in range(1, 120) if lejos_carretera[int(yp + ny_ * d), int(xp + nx_ * d)] > 0.5) * ESCALA
    cv2.circle(despejar, (int(xp), int(yp)), 70, 1, -1)
    # (fotos) sin techo; las rampas corren junto a la carretera, fuera de la cerca de la UCR
    elem.append({"tipo": "puente_peatonal", "id": 32, "p": a_metros(xp, yp), "giro": round(giro_calle, 3), "semiancho": round(semi, 2)})
    cv2.circle(despejar_post, PLANTA["centro"], int(12 / ESCALA), 1, -1)
    # (anotaciones) sin el árbol frente al ala de baños del auditorio (22)
    cv2.circle(despejar_post, (int(-50.78 / ESCALA + ORIGEN[0]), int(-24.39 / ESCALA + ORIGEN[1])), int(1.5 / ESCALA), 1, -1)
    # (anotaciones, nov. 2026) aceras que se tocan punta con punta van seguidas, como una sola (sin la unión rara de
    # anchos distintos y losas cortadas, p. ej. la de la calle con el tramo norte del pasillo 26)
    unidas_ = True
    while unidas_:
        unidas_ = False
        aceras_ = [e for e in elem if e["tipo"] == "acera" and len(e["puntos"]) >= 2 and set(e) <= {"tipo", "id", "puntos", "ancho"}]
        for a_ in aceras_:
            b_ = next((b for b in aceras_ if b is not a_ and math.dist(a_["puntos"][-1], b["puntos"][0]) < 0.05), None)
            if b_:
                a_["puntos"] = a_["puntos"] + b_["puntos"][1:]
                a_["ancho"] = min(a_.get("ancho", 1.8), b_.get("ancho", 1.8))
                elem.remove(b_); unidas_ = True
                break
    return elem, {"despejar_post": despejar_post, "calles_extra": calles_extra, "asfalto": asfalto, "rayas": rayas, "lastre": lastre, "claro": claro, "despejar": despejar, "cerca": cerca_extra,
                  "plaza": claro_plaza}


def edificio_json(e):
    alto = 0 if e.get("tipo") == "piscina" else e.get("alto", round(max(e["pisos"], 1) * PISO, 1))
    vol, techo, cumbre = volumenes(e, alto)
    pts = [p for v in vol for p in v["contorno"]]
    centro = [round(sum(p[0] for p in pts) / len(pts), 2), round(sum(p[1] for p in pts) / len(pts), 2)]
    estilo = dict(e.get("estilo", {}))
    if estilo.get("cupula") and "alas" in e:   # la torrecita va sobre la linternilla del primer cuerpo, no en el aire
        _, _, c0 = volumenes({**e, "alas": e["alas"][:1]}, alto)
        estilo["cupula"] = [*a_metros(*e["alas"][0][:2]), round(c0, 2)]
    if "banos" in estilo:   # tramo del extremo que ocupan los baños, y la cara del extremo (para el rótulo)
        cx, cy, l, a, g = e["rect"]
        b, c_, s_ = estilo["banos"], math.cos(math.radians(g)), math.sin(math.radians(g))
        L = l * b["fraccion"]
        u = b["extremo"] * (l - L) / 2
        estilo["banos"] = {"contorno": [a_metros(*q) for q in rect_contorno(cx + c_ * u, cy + s_ * u, L, a, g)],
                           "fin": a_metros(cx + c_ * b["extremo"] * l / 2, cy + s_ * b["extremo"] * l / 2),
                           "eje": [round(c_ * b["extremo"], 3), round(s_ * b["extremo"], 3)], "ancho": round(a * ESCALA, 2)}
    return {"id": NUMERACION[e["id"]], "croquis": e["id"], "tipo": e.get("tipo", "edificio"), "pisos": e["pisos"], "alto": alto, "centro": centro,
            "cumbre": round(cumbre, 2), "volumenes": vol, "techo": [c for v in techo for c in v], "estilo": estilo,
            **({"dependencias": DEPENDENCIAS[e["id"]]} if e["id"] in DEPENDENCIAS else {})}


def salidas_carretera(suelo_rgb, terreno):
    """Dónde salen la carretera y las calles por los bordes de la textura del suelo, para prolongarlas en la
    maqueta (alrededor de la maqueta hay zacate y sin esto las calles quedarían cortadas en el borde).
    Devuelve [{a, b: extremos [x, z] del tramo de calle sobre el borde, dir: [dx, dz] hacia afuera}]:
    la prolongación arranca exactamente en ese tramo, así empata con la textura aunque la calle cruce en diagonal."""
    a = np.asarray(suelo_rgb).astype(int)
    h, w = a.shape[:2]
    gris = (np.abs(a[..., 0] - a[..., 2]) < 18) & (a[..., 0] < 160) & (a[..., 1] < 165)
    mx, mz = terreno["ancho"] / w, terreno["largo"] / h
    ys, xs = np.nonzero(gris)
    a_m = lambda x, y: [round(float(terreno["x"] + x * mx), 2), round(float(terreno["z"] + y * mz), 2)]
    salidas = []
    bordes = [(gris[0, :], lambda i: (i, 0), (0, 1)), (gris[h - 1, :], lambda i: (i, h), (0, -1)),
              (gris[:, 0], lambda i: (0, i), (1, 0)), (gris[:, w - 1], lambda i: (w, i), (-1, 0))]
    for fila, punto, adentro in bordes:
        corridas, inicio = [], None
        for i, v in enumerate(list(fila) + [False]):
            if v and inicio is None:
                inicio = i
            elif not v and inicio is not None:
                if i - inicio >= 12:   # menos de unos 5 m: es la orilla de una calle que sale por la esquina
                    corridas.append((inicio, i))
                inicio = None
        for i0, i1 in corridas:
            bx, by = punto((i0 + i1) / 2)
            # dirección: del centro de la calle unos píxeles adentro hacia el borde
            d_borde = (xs - bx) * adentro[0] + (ys - by) * adentro[1]
            lateral = np.abs((xs - bx) * adentro[1] - (ys - by) * adentro[0])
            sel = (d_borde > 6) & (d_borde < 30) & (lateral < (i1 - i0) / 2 + 20)
            if sel.sum() < 10:
                continue
            dx, dz = (bx - xs[sel].mean()) * mx, (by - ys[sel].mean()) * mz
            n = math.hypot(dx, dz)
            salidas.append({"a": a_m(*punto(i0)), "b": a_m(*punto(i1)), "dir": [round(float(dx / n), 4), round(float(dz / n), 4)]})
    return salidas

def main(pdf, sat=None):
    ensanchar_constantes()
    img = ensanchar_imagen(rasterizar(pdf)).astype(int)
    R, G, B = img[..., 0], img[..., 1], img[..., 2]
    gris = (abs(R - G) < 6) & (abs(G - B) < 6)
    x0, y0, x1, y1 = RECORTE

    # --- carretera (gris oscuro) y calles internas (gris claro); se quitan textos y líneas guía finas
    carretera = (gris & (R >= 128) & (R <= 150)).astype(np.uint8) * 255
    carretera[:950] = 0
    carretera[2250:2470, 1800:] = 0   # la «N» del norte
    # las líneas punteadas que unen la leyenda con los edificios son del mismo gris: se borran por finas
    carretera = cv2.morphologyEx(carretera, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15)))
    calles = (gris & (R >= 214) & (R <= 226)).astype(np.uint8) * 255
    calles = cv2.morphologyEx(calles, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)))
    # La leyenda de la zona 2 tapa un tramo de la carretera en el croquis: se completa a mano
    cv2.polylines(carretera, [np.array([(0, 1242), (125, 1206), (470, 1112), (830, 1036)], np.int32)], False, 255, 46)
    # La ruta 32 sigue hacia el este, pero el croquis la corta al norte del edificio 12: se prolonga hasta
    # el borde con la misma dirección y el mismo ancho que trae
    ys32, xs32 = np.nonzero(carretera[:1300])
    punta = int(xs32.max())
    cols = [x for x in range(punta - 200, punta - 70, 6) if (xs32 == x).any()]
    medios = [ys32[xs32 == x].mean() for x in cols]
    ancho32 = int(np.median([(xs32 == x).sum() for x in cols]))
    recta = np.polyfit(cols, medios, 1)
    y_de = lambda x: float(np.polyval(recta, x))
    cv2.line(carretera, (punta - 90, int(y_de(punta - 90))), (x1 + 40, int(y_de(x1 + 40))), 255, ancho32)

    # --- pista de atletismo: la vuelta de calle gris claro al sur del campus
    n, lab, st, _ = cv2.connectedComponentsWithStats(calles)
    pista_cruda = np.zeros_like(calles)
    for i in range(1, n):
        if st[i, 1] > 2300 and st[i, 4] > 20000:
            pista_cruda[lab == i] = 255
    calles[pista_cruda > 0] = 0
    # El croquis deja el anillo abierto arriba y le pega el camino de acceso abajo. La pista real es un
    # óvalo cerrado: se rehace como el borde de su envolvente convexa, y el acceso queda como calle.
    acceso = pista_cruda.copy(); acceso[:2880] = 0
    calles[acceso > 0] = 255
    anillo = pista_cruda.copy(); anillo[2880:] = 0
    cs, _ = cv2.findContours(anillo, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    lleno = np.zeros_like(anillo)
    cv2.fillPoly(lleno, [cv2.convexHull(np.vstack(cs))], 255)
    # (revisión) la envolvente convexa deja recto y con un quiebre el lado que el croquis no cierra: se ajusta una
    # pista de verdad (dos rectas y dos semicírculos) al borde exterior que sí está dibujado
    from scipy.optimize import least_squares
    borde_o = np.vstack(cs)[:, 0, :].astype(float)
    borde_o = borde_o[borde_o[:, 1] < 2870]                         # sin el corte recto donde estaba el acceso
    mx_o, my_o = borde_o.mean(axis=0)
    _, v_o = np.linalg.eigh(np.cov(borde_o.T)); ang0 = math.atan2(v_o[1, -1], v_o[0, -1])
    def resto(q):
        cx_, cy_, an_, a_, r_ = q
        ux_, uy_ = math.cos(an_), math.sin(an_)
        lo_ = (borde_o[:, 0] - cx_) * ux_ + (borde_o[:, 1] - cy_) * uy_
        tr_ = -(borde_o[:, 0] - cx_) * uy_ + (borde_o[:, 1] - cy_) * ux_
        return np.hypot(np.clip(np.abs(lo_) - a_, 0, None), tr_) - r_
    sol = least_squares(resto, [mx_o, my_o, ang0, 200.0, 150.0]).x
    cx_s, cy_s, an_s, a_s, r_s = sol
    us_, vs_ = (math.cos(an_s), math.sin(an_s)), (-math.sin(an_s), math.cos(an_s))
    lleno = np.zeros_like(anillo)
    esq_ = [(cx_s + us_[0] * a_s * i + vs_[0] * r_s * j, cy_s + us_[1] * a_s * i + vs_[1] * r_s * j) for i, j in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    cv2.fillPoly(lleno, [np.array(esq_, np.int32)], 255)
    for i in (-1, 1):
        cv2.circle(lleno, (int(round(cx_s + us_[0] * a_s * i)), int(round(cy_s + us_[1] * a_s * i))), int(round(r_s)), 255, -1)
    pista = cv2.subtract(lleno, cv2.erode(lleno, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (49, 49))))
    # (revisión) el acceso de la pista es un camino recto que llega al borde del óvalo: se rehace como una franja
    # limpia (el croquis le pegaba una cuña de asfalto a lo largo de la curva) y no se pinta sobre carriles ni cancha
    calles[acceso > 0] = 0
    lejos_ovalo = cv2.dilate(lleno, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (73, 73)))   # ~9 m alrededor
    nucleo = ((acceso > 0) & (lejos_ovalo == 0)).astype(np.uint8)
    n_, lab_, st_, _ = cv2.connectedComponentsWithStats(nucleo)
    nuevo_acceso = np.zeros_like(acceso)
    if n_ > 1:
        k_ = 1 + int(np.argmax(st_[1:, 4]))
        ys_a, xs_a = np.nonzero(lab_ == k_)
        mx_a, my_a = xs_a.mean(), ys_a.mean()
        _, vecs_a = np.linalg.eigh(np.cov(np.vstack([xs_a, ys_a])))
        ax_, ay_ = vecs_a[:, -1]
        cy_o, cx_o = np.mean(np.nonzero(lleno), axis=1)
        if ax_ * (cx_o - mx_a) + ay_ * (cy_o - my_a) < 0:
            ax_, ay_ = -ax_, -ay_          # a lo largo del camino, hacia la pista
        a_lo = (xs_a - mx_a) * ax_ + (ys_a - my_a) * ay_
        a_tr = -(xs_a - mx_a) * ay_ + (ys_a - my_a) * ax_
        ancho_a = float(np.percentile(a_tr, 95) - np.percentile(a_tr, 5))
        ini = (mx_a + ax_ * a_lo.min(), my_a + ay_ * a_lo.min())
        fin = next(((mx_a + ax_ * s, my_a + ay_ * s) for s in range(int(a_lo.max()), 600)
                    if lleno[int(my_a + ay_ * s), int(mx_a + ax_ * s)]), (mx_a + ax_ * a_lo.max(), my_a + ay_ * a_lo.max()))
        cv2.line(nuevo_acceso, (int(ini[0]), int(ini[1])), (int(fin[0]), int(fin[1])), 255, max(int(ancho_a), 8))
    acceso = cv2.bitwise_and(nuevo_acceso, cv2.bitwise_not(lleno))
    calles[acceso > 0] = 255
    # eje largo de la pista (componente principal del óvalo) y medio largo de la cancha, para los marcos
    ys_o, xs_o = np.nonzero(lleno)
    _, vecs_o = np.linalg.eigh(np.cov(np.vstack([xs_o, ys_o])))
    vx_o, vy_o = vecs_o[:, -1]
    proy_o = (xs_o - xs_o.mean()) * vx_o + (ys_o - ys_o.mean()) * vy_o
    trans_o = -(xs_o - xs_o.mean()) * vy_o + (ys_o - ys_o.mean()) * vx_o
    eje_pista = math.atan2(-vy_o, vx_o)                                   # en recorrido.js: dirección (cos, −sen)
    # medidas interiores del óvalo (sin el anillo de 6,1 m); en una pista reglamentaria la cancha termina unos
    # 0,72 semianchos antes del extremo interior de las curvas
    largo_in = (proy_o.max() - proy_o.min()) / 2 * ESCALA - 49 * ESCALA / 2
    ancho_in = (trans_o.max() - trans_o.min()) / 2 * ESCALA - 49 * ESCALA / 2
    medio_cancha = largo_in - 0.72 * ancho_in
    # el camino recto que baja de la pista a la carretera sigue siendo calle
    interior = np.zeros_like(pista)
    cs, _ = cv2.findContours(pista, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(interior, cs, -1, 255, -1)

    # --- textura del terreno
    k = 0.6
    h, w = int((y1 - y0) * k), int((x1 - x0) * k)
    rng = np.random.default_rng(7)
    suelo = np.zeros((h, w, 3), np.float32)
    suelo[:] = (151, 196, 122)
    ruido = cv2.GaussianBlur(rng.normal(0, 1, (h // 8, w // 8)).astype(np.float32), (0, 0), 1.6)
    ruido = cv2.resize(ruido, (w, h), interpolation=cv2.INTER_CUBIC)[..., None]
    suelo += ruido * 9

    def pintar(mascara, color, borde=None):
        m = cv2.resize(mascara[y0:y1, x0:x1], (w, h), interpolation=cv2.INTER_AREA).astype(np.float32)[..., None] / 255
        if borde:
            b = cv2.dilate(m[..., 0], cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))[..., None]
            suelo[:] = suelo * (1 - b) + np.array(borde, np.float32) * b
        suelo[:] = suelo * (1 - m) + np.array(color, np.float32) * m

    pintar(interior, (170, 210, 140))
    pintar(pista, (196, 116, 88), borde=(235, 235, 228))
    # calles internas: asfalto con cordón de concreto (fotos); el camino a la pista es de lastre
    # quebrada: baja del cerro, pasa bajo la calle de entrada, da la vuelta al sur y sigue al este hasta el puente
    quebrada = np.zeros_like(calles)
    # el puente se ajusta al eje real de la calle: centro y dirección salen del trazo de la calle en el croquis
    px0, py0 = PUENTE["centro"]
    filas, centros = [], []
    for yy in range(py0 - 45, py0 + 46, 3):
        xs_f = np.nonzero(calles[yy, px0 - 70:px0 + 70])[0]
        if len(xs_f):
            filas.append(yy); centros.append(px0 - 70 + xs_f.mean())
    # la calle se curva justo en el puente: se ajusta una parábola al eje y el puente sigue la curva
    coef = np.polyfit(filas, centros, 2)
    PUENTE["centro"] = (int(round(np.polyval(coef, py0))), py0)
    mitad = PUENTE["largo"] / 2 + 6
    PUENTE["eje"] = [(float(np.polyval(coef, yy)), float(yy)) for yy in np.linspace(py0 - mitad, py0 + mitad, 9)]
    # trazado del plano de la OEPI (relieve.py), llevado a la maqueta con los edificios comunes y el puente
    datos_relieve = relieve.cargar()
    a_maqueta = relieve.registro(datos_relieve, [(relieve.CRUCE_PUENTE, a_metros(*PUENTE["centro"])), relieve.CRUCE_ENTRADA] + relieve.ENTRE_MALLAS)
    cauce_m, n_plano = relieve.cauce(datos_relieve, a_maqueta, borde_x=a_metros(x1, y0)[0])
    # los árboles se siguen despejando con el trazado anterior (ver SENDERO_ANTERIOR); el nuevo tramo se despeja al final
    quebrada_arboles = np.zeros_like(calles)
    cv2.polylines(quebrada_arboles, [np.round([(x / ESCALA + ORIGEN[0], z / ESCALA + ORIGEN[1]) for x, z in cauce_m]).astype(np.int32)], False, 255, 13)
    cauce_m, n_plano = relieve.con_tramo_arriba(cauce_m, n_plano, QUEBRADA_ARRIBA)
    # (anotaciones) entre la piscina y el puente de residencias la quebrada va unos metros más al sur: unos 2 m
    # frente a las mesas y unos 4 m al pasar bajo el puente; se empareja sin quiebre antes y después
    def corrimiento_(x):
        if x < 72 or x > 124: return 0.0
        if x < 84: return 2.0 * (x - 72) / 12
        if x < 102: return 2.0 + 2.0 * (x - 84) / 18
        if x < 114: return 4.0
        return 4.0 * (124 - x) / 10
    cauce_m = np.array([(x, z + corrimiento_(x)) for x, z in cauce_m])
    # (anotaciones, dic. 2026) la quebrada y su paso bajo la calle de entrada (19) van unos metros más al suroeste, a lo
    # largo de la calle: 5 m en el cruce (y hasta 6 m aguas arriba); se empareja sin quiebre aguas arriba y aguas abajo.
    # La alcantarilla y el cruce del pasillo salen solos del nuevo trazado (lugares_nuevos)
    k_ = int(np.argmin(np.hypot(*(cauce_m - np.asarray(relieve.CRUCE_ENTRADA[1], float)).T)))
    s_ = np.r_[0, np.cumsum(np.hypot(*np.diff(cauce_m, axis=0).T))]
    s_ = s_ - s_[k_]   # negativo aguas arriba
    def corrida19_(d):
        if d < -34 or d > 24: return 0.0
        if d < -14: return 6.0 * (d + 34) / 20 * (1 - 0.5 * (1 - (d + 34) / 20))   # entra suave
        if d < 0: return 6.0 - 1.0 * (d + 14) / 14
        if d < 6: return 5.0
        f_ = (24 - d) / 18
        return 5.0 * f_ * f_ * (3 - 2 * f_)
    DIR19 = np.array([-0.813, 0.582])   # hacia el suroeste, a lo largo de la calle
    cauce_m = np.array([q + DIR19 * corrida19_(d) for q, d in zip(cauce_m, s_)])
    suave = np.array([(x / ESCALA + ORIGEN[0], z / ESCALA + ORIGEN[1]) for x, z in cauce_m], np.float32)
    cv2.polylines(quebrada, [np.round(suave).astype(np.int32)], False, 255, 13)
    lejos_carretera = cv2.distanceTransform((carretera == 0).astype(np.uint8), cv2.DIST_L2, 5)
    elementos, extra = lugares_nuevos(calles, quebrada, lejos_carretera, y_de)
    # (fotos, dic. 2026) matas en las orillas de la quebrada junto al paso de la calle de entrada (19): palmas de
    # abanico, hojas grandes y helechos a 3,6-5 m del cauce (fuera del agua pintada), fuera de la calle y lejos de los pasillos
    alc19_ = next(e for e in elementos if e["tipo"] == "alcantarilla" and e.get("detalles"))
    pc_, gc_ = np.array(alc19_["p"]), alc19_["giro"]
    ux_ = np.array([math.cos(gc_), -math.sin(gc_)]); uz_ = np.array([math.sin(gc_), math.cos(gc_)])   # ejes locales
    pas7_ = np.array([q for e in elementos if e["tipo"] == "pasillo" for q in e["puntos"]])
    # barandas de la calle sobre la quebrada: siguen el borde real del asfalto (la calle va en curva). En cada orilla,
    # desde donde llega el paso rayado (1,8 m más allá) y 7,5 m alejándose del pasillo
    def borde19_(z, lado):
        c_ = pc_ + uz_ * z
        for d in np.arange(1.0, 9.0, 0.05):
            q_ = c_ + ux_ * lado * d
            x_, y_ = int(round(q_[0] / ESCALA + ORIGEN[0])), int(round(q_[1] / ESCALA + ORIGEN[1]))
            if not calles[y_, x_]: return q_ + ux_ * lado * 0.12
        return c_ + ux_ * lado * (alc19_["ancho"] / 2 + 0.15)
    barandas_ = []
    ea_, eb_ = (np.array(q, float) for q in alc19_["extremos"])
    dp_ = (eb_ - ea_) / np.hypot(*(eb_ - ea_)); np_ = np.array([-dp_[1], dp_[0]]); cp_ = (ea_ + eb_) / 2
    esquinas_ = [cp_ + dp_ * sa * np.hypot(*(eb_ - ea_)) / 2 + np_ * sb * 1.6 for sa in (-1, 1) for sb in (-1, 1)]
    for lado_ in (-1, 1):
        # (anotaciones, dic. 2026) la baranda arranca en la esquina del paso rayado de ese lado y se abre en curva
        # hasta la orilla del asfalto, que sigue hacia afuera de la quebrada
        esq_ = max((q for q in esquinas_ if np.sign((q - pc_) @ ux_) == lado_), key=lambda q: lado_ * ((q - pc_) @ uz_))
        z0_ = float((esq_ - pc_) @ uz_)
        orilla_ = [borde19_(z0_ + lado_ * t, lado_) for t in np.arange(1.2, 9.01, 0.6)]
        orilla_ = np.array(orilla_)
        for _ in range(8): orilla_[1:-1] = (orilla_[:-2] + 2 * orilla_[1:-1] + orilla_[2:]) / 4   # sin los dientes del píxel
        pts_ = np.vstack([[esq_], orilla_])
        for _ in range(3):   # Chaikin: curva suave, con la esquina del paso fija
            nue_ = [pts_[0]]
            for a_, b_ in zip(pts_[:-1], pts_[1:]): nue_ += [0.75 * a_ + 0.25 * b_, 0.25 * a_ + 0.75 * b_]
            pts_ = np.array(nue_ + [pts_[-1]])
        pts_ = pts_[::2] if len(pts_) > 40 else pts_
        barandas_.append([[round(float(x), 2), round(float(z), 2)] for x, z in pts_])
    alc19_["barandas"] = barandas_
    kc_ = int(np.argmin(np.hypot(*(cauce_m - pc_).T)))
    matas_, tipos_ = [], ["abanico", "hojas", "arbusto", "helecho", "abanico", "arbusto"]
    for k in range(max(1, kc_ - 30), min(len(cauce_m) - 1, kc_ + 30)):
        c_ = cauce_m[k]; t_ = cauce_m[k + 1] - cauce_m[k - 1]; t_ = t_ / (np.hypot(*t_) or 1); n_ = np.array([-t_[1], t_[0]])
        if np.hypot(*(c_ - pc_)) > 13: continue
        for lado_, d_ in ((-1, 3.6), (1, 3.6), (-1, 5.6), (1, 5.6)):   # dos franjas de matas en cada orilla
            q_ = c_ + n_ * lado_ * (d_ + ((k * 7 + lado_) % 5) * 0.3)
            if abs((q_ - pc_) @ ux_) < alc19_["ancho"] / 2 + 1.0: continue          # sobre la calle o la baranda
            if np.min(np.hypot(*(pas7_ - q_).T)) < 3.3: continue                   # junto a un pasillo
            if np.min(np.hypot(*(cauce_m - q_).T)) < 3.3: continue                 # dentro del cauce
            if any(np.hypot(*(q_ - np.array(m[:2]))) < 1.4 for m in matas_): continue
            matas_.append([round(float(q_[0]), 2), round(float(q_[1]), 2), tipos_[(k + (lado_ > 0) + int(d_)) % len(tipos_)]])
    alc19_["matas"] = matas_
    pintar(extra["claro"], (164, 206, 126))
    pintar(quebrada, (88, 132, 150), borde=(120, 140, 96))
    # área de picnic: zacate más claro y cuidado
    picnic = np.zeros_like(calles)
    cv2.circle(picnic, PICNIC["centro"], PICNIC["radio"], 255, -1)
    pintar(cv2.GaussianBlur(picnic, (0, 0), 6), (166, 208, 120))
    # dentro de la U todo está asfaltado (fotos), también el camino a la pista; cordón de concreto claro
    # (anotaciones, nov. 2026) frente a la soda: se quita el cuadro de asfalto suelto junto a la isla y lo que pasaba de la
    # escalera; el asfalto llega parejo hasta una línea a la altura de la punta del techado (marco del techado 34)
    a_px_ = lambda pts: [np.array([techado34_(u, v, px=True) for u, v in pts], np.int32)]
    quitar_ = np.zeros_like(calles)
    cv2.fillPoly(quitar_, [np.array([(x / ESCALA + ORIGEN[0], z / ESCALA + ORIGEN[1]) for x, z in
                 [(-133.0, 31.0), (-118.0, 28.0), (-115.0, 42.0), (-127.0, 44.0)]], np.int32)], 255)
    cv2.fillPoly(quitar_, a_px_([(8.75, -4.75), (16.0, -4.75), (16.0, 24.0), (8.75, 24.0)]), 255)
    llenar_ = np.zeros_like(calles)
    cv2.fillPoly(llenar_, a_px_([(-3.0, -4.75), (8.75, -4.75), (8.75, 15.0), (-3.0, 15.0)]), 255)
    # (anotaciones, nov. 2026) la cuña entre los tres espacios y el parqueo 6 también es asfalto
    cv2.fillPoly(llenar_, [np.array([(x / ESCALA + ORIGEN[0], z / ESCALA + ORIGEN[1]) for x, z in [(-129.4, 32.36), (-122.01, 41.49), (-109.64, 41.28), (-113.41, 36.61), (-116.5, 27.0), (-127.5, 27.5)]], np.int32)], 255)
    # el rinconcito de zacate entre los tres espacios y la explanada también es asfalto
    cv2.fillPoly(llenar_, [np.array([(x / ESCALA + ORIGEN[0], z / ESCALA + ORIGEN[1]) for x, z in
                 [(-134.5, 30.4), (-128.0, 29.8), (-128.6, 32.6), (-131.5, 35.0)]], np.int32)], 255)
    # (anotaciones, nov. 2026) en el arranque de la escalera de la soda el asfalto llega parejo, sin la franja clara del
    # cordón que se veía como un hueco junto a la columna del techado
    cv2.fillPoly(llenar_, [np.array([(x / ESCALA + ORIGEN[0], z / ESCALA + ORIGEN[1]) for x, z in [(-137.4, 52.29), (-136.33, 53.61), (-130.89, 49.2), (-131.96, 47.88)]], np.int32)], 255)
    quitar_[llenar_ > 0] = 0
    for m_ in (calles, acceso, extra["calles_extra"], extra["asfalto"]):
        m_[quitar_ > 0] = 0
    extra["rayas"][cv2.resize(quitar_, (extra["rayas"].shape[1], extra["rayas"].shape[0]), interpolation=cv2.INTER_NEAREST) > 0] = 0
    extra["calles_extra"][llenar_ > 0] = 255
    extra["asfalto"][llenar_ > 0] = 255   # una sola mancha: sin cordón entre los espacios nuevos y el resto
    # en todo el parqueo frente a la soda el asfalto suelto y el de la explanada son una sola mancha (sin cordón por dentro)
    x0_, x1_, z0_, z1_ = [int(round(v)) for v in (-152 / ESCALA + ORIGEN[0], -94 / ESCALA + ORIGEN[0], 18 / ESCALA + ORIGEN[1], 62 / ESCALA + ORIGEN[1])]
    zona_ = extra["asfalto"][z0_:z1_, x0_:x1_]
    zona_[(extra["calles_extra"][z0_:z1_, x0_:x1_] > 0) | (calles[z0_:z1_, x0_:x1_] > 0) | (acceso[z0_:z1_, x0_:x1_] > 0)] = 255
    pintar(cv2.bitwise_or(cv2.bitwise_or(calles, acceso), extra["calles_extra"]), (84, 88, 94), borde=(214, 212, 204))
    pintar(extra["lastre"], (176, 160, 128))
    pintar(extra["plaza"], (200, 198, 190), borde=(170, 168, 160))
    pintar(extra["asfalto"], (80, 84, 90), borde=(200, 198, 190))
    pintar(cv2.resize(extra["rayas"], (calles.shape[1], calles.shape[0]), interpolation=cv2.INTER_AREA), (236, 236, 232))
    # parqueo junto a la piscina (satélite): rectángulo asfaltado con dos filas de espacios espalda con
    # espalda en la parte norte y pasillos al norte y al sur; se entra desde la calle del este
    u0, u1 = PARQUEO["u"]
    for u_ in np.arange(u0, u1, 0.5):   # no meterse en la calle: se corta 1,5 m antes
        x_, y_ = piscina_a_px(u_, (PARQUEO["v"][0] + PARQUEO["v"][1]) / 2)
        if calles[int(y_), int(x_)]:
            u1 = u_ - 1.5
            break
    PARQUEO["u"] = (u0, u1)
    v0, v1 = PARQUEO["v"]
    esquinas = [piscina_a_px(u0, v0), piscina_a_px(u1, v0), piscina_a_px(u1, v1), piscina_a_px(u0, v1)]
    PARQUEO["rect"] = (*piscina_a_px((u0 + u1) / 2, (v0 + v1) / 2), (u1 - u0) / ESCALA, (v1 - v0) / ESCALA, PISCINA_RECT[4])
    parqueo = np.zeros_like(calles)
    cv2.fillPoly(parqueo, [np.array(esquinas, np.int32)], 255)
    pintar(parqueo, (78, 82, 88), borde=(200, 198, 190))
    # (anotaciones) las rayas de este parqueo ya no se pintan en la textura: recorrido.js las dibuja todas iguales
    # (filas del centro, divisor y filas de los bordes)
    pintar(carretera, (112, 116, 122), borde=(88, 92, 98))
    # (anotaciones, nov. 2026) en el arranque de la escalera de la soda, asfalto parejo sin los bordes claros de las manchas
    # de alrededor (en perspectiva se veían como un hueco junto a la columna del techado)
    arranque_ = np.zeros_like(calles)
    cv2.fillPoly(arranque_, [np.array([(x / ESCALA + ORIGEN[0], z / ESCALA + ORIGEN[1]) for x, z in [(-138.11, 52.21), (-136.91, 53.69), (-131.08, 48.97), (-132.28, 47.49)]], np.int32)], 255)
    pintar(arranque_, (80, 84, 90))
    # (anotaciones, dic. 2026) a los lados de la escalera, desde su escalón de arriba, el talud es zacate: el asfalto y su
    # borde claro bajando la pendiente parecían calle que sobresalía sobre los escalones
    lados_esc_ = np.zeros_like(calles)
    cv2.fillPoly(lados_esc_, [np.array([(x / ESCALA + ORIGEN[0], z / ESCALA + ORIGEN[1]) for x, z in [(-134.29, 51.76), (-132.12, 54.44), (-127.45, 50.66), (-129.63, 47.98)]], np.int32)], 255)
    pintar(lados_esc_, (151, 196, 122))
    arranque2_ = np.zeros_like(calles)
    cv2.fillPoly(arranque2_, [np.array([(x / ESCALA + ORIGEN[0], z / ESCALA + ORIGEN[1]) for x, z in [(-135.14, 50.71), (-134.29, 51.76), (-129.63, 47.98), (-130.48, 46.93)]], np.int32)], 255)
    pintar(arranque2_, (80, 84, 90))
    # sombra suave bajo cada edificio (contacto con el suelo)
    sombra = np.zeros((y1 - y0, x1 - x0), np.uint8)
    for e in EDIFICIOS:
        for pol in contornos_px(e):
            cv2.fillPoly(sombra, [np.array([(x - x0 + 6, y - y0 + 6) for x, y in pol], np.int32)], 255)
    sombra = cv2.GaussianBlur(cv2.resize(sombra, (w, h)), (0, 0), 6).astype(np.float32)[..., None] / 255
    suelo *= 1 - sombra * 0.28
    # (foto de la entrada) la parte norte de la isla frente al rótulo es una plaza de adoquín; el zacate queda solo en
    # una franja de LARGO_ZACATE_ENTRADA m detrás de la cual está el rótulo. Se pinta en la textura (de lejos) y
    # recorrido.js la dibuja con su textura de adoquín
    (ax_, az_), (bx_, bz_) = [a_metros(x, y) for x, y in contornos_px(next(e for e in EDIFICIOS if e["id"] == 6))[0][:2]]
    ux_, uz_ = bx_ - ax_, bz_ - az_
    nx_, nz_ = uz_, -ux_
    if nz_ > 0:
        nx_, nz_ = -nx_, -nz_
    nn_ = math.hypot(nx_, nz_); nx_, nz_ = nx_ / nn_, nz_ / nn_
    cx_, cz_ = np.mean([a_metros(x, y) for x, y in contornos_px(next(e for e in EDIFICIOS if e["id"] == 6))[0]], axis=0)
    tx_, tz_ = a_metros(x0, y0)
    sx_ = w / ((x1 - x0) * ESCALA)
    XX, ZZ = np.meshgrid(tx_ + (np.arange(w) + 0.5) / sx_, tz_ + (np.arange(h) + 0.5) / sx_)
    bb = (XX - cx_) * nx_ + (ZZ - cz_) * nz_
    verde_ = ((suelo[..., 1] > suelo[..., 0] + 12) & (suelo[..., 1] > suelo[..., 2] + 12)).astype(np.uint8)
    _, comp = cv2.connectedComponents(verde_)
    semilla = (int((cz_ + nz_ * 14 - tz_) * sx_), int((cx_ + nx_ * 14 - tx_) * sx_))
    isla = (comp == comp[semilla]) & (comp[semilla] > 0)
    plaza = (isla & (bb > ISLA_ENTRADA["zacate_hasta"])).astype(np.uint8)
    plaza = cv2.morphologyEx(plaza, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    suelo[plaza > 0] = (184, 178, 168)
    cont_ = max(cv2.findContours(plaza, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0], key=cv2.contourArea)
    cont_ = cv2.approxPolyDP(cont_, 1.0, True)[:, 0]
    pol_ = [[round(tx_ + x / sx_, 2), round(tz_ + y / sx_, 2)] for x, y in cont_]
    junto = sorted(pol_, key=lambda q: abs((q[0] - cx_) * nx_ + (q[1] - cz_) * nz_ - ISLA_ENTRADA["zacate_hasta"]))[:2]
    plaza_entrada = {"poligono": pol_, "borde_zacate": sorted(junto)}
    salida = RAIZ / "src/assets/img/campus-suelo.webp"
    cv2.imwrite(str(salida), cv2.cvtColor(np.clip(suelo, 0, 255).astype(np.uint8), cv2.COLOR_RGB2BGR), [cv2.IMWRITE_WEBP_QUALITY, 82])

    # --- árboles: manchas verdes del dibujo; las grandes se llenan con varios árboles
    verde_crudo = ((G > R + 25) & (G > B + 25)).astype(np.uint8)
    verde_crudo[:950] = 0
    verde_crudo[2300:] = 0   # al sur de los edificios el croquis no dibuja árboles (solo leyendas)
    verde = verde_crudo * 255
    verde = cv2.morphologyEx(verde, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15)))
    ocupado = cv2.dilate(((calles > 0) | (carretera > 0) | (pista > 0)).astype(np.uint8), np.ones((15, 15), np.uint8))
    for e in EDIFICIOS:
        for pol in contornos_arboles(e):
            cv2.fillPoly(ocupado, [np.array(pol, np.int32)], 1)
    n, lab, st, cen = cv2.connectedComponentsWithStats(verde)
    arboles = []
    # distancia mínima entre árboles y edificios (≈ 9 m), para que la maqueta respire y se vean las fachadas
    lejos_edificios = np.zeros_like(ocupado)
    for e in EDIFICIOS:
        for pol in contornos_arboles(e):
            cv2.fillPoly(lejos_edificios, [np.array(pol, np.int32)], 1)
    lejos_edificios = cv2.dilate(lejos_edificios, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (73, 73)))
    cv2.circle(lejos_edificios, PICNIC["centro"], PICNIC["radio"] + 18, 1, -1)
    cv2.circle(lejos_edificios, PUENTE["centro"], 40, 1, -1)
    # alrededor de la piscina van el deck, los baños, los vestidores y el parqueo de bicicletas: sin árboles
    pcx_, pcy_, pl_, pa_, pg_ = PISCINA_RECT
    cv2.fillPoly(lejos_edificios, [np.array(rect_contorno(pcx_, pcy_, pl_ + 150, pa_ + 150, pg_), np.int32)], 1)
    lejos_edificios |= cv2.dilate((quebrada_arboles > 0).astype(np.uint8), np.ones((25, 25), np.uint8))   # sin árboles en el cauce
    cv2.circle(lejos_edificios, PLANTA_ARBOLES["centro"], 115, 1, -1)
    cv2.fillPoly(lejos_edificios, [np.array(rect_contorno(*PARQUEO["rect"]), np.int32)], 1)
    lejos_edificios |= extra["despejar"]
    satelital = arboles_satelitales(sat, rng, ocupado | lejos_edificios) if sat else None
    for i in range(1, n):
        area = st[i, 4]
        if area < 1500:
            continue   # íconos de baños y adornos
        comp = (lab == i).astype(np.uint8)
        cs, _ = cv2.findContours(comp, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        # las palmeras del croquis son estrellas de hojas finas: poco verde dentro de su contorno
        solidez = (verde_crudo & comp).sum() / max(cv2.contourArea(cv2.convexHull(cs[0])), 1)
        palma = solidez < 0.7
        if palma:   # una palmera grande por dibujo, con algunas pequeñas alrededor si el dibujo es amplio
            r = math.sqrt(area / math.pi)
            puntos = [(cen[i][0], cen[i][1], r * 0.75)]
            if area > 25000:
                puntos += [(cen[i][0] + r * 0.7 * math.cos(t), cen[i][1] + r * 0.7 * math.sin(t), r * 0.45) for t in (0.6, 2.7, 4.6)]
        elif area < 9000:
            puntos = [(cen[i][0], cen[i][1], math.sqrt(area / math.pi))]
        else:
            x, y, ww, hh = st[i, :4]
            puntos = []
            for yy in range(y + 30, y + hh, 62):
                for xx in range(x + 30 + (31 if (yy // 62) % 2 else 0), x + ww, 62):
                    if comp[yy, xx]:
                        puntos.append((xx + rng.uniform(-10, 10), yy + rng.uniform(-10, 10), rng.uniform(28, 38)))
        for x, y, r in puntos:
            xi, yi = int(x), int(y)
            if ocupado[yi, xi] or lejos_edificios[yi, xi]:
                continue
            if satelital is not None and not palma and satelital["cubre"](x, y):
                continue   # donde hay foto satelital, mandan los árboles de la foto
            arboles.append({"p": a_metros(x, y), "r": round(min(r, 45) * ESCALA, 2), "palma": bool(palma)})
    if satelital is not None:
        arboles += satelital["arboles"]
    # (revisión) ningún árbol con la copa sobre los carriles de la pista
    lejos_pista = cv2.distanceTransform((pista == 0).astype(np.uint8), cv2.DIST_L2, 5)
    a_px_ = lambda x, z: (int(round(x / ESCALA + ORIGEN[0])), int(round(z / ESCALA + ORIGEN[1])))
    nuevos_ = np.zeros_like(lejos_edificios)   # edificios que cambiaron de forma: sin árboles a menos de ~9 m
    for e in EDIFICIOS:
        if "rect_arboles" in e:
            for pol in contornos_px(e):
                cv2.fillPoly(nuevos_, [np.array(pol, np.int32)], 1)
    nuevos_ = cv2.dilate(nuevos_, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (73, 73)))
    lejos_q_ = cv2.distanceTransform((quebrada == 0).astype(np.uint8), cv2.DIST_L2, 5) * ESCALA   # cauce nuevo: sin troncos encima
    arboles = [a for a in arboles if lejos_q_[a_px_(*a["p"])[1], a_px_(*a["p"])[0]] > 2.5]
    arboles = [a for a in arboles if not extra["despejar_post"][a_px_(*a["p"])[1], a_px_(*a["p"])[0]]
               and not nuevos_[a_px_(*a["p"])[1], a_px_(*a["p"])[0]]]
    arboles = [a for a in arboles if lejos_pista[a_px_(*a["p"])[1], a_px_(*a["p"])[0]] * ESCALA >= a["r"] + 0.5
               and not lleno[a_px_(*a["p"])[1], a_px_(*a["p"])[0]]]   # ni dentro de la cancha
    # (anotaciones) el árbol junto a la caseta de arriba (11) es grande y en él vive una manada de congos: se cambia
    # el árbol común más cercano a la caseta por un árbol grande con los congos (recorrido.js: congos)
    torre_ = next((e for e in elementos if e.get("uso") == "torre"), None)
    if torre_:
        arbol_c = min((a for a in arboles if not a["palma"]), key=lambda a: math.dist(a["p"], torre_["p"]))
        arboles.remove(arbol_c)
        # (anotaciones) un poco más lejos del pabellón 1: 8 m en la dirección que se aleja de su centro; los árboles
        # comunes que quedan bajo la copa grande se quitan
        e1 = next(e for e in EDIFICIOS if e["id"] == 1)
        c1 = a_metros(*e1["rect"][:2])
        dx_, dz_ = arbol_c["p"][0] - c1[0], arbol_c["p"][1] - c1[1]
        n_ = math.hypot(dx_, dz_) or 1
        p_c = [round(arbol_c["p"][0] + dx_ / n_ * 8, 2), round(arbol_c["p"][1] + dz_ / n_ * 8, 2)]
        arboles[:] = [a for a in arboles if math.dist(a["p"], p_c) > 12 + a["r"] * 0.5]
        elementos.append({"tipo": "congos", "id": None, "p": p_c, "escala": 2.0})

    # --- cerca perimetral (fotos): malla verde con alambre de púas a lo largo de las carreteras que
    # rodean la U. Se toma la zona del campus (lo que queda de este lado de la carretera, empezando en la
    # biblioteca) y se sigue su borde solo donde da a la carretera; se abre en las calles de acceso.
    lejos_carretera = cv2.distanceTransform((carretera == 0).astype(np.uint8), cv2.DIST_L2, 5)
    # la ruta 32 se acaba antes del borde del croquis: se prolonga hasta el borde para que el lado norte
    # (fuera de la U) no quede unido al campus
    bloqueo = carretera.copy()
    ys32, xs32 = np.nonzero(carretera[:1300])
    if len(xs32):
        k = int(np.argmax(xs32))
        cv2.line(bloqueo, (int(xs32[k]), int(ys32[k])), (x1, int(ys32[k]) - 40), 255, 46)
    libre = (cv2.distanceTransform((bloqueo == 0).astype(np.uint8), cv2.DIST_L2, 5) > 22).astype(np.uint8)
    marco = np.zeros_like(libre); marco[y0 + 2:y1 - 2, x0 + 2:x1 - 2] = 1
    libre &= marco
    zona = np.zeros((libre.shape[0] + 2, libre.shape[1] + 2), np.uint8)
    cv2.floodFill(libre.copy(), zona, (int(ensanchar(1510)), 1113), 1, flags=4 | (1 << 8))
    zona = zona[1:-1, 1:-1]
    cs, _ = cv2.findContours(zona, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    borde = max(cs, key=cv2.contourArea)[:, 0, :]
    # portón de la pista: donde el camino de acceso de la pista llega a la carretera
    ys, xs = np.nonzero(acceso)
    k_min = int(np.argmin(lejos_carretera[ys, xs])) if len(xs) else None
    porton = None
    tramo_porton = []
    if k_min is not None:
        # (revisión) el portón va exactamente donde el camino de acceso cruza la línea de la cerca: el tramo del
        # borde que cae sobre el camino es la abertura, sus extremos son los postes y el portón la cierra de lado a lado
        acc_d = cv2.dilate(acceso, np.ones((5, 5), np.uint8))
        en_camino = [i for i, (x, y) in enumerate(borde) if acc_d[int(y), int(x)]]
        grupos_ = []
        for i in en_camino:
            if grupos_ and i - grupos_[-1][-1] <= 3:
                grupos_[-1].append(i)
            else:
                grupos_.append([i])
        if grupos_:
            tramo_porton = max(grupos_, key=len)
            (ax_, ay_), (bx_, by_) = [tuple(map(float, borde[i])) for i in (tramo_porton[0], tramo_porton[-1])]
            L_ = math.hypot(bx_ - ax_, by_ - ay_) or 1
            ux_, uy_ = (bx_ - ax_) / L_, (by_ - ay_) / L_
            mx_, my_ = (ax_ + bx_) / 2, (ay_ + by_) / 2
            cy_pista, cx_pista = np.mean(np.nonzero(pista), axis=1)
            nx_, ny_ = -uy_, ux_
            if nx_ * (cx_pista - mx_) + ny_ * (cy_pista - my_) < 0:
                nx_, ny_ = -nx_, -ny_   # +z local del portón apunta a la pista
            m_ = 0.4 / ESCALA
            porton = {"p": a_metros(mx_, my_), "hacia_pista": round(math.atan2(nx_, ny_), 3), "semiancho": round(L_ / 2 * ESCALA + 0.4, 2),
                      "postes": [a_metros(ax_ - ux_ * m_, ay_ - uy_ * m_), a_metros(bx_ + ux_ * m_, by_ + uy_ * m_)]}
    # portón verde de la entrada por residencias (fotos): donde la calle interna junto a las residencias
    # sale a la carretera
    ys, xs = np.nonzero((calles > 0) & (acceso == 0) & (lejos_carretera > 18) & (lejos_carretera < 26))
    sel = (xs > 1600) & (ys > 1700)
    porton_res = None
    if sel.any():
        rx, ry = float(xs[sel].mean()), float(ys[sel].mean())
        # dirección de la calle interna en el portón (componente principal de la calle alrededor)
        yc, xc = np.nonzero(calles[int(ry) - 45:int(ry) + 45, int(rx) - 45:int(rx) + 45])
        _, vecs = np.linalg.eigh(np.cov(np.vstack([xc, yc])))
        dx_, dy_ = vecs[:, -1]
        sx = cv2.Sobel(lejos_carretera, cv2.CV_32F, 1, 0, ksize=5)[int(ry), int(rx)]
        sy = cv2.Sobel(lejos_carretera, cv2.CV_32F, 0, 1, ksize=5)[int(ry), int(rx)]
        if dx_ * sx + dy_ * sy < 0:
            dx_, dy_ = -dx_, -dy_   # hacia adentro del campus
        # ancho de la calle en el portón, para que las hojas la cierren de borde a borde
        semi_ = next(d for d in range(1, 60) if not calles[int(ry + dx_ * d), int(rx - dy_ * d)]) * ESCALA
        porton_res = {"p": a_metros(rx, ry), "hacia_dentro": round(math.atan2(dx_, dy_), 3), "semiancho": round(semi_, 2),
                      "postes": [a_metros(rx + dy_ * (semi_ + 0.5) / ESCALA, ry - dx_ * (semi_ + 0.5) / ESCALA),
                                 a_metros(rx - dy_ * (semi_ + 0.5) / ESCALA, ry + dx_ * (semi_ + 0.5) / ESCALA)]}
    # la cerca se abre en las calles internas que salen a la carretera y, en la pista, solo donde va el portón
    accesos = cv2.dilate(((calles > 0) & (acceso == 0)).astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (31, 31)))
    for i in tramo_porton:   # la cerca se abre solo donde está el portón
        cv2.circle(accesos, (int(borde[i][0]), int(borde[i][1])), 3, 1, -1)
    entrada6 = (1049, 1131)
    tramos, tramo = [], []
    for i in range(0, len(borde), 6):
        x, y = int(borde[i][0]), int(borde[i][1])
        sirve = (lejos_carretera[y, x] < 60 and x0 + 8 < x < x1 - 8 and y0 + 8 < y < y1 - 8
                 and not accesos[y, x] and math.hypot(x - entrada6[0], y - entrada6[1]) > 75
                 and not (960 < x < 1170 and y < 1115))   # entre la entrada y el acceso cerrado no hay cerca
        if sirve:
            tramo.append((x, y))
        elif tramo:
            tramos.append(tramo); tramo = []
    if tramo:
        tramos.append(tramo)
    cerca = []
    for t in tramos:
        if len(t) < 4:
            continue
        simple = cv2.approxPolyDP(np.array(t, np.float32).reshape(-1, 1, 2), 3, False)[:, 0, :]
        cerca.append([a_metros(float(x), float(y)) for x, y in simple])
    if len(extra["cerca"]) > 1:
        cerca.append([a_metros(float(x), float(y)) for x, y in extra["cerca"]])
        pass
    # la cerca empalma con los postes del portón de la pista y del de residencias
    for pe in (porton["postes"] if porton else []) + (porton_res["postes"] if porton_res else []):
        mejor = min(((t, k) for t in cerca for k in (0, -1)), key=lambda tk: math.dist(tk[0][tk[1]], pe))
        if math.dist(mejor[0][mejor[1]], pe) < 16:
            (mejor[0].insert(0, pe) if mejor[1] == 0 else mejor[0].append(pe))
    porton_n = next((e for e in elementos if e["tipo"] == "porton"), None)
    if porton_n:
        # (revisión) el portón del acceso cerrado va en la misma línea que la cerca que viene del este y cierra el
        # asfalto de borde a borde: se sigue esa línea desde el último poste hasta entrar y salir del asfalto
        pe = a_metros(*porton_n.pop("poste_este"))
        t0 = min(cerca[:-1], key=lambda t: min(math.dist(t[0], pe), math.dist(t[-1], pe)))
        if math.dist(t0[0], pe) < math.dist(t0[-1], pe):
            t0.reverse()
        en_asfalto = lambda x, z: bool(calles[int(round(z / ESCALA + ORIGEN[1])), int(round(x / ESCALA + ORIGEN[0]))])
        (ax_, az_), (bx_, bz_) = t0[-2], t0[-1]
        L_ = math.hypot(bx_ - ax_, bz_ - az_); ux_, uz_ = (bx_ - ax_) / L_, (bz_ - az_) / L_
        pasos = [s / 10 for s in range(0, int((L_ + 30) * 10))]
        dentro_ = [s for s in pasos if en_asfalto(ax_ + ux_ * s, az_ + uz_ * s)]
        if dentro_:
            # tramos de asfalto en la línea (la esquina redondeada de la calle interna y luego el acceso): el portón
            # va desde el primer asfalto hasta el final del tramo más largo, que es el acceso
            tramos_a = []
            for s in dentro_:
                if tramos_a and s - tramos_a[-1][1] <= 1.0:
                    tramos_a[-1][1] = s
                else:
                    tramos_a.append([s, s])
            s_e = tramos_a[0][0]
            s_w = max(tramos_a, key=lambda r: r[1] - r[0])[1] + 0.1
            E_ = (ax_ + ux_ * (s_e - 0.3), az_ + uz_ * (s_e - 0.3)); W_ = (ax_ + ux_ * (s_w + 0.3), az_ + uz_ * (s_w + 0.3))
            t0[-1] = [round(E_[0], 2), round(E_[1], 2)]
            # (anotaciones) el portón no va atravesado en el acceso: va entre el poste de la cerca y el arranque de
            # la cerca de la franja de zacate (la entrada de asfalto a la calle interna), y el acceso queda libre
            M_ = cerca[-1][0]
            L_p = math.dist(E_, M_); ux_p, uz_p = (M_[0] - E_[0]) / L_p, (M_[1] - E_[1]) / L_p
            porton_n["p"] = [round((E_[0] + M_[0]) / 2, 2), round((E_[1] + M_[1]) / 2, 2)]
            porton_n["giro"] = round(math.atan2(-uz_p, ux_p), 3)
            porton_n["hoja"] = round(L_p / 2 - 0.1, 2)
    # (anotaciones) la cerca de la ruta 32 sigue, pegada al borde sur de esa calle interna, hasta una pared que sostiene el portón
    # de entrada a la Universidad, junto a la calle que baja a la entrada. Va DESPUÉS de calcular el portón del acceso, que toma
    # como referencia el último tramo de `cerca` (la franja de zacate): no se puede agregar antes.
    fin_cerca = min((t[k] for t in cerca for k in (0, -1)), key=lambda q: math.dist(q, (-101.25, -102.5)))
    if math.dist(fin_cerca, (-101.25, -102.5)) < 6:
        # (anotaciones, nov. 2026) la malla sigue de frente hasta la curva; en la vuelta va el muro blanco curvo con
        # «UCR» y de él sale un portón gris, cerrado, atravesado en la calle interna
        # (anotaciones) muro recto de lado (de norte a sur) al final de la malla, con «UCR» hacia la calle que baja, y
        # el portón gris abierto, pegado a su cara
        cerca.append([fin_cerca, (-99.2, Z_CERCA_CALLE), (-58.0, Z_CERCA_CALLE)])
        elementos.append({"tipo": "muro_ucr", "id": None, "a": [-57.8, Z_CERCA_CALLE - 0.2], "b": [-57.8, Z_CERCA_CALLE + 3.0], "alto": 2.4})
    # (anotaciones) mallas de la zona de residencias, iguales a la perimetral. Las dos que bordean la quebrada
    # arrancan pegadas a la baranda este del puente (36); la del norte sube luego hasta la cerca de la ruta 32 y la
    # del sur cierra con la que baja hasta la cerca del sur. Otra rodea las residencias por el norte, llega a un
    # portón en la calle de residencias y sigue junto a la calle, por detrás de la acera, hasta el portón (33)
    mallas = [
        [[114.72, -7.26], [116.0, -6.25], [124.0, -3.5], [132.0, -1.0], [140.0, 1.25], [148.0, 2.0], [156.0, 2.5],
         [164.0, 2.0], [172.0, 1.25], [180.0, 0.0], [188.0, -1.25], [196.0, -2.25], [204.0, -2.5], [209.0, -2.6],
         [209.0, -129.94]],
        [[115.73, -2.17], [118.3, 2.55], [122.8, 9.06], [133.7, 10.04], [144.1, 10.58], [157.8, 12.2], [169.0, 17.06],
         [180.78, 22.49], [185.24, 35.48], [187.9, 45.31], [193.16, 62.83], [196.52, 77.13], [200.05, 92.14],
         [202.84, 100.48], [206.28, 109.77]],
        # (anotaciones) el portón va en diagonal, cortando la esquina entre esta malla y la que sigue la calle
        [[183.9, 31.56], [174.26, 42.06], [164.38, 52.5], [149.13, 54.5], [134.6, 54.1]],
        [[130.15, 59.5], [130.32, 61.97], [130.84, 66.0], [131.19, 70.03], [132.03, 74.01], [132.52, 77.96],
         [133.12, 81.98], [133.73, 85.9], [134.31, 89.94], [135.29, 93.97], [136.2, 98.1], [137.52, 101.99],
         [138.52, 105.98], [139.66, 110.08], [142.03, 113.97], [144.68, 117.72], [147.52, 121.85], [150.15, 125.65],
         [152.32, 130.1], [153.96, 133.99], [155.56, 138.07], [157.32, 141.96], [157.09, 147.61]],
    ]
    cerca += mallas
    # portón de la malla de residencias, en la calle, entre el final de la malla del norte y la que sigue la calle
    pa_, pb_ = mallas[2][-1], mallas[3][0]
    L_r = math.dist(pa_, pb_)
    elementos.append({"tipo": "porton", "id": None, "p": [round((pa_[0] + pb_[0]) / 2, 2), round((pa_[1] + pb_[1]) / 2, 2)],
                      "giro": round(math.atan2(-(pb_[1] - pa_[1]) / L_r, (pb_[0] - pa_[0]) / L_r), 3), "hoja": round(L_r / 2 - 0.25, 2)})
    # sin troncos sobre las mallas nuevas
    def lejos_malla(q):
        for t_ in mallas:
            for (ax_, az_), (bx_, bz_) in zip(t_, t_[1:]):
                L2 = (bx_ - ax_) ** 2 + (bz_ - az_) ** 2
                u_ = max(0.0, min(1.0, ((q[0] - ax_) * (bx_ - ax_) + (q[1] - az_) * (bz_ - az_)) / L2))
                if math.dist(q, (ax_ + u_ * (bx_ - ax_), az_ + u_ * (bz_ - az_))) < 1.0:
                    return False
        return True
    arboles = [a for a in arboles if lejos_malla(a["p"])]
    cy_pista, cx_pista = np.mean(np.nonzero(pista), axis=1)

    ys_c, xs_c = np.nonzero(calles)
    for e in EDIFICIOS:
        if e.get("frente_calle"):
            cx_e, cy_e = e["rect"][:2]
            i = int(np.argmin(np.hypot(xs_c - cx_e, ys_c - cy_e)))
            dx_e, dy_e = xs_c[i] - cx_e, ys_c[i] - cy_e
            n = math.hypot(dx_e, dy_e) or 1
            e["estilo"]["frente"] = [round(dx_e / n, 3), round(dy_e / n, 3)]
    for e in EDIFICIOS:
        for pol in contornos_px(e):
            for x, y in pol:
                d = lejos_carretera[int(y), int(x)]
                if d < 34:
                    print(f"  ! el edificio {e['id']} queda pegado a la carretera ({d:.0f} px): se sale de la cerca")

    # --- relieve (plano de la OEPI): plataformas a nivel donde hay edificios, la explanada, la pista, el parqueo
    # de la piscina y la plaza del auditorio; bajo calles, pasillos y aceras el cauce no se excava
    terreno = {"x": a_metros(x0, y0)[0], "z": a_metros(x0, y0)[1], "ancho": round((x1 - x0) * ESCALA, 2), "largo": round((y1 - y0) * ESCALA, 2)}
    poligonos = lambda mascara: [[a_metros(float(x), float(y)) for x, y in c[:, 0]]
                                 for c in cv2.findContours(mascara, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0] if len(c) >= 3]
    caja_m = lambda c, giro, largo, ancho: [(c[0] + math.cos(giro) * u * largo / 2 + math.sin(giro) * v * ancho / 2,
                                            c[1] - math.sin(giro) * u * largo / 2 + math.cos(giro) * v * ancho / 2)
                                           for u, v in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    plataformas = []
    for e in EDIFICIOS:
        loma = e.get("estilo", {}).get("loma", 0)   # (fotos) el edificio está en lo alto de un talud de zacate
        for pol in contornos_px(e):
            plataformas.append({"pol": [a_metros(x, y) for x, y in pol], "subir": loma, "suave": 9.0 if loma else 7.0})
    # la escalera, las rampas y los descansos que suben al edificio en la loma arrancan abajo, al nivel de alrededor
    i_loma = next(i for i, pl in enumerate(plataformas) if pl["subir"])
    for el in elementos:
        if el["tipo"] in ("escalera", "descanso"):
            plataformas.append({"pol": caja_m(el["p"], el["giro"], el["largo"] + 1, el["ancho"] + 1), "nivel": 0.0, "suave": 1.0})
        elif el["tipo"] == "rampa":
            (ax_, az_), (bx_, bz_) = el["desde"], el["hasta"]
            giro_ = math.atan2(-(bz_ - az_), bx_ - ax_)
            plataformas.append({"pol": caja_m(((ax_ + bx_) / 2, (az_ + bz_) / 2), giro_, math.dist(el["desde"], el["hasta"]) + 1, el["ancho"] + 1),
                                "nivel": 0.0, "suave": 1.0})
    for pl in plataformas[i_loma + 1:]:
        if pl.get("nivel") == 0.0:
            pl.pop("nivel"); pl["como"] = i_loma; pl["bajar"] = True
    i_explanada = len(plataformas)
    plataformas.append({"pol": [a_metros(x, y) for x, y in EXPLANADA]})
    plataformas.append({"pol": [a_metros(x, y) for x, y in esquinas]})
    plataformas += [{"pol": pol} for pol in poligonos(lleno)]
    # (Sede) al construir el auditorio se excavó el pie del cerro: el frente del auditorio, la plaza y el baño quedan
    # a nivel; el cerro sigue detrás y lo contiene el sendero que sube a la explanada
    sendero = min((el for el in elementos if el["tipo"] == "pasillo"),
                  key=lambda el: math.dist(el["puntos"][0], a_metros(*SENDERO_EXPLANADA[0])))
    pts_ex = [p for e in EDIFICIOS if e["id"] == 5 for pol in contornos_px(e) for p in pol]
    bx_, by_ = BANO_MINIAUDITORIO
    pts_ex += [(bx_ + dx, by_ + dy) for dx in (-16, 16) for dy in (-16, 16)]
    pts_ex += [tuple(p) for p in np.argwhere(extra["plaza"] > 0)[:, ::-1][::50]]
    pts_ex += [(x / ESCALA + ORIGEN[0], z / ESCALA + ORIGEN[1]) for x, z in sendero["puntos"]]
    casco = cv2.convexHull(np.array(pts_ex, np.float32))[:, 0]
    # (anotaciones) el parqueo frente a Docencia y el asfalto que lo rodea quedan llanos, al nivel del parqueo
    # administrativo
    par_ = {el["id"]: el for el in elementos if el["tipo"] == "parqueo"}
    if 25 in par_ and 34 in par_:
        p6_, p8_ = par_[25], par_[34]
        esq6_ = caja_m(p6_["centro"], -p6_["giro"], p6_["largo"] + 2, p6_["ancho"] + 2)
        rojo_ = [(-101.3, 23.2), (-93.0, 21.6), (-92.4, 29.2), (-96.4, 37.4), (-109.1, 42.0), (-115.1, 38.2), (-122.0, 32.4)]
        casco6_ = cv2.convexHull(np.array(esq6_ + rojo_, np.float32))[:, 0]
        muestras8_ = [(p8_["centro"][0] + math.cos(-p8_["giro"]) * u + math.sin(-p8_["giro"]) * v,
                       p8_["centro"][1] - math.sin(-p8_["giro"]) * u + math.cos(-p8_["giro"]) * v)
                      for u in np.linspace(-p8_["largo"] / 2, p8_["largo"] / 2, 7) for v in np.linspace(-p8_["ancho"] / 2, p8_["ancho"] / 2, 4)]
        plataformas.append({"pol": [tuple(map(float, q)) for q in casco6_], "nivel_de": muestras8_, "suave": 5.0})
    i_excavado = len(plataformas)
    # (anotaciones) la plaza y el frente del auditorio quedan llanos, al nivel de la calle y de la entrada
    plataformas.append({"pol": [a_metros(float(x), float(y)) for x, y in casco], "nivel": NIVEL_ENTRADA, "suave": 2.0})
    plataformas += [{"pol": pol} for pol in poligonos(extra["plaza"])]
    cima = int(np.argmin([math.dist(p, a_metros(*CIMA_SENDERO)) for p in sendero["puntos"]]))
    rampas = [{"puntos": sendero["puntos"], "ancho": sendero["ancho"] + 2, "desde": i_excavado, "hasta": i_explanada, "cima": cima}]
    tubo = cv2.bitwise_or(cv2.bitwise_or(calles, acceso), cv2.bitwise_or(carretera, extra["calles_extra"]))
    # (anotaciones) bajo el puente de residencias la quebrada pasa abierta, no entubada: ahí se excava el cauce
    ej_ = np.array(PUENTE["eje"], np.float32)
    cv2.polylines(tubo, [np.round(ej_[2:-2]).astype(np.int32)], False, 0, int(12 / ESCALA))
    for el in elementos:   # pasillos y aceras cruzan la quebrada sobre una alcantarilla: ahí tampoco se excava
        if el["tipo"] in ("pasillo", "acera") and len(el.get("puntos", [])) > 1:
            pts = np.array([(x / ESCALA + ORIGEN[0], z / ESCALA + ORIGEN[1]) for x, z in el["puntos"]], np.int32)
            cv2.polylines(tubo, [pts], False, 255, int(el.get("ancho", 2) / ESCALA) + 4)
    info_r, alturas, _ = relieve.malla(terreno, relieve.muestras(datos_relieve, a_maqueta), plataformas, cauce_m, n_plano,
                                      tubo[y0:y1, x0:x1], rampas, LLANOS, CAUCE_SOMERO)
    print(f"Relieve: {info_r['nx']}x{info_r['nz']} celdas de {info_r['paso']} m, de {alturas.min():.1f} a {alturas.max():.1f} m")

    datos = {
        "nota": "Generado por herramientas/campus3d.py a partir del croquis oficial «Distribución de Aulas» (planta) y del "
                "plano de conjunto de la OEPI de 2010 (relieve y quebrada). Esquemático, no a escala.",
        "terreno": terreno,
        "relieve": relieve.codificar(info_r, alturas),
        "edificios": [edificio_json(e) for e in EDIFICIOS],
        "arboles": arboles,
        "cerca": cerca,
        "porton_pista": porton,
        "porton_residencias": porton_res,
        "plaza_entrada": plaza_entrada,
        "picnic": {"centro": a_metros(*PICNIC["centro"]), "radio": round(PICNIC["radio"] * ESCALA, 2)},
        "parqueo": {"centro": a_metros(*PARQUEO["rect"][:2]), "largo": round(PARQUEO["rect"][2] * ESCALA, 2),
                    "ancho": round(PARQUEO["rect"][3] * ESCALA, 2), "giro": round(math.radians(PARQUEO["rect"][4]), 3),
                    "divisor": round(PARQUEO["divisor"] - (PARQUEO["v"][0] + PARQUEO["v"][1]) / 2, 2),
                    # (anotaciones) filas de espacios en los bordes norte y sur (fondo en m) y espacio de discapacidad
                    "rayas_bordes": 5.0, "discapacidad": True},
        "planta": {"centro": a_metros(*PLANTA["centro"]), "giro": round(math.radians(PLANTA["giro"]), 3)},
        # (anotaciones) el puente lleva acera solo del lado este, donde llega la acera de la calle de las residencias
        "puente": {"centro": a_metros(*PUENTE["centro"]), "eje": [a_metros(x, y) for x, y in PUENTE["eje"]], "acera": "este"},
        "elementos": [{**el, "id": NUMERACION.get(el["id"]) if el.get("id") else el.get("id")} for el in elementos],
        "numeros": {"pista": NUMERACION[19], "porton_residencias": NUMERACION[20], "picnic": NUMERACION[21],
                    "planta": NUMERACION[22], "puente": NUMERACION[23], "parqueo_piscina": NUMERACION[33]},
        "pista": {"centro": a_metros(float(cx_pista), float(cy_pista)), "eje": round(float(eje_pista), 3), "medio_cancha": round(float(medio_cancha), 1)},
    }
    datos["salidas"] = salidas_carretera(np.clip(suelo, 0, 255).astype(np.uint8), datos["terreno"])
    (RAIZ / "src/data/campus3d.json").write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
    print(f"Maqueta: {len(EDIFICIOS)} edificios, {len(arboles)} árboles, {sum(len(c) for c in cerca)} puntos de cerca en {len(cerca)} tramos, textura {w}x{h}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
