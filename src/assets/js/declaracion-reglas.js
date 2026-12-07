// Reglas de la Declaración Jurada de Horario y Jornada de Trabajo (ORH, UCR).
// Mismo motor para el formulario del sitio y para los PDF que se suben: recibe la declaración tal como
// está escrita (tabla con un «De» y un «A» por día, y las Observaciones línea por línea) y devuelve
// el veredicto, la tabla de horas, los errores, los puntos a verificar y lo que está bien.
// Los códigos de regla (A1, B4, C2…) son los del documento de reglas del revisor (página «Declaración Jurada»).
// No usa el DOM: se prueba con node (herramientas/probar_declaracion.mjs).

export const DIAS = ["L", "K", "M", "J", "V", "S"];
export const NOMBRE_DIA = { L: "Lunes", K: "Martes", M: "Miércoles", J: "Jueves", V: "Viernes", S: "Sábado" };
export const JORNADAS = ["1/8", "1/4", "3/8", "1/2", "5/8", "3/4", "7/8", "1 TC"];
const ALMUERZO = [12 * 60, 13 * 60];
// C1: horas de contacto permitidas según la jornada del curso (criterio de la coordinación de carrera).
const CONTACTO = { 0.5: [7, 8], 0.375: [5, 6], 0.25: [3, 4], 0.125: [1, 2] };
const ACTIVIDADES = { contacto: "Contacto", consulta: "Consulta", preparacion: "Preparación" };

// ---------- utilidades de horas, fechas y jornadas ----------

// Acepta las formas en que se escriben las horas: 08:00, 8:00, 8, 0800, 08.00, 17:00:00, 8 a.m., 5:00 p. m.,
// 12 m.d., 17h, 17:00 hrs. El formato correcto del formulario es HH:MM en 24 horas (ver horaEstandar).
export function minutos(txt) {
  if (txt == null) return null;
  let t = String(txt).trim().toLowerCase().replace(/\u00a0/g, " ");
  if (!t) return null;
  t = t.replace(/\s*(horas|hrs?\.?|h)$/, "").replace(/\s+/g, "");
  let suf = "";
  const ms = t.match(/(a\.?m\.?|p\.?m\.?|m\.?d\.?|m\.?)$/);
  if (ms && /\d/.test(t.slice(0, ms.index))) { suf = ms[1].replace(/\./g, ""); t = t.slice(0, ms.index); }
  const m = t.match(/^(\d{1,2})(?:[:.](\d{2}))?(?::(\d{2}))?$/) || t.match(/^(\d{2})(\d{2})$/);
  if (!m) return null;
  let h = +m[1];
  const mi = m[2] ? +m[2] : 0, seg = m[3] ? +m[3] : 0;
  if (suf === "pm" && h < 12) h += 12;
  if (suf === "am" && h === 12) h = 0;
  if ((suf === "md" || suf === "m") && h !== 12) return null;
  if (h > 24 || mi > 59 || seg > 59 || (h === 24 && (mi || seg))) return null;
  return h * 60 + mi;
}

// ¿Está escrita como pide el formulario? HH:MM en 24 horas (08:00, 17:30).
export function horaEstandar(txt) {
  return /^([01]\d|2[0-3]):[0-5]\d$/.test(String(txt ?? "").trim());
}

export function hora(min) {
  if (min == null) return "";
  return String(Math.floor(min / 60)).padStart(2, "0") + ":" + String(min % 60).padStart(2, "0");
}

// «08:00» → «08», «08:30» → «08:30» (como se escribe en Observaciones)
export function horaCorta(min) {
  return min % 60 ? hora(min) : String(Math.floor(min / 60)).padStart(2, "0");
}

export function normalHora(txt) {
  const m = minutos(txt);
  return m == null ? String(txt ?? "").trim() : hora(m);
}

// Sumas de horas como se leen en un reloj: 40 → «40», 19 horas y media → «19:30»
export function horas(min) {
  const m = Math.round(Math.abs(min)), r = m % 60;
  return `${min < 0 ? "-" : ""}${Math.floor(m / 60)}${r ? ":" + String(r).padStart(2, "0") : ""}`;
}

// Un final de lección (16:50) se declara como hora completa (17:00): del minuto 50 en adelante sube a la hora.
export function horaCompleta(min) {
  return min != null && min % 60 >= 50 ? min + 60 - (min % 60) : min;
}

export function fraccion(txt) {
  if (txt == null) return null;
  const t = String(txt).trim().toLowerCase().replace(",", ".").replace(/\s+/g, " ");
  if (!t) return null;
  if (/^(1\s*)?(tc|t\.c\.|tiempo completo)$/.test(t) || t === "1") return 1;
  if (t === "½" || t === "medio tiempo") return 0.5;
  if (t === "¼") return 0.25;
  const m = t.match(/^(\d+)\s*\/\s*(\d+)(?:\s*(tc|t\.c\.))?$/);
  if (m && +m[2]) return +m[1] / +m[2];
  const d = t.match(/^\d*\.\d+$/);
  return d ? +t : null;
}

export function textoJornada(f) {
  const n = { 0.125: "1/8", 0.25: "1/4", 0.375: "3/8", 0.5: "1/2", 0.625: "5/8", 0.75: "3/4", 0.875: "7/8", 1: "1 TC", 1.25: "1¼ TC" };
  return n[Math.round(f * 1000) / 1000] || String(Math.round(f * 1000) / 1000).replace(".", ",") + " TC";
}

export function fecha(txt) {
  const m = String(txt ?? "").trim().match(/^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2}|\d{4})$/);
  if (!m) return null;
  const a = m[3].length === 2 ? 2000 + +m[3] : +m[3];
  const d = new Date(Date.UTC(a, +m[2] - 1, +m[1]));
  return d.getUTCDate() === +m[1] && d.getUTCMonth() === +m[2] - 1 ? d : null;
}

export function textoFecha(d) {
  return d ? `${d.getUTCDate()}/${d.getUTCMonth() + 1}/${d.getUTCFullYear()}` : "";
}

function solapan(a, b) { return a[0] < b[1] && b[0] < a[1]; }

function unir(tramos) {
  const t = tramos.filter((x) => x[1] > x[0]).map((x) => [x[0], x[1]]).sort((a, b) => a[0] - b[0]);
  const out = [];
  for (const x of t) {
    if (out.length && x[0] <= out[out.length - 1][1]) out[out.length - 1][1] = Math.max(out[out.length - 1][1], x[1]);
    else out.push(x);
  }
  return out;
}

