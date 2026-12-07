// Pruebas del motor de reglas de la Declaración Jurada (src/assets/js/declaracion-reglas.js).
// Uso: node herramientas/probar_declaracion.mjs
import fs from "fs";
import { fileURLToPath } from "url";
import { revisar, leerObservacion, separarObservaciones, escribirObservacion, minutos, fraccion, horaEstandar, horas, horaCompleta, leerPersona } from "../src/assets/js/declaracion-reglas.js";

const raiz = fileURLToPath(new URL("..", import.meta.url));
const ejemplo = JSON.parse(fs.readFileSync(raiz + "herramientas/fuentes/declaracion/ejemplo-orh.json", "utf8"));
const copia = () => JSON.parse(JSON.stringify(ejemplo));
let fallas = 0, total = 0;
function ok(cond, nombre, extra = "") {
  total++;
  if (!cond) { fallas++; console.log(`FALLA  ${nombre} ${extra}`); }
}
const reglas = (r) => r.errores.map((e) => e.regla);

// lectura de Observaciones
const o = leerObservacion("IF0004 Desarrollo de Software II: Contacto: K,J 8 a 12 - Atención: K,J 13 a 15 – Preparación: M 08 a 12 y 13 a 17");
ok(o.etiqueta === "IF0004 Desarrollo de Software II", "etiqueta del curso", o.etiqueta);
ok(o.tramos.length === 6, "seis tramos del curso", o.tramos.length);
ok(o.tramos.filter((t) => t.actividad === "consulta").length === 2, "Atención se lee como consulta");
const o2 = leerObservacion("Coordinación de Carrera: L 08 a 12 y 13 a 17, M 17 a 21 y V 14 a 17 (Con base a acuerdo CTRSA-126-2025)");
ok(o2.tramos.length === 4 && o2.notas.length === 1, "paréntesis no se leen como horas", JSON.stringify(o2.tramos));
ok(leerObservacion("Clases: L-V 1 a 3").tramos.every((t) => t.de === 13 * 60), "«1 a 3» es de la tarde y L-V son cinco días");
ok(minutos("8") === 480 && minutos("13:30") === 810 && minutos("1330") === 810, "lectura de horas");
for (const [t, m] of [["17:00:00", 1020], ["5:00 p.m.", 1020], ["5 pm", 1020], ["5:00 p. m.", 1020], ["17h", 1020], ["17:00 hrs", 1020],
  ["17.00", 1020], ["12 m.d.", 720], ["12 md", 720], ["8 a.m.", 480], ["12:00 a.m.", 0], ["0800", 480], ["8", 480]])
  ok(minutos(t) === m, `hora «${t}»`, String(minutos(t)));
ok(minutos("25:00") === null && minutos("8:75") === null && minutos("5 md") === null && minutos("ocho") === null, "horas imposibles no se leen");
ok(horaEstandar("08:00") && horaEstandar("17:30") && !horaEstandar("8:00") && !horaEstandar("17:00:00") && !horaEstandar("5:00 p.m."), "formato estándar HH:MM");
ok(fraccion("1/2") === 0.5 && fraccion("1 TC") === 1 && fraccion("½") === 0.5, "lectura de jornadas");
const esc = escribirObservacion("IF0004 Desarrollo de Software II", [
  { dia: "K", de: 480, a: 720, actividad: "contacto" }, { dia: "J", de: 480, a: 720, actividad: "contacto" },
  { dia: "K", de: 780, a: 900, actividad: "consulta" }, { dia: "J", de: 780, a: 900, actividad: "consulta" },
  { dia: "M", de: 480, a: 720, actividad: "preparacion" }, { dia: "M", de: 780, a: 1020, actividad: "preparacion" }], "", true);
ok(esc === "IF0004 Desarrollo de Software II: Contacto: K, J 08 a 12 – Consulta: K, J 13 a 15 – Preparación: M 08 a 12 y 13 a 17", "observación escrita por el formulario", esc);
ok(leerObservacion(esc).tramos.length === 6, "lo escrito se vuelve a leer igual");

