from __future__ import annotations

import csv
import io
import json
import os
import sqlite3
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify, render_template, request, send_from_directory
from werkzeug.utils import secure_filename

BASE_DIR = Path(__file__).resolve().parent
DATABASE = BASE_DIR / "database.db"
UPLOAD_FOLDER = BASE_DIR / "uploads"
ALLOWED_XML = {"xml"}
ALLOWED_OC = {"pdf", "xml", "xlsx", "xls", "doc", "docx"}
WEEKDAYS_PT = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"]

app = Flask(__name__)
app.config.update(
    UPLOAD_FOLDER=str(UPLOAD_FOLDER),
    MAX_CONTENT_LENGTH=32 * 1024 * 1024,
    SECRET_KEY=os.environ.get("SECRET_KEY", "troque-esta-chave-em-producao"),
)
UPLOAD_FOLDER.mkdir(exist_ok=True)


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS agendamentos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                data_agendada TEXT NOT NULL,
                fornecedor TEXT NOT NULL,
                numero_nota TEXT NOT NULL,
                quantidade_notas INTEGER NOT NULL DEFAULT 1 CHECK (quantidade_notas > 0),
                volumes INTEGER NOT NULL DEFAULT 0 CHECK (volumes >= 0),
                observacao TEXT,
                xml_nome TEXT,
                xml_path TEXT,
                oc_nome TEXT,
                oc_path TEXT,
                criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(agendamentos)")}
        migrations = {
            "tipo_agendamento": "TEXT NOT NULL DEFAULT 'notas'",
            "notas_json": "TEXT NOT NULL DEFAULT '[]'",
            "xml_arquivos_json": "TEXT NOT NULL DEFAULT '[]'",
            "oc_arquivos_json": "TEXT NOT NULL DEFAULT '[]'",
        }
        for column, definition in migrations.items():
            if column not in columns:
                conn.execute(f"ALTER TABLE agendamentos ADD COLUMN {column} {definition}")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ag_data ON agendamentos(data_agendada)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ag_fornecedor ON agendamentos(fornecedor)")


def parse_date(value: str) -> date:
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError) as exc:
        raise ValueError("Informe uma data válida.") from exc


def week_bounds(day: date) -> tuple[date, date]:
    monday = day - timedelta(days=day.weekday())
    return monday, monday + timedelta(days=6)


def json_list(value: Any) -> list:
    try:
        loaded = json.loads(value or "[]")
        return loaded if isinstance(loaded, list) else []
    except (json.JSONDecodeError, TypeError):
        return []


def notes_from_row(row: sqlite3.Row) -> list[dict[str, Any]]:
    notes = json_list(row["notas_json"] if "notas_json" in row.keys() else "[]")
    result = []
    for note in notes:
        if not isinstance(note, dict):
            continue
        number = str(note.get("numero_nota", "")).strip()
        try:
            volumes = max(0, int(note.get("volumes", 0)))
        except (TypeError, ValueError):
            volumes = 0
        if number:
            result.append({"numero_nota": number, "volumes": volumes})
    if result:
        return result
    old_number = row["numero_nota"] if "numero_nota" in row.keys() else ""
    if old_number and old_number != "N/A":
        return [{"numero_nota": old_number, "volumes": int(row["volumes"] or 0)}]
    return []


def files_from_row(row: sqlite3.Row, kind: str) -> list[dict[str, str]]:
    column = f"{kind}_arquivos_json"
    files = json_list(row[column] if column in row.keys() else "[]")
    valid = [f for f in files if isinstance(f, dict) and f.get("nome") and f.get("path")]
    if valid:
        return valid
    old_name = row[f"{kind}_nome"] if f"{kind}_nome" in row.keys() else None
    old_path = row[f"{kind}_path"] if f"{kind}_path" in row.keys() else None
    return [{"nome": old_name, "path": old_path}] if old_name and old_path else []


