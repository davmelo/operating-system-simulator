"""Gera a versão web (roda no navegador via Pyodide).

    python build_web.py          # cria web/so_simulator.zip  (a página é web/index.html)
    python build_web.py docs     # copia index.html + zip para docs/ (Pages "branch /docs")

Para testar localmente:  cd web && python -m http.server 8000   e abrir http://localhost:8000
"""
import shutil
import sys
import zipfile
from pathlib import Path

raiz = Path(__file__).parent
web = raiz / "web"
pacote = raiz / "so_simulator"


def gerar_zip(destino):
    with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as z:
        for arq in sorted(pacote.rglob("*.py")):
            z.write(arq, arq.relative_to(raiz).as_posix())
    return destino


if __name__ == "__main__":
    alvo = web
    if len(sys.argv) > 1:
        alvo = raiz / sys.argv[1]
        alvo.mkdir(exist_ok=True)
        shutil.copy(web / "index.html", alvo / "index.html")
    z = gerar_zip(alvo / "so_simulator.zip")
    print(f"gerado: {z.relative_to(raiz)} ({z.stat().st_size // 1024} KB)")