// el ejemplo real (datos personales ficticios): solo el formato de fecha
let r = revisar(copia());
ok(r.veredicto === "Se puede firmar con correcciones menores", "veredicto del ejemplo", r.veredicto);
ok(JSON.stringify(reglas(r)) === '["B7"]', "solo B7 en el ejemplo", reglas(r).join(","));
ok(r.totales.ucr === 2400 && r.totales.total === 3000, "totales del ejemplo");
ok(r.verificar.some((v) => v.regla === "B8"), "contradicción de categoría (B8)");
ok(r.faltaFirma.length === 2, "faltan dos firmas");

// horas con segundos o en 12 horas: se aceptan (sin B11 grave), con una recomendación menor
let d = copia(); d.filas[2].dias.M = { de: "17:00:00", a: "21:00:00" }; d.filas[3].dias.K = { de: "3:00 p.m.", a: "8:00" };
r = revisar(d);
ok(!r.errores.some((e) => e.regla === "B11" && e.gravedad === "grave") && !reglas(r).includes("B1") && !reglas(r).includes("B4"), "horas raras se leen bien", reglas(r).join(","));
ok(r.errores.some((e) => e.regla === "B11" && e.gravedad === "menor" && /17:00:00/.test(e.texto) && /se leyó 15:00–20:00/.test(e.texto)), "y se pide estandarizarlas");
ok(r.nivel === "regular", "solo correcciones menores", r.nivel);

// B4: Observaciones distintas de la tabla («V 14 a 19» con tabla 14:00–17:00)
d = copia(); d.observaciones[1] = d.observaciones[1].replace("V 14 a 17", "V 14 a 19");
r = revisar(d);
ok(reglas(r).includes("B4") && r.nivel === "mal", "B4 por horario distinto", reglas(r).join(","));

// B3: tramo que cruza el almuerzo sin Observación
d = copia(); d.observaciones = d.observaciones.filter((l) => !l.startsWith("Coordinación de Carrera"));
r = revisar(d);
ok(!reglas(r).includes("B3") && r.verificar.some((v) => v.texto.startsWith("Alerta de almuerzo")), "almuerzo: alerta, no error", reglas(r).join(","));
ok(!reglas(r).includes("B1"), "con el almuerzo descontado la fila sigue sumando 15 h");

// horas completas y sumas como reloj
ok(horaCompleta(1010) === 1020 && horaCompleta(990) === 990, "16:50 sube a 17:00 y 16:30 se respeta");
ok(horas(1170) === "19:30" && horas(2400) === "40", "sumas en horas y minutos", horas(1170));
d = copia(); d.filas[3].dias.J.a = "19:50";
r = revisar(d);
ok(!reglas(r).includes("B1") && !reglas(r).includes("B4") && r.errores.some((e) => e.donde === "Horas completas"), "19:50 suma como 20:00 y se avisa", reglas(r).join(","));

// encabezado de un PDF subido
const per = leerPersona("Nombre de la persona funcionaria: Persona de Prueba Identificación: 1-0000-0000 Teléfono 0000-0000\nUnidad Académica o Administrativa: Sede del Caribe Correo electrónico: prueba@ucr.ac.cr");
ok(per.nombre === "Persona de Prueba" && per.identificacion === "1-0000-0000" && per.telefono === "0000-0000" && per.unidad === "Sede del Caribe" && per.correo === "prueba@ucr.ac.cr", "encabezado leído", JSON.stringify(per));
ok(leerPersona("Nombre de l a persona funcionar ia : Persona de Prueba Identificación: 1-0000-0000").nombre === "Persona de Prueba", "etiqueta partida por letras");
ok(Object.keys(leerPersona("Nombre de la persona funcionaria: Identificación: Teléfono")).length === 0, "encabezado vacío no inventa datos");