def save_uploads(files: list, kind: str, scheduled: date) -> list[dict[str, str]]:
    allowed = ALLOWED_XML if kind == "xml" else ALLOWED_OC
    relative_dir = Path(str(scheduled.year)) / f"{scheduled.month:02d}"
    target_dir = UPLOAD_FOLDER / relative_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    saved = []
    for storage in files:
        if not storage or not storage.filename:
            continue
        original = secure_filename(storage.filename)
        if "." not in original or original.rsplit(".", 1)[1].lower() not in allowed:
            raise ValueError(f"Formato inválido em {kind.upper()}: {storage.filename}")
        extension = original.rsplit(".", 1)[1].lower()
        relative_path = relative_dir / f"{kind}_{uuid.uuid4().hex}.{extension}"
        storage.save(UPLOAD_FOLDER / relative_path)
        saved.append({"nome": original, "path": str(relative_path).replace("\\", "/")})
    return saved


def query_appointments(start: str = "", end: str = "", supplier: str = "") -> list[sqlite3.Row]:
    query = "SELECT * FROM agendamentos WHERE 1=1"
    params: list[str] = []
    if start:
        query += " AND data_agendada >= ?"
        params.append(start)
    if end:
        query += " AND data_agendada <= ?"
        params.append(end)
    if supplier:
        query += " AND fornecedor LIKE ?"
        params.append(f"%{supplier}%")
    query += " ORDER BY data_agendada, fornecedor, id"
    with get_db() as conn:
        return conn.execute(query, params).fetchall()


def daily_loads(target: date) -> list[dict[str, Any]]:
    monday, _ = week_bounds(target)
    friday = monday + timedelta(days=4)
    with get_db() as conn:
        rows = conn.execute("""
            SELECT data_agendada,
                   COALESCE(SUM(CASE WHEN tipo_agendamento='notas' THEN quantidade_notas ELSE 0 END), 0) notas,
                   COUNT(*) agendamentos
            FROM agendamentos
            WHERE data_agendada BETWEEN ? AND ?
            GROUP BY data_agendada
        """, (monday.isoformat(), friday.isoformat())).fetchall()
    by_date = {row["data_agendada"]: dict(row) for row in rows}
    return [
        {
            "data": (monday + timedelta(days=i)).isoformat(),
            "dia": WEEKDAYS_PT[i],
            "notas": int(by_date.get((monday + timedelta(days=i)).isoformat(), {}).get("notas", 0) or 0),
            "agendamentos": int(by_date.get((monday + timedelta(days=i)).isoformat(), {}).get("agendamentos", 0) or 0),
        }
        for i in range(5)
    ]


def equalization(target: date, incoming: int) -> dict[str, Any]:
    loads = daily_loads(target)
    selected = next((x for x in loads if x["data"] == target.isoformat()), None)
    best = min(loads, key=lambda x: (x["notas"], x["data"]))
    if target.weekday() > 4:
        return {"nivel": "alerta", "mensagem": "A data cai no fim de semana. Considere um dia útil.", "sugestao_data": best["data"]}
    projected = (selected["notas"] if selected else 0) + incoming
    if selected and best["data"] != selected["data"] and projected > best["notas"] + 1:
        return {"nivel": "sugestao", "mensagem": f"{selected['dia']} ficará com {projected} nota(s). {best['dia']} possui {best['notas']}. Para equalizar, prefira {best['dia']}.", "sugestao_data": best["data"]}
    return {"nivel": "ok", "mensagem": "A distribuição está equilibrada para a semana selecionada.", "sugestao_data": target.isoformat()}


