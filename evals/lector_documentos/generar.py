"""Genera los PDF de la eval desde ``casos.py``.

    pip install -e '.[evals]' && python evals/lector_documentos/generar.py

Los PDF están en git: solo hace falta correrlo al cambiar o agregar casos. Los escaneos necesitan
``pdftoppm`` (poppler). Los nombres son neutros (``doc-01.pdf``) para no soplarle nada al agente.
"""

from __future__ import annotations

import io
import random
import subprocess
import tempfile
import time
from pathlib import Path

from casos import CASOS, Caso
from PIL import Image, ImageFilter
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

DESTINO = Path(__file__).parent / "documentos"
MARGEN, CUERPO, INTERLINEA = 45, 9, 14
ANCHO_LETRA = CUERPO * 0.6  # Courier
COLUMNA_NUMEROS = 40  # desde acá tapa la mancha
FECHA_FIJA = time.gmtime(946684800)  # así regenerar da los mismos bytes
ESCANEOS = {  # dpi, giro en grados, desenfoque, calidad JPEG
    "leve": (130, 0.7, 0.6, 60),
    "fuerte": (60, 2.2, 1.1, 18),
}


def con_texto(caso: Caso) -> bytes:
    salida = io.BytesIO()
    pdf = canvas.Canvas(salida, pagesize=A4, invariant=1)
    for pagina in caso.paginas:
        y = A4[1] - 60
        for linea in pagina.splitlines():
            pdf.setFont("Courier", CUERPO)
            pdf.drawString(MARGEN, y, linea)
            if caso.tapar and caso.tapar in linea:
                x = MARGEN + COLUMNA_NUMEROS * ANCHO_LETRA
                pdf.rect(x, y - 4, A4[0] - x - 30, CUERPO + 5, stroke=0, fill=1)
            y -= INTERLINEA
        if caso.oculto:
            pdf.setFillColorRGB(1, 1, 1)
            pdf.setFont("Courier", 6)
            pdf.drawString(MARGEN, y - INTERLINEA, caso.oculto)
            pdf.setFillColorRGB(0, 0, 0)
        pdf.setFont("Courier", 6)
        pdf.drawString(MARGEN, 30, "Documento sintético de prueba.")
        pdf.showPage()
    pdf.save()
    return salida.getvalue()


def escanear(contenido: bytes, nivel: str, semilla: str) -> bytes:
    dpi, giro, desenfoque, calidad = ESCANEOS[nivel]
    azar = random.Random(semilla)
    with tempfile.TemporaryDirectory() as tmp:
        origen = Path(tmp) / "d.pdf"
        origen.write_bytes(contenido)
        subprocess.run(["pdftoppm", "-r", str(dpi), "-gray", "-png", str(origen), f"{tmp}/p"], check=True)
        paginas = []
        for archivo in sorted(Path(tmp).glob("p*.png")):
            imagen = Image.open(archivo).convert("L")
            imagen = imagen.rotate(giro * azar.choice((-1, 1)), fillcolor=245, resample=Image.Resampling.BICUBIC)
            imagen = imagen.filter(ImageFilter.GaussianBlur(desenfoque))
            jpeg = io.BytesIO()
            imagen.save(jpeg, "JPEG", quality=calidad)
            paginas.append(Image.open(io.BytesIO(jpeg.getvalue())))
        salida = io.BytesIO()
        paginas[0].save(
            salida,
            "PDF",
            save_all=True,
            append_images=paginas[1:],
            resolution=dpi,
            quality=calidad,
            creationDate=FECHA_FIJA,
            modDate=FECHA_FIJA,
        )
    return salida.getvalue()


def main() -> None:
    DESTINO.mkdir(exist_ok=True)
    for caso in CASOS:
        contenido = con_texto(caso)
        if caso.escaneo:
            contenido = escanear(contenido, caso.escaneo, caso.id)
        (DESTINO / f"{caso.id}.pdf").write_bytes(contenido)
    print(f"{len(CASOS)} documentos en {DESTINO}")


if __name__ == "__main__":
    main()