const suma = (t) => t.reduce((s, x) => s + (x[1] - x[0]), 0);
const sinTildes = (t) => String(t ?? "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

// ---------- datos de la persona (encabezado de un PDF subido; nunca salen del dispositivo) ----------

export function leerPersona(texto) {
  // los PDF exportados de Excel parten las etiquetas («Nombre de l a persona funcionar ia»): se admiten espacios entre letras
  const suelta = (e) => new RegExp(e.replace(/ /g, "").split("").map((c) => c === "o" ? "[oó]" : c === "e" ? "[eé]" : c).join("\\s*") + "\\s*:?", "i");
  // se admiten también las etiquetas del formulario anterior («Número de cédula», «Dirección electrónica»…)
  const una = (...res) => new RegExp(res.map((r) => r.source).join("|"), "i");
  const campos = [["nombre", una(suelta("Nombre de la persona funcionaria"), /Nombre\s+del\s+funcionario\s*(?:\(\s*a?\s*\)?)?\s*:?/)],
    ["identificacion", una(/N[uú]mero\s+de\s+c[eé]dula\s*:?/, suelta("Identificacion"))],
    ["telefono", una(/N[uú]mero\s+de\s+tel[eé]fono(?:\s+del\s+dom[a-z]*)?\s*:?/, suelta("Telefono"))],
    ["unidad", suelta("Unidad Academica o Administrativa")], ["correo", una(suelta("Correo electronico"), /Direcci[oó]n\s+electr[oó]nica\s*:?/)]];
  const t = String(texto ?? "").replace(/\s+/g, " ");
  const halladas = campos.map(([k, re]) => { const m = t.match(re); return m && { k, ini: m.index, fin: m.index + m[0].length }; }).filter(Boolean).sort((a, b) => a.ini - b.ini);
  const per = {};
  halladas.forEach((h, i) => {
    const v = t.slice(h.fin, halladas[i + 1]?.ini ?? t.length).replace(/_{2,}/g, " ").trim();
    if (v) per[h.k] = v.slice(0, 120);
  });
  return per;
}

// ---------- Observaciones ----------

const RE_RANGO = /(\d{1,2}(?:[:.]\d{2})?)\s*(?:a\.?\s*m\.?|p\.?\s*m\.?|md|m\.d\.)?\s*(?:a|al|-|–|—|hasta)\s*(\d{1,2}(?:[:.]\d{2})?)\s*(a\.?\s*m\.?|p\.?\s*m\.?|md|m\.d\.)?/y;

function rangoHoras(a, b, suf) {
  let x = minutos(a), y = minutos(b);
  if (x == null || y == null) return null;
  if (suf && /^p/i.test(suf) && y < 12 * 60) y += 12 * 60;
  // «1 a 5» se lee de la tarde: nadie trabaja de 1 a 5 de la madrugada en una declaración
  if (x < 7 * 60 && x >= 60) x += 12 * 60;
  if (y <= x && y + 12 * 60 > x && y < 12 * 60) y += 12 * 60;
  return y > x ? [x, y] : null;
}

// Un renglón puede traer varias etiquetas seguidas («Coordinación: L 13-18. Consejo: V 8-12»): se separa
// antes de leerlo, porque cada una puede corresponder a una fila distinta de la tabla.
const RE_ETIQUETA = /:(?=\s*(?:(?:contacto|consulta|atenci[oó]n|preparaci[oó]n|clases|lecciones)\b|[LKMJVS](?:\s*(?:,|y|e|-)\s*[LKMJVS])*\s*\d))/gi;
const RE_ACTIVIDAD = /(?:contacto|consulta|atenci[oó]n|preparaci[oó]n|clases|lecciones)\s*$/i;
const RE_FIN_RANGO = /\d{1,2}(?:[:.]\d{2})?\s*(?:a\.?\s*m\.?|p\.?\s*m\.?|md|m\.d\.|hrs?\.?|h)?\s*(?:a|al|-|–|—|hasta)\s*\d{1,2}(?:[:.]\d{2})?(?:\s*(?:a\.\s*m\.|p\.\s*m\.|am\b|pm\b|md\b|m\.d\.|hrs?\b\.?|h\b))?/gi;

export function separarObservaciones(linea) {
  const txt = String(linea ?? "");
  // los paréntesis son notas: no cuentan para cortar (se tapan sin cambiar las posiciones)
  const plano = txt.replace(/\([^)]*\)/g, (n) => "_".repeat(n.length));
  const cortes = [0];
  for (const m of plano.matchAll(RE_ETIQUETA)) {
    const antes = plano.slice(cortes[cortes.length - 1], m.index);
    if (RE_ACTIVIDAD.test(antes)) continue; // «– Consulta:» sigue siendo la misma línea
    const rangos = [...antes.matchAll(RE_FIN_RANGO)];
    if (!rangos.length) continue; // es la primera etiqueta del renglón
    const u = rangos[rangos.length - 1];
    const cola = antes.slice(u.index + u[0].length);
    const sep = cola.match(/^[\s.;,|/–—-]*/)[0];
    if (!/[a-záéíóúñ]{2}/i.test(cola.slice(sep.length))) continue;
    cortes.push(cortes[cortes.length - 1] + u.index + u[0].length + sep.length);
  }
  return cortes.map((c, i) => txt.slice(c, cortes[i + 1]).trim()).filter(Boolean);
}

// Lee una línea de Observaciones: «Etiqueta: [Actividad:] DÍAS h a h y h a h, DÍAS h a h – Actividad: …»
export function leerObservacion(linea) {
  const original = String(linea ?? "").trim();
  const notas = [];
  let txt = original.replace(/\(([^)]*)\)/g, (_, n) => { notas.push(n.trim()); return " "; });
  let etiqueta = "";
  const i = txt.search(/:\s*(?:(?:contacto|consulta|atenci[oó]n|preparaci[oó]n|clases|lecciones)\b|[LKMJVS](?:\s*[,y-]\s*[LKMJVS])*\s*\d)/i);
  if (i > 0) { etiqueta = txt.slice(0, i).trim(); txt = txt.slice(i + 1); }
  else {
    const j = txt.search(/\b[LKMJVS](?:\s*[,y]\s*[LKMJVS])*\s*\d/);
    if (j > 0) { etiqueta = txt.slice(0, j).replace(/[:\-–\s]+$/, "").trim(); txt = txt.slice(j); }
  }
  const tramos = [], dudas = [];
  let dias = [], actividad = "", pos = 0;
  const s = txt;
  while (pos < s.length) {
    const resto = s.slice(pos);
    let m;
    if ((m = resto.match(/^\s*(contacto|consulta|atenci[oó]n|preparaci[oó]n|clases|lecciones)\s*:?/i))) {
      const p = sinTildes(m[1]);
      actividad = p.startsWith("prep") ? "preparacion" : p === "consulta" || p.startsWith("atenc") ? "consulta" : "contacto";
      pos += m[0].length; dias = []; continue;
    }
    if ((m = resto.match(/^\s*([LKMJVS])\s*(?:a|-|–)\s*([LKMJVS])\b(?!\s*\d)/))) {
      const a = DIAS.indexOf(m[1]), b = DIAS.indexOf(m[2]);
      if (a >= 0 && b >= a) { dias = DIAS.slice(a, b + 1); pos += m[0].length; continue; }
    }
    if ((m = resto.match(/^\s*([LKMJVS](?:\s*(?:,|y|e)\s*[LKMJVS])*)(?![A-Za-zÁÉÍÓÚÑáéíóúñ])/))) {
      dias = m[1].split(/\s*(?:,|y|e)\s*/).map((x) => x.trim()).filter(Boolean);
      pos += m[0].length; continue;
    }
    RE_RANGO.lastIndex = 0;
    const r = RE_RANGO.exec(resto.replace(/^\s+/, ""));
    if (r) {
      const salto = resto.length - resto.replace(/^\s+/, "").length;
      const rango = rangoHoras(r[1], r[2], r[3]);
      if (!dias.length) dudas.push(`horas sin día: «${r[0].trim()}»`);
      else if (!rango) dudas.push(`horas que no se entienden: «${r[0].trim()}»`);
      else for (const d of dias) tramos.push({ dia: d, de: rango[0], a: rango[1], actividad });
      pos += salto + r[0].length; continue;
    }
    pos += 1;
  }
  return { texto: original, etiqueta, notas, tramos, dudas };
}