def serialize_row(row: sqlite3.Row) -> dict[str, Any]:
    notes = notes_from_row(row)
    return {
        "id": row["id"],
        "data_agendada": row["data_agendada"],
        "tipo_agendamento": row["tipo_agendamento"] or "notas",
        "fornecedor": None if row["fornecedor"] == "N/A" else row["fornecedor"],
        "quantidade_notas": len(notes),
        "total_volumes": sum(int(n["volumes"]) for n in notes),
        "observacao": row["observacao"],
        "notas": notes,
        "xml_arquivos": files_from_row(row, "xml"),
        "oc_arquivos": files_from_row(row, "oc"),
        "criado_em": row["criado_em"],
    }


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/agendamentos")
def list_appointments():
    rows = query_appointments(request.args.get("start", "")[:10], request.args.get("end", "")[:10])
    events = []
    for row in rows:
        item = serialize_row(row)
        other = item["tipo_agendamento"] == "outro"
        events.append({
            "id": item["id"],
            "title": f"Outro | {item['observacao'] or 'Agendamento diverso'}" if other else f"{item['quantidade_notas']} nota(s) | {item['fornecedor']}",
            "start": item["data_agendada"],
            "allDay": True,
            "color": "#7B61A8" if other else "#1769E0",
            "extendedProps": item,
        })
    return jsonify(events)


@app.get("/api/indicadores")
def indicators():
    reference = parse_date(request.args.get("data", date.today().isoformat()))
    monday, sunday = week_bounds(reference)
    with get_db() as conn:
        row = conn.execute("""
            SELECT COUNT(*) agendamentos,
                   COALESCE(SUM(CASE WHEN tipo_agendamento='notas' THEN quantidade_notas ELSE 0 END),0) notas,
                   COALESCE(SUM(CASE WHEN tipo_agendamento='notas' THEN volumes ELSE 0 END),0) volumes
            FROM agendamentos WHERE data_agendada BETWEEN ? AND ?
        """, (monday.isoformat(), sunday.isoformat())).fetchone()
    notes = int(row["notas"] or 0)
    return jsonify({"periodo": f"{monday.strftime('%d/%m')} a {sunday.strftime('%d/%m/%Y')}", "agendamentos": int(row["agendamentos"]), "notas": notes, "volumes": int(row["volumes"]), "media_notas_dia_util": round(notes / 5, 1), "carga_semana": daily_loads(reference)})


@app.get("/api/sugestao")
def suggestion():
    target = parse_date(request.args.get("data", date.today().isoformat()))
    try:
        quantity = max(1, int(request.args.get("quantidade_notas", "1")))
    except ValueError:
        quantity = 1
    return jsonify(equalization(target, quantity))