// varias etiquetas en un solo renglón: cada una va a su fila
d = { filas: [
  { seccion: "ucr", lugar: "Sede", cargo: "Interino Licenciado", jornada: "1/2", desde: "1/1/2027", hasta: "7/3/2027", dias: { L: { de: "08:00", a: "12:00" }, K: { de: "08:00", a: "12:00" }, M: { de: "08:00", a: "10:00" }, J: { de: "08:00", a: "15:00" }, V: { de: "14:00", a: "18:00" } } },
  { seccion: "ucr", lugar: "Sede", cargo: "Consejo de Carrera", jornada: "1/8", desde: "1/1/2027", hasta: "7/3/2027", dias: { V: { de: "08:00", a: "14:00" } } },
  { seccion: "ucr", lugar: "Sede", cargo: "Coordinación de Carrera", jornada: "3/8", desde: "1/1/2027", hasta: "7/3/2027", dias: { L: { de: "13:00", a: "18:00" }, K: { de: "13:00", a: "15:00" }, M: { de: "10:00", a: "19:00" } } },
  { seccion: "otras", lugar: "FUNDEVI", cargo: "Coordinador", jornada: "1/4", desde: "1/1/2027", hasta: "31/12/2027", dias: { K: { de: "15:00", a: "20:00" }, J: { de: "15:00", a: "20:00" } } },
], observaciones: ["Apoyo U. Académica L, K 08-12, M 08-10, J 8-15 y V14-18. Coord. IE: L 13-18, K 13-15; M 10-19. Consejo Carrera: V 8-12, 13-14. ED204: K,J 15-20."] };
const unRenglon = d.observaciones[0];
for (const [nombre, lineas] of [["un renglón", [unRenglon]], ["dos renglones", unRenglon.split(/(?=Coord)/)]]) {
  d.observaciones = lineas;
  r = revisar(d);
  ok(!reglas(r).length, `etiquetas seguidas, ${nombre}: sin errores`, JSON.stringify(r.errores.map((e) => e.donde + " " + e.texto)));
  ok(r.totales.ucr === 2400 && r.totales.total === 3000, `etiquetas seguidas, ${nombre}: 40 h y 50 h`, JSON.stringify(r.totales));
  ok(r.verificar.some((v) => v.regla === "A10" && /miércoles: 10 h/i.test(v.texto)), `etiquetas seguidas, ${nombre}: el miércoles descuenta el almuerzo`);
}
ok(separarObservaciones(esc).length === 1, "las actividades de un curso no se separan");

// dos cursos repartidos entre dos recintos, con un día en dos renglones
const h = (de, a) => ({ de, a });
d = { filas: [
  { seccion: "ucr", lugar: "Recinto A", cargo: "Interino Licenciado", jornada: "1/2", desde: "5/8/2024", hasta: "8/12/2024", dias: { K: h("08:00", "12:00"), M: h("08:00", "12:00"), J: h("08:00", "12:00"), V: h("08:00", "12:00") } },
  { seccion: "ucr", lugar: "", cargo: "", jornada: "", desde: "", hasta: "", dias: { M: h("13:00", "17:00") } },
  { seccion: "ucr", lugar: "Sede", cargo: "Interino Licenciado", jornada: "1/2", desde: "15/7/2024", hasta: "31/12/2024", dias: { K: h("13:00", "17:00"), J: h("13:00", "21:00"), V: h("13:00", "21:00") } },
], observaciones: ["IF6201 Informática Aplicada a los Negocios: Contacto: K 8 a 12 y J 8 a 12 - Atención: K 13 a 17 – Preparación: J 13 a 21",
  "IF2000 Programación I: Contacto: M 13 a 17 y V 8 a 12 - Atención: M 08 a 12 – Preparación: V 13 a 21"] };