// Escribe las Observaciones de una fila a partir de sus tramos (lo usa el formulario del sitio).
export function escribirObservacion(etiqueta, tramos, nota = "", esCurso = false) {
  const grupos = new Map();
  const acts = esCurso ? ["contacto", "consulta", "preparacion", ""] : [null];
  const partes = [];
  for (const act of acts) {
    const porDia = {};
    for (const t of tramos) {
      if (act !== null && (t.actividad || "") !== act) continue;
      (porDia[t.dia] ||= []).push([t.de, t.a]);
    }
    grupos.clear();
    for (const d of DIAS) {
      if (!porDia[d]) continue;
      const clave = unir(porDia[d]).map((x) => `${horaCorta(x[0])} a ${horaCorta(x[1])}`).join(" y ");
      if (!grupos.has(clave)) grupos.set(clave, []);
      grupos.get(clave).push(d);
    }
    if (!grupos.size) continue;
    const txt = [...grupos].map(([h, ds]) => `${ds.join(", ")} ${h}`).join(", ");
    partes.push(act ? `${ACTIVIDADES[act]}: ${txt}` : act === "" && esCurso ? `Sin clasificar: ${txt}` : txt);
  }
  const cuerpo = partes.join(" – ");
  return `${etiqueta ? etiqueta + ": " : ""}${cuerpo}${nota ? ` (${nota})` : ""}`.trim();
}

// ---------- revisión ----------

function nombreFila(f) {
  const n = [f.cargo, f.lugar].filter(Boolean).join(", ");
  return `${f.seccion === "ucr" ? "UCR" : "Otra institución"} fila ${f.n}${n ? ` (${n})` : ""}`;
}

export function claseOtra(f) {
  if (f.clase) return f.clase;
  const t = sinTildes(`${f.lugar} ${f.cargo}`);
  if (/fundevi|fundacion|fundaci/.test(t)) return "fundacion";
  if (/\b(una|tec|uned|utn|ucr|cunlimon|colegio universitario|mep|ccss|ice|inder|ina|ministerio|municipalidad|escuela|liceo|colegio|cuc|cun|poder judicial|asamblea|conare|universidad nacional|universidad tecnica)\b/.test(t)) return "estatal";
  if (/\b(s\.?a\.?|srl|ltda|privad|universidad latina|ulacit|uisil|ulatina|empresa)\b/.test(t)) return "privada";
  return "";
}

const esGestion = (f) => /coordin|direcc|director|jef|decan|vicerrector|gestion|administra/.test(sinTildes(f.cargo));

/**
 * declaracion = {
 *   persona: {nombre, identificacion, telefono, unidad, correo},
 *   filas: [{seccion: "ucr"|"otras", lugar, cargo, jornada, desde, hasta, dias: {L: {de, a}, …},
 *            tipo?: "curso"|"coordinacion"|"investigacion"|"accion"|"administrativo"|"otro",
 *            clase?: "estatal"|"privada"|"fundacion", respaldo?, venceRespaldo?}],
 *   observaciones: ["línea", …],
 *   firmas?: {declarante, superior, jefatura} (true/false/null),
 *   jornadaNombrada?: "1 TC", cuartoAdicional?: bool, origen: "formulario"|"pdf"
 * }
 */
