#!/usr/bin/env python
"""Fusiona el `registro` real aplicando EXACTAMENTE la misma logica de
`Runner._recover_history()` (ejecutor/runner.py), para poder auditar el
historial de forma independiente sin alterar el registro real.

No es parte del pipeline de produccion: es una herramienta de verificacion
de solo lectura. Dedup por (case_id, t_inject): si ya existe un registro con
el mismo (case_id, t_inject) y el nuevo tiene t_restaurado mientras el
existente no, se actualiza (merge) el existente con los campos del nuevo.
En cualquier otro caso con el mismo (case_id, t_inject), el registro
adicional se descarta (igual que la produccion, que no vuelve a "append").
"""
import argparse
import json


def fusionar(registros):
    history = []
    index = {}
    for record in registros:
        stamp = record.get("t_inject")
        if not stamp:
            continue
        key = (record.get("case_id"), stamp)
        existing = index.get(key)
        if existing is None:
            entry = dict(record)
            history.append(entry)
            index[key] = entry
        elif record.get("t_restaurado") and not existing.get("t_restaurado"):
            existing.update(record)
    return history


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--registro", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    registros = []
    with open(args.registro, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            registros.append(json.loads(line))

    fusionados = fusionar(registros)
    with open(args.out, "w", encoding="utf-8") as fh:
        for entry in fusionados:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    print(f"registros originales={len(registros)} fusionados={len(fusionados)}")


if __name__ == "__main__":
    main()