r = revisar(d);
ok(!reglas(r).length, "cursos repartidos: sin errores", JSON.stringify(r.errores.map((e) => e.donde + " " + e.texto)));
ok(r.totales.ucr === 2400 && r.horas.length === 2, "cursos repartidos: dos filas y 40 h", JSON.stringify(r.totales));
ok(r.bien.filter((b) => /cumplen C1 y C2/.test(typeof b === "string" ? b : b.texto)).length === 2, "cada curso se revisa completo", JSON.stringify(r.bien));
d.observaciones[1] = d.observaciones[1].replace("Atención: M 08 a 12", "Atención: M 08 a 10");
r = revisar(d);
ok(r.errores.some((e) => e.regla === "C2" && /IF2000/.test(e.donde)), "consulta corta en un curso repartido se detecta", reglas(r).join(","));
const viejo = leerPersona("Nombre del funcionario( Persona de Prueba Número de cédula 1-0000-0000 Número de teléfono del dom 0000-0000\nUnidad Académica o Administrativa: Sede del Caribe Dirección electrónica: prueba@ucr.ac.cr");
ok(viejo.nombre === "Persona de Prueba" && viejo.identificacion === "1-0000-0000" && viejo.telefono === "0000-0000" && viejo.correo === "prueba@ucr.ac.cr", "encabezado del formulario anterior", JSON.stringify(viejo));

// B4: Observaciones obligatorias
d = copia(); d.observaciones = [];
r = revisar(d);
ok(r.errores.some((e) => e.regla === "B4" && e.gravedad === "grave" && /obligatorio/.test(e.texto)), "Observaciones vacías es error grave");

// B1: una hora de más
d = copia(); d.filas[3].dias.J.a = "21:00"; d.observaciones[3] = "ED204 Educación Continua Sede del Caribe: K 15 a 20, J 15 a 21";
r = revisar(d);
ok(reglas(r).includes("B1"), "B1 con una hora de más", reglas(r).join(","));

// A4: traslape con la fundación
d = copia(); d.filas[3].dias.K = { de: "14:00", a: "19:00" }; d.observaciones[3] = "ED204 Educación Continua Sede del Caribe: K 14 a 19, J 15 a 20";
r = revisar(d);
ok(reglas(r).includes("A4"), "A4 traslape", reglas(r).join(","));

// A1: más de tiempo completo
d = copia(); d.filas.push({ seccion: "ucr", lugar: "Sede del Caribe", cargo: "Interino 2", jornada: "1/4", desde: "20/7/2026", hasta: "31/12/2026", dias: { S: { de: "08:00", a: "12:00" }, L: { de: "17:00", a: "23:00" } } });
r = revisar(d);
ok(reglas(r).includes("A1"), "A1 más de 1 TC", reglas(r).join(","));

// A3: más de 66 h estatales
d = copia(); d.filas.push({ seccion: "otras", lugar: "Colegio Universitario de Limón", cargo: "Docente", jornada: "1 TC", desde: "20/7/2026", hasta: "31/12/2026",
  dias: { S: { de: "06:00", a: "22:00" }, L: { de: "17:00", a: "23:00" }, K: { de: "20:00", a: "23:00" } } });
r = revisar(d);
ok(r.errores.some((e) => e.regla === "A3") || r.errores.some((e) => e.regla === "B1"), "otra estatal se suma al tope", reglas(r).join(","));

// C1/C2: contacto fuera de rango y consulta mal
d = copia(); d.observaciones[0] = "IF0004 Desarrollo de Software II: Contacto: K 8 a 12, J 8 a 11 - Consulta: K,J 13 a 15, J 11 a 12 – Preparación: M 08 a 12 y 13 a 17";
r = revisar(d);
ok(reglas(r).includes("C2"), "C2 consulta que no es la mitad", reglas(r).join(","));

// B6: vigencia más allá del respaldo
d = copia(); d.filas[2].venceRespaldo = "30/11/2026";
r = revisar(d);
ok(reglas(r).includes("B6"), "B6 vigencia fuera del respaldo", reglas(r).join(","));

console.log(fallas ? `${fallas} de ${total} pruebas fallaron` : `Declaración jurada: ${total} pruebas bien`);
process.exit(fallas ? 1 : 0);