@app.post("/api/agendamentos")
def create_appointment():
    try:
        scheduled = parse_date(request.form.get("data_agendada", ""))
        appointment_type = request.form.get("tipo_agendamento", "notas")
        supplier = request.form.get("fornecedor", "").strip()
        observation = request.form.get("observacao", "").strip()
        notes: list[dict[str, Any]] = []

        if appointment_type == "notas":
            quantity = int(request.form.get("quantidade_notas", "0"))
            numbers = request.form.getlist("numero_nota[]")
            volumes = request.form.getlist("volumes_nota[]")
            if not supplier or quantity < 1 or len(numbers) != quantity or len(volumes) != quantity:
                raise ValueError("Preencha fornecedor e todas as notas antes de salvar.")
            for i in range(quantity):
                number = numbers[i].strip()
                volume = int(volumes[i] or 0)
                if not number or volume < 0:
                    raise ValueError(f"Revise os dados da nota {i + 1}.")
                notes.append({"numero_nota": number, "volumes": volume})
            legacy_number = notes[0]["numero_nota"]
            total_volumes = sum(n["volumes"] for n in notes)
        elif appointment_type == "outro":
            if not observation:
                raise ValueError("Descreva o outro tipo de agendamento.")
            supplier, quantity, legacy_number, total_volumes = supplier or "N/A", 1, "N/A", 0
        else:
            raise ValueError("Tipo de agendamento inválido.")

        xml_files = save_uploads(request.files.getlist("xml"), "xml", scheduled)
        oc_files = save_uploads(request.files.getlist("oc"), "oc", scheduled)
        first_xml = xml_files[0] if xml_files else {}
        first_oc = oc_files[0] if oc_files else {}

        with get_db() as conn:
            cursor = conn.execute("""
                INSERT INTO agendamentos (
                    data_agendada, fornecedor, numero_nota, quantidade_notas, volumes,
                    observacao, xml_nome, xml_path, oc_nome, oc_path,
                    tipo_agendamento, notas_json, xml_arquivos_json, oc_arquivos_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                scheduled.isoformat(), supplier, legacy_number, quantity, total_volumes,
                observation, first_xml.get("nome"), first_xml.get("path"), first_oc.get("nome"), first_oc.get("path"),
                appointment_type, json.dumps(notes, ensure_ascii=False), json.dumps(xml_files, ensure_ascii=False), json.dumps(oc_files, ensure_ascii=False),
            ))
        return jsonify({"ok": True, "id": cursor.lastrowid, "mensagem": "Agendamento incluído com sucesso."}), 201
    except (ValueError, TypeError) as exc:
        return jsonify({"ok": False, "mensagem": str(exc)}), 400


@app.delete("/api/agendamentos/<int:appointment_id>")
def delete_appointment(appointment_id: int):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM agendamentos WHERE id=?", (appointment_id,)).fetchone()
        if not row:
            return jsonify({"ok": False, "mensagem": "Agendamento não encontrado."}), 404
        files = files_from_row(row, "xml") + files_from_row(row, "oc")
        conn.execute("DELETE FROM agendamentos WHERE id=?", (appointment_id,))
    for item in files:
        try:
            (UPLOAD_FOLDER / item["path"]).unlink(missing_ok=True)
        except OSError:
            pass
    return jsonify({"ok": True, "mensagem": "Agendamento excluído."})


@app.get("/uploads/<path:filename>")
def uploaded_file(filename: str):
    return send_from_directory(app.config["UPLOAD_FOLDER"], filename, as_attachment=True)


def report_items() -> list[dict[str, Any]]:
    return [serialize_row(row) for row in query_appointments(request.args.get("inicio", ""), request.args.get("fim", ""), request.args.get("fornecedor", "").strip())]


@app.get("/relatorio.csv")
def report_csv():
    items = report_items()
    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output, delimiter=";")
    writer.writerow(["RELATÓRIO DE AGENDAMENTOS"])
    writer.writerow(["Gerado em", datetime.now().strftime("%d/%m/%Y %H:%M")])
    writer.writerow([])
    writer.writerow(["ID", "Data", "Tipo", "Fornecedor", "Nota", "Volumes", "Observação", "XMLs", "OCs", "Criado em"])
    for item in items:
        notes = item["notas"] or [{"numero_nota": "", "volumes": ""}]
        for i, note in enumerate(notes):
            first = i == 0
            writer.writerow([item["id"] if first else "", datetime.strptime(item["data_agendada"], "%Y-%m-%d").strftime("%d/%m/%Y") if first else "", item["tipo_agendamento"] if first else "", item["fornecedor"] or "" if first else "", note["numero_nota"], note["volumes"], item["observacao"] or "" if first else "", " | ".join(f["nome"] for f in item["xml_arquivos"]) if first else "", " | ".join(f["nome"] for f in item["oc_arquivos"]) if first else "", item["criado_em"] if first else ""])
    filename = f"relatorio_agendamentos_{date.today().isoformat()}.csv"
    return Response(output.getvalue(), mimetype="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@app.get("/relatorio.json")
def report_json():
    items = report_items()
    payload = {"gerado_em": datetime.now().isoformat(timespec="seconds"), "filtros": {"inicio": request.args.get("inicio") or None, "fim": request.args.get("fim") or None, "fornecedor": request.args.get("fornecedor") or None}, "total_agendamentos": len(items), "agendamentos": items}
    filename = f"relatorio_agendamentos_{date.today().isoformat()}.json"
    return Response(json.dumps(payload, ensure_ascii=False, indent=2), mimetype="application/json", headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@app.errorhandler(413)
def too_large(_error):
    return jsonify({"ok": False, "mensagem": "O conjunto de arquivos ultrapassa 32 MB."}), 413


init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5050")), debug=True)