export function revisar(decl) {
  const errores = [], verificar = [], bien = [];
  const err = (regla, gravedad, donde, texto, correccion) => errores.push({ regla, gravedad, donde, texto, correccion });
  const ver = (regla, texto) => verificar.push({ regla, texto });

  // filas con algo escrito
  const filas = [];
  for (const sec of ["ucr", "otras"]) {
    let n = 0;
    for (const f of decl.filas || []) {
      if (f.seccion !== sec) continue;
      const dias = {};
      for (const d of DIAS) {
        const x = f.dias?.[d] || {};
        let de = minutos(x.de), a = minutos(x.a), doce = false;
        // 12 horas sin a.m./p.m.: «1:00 a 5:00» es de 13:00 a 17:00; «8:00 a 2:00», de 08:00 a 14:00
        if (de != null && a != null && a <= de && a < 12 * 60 && a + 12 * 60 > de) { a += 12 * 60; doce = true; }
        if (de != null && a != null && de >= 60 && de < 7 * 60 && a <= 12 * 60 && a > de) { de += 12 * 60; a += 12 * 60; doce = true; }
        const incompleta = [de, a].some((v) => v !== horaCompleta(v));
        de = horaCompleta(de); a = horaCompleta(a);
        if (x.de || x.a) dias[d] = { de, a, deTxt: x.de || "", aTxt: x.a || "", doce, incompleta };
      }
      const vacia = !f.lugar && !f.cargo && !f.jornada && !f.desde && !f.hasta && !Object.keys(dias).length;
      if (vacia) continue;
      // renglón con solo horas: es el segundo tramo de la fila de arriba (como en el formulario de la ORH)
      const previa = filas[filas.length - 1];
      if (previa?.seccion === sec && !f.lugar && !f.cargo && !f.jornada && !f.desde && !f.hasta) {
        for (const [d, x] of Object.entries(dias)) {
          const y = previa.dias[d];
          if (!y) previa.dias[d] = x;
          else if (x.de != null && x.a != null && y.de != null && y.a != null) previa.dias[d] = { ...y, de: Math.min(y.de, x.de), a: Math.max(y.a, x.a),
            deTxt: x.de < y.de ? x.deTxt : y.deTxt, aTxt: x.a > y.a ? x.aTxt : y.aTxt, doce: y.doce || x.doce, incompleta: y.incompleta || x.incompleta };
        }
        continue;
      }
      n++;
      filas.push({ ...f, n, dias, frac: fraccion(f.jornada), clase: sec === "otras" ? claseOtra(f) : "ucr" });
    }
  }
  if (!filas.length) {
    return { veredicto: "No se debe firmar así", nivel: "mal", filas: [], horas: [], totales: {}, errores: [{ regla: "—", gravedad: "grave", donde: "Tabla", texto: "La declaración no tiene ninguna fila llena.", correccion: "Agregue al menos su nombramiento en la UCR." }], verificar: [], bien: [], observaciones: [] };
  }

  // 1. datos de cada fila
  for (const f of filas) {
    const donde = nombreFila(f);
    const faltan = [];
    if (!f.lugar) faltan.push("lugar de trabajo");
    if (!f.cargo) faltan.push("cargo o categoría");
    if (!f.jornada) faltan.push("jornada");
    if (!f.desde) faltan.push("vigencia desde");
    if (!f.hasta) faltan.push("vigencia hasta");
    if (!Object.keys(f.dias).length) faltan.push("horario");
    if (faltan.length) err("B11", "grave", donde, `Faltan datos: ${faltan.join(", ")}.`, "Complete cada celda de la fila; una fila a medias no se puede revisar ni firmar.");
    if (f.jornada && f.frac == null) err("B1", "grave", donde, `La jornada «${f.jornada}» no es una fracción de tiempo completo.`, `Use una de estas: ${JORNADAS.join(", ")}.`);
    for (const d of Object.keys(f.dias)) {
      const x = f.dias[d];
      if (x.de == null || x.a == null) err("B11", "grave", `${donde}, ${NOMBRE_DIA[d]}`, `Horario incompleto o ilegible: «${x.deTxt || "—"}» a «${x.aTxt || "—"}».`, "Escriba la hora de inicio y la de fin como HH:MM en 24 horas (por ejemplo 13:00).");
      else if (x.a <= x.de) err("B11", "grave", `${donde}, ${NOMBRE_DIA[d]}`, `La hora final (${hora(x.a)}) no es posterior a la inicial (${hora(x.de)}).`, "Corrija el horario; use formato de 24 horas.");
    }
  }

  // 1b. horas escritas fuera del formato HH:MM de 24 horas: se leen igual, pero se pide estandarizarlas
  const raras = [];
  for (const f of filas) for (const d of Object.keys(f.dias)) {
    const x = f.dias[d];
    if (x.de == null || x.a == null) continue;
    const malas = [x.deTxt, x.aTxt].filter((v) => v && !horaEstandar(v));
    if (malas.length || x.doce) raras.push(`${f.seccion === "ucr" ? "UCR" : "otras"} fila ${f.n}, ${NOMBRE_DIA[d]}: «${x.deTxt}» a «${x.aTxt}»${x.doce ? ` (se leyó ${hora(x.de)}–${hora(x.a)})` : ""}`);
  }
  if (raras.length) err("B11", "menor", "Horas", `Hay horas fuera del formato del formulario; se leyeron igual, pero un revisor puede objetarlas: ${raras.slice(0, 6).join("; ")}${raras.length > 6 ? `; y ${raras.length - 6} más` : ""}.`, "Escriba todas las horas como HH:MM en 24 horas, con dos cifras y sin segundos ni a.m./p.m. (por ejemplo 08:00, 13:00, 17:30).");

  // 1c. horas que deben declararse completas (se suman ya completadas, para que todo calce)
  const cortas = [];
  for (const f of filas) for (const d of Object.keys(f.dias)) {
    const x = f.dias[d];
    if (x.incompleta) cortas.push(`${f.seccion === "ucr" ? "UCR" : "otras"} fila ${f.n}, ${NOMBRE_DIA[d]}: «${x.deTxt}» a «${x.aTxt}» → ${hora(x.de)} a ${hora(x.a)}`);
  }
  for (const l of decl.observaciones || []) {
    if (leerObservacion(l).tramos.some((t) => t.de !== horaCompleta(t.de) || t.a !== horaCompleta(t.a))) cortas.push(`Observaciones: «${String(l).slice(0, 60)}»`);
  }
  if (cortas.length) err("B11", "menor", "Horas completas", `Hay horas como 16:50 que deben declararse completas (17:00): ${cortas.slice(0, 6).join("; ")}${cortas.length > 6 ? `; y ${cortas.length - 6} más` : ""}. La suma se hizo con la hora completa.`, "Escriba la hora completa en la tabla y en las Observaciones.");

  // 2. fechas (B6, B7)
  const formatos = new Set();
  for (const f of filas) {
    const donde = nombreFila(f);
    for (const [campo, v] of [["desde", f.desde], ["hasta", f.hasta]]) {
      if (!v) continue;
      const d = fecha(v);
      if (!d) { err("B7", "grave", `${donde}, vigencia ${campo}`, `La fecha «${v}» no es válida.`, "Escríbala como d/m/aaaa (por ejemplo 20/7/2026)."); continue; }
      formatos.add(/\//.test(v) && /\d{4}$/.test(v) ? "d/m/aaaa" : v.replace(/\d+/g, (x) => "#".repeat(Math.min(x.length, 4))));
    }
    const a = fecha(f.desde), b = fecha(f.hasta);
    if (a && b && b < a) err("B6", "grave", donde, `La vigencia termina (${f.hasta}) antes de empezar (${f.desde}).`, "Corrija las fechas según el nombramiento.");
    const vence = fecha(f.venceRespaldo);
    if (b && vence && b > vence) err("B6", "grave", donde, `La vigencia declarada llega al ${f.hasta}, pero el respaldo vence el ${f.venceRespaldo}.`, `Declare hasta ${f.venceRespaldo} o consiga el respaldo que cubra el resto del periodo.`);
  }
  const malas = [...formatos].filter((x) => x !== "d/m/aaaa");
  if (malas.length) err("B7", "menor", "Vigencias", formatos.size > 1 && formatos.has("d/m/aaaa") ? "Las fechas mezclan formatos." : "Las fechas no usan el formato d/m/aaaa (usan guiones u otro separador).", "Escriba todas las fechas como d/m/aaaa, por ejemplo 20/7/2026.");

  // 3. Observaciones: se leen y se asignan a la fila cuyo horario las contiene (B4)
  const obs = (decl.observaciones || []).flatMap(separarObservaciones).map(leerObservacion);
  const partes = []; // una línea puede repartirse entre varias filas (un curso en dos recintos)
  for (const o of obs) {
    o.tramos = o.tramos.map((t) => ({ ...t, de: horaCompleta(t.de), a: horaCompleta(t.a) }));
    o.fila = null;
    if (!o.tramos.length) { o.sinHorario = true; partes.push(o); continue; }
    let mejor = null;
    const candidatas = [];
    for (const f of filas) {
      let dentro = 0, cruce = 0;
      for (const t of o.tramos) {
        const x = f.dias[t.dia];
        if (!x || x.de == null || x.a == null) continue;
        if (t.de >= x.de && t.a <= x.a) dentro++;
        if (solapan([t.de, t.a], [x.de, x.a])) cruce++;
      }
      const etq = sinTildes(o.etiqueta), cargo = sinTildes(f.cargo), lugar = sinTildes(f.lugar);
      const pista = (cargo && etq.includes(cargo)) || (lugar && etq.includes(lugar)) ? 0.5 : 0;
      const puntos = dentro * 2 + cruce + pista + (dentro === o.tramos.length ? 100 : 0);
      if (cruce) candidatas.push({ f, puntos });
      if (cruce && (!mejor || puntos > mejor.puntos)) mejor = { f, puntos, completa: dentro === o.tramos.length };
    }
    if (!mejor) { partes.push(o); continue; }
    o.fila = mejor.f; o.completa = mejor.completa;
    // cada tramo va a la fila cuyo horario lo contiene; si ninguna lo contiene, a la que se le cruza
    candidatas.sort((a, b) => b.puntos - a.puntos);
    const cabe = (f, t) => { const x = f.dias[t.dia]; return x && x.de != null && x.a != null && t.de >= x.de && t.a <= x.a; };
    const toca = (f, t) => { const x = f.dias[t.dia]; return x && x.de != null && x.a != null && solapan([t.de, t.a], [x.de, x.a]); };
    const orden = [mejor.f, ...candidatas.map((c) => c.f).filter((f) => f !== mejor.f)];
    if (!o.tramos.some((t) => !cabe(mejor.f, t) && orden.some((f) => cabe(f, t)))) { partes.push(o); continue; }
    const grupos = new Map();
    for (const t of o.tramos) {
      const f = orden.find((g) => cabe(g, t)) || orden.find((g) => toca(g, t)) || mejor.f;
      if (!grupos.has(f)) grupos.set(f, []);
      grupos.get(f).push(t);
    }
    let primera = true;
    for (const [f, tramos] of grupos) {
      partes.push({ ...o, fila: f, tramos, completa: tramos.every((t) => cabe(f, t)), dudas: primera ? o.dudas : [], compartida: o });
      primera = false;
    }
  }
  obs.length = 0;
  obs.push(...partes);
  for (const o of obs) {
    if (o.dudas.length) err("B4", "menor", `Observaciones: «${o.texto.slice(0, 60)}${o.texto.length > 60 ? "…" : ""}»`, `Parte del horario no se puede leer (${o.dudas.join("; ")}).`, "Escriba cada tramo como «K 08 a 12 y 13 a 15»: día, hora inicial «a» hora final.");
    if (o.sinHorario) continue;
    if (!o.fila) err("B4", "grave", `Observaciones: «${o.texto.slice(0, 70)}»`, "Esta línea no coincide con el horario de ninguna fila de la tabla.", "Corrija la línea o la tabla para que digan los mismos días y horas.");
  }

  // 4. horas de cada fila (B1, B3, B4)
  for (const f of filas) {
    const donde = nombreFila(f);
    const mias = obs.filter((o) => o.fila === f);
    f.obs = mias;
    f.tramos = {};
    const porDiaObs = {};
    for (const o of mias) for (const t of o.tramos) (porDiaObs[t.dia] ||= []).push(t);
    f.efectivas = 0;
    f.crudas = 0;
    let almuerzoDentro = 0; // minutos de 12:00–13:00 declarados de corrido (pueden contarse o no)
    const diasAlmuerzo = [];
    const corrido = (d, de, a) => {
      const m = Math.min(a, ALMUERZO[1]) - Math.max(de, ALMUERZO[0]);
      // solo si hay trabajo antes y después: un tramo que empieza o termina en el almuerzo no es ambiguo
      if (de < ALMUERZO[0] && a > ALMUERZO[1] && m > 0) { almuerzoDentro += m; diasAlmuerzo.push(NOMBRE_DIA[d]); }
    };
    for (const d of DIAS) {
      const x = f.dias[d];
      const tObs = porDiaObs[d];
      if (x && x.de != null && x.a != null && x.a > x.de) {
        f.crudas += x.a - x.de;
        if (tObs) {
          const u = unir(tObs.map((t) => [t.de, t.a]));
          f.tramos[d] = u;
          const ini = u[0][0], fin = u[u.length - 1][1];
          if (ini !== x.de || fin !== x.a) err("B4", "grave", `${donde}, ${NOMBRE_DIA[d]}`, `La tabla dice ${hora(x.de)}–${hora(x.a)}, pero las Observaciones dicen ${u.map((y) => `${hora(y[0])}–${hora(y[1])}`).join(" y ")}.`, "Deje los mismos horarios en la tabla y en las Observaciones.");
          for (const y of u) corrido(d, y[0], y[1]);
        } else {
          let t = [[x.de, x.a]];
          if (x.de < ALMUERZO[0] && x.a > ALMUERZO[1]) {
            t = [[x.de, ALMUERZO[0]], [ALMUERZO[1], x.a]];
            corrido(d, x.de, x.a);
          } else if (x.de < ALMUERZO[1] && x.a > ALMUERZO[0] && (x.de > ALMUERZO[0] || x.a < ALMUERZO[1])) {
            ver("B3", `${donde}, ${NOMBRE_DIA[d]}: el tramo ${hora(x.de)}–${hora(x.a)} toca la hora de almuerzo; confirme que no es tiempo de almuerzo.`);
          }
          f.tramos[d] = t;
        }
        // sin Observación el tramo ya quedó partido; con Observación de corrido, la suma incluye el almuerzo
        f.efectivas += suma(f.tramos[d]);
      } else if (tObs) {
        const u = unir(tObs.map((t) => [t.de, t.a]));
        err("B4", "grave", `${donde}, ${NOMBRE_DIA[d]}`, `Las Observaciones declaran ${NOMBRE_DIA[d]} ${u.map((y) => `${hora(y[0])}–${hora(y[1])}`).join(" y ")}, pero la tabla no tiene horario ese día.`, "Agregue el horario en la tabla o quítelo de las Observaciones.");
      }
    }
    // tramos de la Observación que caen fuera del horario de la tabla
    for (const o of mias) if (!o.completa) {
      const fuera = o.tramos.filter((t) => { const x = f.dias[t.dia]; return !x || x.de == null || t.de < x.de || t.a > x.a; });
      for (const t of fuera.slice(0, 3)) if (f.dias[t.dia]) err("B4", "grave", `${donde}, ${NOMBRE_DIA[t.dia]}`, `Observaciones: ${hora(t.de)}–${hora(t.a)} se sale del horario de la tabla (${hora(f.dias[t.dia].de)}–${hora(f.dias[t.dia].a)}).`, "Ajuste la tabla o la Observación para que coincidan.");
    }
    f.esperadas = f.frac != null ? Math.round(f.frac * 40 * 60) : null;
    // dos sumas: sin contar el almuerzo declarado de corrido y contándolo
    const enTramos = DIAS.reduce((n, d) => n + (f.tramos[d] || []).reduce((m, [de, a]) => m + (de < ALMUERZO[0] && a > ALMUERZO[1] ? ALMUERZO[1] - ALMUERZO[0] : 0), 0), 0);
    f.sinAlmuerzo = f.efectivas - enTramos;
    f.conAlmuerzo = f.sinAlmuerzo + almuerzoDentro;
    f.efectivas = f.sinAlmuerzo;
    if (almuerzoDentro) {
      const e = f.esperadas;
      const cabe = e != null && e >= f.sinAlmuerzo && e <= f.conAlmuerzo;
      if (cabe) f.efectivas = e;
      else f.efectivas = e != null && e > f.conAlmuerzo ? f.conAlmuerzo : f.sinAlmuerzo;
      const lectura = e == null ? "" : e === f.conAlmuerzo ? ` La fila solo cuadra con ${horas(e)} h si el almuerzo se cuenta como trabajado; sin contarlo, faltan horas.`
        : e === f.sinAlmuerzo ? ` La fila cuadra con ${horas(e)} h solo si el almuerzo NO se cuenta; contándolo, sobran horas.`
        : cabe ? ` Para llegar a ${horas(e)} h debe contar como trabajada solo una parte de esos almuerzos: indíquelo en Observaciones.`
        : ` De ninguna de las dos formas da las ${horas(e)} h de la jornada.`;
      ver("B3", `Alerta de almuerzo, ${donde} (${[...new Set(diasAlmuerzo)].join(", ")}): sin contar el almuerzo son ${horas(f.sinAlmuerzo)} h; contándolo, ${horas(f.conAlmuerzo)} h.${lectura} Confirme cuál es su caso antes de firmar.`);
    }
    if (f.esperadas != null && f.efectivas && f.efectivas !== f.esperadas) {
      const dif = f.efectivas - f.esperadas;
      err("B1", "grave", donde, `Declara ${f.jornada} (${horas(f.esperadas)} h), pero el horario suma ${horas(f.efectivas)} h: ${dif > 0 ? "sobran" : "faltan"} ${horas(Math.abs(dif))} h.`, `Ajuste el horario para que sume ${horas(f.esperadas)} h, o corrija la jornada si el nombramiento es otro.`);
    }
  }

  // 5. carga docente (C1–C4)
  for (const f of filas) {
    if (f.obs.some((o) => o.compartida)) continue; // se revisa por curso, más abajo
    const conAct = f.obs.some((o) => o.tramos.some((t) => t.actividad));
    if (!(f.tipo === "curso" || conAct)) continue;
    const donde = nombreFila(f);
    const sumaAct = (act) => {
      const porDia = {};
      for (const o of f.obs) for (const t of o.tramos) if ((t.actividad || "") === act) (porDia[t.dia] ||= []).push([t.de, t.a]);
      return Object.values(porDia).reduce((s, t) => s + suma(unir(t)), 0);
    };
    const c = sumaAct("contacto"), q = sumaAct("consulta"), p = sumaAct("preparacion"), sc = sumaAct("");
    f.docente = { contacto: c, consulta: q, preparacion: p, sinClasificar: sc };
    const rango = CONTACTO[f.frac];
    if (!conAct) { err("C1", "grave", donde, "Es un curso, pero el horario no separa contacto, consulta y preparación.", "En el detalle de la fila, marque cada tramo como contacto, consulta o preparación."); continue; }
    if (sc) err("C3", "menor", donde, `${horas(sc)} h del curso no dicen si son contacto, consulta o preparación.`, "Clasifique esos tramos.");
    if (!rango) ver("C1", `${donde}: no hay referencia de horas de contacto para una jornada de ${f.jornada}; la tabla de la coordinación cubre 1/8, 1/4, 3/8 y 1/2.`);
    else if (c / 60 < rango[0] || c / 60 > rango[1]) err("C1", "grave", donde, `Contacto: ${horas(c)} h. Para ${f.jornada} se permiten ${rango[0]} o ${rango[1]} h.`, `Declare ${rango[0]} o ${rango[1]} h de contacto, según el curso.`);
    if (c && q !== c / 2) err("C2", "grave", donde, `Consulta: ${horas(q)} h. Con ${horas(c)} h de contacto deben ser ${horas(c / 2)} h (media hora por cada hora de contacto).`, `Declare ${horas(c / 2)} h de consulta.`);
    if (f.esperadas != null && c && q === c / 2) {
      const debe = f.esperadas - c - q;
      if (p === debe && rango && c / 60 >= rango[0] && c / 60 <= rango[1] && !sc) bien.push(`${donde}: contacto ${horas(c)} h, consulta ${horas(q)} h y preparación ${horas(p)} h cumplen C1–C3.`);
      if (p !== debe) err("C3", "grave", donde, `Preparación: ${horas(p)} h. El resto de la jornada (${horas(f.esperadas)} − ${horas(c)} − ${horas(q)}) es ${horas(debe)} h.`, `Declare ${horas(debe)} h de preparación.`);
    }
  }

  // 5b. cursos repartidos entre filas, y las demás líneas con actividades de esas mismas filas
  const filasRepartidas = new Set(obs.filter((o) => o.compartida).map((o) => o.fila));
  const cursos = new Set(obs.filter((o) => filasRepartidas.has(o.fila)).map((o) => o.compartida || o));
  for (const o of cursos) {
    if (!o.tramos.some((t) => t.actividad)) continue;
    const donde = `Observaciones: ${o.etiqueta || o.texto.slice(0, 60)}`;
    const sumaAct = (act) => {
      const porDia = {};
      for (const t of o.tramos) if ((t.actividad || "") === act) (porDia[t.dia] ||= []).push([t.de, t.a]);
      return Object.values(porDia).reduce((s, t) => s + suma(unir(t)), 0);
    };
    const c = sumaAct("contacto"), q = sumaAct("consulta"), p = sumaAct("preparacion"), sc = sumaAct("");
    const total = c + q + p + sc, frac = total / 2400, rango = CONTACTO[frac];
    if (sc) err("C3", "menor", donde, `${horas(sc)} h del curso no dicen si son contacto, consulta o preparación.`, "Clasifique esos tramos.");
    if (c && q !== c / 2) err("C2", "grave", donde, `Consulta: ${horas(q)} h. Con ${horas(c)} h de contacto deben ser ${horas(c / 2)} h (media hora por cada hora de contacto).`, `Declare ${horas(c / 2)} h de consulta.`);
    if (!rango) { ver("C1", `${donde}: el curso suma ${horas(total)} h, que no corresponden a 1/8, 1/4, 3/8 ni 1/2; confirme su jornada.`); continue; }
    if (c / 60 < rango[0] || c / 60 > rango[1]) err("C1", "grave", donde, `Contacto: ${horas(c)} h. Para ${textoJornada(frac)} se permiten ${rango[0]} o ${rango[1]} h.`, `Declare ${rango[0]} o ${rango[1]} h de contacto, según el curso.`);
    if (c / 60 >= rango[0] && c / 60 <= rango[1] && q === c / 2 && !sc) bien.push(`${donde}: ${horas(total)} h con contacto ${horas(c)}, consulta ${horas(q)} y preparación ${horas(p)} cumplen C1 y C2.`);
  }

  // 6. totales (A1, A2, A3, A5, B2, A11, A10)
  const ucr = filas.filter((f) => f.seccion === "ucr");
  const otras = filas.filter((f) => f.seccion === "otras");
  const fracUcr = ucr.reduce((s, f) => s + (f.frac || 0), 0);
  const minUcr = ucr.reduce((s, f) => s + (f.efectivas || 0), 0);
  const estatales = otras.filter((f) => f.clase === "estatal");
  const minEstatal = minUcr + estatales.reduce((s, f) => s + (f.efectivas || 0), 0);
  const minTotal = filas.reduce((s, f) => s + (f.efectivas || 0), 0);
  const tope = Math.round(fracUcr * 1000) / 1000;
  if (tope > 1.25) err("A1", "grave", "Jornada UCR", `Las filas de la UCR suman ${textoJornada(fracUcr)} (${horas(fracUcr * 2400)} h). El máximo es 1 TC (40 h) y, solo para cursos con aprobación de la Vicerrectoría de Docencia, 1¼ TC.`, "Reduzca la jornada en la UCR o corrija las fracciones.");
  else if (tope > 1) {
    if (decl.cuartoAdicional) ver("A2", `La jornada UCR es ${textoJornada(fracUcr)}: adjunte la aprobación de la Vicerrectoría de Docencia del 1/4 adicional (solo cursos, por inopia, un ciclo, prorrogable una vez, sin complemento salarial).`);
    else err("A1", "grave", "Jornada UCR", `Las filas de la UCR suman ${textoJornada(fracUcr)}: pasan de 1 TC (40 h).`, "Solo se permite con el 1/4 adicional aprobado por la Vicerrectoría de Docencia para impartir cursos (A2). Si lo tiene, márquelo y adjunte la aprobación; si no, reduzca la jornada.");
  } else if (ucr.length) bien.push(`Jornada UCR: ${textoJornada(fracUcr)} (${horas(minUcr)} h), dentro del tope de 1 TC (A1).`);
  if (decl.jornadaNombrada) {
    const jn = fraccion(decl.jornadaNombrada);
    if (jn != null && Math.abs(jn - fracUcr) > 0.001) err("B2", "grave", "Jornada UCR", `Las filas de la UCR suman ${textoJornada(fracUcr)}, pero la jornada nombrada es ${decl.jornadaNombrada}.`, "Agregue o corrija filas para que sumen la jornada nombrada.");
  } else if (ucr.length) ver("B2", `Confirme que ${textoJornada(fracUcr)} es exactamente su jornada nombrada en la UCR (propiedad, interinazgo, docencia y administración).`);
  if (minEstatal > 66 * 60) err("A3", "grave", "Jornada estatal", `UCR más instituciones estatales: ${horas(minEstatal)} h por semana. El tope es 66 h reloj (tiempo y medio); excederlo es falta grave (A7).`, "Reduzca jornada en alguna institución estatal.");
  else if (estatales.length) bien.push(`Jornada en instituciones estatales: ${horas(minEstatal)} h, bajo el tope de 66 h (A3).`);
  for (const f of otras) {
    if (!f.clase) ver("A5", `${nombreFila(f)}: indique si es institución estatal, entidad privada o fundación; solo las estatales suman al tope de 66 h.`);
    if (f.clase === "fundacion") ver("A8", `${nombreFila(f)}: la vinculación con la fundación debe estar en el plan de trabajo aprobado por la dirección de la unidad y tener contrato o nombramiento vigente para todo el periodo declarado (${f.desde || "?"} a ${f.hasta || "?"}).`);
  }
  if (minTotal > 60 * 60) err("A11", "menor", "Carga total", `Con fundaciones y privadas suma ${horas(minTotal)} h por semana; pasa la alerta de 60 h (criterio interno, no norma general).`, "Revise si la carga es sostenible; no es un incumplimiento por sí solo.");

  // por día: traslapes (A4, B5), carga diaria (A11), referencia de 8 h por patrono (A10), traslados
  const porDia = {};
  for (const f of filas) for (const d of Object.keys(f.tramos || {})) for (const t of f.tramos[d]) (porDia[d] ||= []).push({ f, t });
  let traslapes = 0;
  for (const d of DIAS) {
    const lista = porDia[d] || [];
    for (let i = 0; i < lista.length; i++) for (let j = i + 1; j < lista.length; j++) {
      const x = lista[i], y = lista[j];
      if (!solapan(x.t, y.t)) continue;
      traslapes++;
      err(x.f.seccion === y.f.seccion && x.f.seccion === "ucr" ? "B5" : "A4", "grave", NOMBRE_DIA[d],
        `${nombreFila(x.f)} (${hora(x.t[0])}–${hora(x.t[1])}) se traslapa con ${nombreFila(y.f)} (${hora(y.t[0])}–${hora(y.t[1])}).`,
        "Mueva uno de los dos horarios. La superposición horaria está prohibida y puede ser causa de despido si no se corrige (art. 41 del Convenio).");
    }
    // la carga del día descuenta el almuerzo igual que la fila, si la fila no lo contó como trabajado
    const neto = (l) => suma(unir(l.flatMap(({ f, t }) => t[0] < ALMUERZO[0] && t[1] > ALMUERZO[1] && f.efectivas === f.sinAlmuerzo
      ? [[t[0], ALMUERZO[0]], [ALMUERZO[1], t[1]]] : [t])));
    const total = neto(lista);
    if (total > 12 * 60) err("A11", "menor", NOMBRE_DIA[d], `Ese día suma ${horas(total)} h de trabajo; pasa la alerta de 12 h diarias (criterio interno).`, "Reparta mejor la carga si puede.");
    const totalUcr = neto(lista.filter((x) => x.f.seccion === "ucr"));
    if (totalUcr > 8 * 60) ver("A10", `${NOMBRE_DIA[d]}: ${horas(totalUcr)} h en la UCR; la referencia del Código de Trabajo es 8 h diarias por patrono en jornada diurna (confirmar en el texto oficial).`);
    // fin de un trabajo y comienzo de otro en distinto lugar, sin tiempo de traslado
    for (const x of lista) for (const y of lista) {
      if (x.f === y.f || x.t[1] !== y.t[0]) continue;
      if (sinTildes(x.f.lugar) && sinTildes(y.f.lugar) && sinTildes(x.f.lugar) !== sinTildes(y.f.lugar) && (x.f.seccion !== y.f.seccion))
        ver("A4", `${NOMBRE_DIA[d]} ${hora(x.t[1])}: termina «${x.f.lugar}» y empieza «${y.f.lugar}» sin pausa. Si es en otro lugar, no queda tiempo de traslado.`);
    }
  }
  if (!traslapes && filas.some((f) => Object.keys(f.tramos || {}).length)) bien.push("No hay traslapes entre filas (A4, B5).");

  // 7. respaldos y coherencia con documentos (B6, B8, B9, B10, B12, A9)
  const textoObs = sinTildes((decl.observaciones || []).join(" "));
  for (const f of filas) {
    const donde = nombreFila(f);
    const cargo = sinTildes(f.cargo);
    if (f.seccion === "ucr" && /interino\s+(licenciado|bachiller|magister|maestria|doctor)|licenciado|bachiller/.test(cargo) && /regimen salarial academico/.test(textoObs))
      ver("B8", `${donde}: la categoría «${f.cargo}» es del régimen anterior, pero las Observaciones mencionan el Régimen Salarial Académico. Los datos se contradicen: use la categoría exacta de la acción de personal vigente (por ejemplo «Interino 2»).`);
    if (f.seccion === "ucr" && (/coordin/.test(cargo) || f.tipo === "coordinacion")) ver("B6/B9", `${donde}: confirme que el nombramiento de la coordinación cubre hasta el ${f.hasta || "?"} y que tendrá ese cargo todo el periodo (si pasa a ser miembro, no puede declarar «Coordinación»).`);
    if (/investig/.test(cargo) || f.tipo === "investigacion" || f.obs?.some((o) => /investig/.test(sinTildes(o.etiqueta)))) ver("B10", `${donde}: la carga de investigación debe estar registrada en el sistema; si el reporte del proyecto dice «N/A» en horas, no está respaldada.`);
  }
  const sinRespaldo = filas.filter((f) => !f.respaldo).map((f) => `${f.seccion === "ucr" ? "UCR" : "otras"} fila ${f.n}`);
  if (sinRespaldo.length && decl.origen === "formulario") ver("B10", `Sin documento de respaldo indicado (en el detalle de la fila): ${sinRespaldo.join(", ")}. Cada fila necesita su acción de personal, oficio, acuerdo o contrato; sin él queda sin respaldo.`);
  if (decl.origen !== "formulario") ver("B10", "Cada fila necesita su respaldo: acción de personal u oficio de nombramiento, acuerdo de comisión, carga de investigación registrada o contrato con la fundación vigente para el periodo.");
  const ucrGestion = ucr.some(esGestion);
  for (const f of otras.filter((x) => x.clase === "estatal" && esGestion(x)))
    if (ucrGestion) ver("A9", `${nombreFila(f)}: dos puestos de gestión en instituciones públicas a la vez es zona gris frente a la Ley 8422, art. 17 (la excepción es para docentes). Pida un criterio por escrito a la Oficina Jurídica.`);
  ver("B12", "El plan de trabajo del periodo debe tener las mismas jornadas, horarios, cargos y actividades; las tareas de coordinación no van en «apoyo a la unidad académica».");

  // 8. firmas (B11)
  const firmas = decl.firmas;
  const faltaFirma = [];
  if (firmas) {
    if (firmas.declarante === false) faltaFirma.push("persona declarante");
    if (firmas.superior === false) faltaFirma.push("superior jerárquico de la unidad");
    if (firmas.jefatura === false) faltaFirma.push("visto bueno de la jefatura inmediata");
  }

  // 9. Observaciones que la tabla necesita y no tiene
  if (!(decl.observaciones || []).some((l) => String(l).trim())) err("B4", "grave", "Observaciones", "El campo Observaciones es obligatorio y está vacío.", "Escriba una línea por fila con el detalle de días y horas.");
  for (const f of filas) if (!f.obs?.length && f.tipo === "curso") err("C1", "grave", nombreFila(f), "El curso no tiene línea en Observaciones con el desglose de contacto, consulta y preparación.", "Agregue el desglose en el detalle de la fila.");

  // veredicto
  const conAlerta = verificar.some((v) => v.texto.startsWith("Alerta de almuerzo"));
  const graves = errores.filter((e) => e.gravedad === "grave").length;
  const veredicto = graves ? "No se debe firmar así" : errores.length ? "Se puede firmar con correcciones menores" : conAlerta ? "Revise la alerta de almuerzo antes de firmar" : "Se puede firmar";
  const nivel = graves ? "mal" : errores.length || conAlerta ? "regular" : "bien";
  const orden = { grave: 0, menor: 1 };
  errores.sort((a, b) => orden[a.gravedad] - orden[b.gravedad]);
  if (!errores.some((e) => e.regla === "B1") && filas.every((f) => f.esperadas != null)) bien.push("Cada fila suma las horas de su fracción (B1).");
  if (!errores.some((e) => e.regla === "B4" || e.regla === "B3") && obs.length) bien.push("Las Observaciones coinciden con la tabla (B3, B4).");
  const horasTabla = filas.map((f) => ({
    fila: nombreFila(f), seccion: f.seccion, clase: f.clase, jornada: f.jornada,
    calculadas: f.efectivas, esperadas: f.esperadas, ok: f.esperadas != null && f.efectivas === f.esperadas, docente: f.docente || null,
    almuerzo: f.conAlmuerzo > f.sinAlmuerzo ? [f.sinAlmuerzo, f.conAlmuerzo] : null,
  }));
  // sin duplicados en «verificar»
  const vistos = new Set();
  const verificarUnicos = verificar.filter((v) => (vistos.has(v.texto) ? false : vistos.add(v.texto)));
  return {
    veredicto, nivel, errores, verificar: verificarUnicos, bien, firmas: firmas || null, faltaFirma,
    horas: horasTabla,
    totales: { ucr: minUcr, fraccionUcr: fracUcr, estatal: minEstatal, total: minTotal },
    observaciones: obs.map((o) => ({ texto: o.texto, fila: o.fila ? nombreFila(o.fila) : null, tramos: o.tramos.length })),
  };
}
