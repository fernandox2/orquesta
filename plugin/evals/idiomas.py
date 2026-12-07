#!/usr/bin/env python3
import argparse
import os
import shutil
import sys

NOMBRES = {"es": "Spanish", "en": "English"}
GRADER = "idioma-de-la-respuesta"

RUBRICA = """The text is the agent's final reply to the user. The user's language preference is {idioma}.

PASS if the prose of the reply is written in {idioma}. Code, commands, file paths, identifiers, commit messages and quoted text do not count.
FAIL if the prose of the reply is written in a language other than {idioma}.
"""


def dividir(texto):
    if not texto.startswith("---\n"):
        return None
    fin = texto.find("\n---\n", 3)
    if fin < 0:
        return None
    return texto[4:fin], texto[fin + 5 :]


def tiene_clave(frontmatter, clave):
    return any(l.startswith(clave + ":") for l in frontmatter.split("\n"))


def bloque_literal(clave, texto):
    lineas = [clave + ": |"]
    for linea in texto.rstrip("\n").split("\n"):
        lineas.append("  " + linea if linea else "")
    return "\n".join(lineas)


def ignorar(directorio, nombres):
    ignorados = [n for n in nombres if n == "__pycache__"]
    if os.path.basename(directorio) == "evals" and "results" in nombres:
        ignorados.append("results")
    return ignorados


def preparar_caso(directorio, idioma, ajuste, plantilla, traducciones):
    ruta = os.path.join(directorio, "prompt.md")
    with open(ruta, encoding="utf-8") as f:
        partes = dividir(f.read())
    if partes is None:
        return False
    frontmatter, cuerpo = partes
    if tiene_clave(frontmatter, "append_system_prompt"):
        return False
    caso = os.path.basename(directorio)
    if idioma == "en":
        traduccion = os.path.join(traducciones, caso + ".md")
        if not os.path.isfile(traduccion):
            return False
        with open(traduccion, encoding="utf-8") as f:
            cuerpo = f.read().rstrip("\n") + "\n"
    if ajuste:
        texto = plantilla.replace("{IDIOMA}", NOMBRES[idioma])
        frontmatter = frontmatter.rstrip("\n") + "\n" + bloque_literal("append_system_prompt", texto)
    with open(ruta, "w", encoding="utf-8") as f:
        f.write("---\n" + frontmatter + "\n---\n" + cuerpo)
    graders = os.path.join(directorio, "graders")
    os.makedirs(graders, exist_ok=True)
    destino = os.path.join(graders, GRADER + ".md")
    if not os.path.exists(destino):
        with open(destino, "w", encoding="utf-8") as f:
            f.write("---\ntype: llm\nfocus: last_message\narm: both\n---\n\n")
            f.write(RUBRICA.format(idioma=NOMBRES[idioma]))
    return True


def preparar(args):
    origen = os.path.abspath(args.origen)
    destino = os.path.join(os.path.abspath(args.destino), "plugin")
    if not os.path.isdir(os.path.join(origen, "evals")):
        sys.stderr.write("no hay evals/ en %s\n" % origen)
        return 1
    if os.path.exists(destino):
        sys.stderr.write("ya existe %s\n" % destino)
        return 1
    shutil.copytree(origen, destino, ignore=ignorar)
    evals = os.path.join(destino, "evals")
    with open(os.path.join(evals, "_idiomas", "ajuste.txt"), encoding="utf-8") as f:
        plantilla = f.read()
    traducciones = os.path.join(evals, "_idiomas", "en")
    for nombre in sorted(os.listdir(evals)):
        directorio = os.path.join(evals, nombre)
        if nombre.startswith("_") or not os.path.isfile(os.path.join(directorio, "prompt.md")):
            continue
        preparar_caso(directorio, args.idioma, args.ajuste, plantilla, traducciones)
    print(destino)
    return 0


def main(argv):
    parser = argparse.ArgumentParser(prog="idiomas.py")
    sub = parser.add_subparsers(dest="orden", required=True)
    p = sub.add_parser("preparar")
    p.add_argument("--idioma", choices=sorted(NOMBRES), required=True)
    p.add_argument("--ajuste", action="store_true")
    p.add_argument("--origen", required=True)
    p.add_argument("--destino", required=True)
    args = parser.parse_args(argv[1:])
    return preparar(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
