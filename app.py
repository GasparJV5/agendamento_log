from __future__ import annotations

import csv
import io
import json
import os
import re
import secrets
import sqlite3
import uuid
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify, render_template, request, send_from_directory
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

BASE_DIR = Path(__file__).resolve().parent
DATABASE = Path(os.environ.get("DATABASE_PATH") or (BASE_DIR / "database.db"))
UPLOAD_FOLDER = Path(os.environ.get("UPLOAD_FOLDER") or (BASE_DIR / "uploads"))

ALLOWED_XML = {"xml"}
ALLOWED_OC = {"pdf", "xml", "xlsx", "xls", "doc", "docx"}

WEEKDAYS_PT = [
    "Segunda-feira",
    "Terça-feira",
    "Quarta-feira",
    "Quinta-feira",
    "Sexta-feira",
    "Sábado",
    "Domingo",
]

DAILY_TARGET = 100
DAILY_LIMIT = 120
DEFAULT_START_TIME = "08:00"
DEFAULT_END_TIME = "09:00"

app = Flask(__name__)
app.config.update(
    UPLOAD_FOLDER=str(UPLOAD_FOLDER),
    MAX_CONTENT_LENGTH=32 * 1024 * 1024,
    SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
)

UPLOAD_FOLDER.mkdir(parents=True, exist_ok=True)


@contextmanager
def get_db():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def add_column_if_missing(
    conn: sqlite3.Connection,
    table: str,
    column: str,
    definition: str,
) -> None:
    columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_db() -> None:
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS fornecedores (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cnpj TEXT NOT NULL UNIQUE,
                razao_social TEXT NOT NULL,
                nome_fantasia TEXT,
                criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                atualizado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                ultimo_agendamento_em TEXT
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS fornecedor_historico (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fornecedor_id INTEGER NOT NULL,
                campo TEXT NOT NULL,
                valor_anterior TEXT,
                valor_novo TEXT,
                alterado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (fornecedor_id) REFERENCES fornecedores(id)
            )
        """)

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

        migrations = {
            "tipo_agendamento": "TEXT NOT NULL DEFAULT 'notas'",
            "notas_json": "TEXT NOT NULL DEFAULT '[]'",
            "xml_arquivos_json": "TEXT NOT NULL DEFAULT '[]'",
            "oc_arquivos_json": "TEXT NOT NULL DEFAULT '[]'",
            "fornecedor_id": "INTEGER",
            "fornecedor_cnpj": "TEXT",
            "status": "TEXT NOT NULL DEFAULT 'agendado'",
            "hora_agendada": "TEXT",
            "horario_inicio": "TEXT",
            "horario_fim": "TEXT",
            "atualizado_em": "TEXT",
            "reativado_em": "TEXT",
            "motivo_reativacao": "TEXT",
            "reagendamentos": "INTEGER NOT NULL DEFAULT 0",
        }

        for column, definition in migrations.items():
            add_column_if_missing(conn, "agendamentos", column, definition)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS notas_fiscais (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agendamento_id INTEGER NOT NULL,
                fornecedor_id INTEGER,
                fornecedor_cnpj TEXT,
                numero_nota TEXT NOT NULL,
                serie TEXT,
                chave_acesso TEXT,
                volumes INTEGER NOT NULL DEFAULT 0,
                ordem_compra TEXT,
                tem_oc INTEGER NOT NULL DEFAULT 0,
                xml_nome TEXT,
                xml_path TEXT,
                criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (agendamento_id) REFERENCES agendamentos(id) ON DELETE CASCADE,
                FOREIGN KEY (fornecedor_id) REFERENCES fornecedores(id)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS cobrancas_oc (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agendamento_id INTEGER NOT NULL,
                nota_fiscal_id INTEGER,
                fornecedor_id INTEGER,
                fornecedor_cnpj TEXT,
                fornecedor TEXT NOT NULL,
                numero_nota TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pendente',
                responsavel TEXT,
                observacao TEXT,
                identificado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                ultima_cobranca_em TEXT,
                resolvido_em TEXT,
                FOREIGN KEY (agendamento_id) REFERENCES agendamentos(id) ON DELETE CASCADE,
                FOREIGN KEY (nota_fiscal_id) REFERENCES notas_fiscais(id) ON DELETE SET NULL
            )
        """)

        conn.execute("CREATE INDEX IF NOT EXISTS idx_cobranca_status ON cobrancas_oc(status)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_cobranca_fornecedor ON cobrancas_oc(fornecedor_cnpj)")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS tratativas_oc (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chave_referencia TEXT NOT NULL UNIQUE,
                fornecedor_cnpj TEXT NOT NULL,
                fornecedor TEXT NOT NULL,
                numero_nota TEXT NOT NULL,
                serie TEXT,
                chave_acesso TEXT,
                volumes INTEGER NOT NULL DEFAULT 0,
                xml_nome TEXT,
                status TEXT NOT NULL DEFAULT 'pendente',
                solucao_tipo TEXT,
                solucao_detalhe TEXT,
                responsavel TEXT,
                criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                tratado_em TEXT
            )
        """)
        add_column_if_missing(conn, "tratativas_oc", "motivo_encerramento", "TEXT")
        add_column_if_missing(conn, "tratativas_oc", "encerrado_por", "TEXT")
        add_column_if_missing(conn, "tratativas_oc", "encerrado_em", "TEXT")
        add_column_if_missing(conn, "tratativas_oc", "agendamento_id", "INTEGER")
        add_column_if_missing(conn, "tratativas_oc", "nome_fantasia", "TEXT")
        add_column_if_missing(conn, "tratativas_oc", "ordem_compra", "TEXT")
        add_column_if_missing(conn, "tratativas_oc", "xml_path", "TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tratativa_oc_status ON tratativas_oc(status)")

        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_fornecedor_cnpj ON fornecedores(cnpj)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ag_data ON agendamentos(data_agendada)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ag_fornecedor ON agendamentos(fornecedor)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ag_fornecedor_id ON agendamentos(fornecedor_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ag_fornecedor_cnpj ON agendamentos(fornecedor_cnpj)")
        conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_nf_chave
            ON notas_fiscais(chave_acesso)
            WHERE chave_acesso IS NOT NULL AND chave_acesso <> ''
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_nf_fornecedor_numero
            ON notas_fiscais(fornecedor_id, numero_nota, serie)
        """)


def parse_date(value: str) -> date:
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError) as exc:
        raise ValueError("Informe uma data válida.") from exc


def normalize_time(value: str | None) -> str | None:
    value = (value or "").strip()
    if not value:
        return None
    for fmt in ("%H:%M", "%H:%M:%S"):
        try:
            return datetime.strptime(value, fmt).strftime("%H:%M")
        except ValueError:
            pass
    raise ValueError("Informe uma hora válida no formato HH:MM.")


FIXED_SLOTS = [f"{hour:02d}:00" for hour in range(7, 19)]


def slot_end(start_time: str) -> str:
    if start_time not in FIXED_SLOTS:
        raise ValueError("Selecione um dos horários fixos disponíveis.")
    return (datetime.strptime(start_time, "%H:%M") + timedelta(hours=1)).strftime("%H:%M")


def resolve_schedule_time() -> tuple[str, str, str]:
    inicio = normalize_time(request.form.get("horario_inicio") or request.form.get("hora_agendada"))
    if not inicio:
        raise ValueError("Selecione um horário fixo.")
    fim = slot_end(inicio)
    return inicio, inicio, fim


def validate_schedule_conflict(
    conn: sqlite3.Connection,
    scheduled: date,
    start_time: str,
    end_time: str,
    ignore_id: int | None = None,
) -> None:
    query = """
        SELECT id, fornecedor, horario_inicio, horario_fim
        FROM agendamentos
        WHERE data_agendada = ?
          AND COALESCE(status, 'agendado') <> 'cancelado'
          AND horario_inicio IS NOT NULL
          AND horario_fim IS NOT NULL
          AND horario_inicio < ?
          AND horario_fim > ?
    """
    params: list[Any] = [scheduled.isoformat(), end_time, start_time]
    if ignore_id is not None:
        query += " AND id <> ?"
        params.append(ignore_id)
    conflict = conn.execute(query, params).fetchone()
    if conflict:
        raise ValueError(
            f"Conflito com o agendamento #{conflict['id']} "
            f"({conflict['horario_inicio']} às {conflict['horario_fim']})."
        )


def month_bounds(reference: date) -> tuple[date, date]:
    start = reference.replace(day=1)
    if start.month == 12:
        end = date(start.year + 1, 1, 1)
    else:
        end = date(start.year, start.month + 1, 1)
    return start, end


def week_bounds(day: date) -> tuple[date, date]:
    monday = day - timedelta(days=day.weekday())
    return monday, monday + timedelta(days=6)


def next_business_day(day: date) -> date:
    candidate = day + timedelta(days=1)
    while candidate.weekday() > 4:
        candidate += timedelta(days=1)
    return candidate


def json_list(value: Any) -> list:
    try:
        loaded = json.loads(value or "[]")
        return loaded if isinstance(loaded, list) else []
    except (json.JSONDecodeError, TypeError):
        return []


def normalize_cnpj(value: str) -> str:
    digits = re.sub(r"\D", "", value or "")
    if len(digits) != 14:
        raise ValueError("O CNPJ identificado no XML é inválido.")
    return digits


def format_cnpj(cnpj: str | None) -> str:
    digits = re.sub(r"\D", "", cnpj or "")
    if len(digits) != 14:
        return cnpj or ""
    return f"{digits[:2]}.{digits[2:5]}.{digits[5:8]}/{digits[8:12]}-{digits[12:]}"


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def first_text(element: ET.Element | None, names: set[str]) -> str | None:
    if element is None:
        return None
    for child in element.iter():
        if local_name(child.tag) in names:
            value = (child.text or "").strip()
            if value:
                return value
    return None


def texts_by_name(element: ET.Element | None, names: set[str]) -> list[str]:
    if element is None:
        return []
    values: list[str] = []
    for child in element.iter():
        if local_name(child.tag) in names:
            value = (child.text or "").strip()
            if value and value not in values:
                values.append(value)
    return values


def extract_xml_volumes(inf_nfe: ET.Element) -> tuple[int, bool]:
    """Soma todos os qVol válidos da NF-e e informa se o campo foi encontrado."""
    total = 0
    found = False

    for node in inf_nfe.iter():
        if local_name(node.tag) != "qVol":
            continue

        raw_value = (node.text or "").strip()
        if not raw_value:
            continue

        try:
            numeric_value = float(raw_value.replace(".", "").replace(",", "."))
        except ValueError:
            continue

        total += max(0, int(numeric_value))
        found = True

    return total, found


def parse_nfe_xml(storage: FileStorage) -> dict[str, Any]:
    storage.stream.seek(0)
    content = storage.stream.read()
    storage.stream.seek(0)

    if not content:
        raise ValueError(f"O XML {storage.filename} está vazio.")

    try:
        root = ET.fromstring(content)
    except ET.ParseError as exc:
        raise ValueError(f"O arquivo {storage.filename} não contém um XML válido.") from exc

    inf_nfe = next((node for node in root.iter() if local_name(node.tag) == "infNFe"), None)
    if inf_nfe is None:
        raise ValueError(f"O arquivo {storage.filename} não contém uma NF-e válida.")

    emit = next((node for node in inf_nfe.iter() if local_name(node.tag) == "emit"), None)
    ide = next((node for node in inf_nfe.iter() if local_name(node.tag) == "ide"), None)
    transp = next((node for node in inf_nfe.iter() if local_name(node.tag) == "transp"), None)

    if emit is None or ide is None:
        raise ValueError(f"Não foi possível identificar emitente e nota em {storage.filename}.")

    cnpj = normalize_cnpj(first_text(emit, {"CNPJ"}) or "")
    corporate_name = first_text(emit, {"xNome"}) or ""
    trade_name = first_text(emit, {"xFant"})
    number = first_text(ide, {"nNF"})
    series = first_text(ide, {"serie"})

    if not corporate_name:
        raise ValueError(f"O XML {storage.filename} não possui razão social do emitente.")
    if not number:
        raise ValueError(f"O número da NF-e não foi encontrado em {storage.filename}.")

    access_key = (inf_nfe.attrib.get("Id") or "").replace("NFe", "")
    access_key = re.sub(r"\D", "", access_key)
    if len(access_key) != 44:
        access_key = re.sub(r"\D", "", first_text(root, {"chNFe"}) or "")
    if len(access_key) != 44:
        access_key = ""

    volumes, volumes_identificados = extract_xml_volumes(inf_nfe)

    purchase_orders = texts_by_name(inf_nfe, {"xPed", "nItemPed"})
    extra_text = " ".join(texts_by_name(inf_nfe, {"infAdProd", "infCpl"}))
    for match in re.findall(r"\b(?:OC|PEDIDO|PED)\s*[:#-]?\s*([A-Z0-9.-]+)", extra_text, flags=re.IGNORECASE):
        if match not in purchase_orders:
            purchase_orders.append(match)

    return {
        "arquivo": storage.filename,
        "cnpj": cnpj,
        "cnpj_formatado": format_cnpj(cnpj),
        "razao_social": corporate_name.strip(),
        "nome_fantasia": (trade_name or "").strip() or None,
        "numero_nota": str(number).strip(),
        "serie": (series or "").strip() or None,
        "chave_acesso": access_key or None,
        "volumes": volumes,
        "volumes_identificados": volumes_identificados,
        "ordens_compra": purchase_orders,
        "ordem_compra": " | ".join(purchase_orders),
        "tem_oc": bool(purchase_orders),
    }


def parse_xml_files(files: list[FileStorage]) -> list[dict[str, Any]]:
    parsed: list[dict[str, Any]] = []
    for storage in files:
        if not storage or not storage.filename:
            continue
        original = secure_filename(storage.filename)
        extension = original.rsplit(".", 1)[-1].lower() if "." in original else ""
        if extension not in ALLOWED_XML:
            raise ValueError(f"Formato inválido em XML: {storage.filename}")
        parsed.append(parse_nfe_xml(storage))
    return parsed


def group_parsed_xmls(parsed_xmls: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {}
    for parsed in parsed_xmls:
        cnpj = parsed["cnpj"]
        if cnpj not in groups:
            groups[cnpj] = {
                "cnpj": cnpj,
                "cnpj_formatado": format_cnpj(cnpj),
                "razao_social": parsed["razao_social"],
                "nome_fantasia": parsed["nome_fantasia"],
                "notas": [],
                "total_volumes": 0,
                "xml_sem_oc": [],
            }
        groups[cnpj]["notas"].append(parsed)
        groups[cnpj]["total_volumes"] += int(parsed["volumes"] or 0)
        if not parsed["tem_oc"]:
            groups[cnpj]["xml_sem_oc"].append(parsed["arquivo"])
    return groups


def upsert_supplier(conn: sqlite3.Connection, cnpj: str, corporate_name: str, trade_name: str | None = None) -> int:
    normalized_cnpj = normalize_cnpj(cnpj)
    corporate_name = (corporate_name or "").strip()
    trade_name = (trade_name or "").strip() or None
    if not corporate_name:
        raise ValueError("O XML não contém a razão social do fornecedor.")

    existing = conn.execute("SELECT * FROM fornecedores WHERE cnpj = ?", (normalized_cnpj,)).fetchone()
    now = datetime.now().isoformat(timespec="seconds")

    if existing:
        if existing["razao_social"] != corporate_name:
            conn.execute(
                """
                INSERT INTO fornecedor_historico (fornecedor_id, campo, valor_anterior, valor_novo)
                VALUES (?, ?, ?, ?)
                """,
                (existing["id"], "razao_social", existing["razao_social"], corporate_name),
            )
        conn.execute(
            """
            UPDATE fornecedores
               SET razao_social = ?,
                   nome_fantasia = COALESCE(?, nome_fantasia),
                   atualizado_em = ?,
                   ultimo_agendamento_em = ?
             WHERE id = ?
            """,
            (corporate_name, trade_name, now, now, existing["id"]),
        )
        return int(existing["id"])

    cursor = conn.execute(
        """
        INSERT INTO fornecedores (cnpj, razao_social, nome_fantasia, atualizado_em, ultimo_agendamento_em)
        VALUES (?, ?, ?, ?, ?)
        """,
        (normalized_cnpj, corporate_name, trade_name, now, now),
    )
    return int(cursor.lastrowid)


def save_uploads(files: list[FileStorage], kind: str, scheduled: date) -> list[dict[str, str]]:
    allowed = ALLOWED_XML if kind == "xml" else ALLOWED_OC
    relative_dir = Path(str(scheduled.year)) / f"{scheduled.month:02d}"
    target_dir = UPLOAD_FOLDER / relative_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    saved: list[dict[str, str]] = []

    for storage in files:
        if not storage or not storage.filename:
            continue
        original = secure_filename(storage.filename)
        if "." not in original:
            raise ValueError(f"Formato inválido em {kind.upper()}: {storage.filename}")
        extension = original.rsplit(".", 1)[1].lower()
        if extension not in allowed:
            raise ValueError(f"Formato inválido em {kind.upper()}: {storage.filename}")
        relative_path = relative_dir / f"{kind}_{uuid.uuid4().hex}.{extension}"
        storage.stream.seek(0)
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
    query += " ORDER BY data_agendada, COALESCE(hora_agendada, horario_inicio, '23:59'), fornecedor, id"
    with get_db() as conn:
        return conn.execute(query, params).fetchall()


def files_from_row(row: sqlite3.Row, kind: str) -> list[dict[str, str]]:
    column = f"{kind}_arquivos_json"
    files = json_list(row[column] if column in row.keys() else "[]")
    valid = [file for file in files if isinstance(file, dict) and file.get("nome") and file.get("path")]
    if valid:
        return valid
    old_name = row[f"{kind}_nome"] if f"{kind}_nome" in row.keys() else None
    old_path = row[f"{kind}_path"] if f"{kind}_path" in row.keys() else None
    return [{"nome": old_name, "path": old_path}] if old_name and old_path else []


def notes_from_db(appointment_id: int) -> list[dict[str, Any]]:
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM notas_fiscais WHERE agendamento_id = ? ORDER BY id", (appointment_id,)).fetchall()
    return [
        {
            "id": row["id"],
            "numero_nota": row["numero_nota"],
            "serie": row["serie"],
            "chave_acesso": row["chave_acesso"],
            "volumes": int(row["volumes"] or 0),
            "ordem_compra": row["ordem_compra"],
            "tem_oc": bool(row["tem_oc"]),
            "xml_nome": row["xml_nome"],
            "xml_path": row["xml_path"],
        }
        for row in rows
    ]


def notes_from_row(row: sqlite3.Row) -> list[dict[str, Any]]:
    db_notes = notes_from_db(int(row["id"]))
    if db_notes:
        return db_notes

    notes = json_list(row["notas_json"] if "notas_json" in row.keys() else "[]")
    result: list[dict[str, Any]] = []
    for note in notes:
        if not isinstance(note, dict):
            continue
        number = str(note.get("numero_nota", "")).strip()
        try:
            volumes = max(0, int(note.get("volumes", 0)))
        except (TypeError, ValueError):
            volumes = 0
        if number:
            result.append({
                "numero_nota": number,
                "serie": note.get("serie"),
                "chave_acesso": note.get("chave_acesso"),
                "volumes": volumes,
                "ordem_compra": note.get("ordem_compra"),
                "tem_oc": bool(note.get("ordem_compra")),
            })
    if result:
        return result

    old_number = row["numero_nota"] if "numero_nota" in row.keys() else ""
    if old_number and old_number != "N/A":
        return [{
            "numero_nota": old_number,
            "serie": None,
            "chave_acesso": None,
            "volumes": int(row["volumes"] or 0),
            "ordem_compra": None,
            "tem_oc": False,
        }]
    return []


def daily_loads(target: date) -> list[dict[str, Any]]:
    monday, _ = week_bounds(target)
    friday = monday + timedelta(days=4)
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT data_agendada,
                   COALESCE(SUM(CASE WHEN tipo_agendamento = 'notas' THEN quantidade_notas ELSE 0 END), 0) AS notas,
                   COALESCE(SUM(CASE WHEN tipo_agendamento = 'notas' THEN volumes ELSE 0 END), 0) AS volumes,
                   COUNT(*) AS agendamentos
            FROM agendamentos
            WHERE data_agendada BETWEEN ? AND ?
              AND COALESCE(status, 'agendado') <> 'cancelado'
            GROUP BY data_agendada
            """,
            (monday.isoformat(), friday.isoformat()),
        ).fetchall()
    by_date = {row["data_agendada"]: dict(row) for row in rows}
    result: list[dict[str, Any]] = []
    for i in range(5):
        current = monday + timedelta(days=i)
        data_key = current.isoformat()
        stored = by_date.get(data_key, {})
        result.append({
            "data": data_key,
            "dia": WEEKDAYS_PT[i],
            "notas": int(stored.get("notas", 0) or 0),
            "volumes": int(stored.get("volumes", 0) or 0),
            "agendamentos": int(stored.get("agendamentos", 0) or 0),
        })
    return result


def available_workdays(target: date) -> list[dict[str, Any]]:
    today = date.today()
    start = max(target, today)
    monday, _ = week_bounds(start)
    friday = monday + timedelta(days=4)
    loads = daily_loads(start)
    valid = [item for item in loads if start <= parse_date(item["data"]) <= friday]
    if valid:
        return valid
    return daily_loads(monday + timedelta(days=7))


def equalization(target: date, incoming: int) -> dict[str, Any]:
    today = date.today()
    incoming = max(1, int(incoming or 1))

    if target < today:
        valid = available_workdays(today)
        best = min(valid, key=lambda item: (item["notas"], item["data"]))
        return {
            "nivel": "bloqueio",
            "pode_salvar": False,
            "mensagem": f"A data informada já passou. A próxima data sugerida é {best['dia']}.",
            "sugestao_data": best["data"],
        }

    if target.weekday() > 4:
        next_day = next_business_day(target)
        return {
            "nivel": "bloqueio",
            "pode_salvar": False,
            "mensagem": "A data selecionada cai no fim de semana. Selecione um dia útil.",
            "sugestao_data": next_day.isoformat(),
        }

    loads = available_workdays(target)
    selected = next((item for item in loads if item["data"] == target.isoformat()), None)
    current = selected["notas"] if selected else 0
    projected = current + incoming

    candidates_ideal = [
        item for item in loads
        if item["data"] != target.isoformat() and item["notas"] + incoming <= DAILY_TARGET
    ]
    candidates_limit = [
        item for item in loads
        if item["data"] != target.isoformat() and item["notas"] + incoming <= DAILY_LIMIT
    ]
    if candidates_ideal:
        best = min(candidates_ideal, key=lambda item: (item["notas"], item["data"]))
    elif candidates_limit:
        best = min(candidates_limit, key=lambda item: (item["notas"], item["data"]))
    else:
        best = min(loads, key=lambda item: (item["notas"], item["data"]))

    if projected > DAILY_LIMIT:
        return {
            "nivel": "bloqueio",
            "pode_salvar": False,
            "mensagem": f"A data chegaria a {projected} notas, acima do limite permitido de {DAILY_LIMIT}. Agende o excedente para {best['dia']}.",
            "sugestao_data": best["data"],
        }

    if projected > DAILY_TARGET:
        return {
            "nivel": "alerta",
            "pode_salvar": True,
            "mensagem": f"A data chegaria a {projected} notas. A capacidade ideal é {DAILY_TARGET}, mas o sistema permite até {DAILY_LIMIT}. Para equalizar, prefira {best['dia']}.",
            "sugestao_data": best["data"],
        }

    if best["data"] != target.isoformat() and projected > best["notas"] + 1:
        return {
            "nivel": "sugestao",
            "pode_salvar": True,
            "mensagem": f"A data ficará com {projected} nota(s). {best['dia']} possui {best['notas']}. Para equalizar, prefira {best['dia']}.",
            "sugestao_data": best["data"],
        }

    return {
        "nivel": "ok",
        "pode_salvar": True,
        "mensagem": f"A data ficará com {projected} nota(s), dentro da capacidade operacional.",
        "sugestao_data": target.isoformat(),
    }


def validate_capacity_or_raise(target: date, incoming: int) -> None:
    result = equalization(target, incoming)
    if not result.get("pode_salvar", False):
        raise ValueError(result["mensagem"])


def check_duplicate_invoice(
    conn: sqlite3.Connection,
    fornecedor_id: int | None,
    numero_nota: str,
    serie: str | None,
    chave_acesso: str | None,
    ignore_appointment_id: int | None = None,
) -> None:
    params: list[Any] = []
    if chave_acesso:
        query = """
            SELECT nf.*, ag.data_agendada
            FROM notas_fiscais nf
            JOIN agendamentos ag ON ag.id = nf.agendamento_id
            WHERE nf.chave_acesso = ?
        """
        params.append(chave_acesso)
        if ignore_appointment_id:
            query += " AND nf.agendamento_id <> ?"
            params.append(ignore_appointment_id)
        existing = conn.execute(query, params).fetchone()
        if existing:
            ag_date = datetime.strptime(existing["data_agendada"], "%Y-%m-%d").strftime("%d/%m/%Y")
            raise ValueError(f"A NF-e {numero_nota} já foi agendada em {ag_date}.")
        return

    if fornecedor_id:
        query = """
            SELECT nf.*, ag.data_agendada
            FROM notas_fiscais nf
            JOIN agendamentos ag ON ag.id = nf.agendamento_id
            WHERE nf.fornecedor_id = ?
              AND nf.numero_nota = ?
              AND COALESCE(nf.serie, '') = COALESCE(?, '')
        """
        params = [fornecedor_id, numero_nota, serie or ""]
        if ignore_appointment_id:
            query += " AND nf.agendamento_id <> ?"
            params.append(ignore_appointment_id)
        existing = conn.execute(query, params).fetchone()
        if existing:
            ag_date = datetime.strptime(existing["data_agendada"], "%Y-%m-%d").strftime("%d/%m/%Y")
            raise ValueError(f"A nota {numero_nota} já foi agendada em {ag_date}.")


def serialize_row(row: sqlite3.Row) -> dict[str, Any]:
    notes = notes_from_row(row)
    xml_files = files_from_row(row, "xml")
    oc_files = files_from_row(row, "oc")
    hora = row["hora_agendada"] if "hora_agendada" in row.keys() else None
    inicio = row["horario_inicio"] if "horario_inicio" in row.keys() else None
    fim = row["horario_fim"] if "horario_fim" in row.keys() else None

    return {
        "id": row["id"],
        "data_agendada": row["data_agendada"],
        "hora_agendada": hora or inicio,
        "tipo_agendamento": row["tipo_agendamento"] or "notas",
        "status": row["status"] or "agendado",
        "fornecedor_id": row["fornecedor_id"],
        "fornecedor_cnpj": row["fornecedor_cnpj"],
        "fornecedor_cnpj_formatado": format_cnpj(row["fornecedor_cnpj"]),
        "fornecedor": None if row["fornecedor"] == "N/A" else row["fornecedor"],
        "quantidade_notas": len(notes),
        "total_volumes": sum(int(note["volumes"] or 0) for note in notes),
        "observacao": row["observacao"],
        "horario_inicio": inicio or hora,
        "horario_fim": fim,
        "notas": notes,
        "xml_arquivos": xml_files,
        "oc_arquivos": oc_files,
        "criado_em": row["criado_em"],
        "atualizado_em": row["atualizado_em"],
    }


@app.get("/health")
def health():
    with get_db() as conn:
        conn.execute("SELECT 1").fetchone()
    return jsonify({"status": "ok", "service": "agendamento_log"})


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
        start = item["data_agendada"]
        end = None
        all_day = True
        if item["horario_inicio"]:
            start = f"{item['data_agendada']}T{item['horario_inicio']}"
            all_day = False
            if item["horario_fim"]:
                end = f"{item['data_agendada']}T{item['horario_fim']}"

        if other:
            title = f"Outro | {item['observacao'] or 'Agendamento diverso'}"
            color = "#7B61A8"
        else:
            hour_label = f"{item['hora_agendada']} | " if item.get("hora_agendada") else ""
            title = f"{hour_label}{item['quantidade_notas']} nota(s) | {item['fornecedor']}"
            color = "#B36B00" if item["quantidade_notas"] > DAILY_TARGET else "#1769E0"

        events.append({
            "id": item["id"],
            "title": title,
            "start": start,
            "end": end,
            "allDay": all_day,
            "color": color,
            "extendedProps": item,
        })
    return jsonify(events)


@app.get("/api/consulta-painel")
def dashboard_query():
    start = parse_date(request.args.get("inicio", ""))
    end = parse_date(request.args.get("fim", ""))
    if end < start:
        return jsonify({"ok": False, "mensagem": "A data final deve ser igual ou posterior à data inicial."}), 400
    if (end - start).days > 366:
        return jsonify({"ok": False, "mensagem": "Consulte no máximo 367 dias por vez."}), 400

    with get_db() as conn:
        totals = conn.execute("""
            SELECT COUNT(*) AS agendamentos,
                   COALESCE(SUM(CASE WHEN tipo_agendamento='notas' THEN quantidade_notas ELSE 0 END), 0) AS notas,
                   COALESCE(SUM(CASE WHEN tipo_agendamento='notas' THEN volumes ELSE 0 END), 0) AS volumes,
                   COUNT(DISTINCT data_agendada) AS dias_movimento
            FROM agendamentos
            WHERE data_agendada BETWEEN ? AND ?
              AND COALESCE(status, 'agendado') <> 'cancelado'
        """, (start.isoformat(), end.isoformat())).fetchone()
        daily = conn.execute("""
            SELECT data_agendada,
                   COUNT(*) AS agendamentos,
                   COALESCE(SUM(CASE WHEN tipo_agendamento='notas' THEN quantidade_notas ELSE 0 END), 0) AS notas,
                   COALESCE(SUM(CASE WHEN tipo_agendamento='notas' THEN volumes ELSE 0 END), 0) AS volumes
            FROM agendamentos
            WHERE data_agendada BETWEEN ? AND ?
              AND COALESCE(status, 'agendado') <> 'cancelado'
            GROUP BY data_agendada
            ORDER BY data_agendada
        """, (start.isoformat(), end.isoformat())).fetchall()

    calendar_days = (end - start).days + 1
    business_days = sum(
        1 for offset in range(calendar_days)
        if (start + timedelta(days=offset)).weekday() < 5
    )
    notes = int(totals["notas"] or 0)
    max_notes = max((int(row["notas"] or 0) for row in daily), default=0)
    return jsonify({
        "ok": True,
        "inicio": start.isoformat(),
        "fim": end.isoformat(),
        "dias_uteis": business_days,
        "indicadores": {
            "notas": notes,
            "volumes": int(totals["volumes"] or 0),
            "agendamentos": int(totals["agendamentos"] or 0),
            "media_notas_dia_util": round(notes / business_days, 1) if business_days else 0,
            "dias_movimento": int(totals["dias_movimento"] or 0),
            "maior_carga_notas": max_notes,
            "capacidade_ideal_dia": DAILY_TARGET,
            "limite_dia": DAILY_LIMIT,
        },
        "carga_diaria": [dict(row) for row in daily],
    })


@app.get("/api/indicadores")
def indicators():
    reference = parse_date(request.args.get("data", date.today().isoformat()))
    monday, sunday = week_bounds(reference)
    month_start, next_month = month_bounds(reference)

    with get_db() as conn:
        weekly = conn.execute(
            """
            SELECT COUNT(*) AS agendamentos,
                   COALESCE(SUM(CASE WHEN tipo_agendamento = 'notas' THEN quantidade_notas ELSE 0 END), 0) AS notas,
                   COALESCE(SUM(CASE WHEN tipo_agendamento = 'notas' THEN volumes ELSE 0 END), 0) AS volumes
            FROM agendamentos
            WHERE data_agendada BETWEEN ? AND ?
              AND COALESCE(status, 'agendado') <> 'cancelado'
            """,
            (monday.isoformat(), sunday.isoformat()),
        ).fetchone()
        monthly = conn.execute(
            """
            SELECT COUNT(*) AS agendamentos,
                   COALESCE(SUM(CASE WHEN tipo_agendamento = 'notas' THEN quantidade_notas ELSE 0 END), 0) AS notas,
                   COALESCE(SUM(CASE WHEN tipo_agendamento = 'notas' THEN volumes ELSE 0 END), 0) AS volumes
            FROM agendamentos
            WHERE data_agendada >= ?
              AND data_agendada < ?
              AND COALESCE(status, 'agendado') <> 'cancelado'
            """,
            (month_start.isoformat(), next_month.isoformat()),
        ).fetchone()

    weekly_notes = int(weekly["notas"] or 0)
    return jsonify({
        "periodo": f"{monday.strftime('%d/%m')} a {sunday.strftime('%d/%m/%Y')}",
        "semana": {
            "agendamentos": int(weekly["agendamentos"] or 0),
            "notas": weekly_notes,
            "volumes": int(weekly["volumes"] or 0),
            "media_notas_dia_util": round(weekly_notes / 5, 1),
            "carga_semana": daily_loads(reference),
        },
        "mes": {
            "agendamentos": int(monthly["agendamentos"] or 0),
            "notas": int(monthly["notas"] or 0),
            "volumes": int(monthly["volumes"] or 0),
            "periodo": month_start.strftime("%m/%Y"),
        },
    })


@app.get("/api/sugestao")
def suggestion():
    target = parse_date(request.args.get("data", date.today().isoformat()))
    try:
        quantity = max(1, int(request.args.get("quantidade_notas", "1")))
    except ValueError:
        quantity = 1
    return jsonify(equalization(target, quantity))


@app.post("/api/xml/pre-analise")
def xml_preview():
    try:
        xml_files = request.files.getlist("xml")
        parsed = parse_xml_files(xml_files)
        groups = group_parsed_xmls(parsed)

        # A pre-analysis is now an intake step: persist every XML immediately.
        # This allows an OC treatment to be scheduled later without asking for the file again.
        saved_xmls = save_uploads(xml_files, "xml", date.today())
        saved_by_name = {item["nome"]: item for item in saved_xmls}

        with get_db() as conn:
            for note in parsed:
                saved_xml = saved_by_name.get(secure_filename(note["arquivo"]))
                xml_path = saved_xml["path"] if saved_xml else None
                if note["tem_oc"]:
                    continue
                reference = note["chave_acesso"] or f"{note['cnpj']}:{note['numero_nota']}:{note.get('serie') or ''}"
                conn.execute("""
                    INSERT INTO tratativas_oc (
                        chave_referencia, fornecedor_cnpj, fornecedor, nome_fantasia,
                        numero_nota, serie, chave_acesso, volumes, xml_nome, xml_path,
                        ordem_compra
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(chave_referencia) DO UPDATE SET
                        fornecedor=excluded.fornecedor,
                        volumes=excluded.volumes,
                        xml_nome=excluded.xml_nome,
                        xml_path=COALESCE(excluded.xml_path, tratativas_oc.xml_path),
                        nome_fantasia=excluded.nome_fantasia,
                        status=CASE
                            WHEN tratativas_oc.status IN ('recusado', 'excluido') THEN tratativas_oc.status
                            ELSE tratativas_oc.status
                        END
                """, (
                    reference, note["cnpj"], note["razao_social"], note.get("nome_fantasia"),
                    note["numero_nota"], note["serie"], note["chave_acesso"],
                    int(note["volumes"] or 0), note["arquivo"], xml_path,
                    (note.get("ordens_compra") or [None])[0],
                ))
        return jsonify({
            "ok": True,
            "total_fornecedores": len(groups),
            "total_notas": len(parsed),
            "grupos": list(groups.values()),
        })
    except ValueError as exc:
        return jsonify({"ok": False, "mensagem": str(exc)}), 400


def insert_manual_notes(conn: sqlite3.Connection, appointment_id: int, notes: list[dict[str, Any]], fornecedor_id: int | None = None, fornecedor_cnpj: str | None = None) -> None:
    for note in notes:
        conn.execute(
            """
            INSERT INTO notas_fiscais (
                agendamento_id, fornecedor_id, fornecedor_cnpj, numero_nota, serie,
                chave_acesso, volumes, ordem_compra, tem_oc
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                appointment_id,
                fornecedor_id,
                fornecedor_cnpj,
                note["numero_nota"],
                note.get("serie"),
                note.get("chave_acesso"),
                int(note.get("volumes") or 0),
                note.get("ordem_compra"),
                1 if note.get("tem_oc") else 0,
            ),
        )


@app.post("/api/agendamentos")
def create_appointment():
    try:
        scheduled = parse_date(request.form.get("data_agendada", ""))
        appointment_type = request.form.get("tipo_agendamento", "notas")
        supplier = request.form.get("fornecedor", "").strip()
        observation = request.form.get("observacao", "").strip()
        hora_agendada, horario_inicio, horario_fim = resolve_schedule_time()

        xml_files = request.files.getlist("xml")
        oc_files = request.files.getlist("oc")
        parsed_xmls = parse_xml_files(xml_files)

        if appointment_type == "notas":
            if parsed_xmls:
                validate_capacity_or_raise(scheduled, len(parsed_xmls))
                all_groups = group_parsed_xmls(parsed_xmls)
                try:
                    processed_cnpjs = {
                        re.sub(r"\D", "", value)
                        for value in json.loads(request.form.get("cnpjs_processados_json", "[]"))
                        if value
                    }
                except (json.JSONDecodeError, TypeError):
                    processed_cnpjs = set()
                groups = {cnpj: group for cnpj, group in all_groups.items() if cnpj not in processed_cnpjs}
                if not groups:
                    return jsonify({
                        "ok": True, "ids": [], "ha_fornecedores_pendentes": False,
                        "fornecedores_pendentes": [], "mensagem": "Todos os fornecedores foram agendados.",
                    }), 200
                selected_cnpj = re.sub(r"\D", "", request.form.get("fornecedor_cnpj_selecionado", ""))
                if len(groups) > 1 and not selected_cnpj:
                    return jsonify({
                        "ok": False,
                        "requer_escolha_fornecedor": True,
                        "mensagem": "Escolha qual fornecedor deseja agendar primeiro.",
                        "grupos": list(groups.values()),
                    }), 409
                if selected_cnpj:
                    if selected_cnpj not in groups:
                        raise ValueError("O fornecedor selecionado não pertence aos XMLs enviados.")
                    groups = {selected_cnpj: groups[selected_cnpj]}
                created_ids: list[int] = []

                with get_db() as conn:
                    slot_start = horario_inicio
                    slot_finish = horario_fim
                    for group in groups.values():
                        validate_schedule_conflict(conn, scheduled, slot_start, slot_finish)
                        untreated = []
                        for pending_note in group["notas"]:
                            if pending_note["tem_oc"]:
                                continue
                            reference = pending_note["chave_acesso"] or f"{pending_note['cnpj']}:{pending_note['numero_nota']}:{pending_note.get('serie') or ''}"
                            treatment = conn.execute(
                                "SELECT * FROM tratativas_oc WHERE chave_referencia=?",
                                (reference,),
                            ).fetchone()
                            if treatment and treatment["status"] in ("recusado", "excluido"):
                                raise ValueError(
                                    f"A NF {pending_note['numero_nota']} foi {treatment['status']} e não pode ser agendada. "
                                    "Reabra a tratativa antes de continuar."
                                )
                            if not treatment or treatment["status"] != "tratado":
                                untreated.append({
                                    "numero_nota": pending_note["numero_nota"],
                                    "fornecedor": group["razao_social"],
                                    "chave_referencia": reference,
                                })
                        if untreated:
                            return jsonify({
                                "ok": False, "requer_tratativa_oc": True,
                                "mensagem": "Existem notas sem OC que precisam de tratativa antes do agendamento.",
                                "pendencias": untreated,
                            }), 409

                        supplier_id = upsert_supplier(conn, group["cnpj"], group["razao_social"], group["nome_fantasia"])
                        for note in group["notas"]:
                            check_duplicate_invoice(conn, supplier_id, note["numero_nota"], note["serie"], note["chave_acesso"])

                        related_storages = []
                        for parsed in group["notas"]:
                            for storage in xml_files:
                                if storage.filename == parsed["arquivo"]:
                                    related_storages.append(storage)
                                    break

                        saved_xmls = save_uploads(related_storages, "xml", scheduled)
                        saved_ocs = save_uploads(oc_files, "oc", scheduled)
                        notes_payload: list[dict[str, Any]] = []
                        for index, note in enumerate(group["notas"]):
                            xml_file = saved_xmls[index] if index < len(saved_xmls) else {}
                            notes_payload.append({
                                "numero_nota": note["numero_nota"],
                                "serie": note["serie"],
                                "chave_acesso": note["chave_acesso"],
                                "volumes": note["volumes"],
                                "ordem_compra": note["ordem_compra"],
                                "tem_oc": note["tem_oc"],
                                "xml_nome": xml_file.get("nome"),
                                "xml_path": xml_file.get("path"),
                            })

                        first_xml = saved_xmls[0] if saved_xmls else {}
                        first_oc = saved_ocs[0] if saved_ocs else {}
                        cursor = conn.execute(
                            """
                            INSERT INTO agendamentos (
                                data_agendada, hora_agendada, horario_inicio, horario_fim,
                                fornecedor, numero_nota, quantidade_notas, volumes, observacao,
                                xml_nome, xml_path, oc_nome, oc_path, tipo_agendamento,
                                notas_json, xml_arquivos_json, oc_arquivos_json,
                                fornecedor_id, fornecedor_cnpj, status, atualizado_em
                            )
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                scheduled.isoformat(), slot_start, slot_start, slot_finish,
                                group["razao_social"], notes_payload[0]["numero_nota"], len(notes_payload),
                                sum(int(note["volumes"] or 0) for note in notes_payload), observation,
                                first_xml.get("nome"), first_xml.get("path"), first_oc.get("nome"), first_oc.get("path"),
                                "notas", json.dumps(notes_payload, ensure_ascii=False),
                                json.dumps(saved_xmls, ensure_ascii=False), json.dumps(saved_ocs, ensure_ascii=False),
                                supplier_id, group["cnpj"], "agendado", datetime.now().isoformat(timespec="seconds"),
                            ),
                        )
                        appointment_id = int(cursor.lastrowid)
                        created_ids.append(appointment_id)
                        for note in notes_payload:
                            note_cursor = conn.execute(
                                """
                                INSERT INTO notas_fiscais (
                                    agendamento_id, fornecedor_id, fornecedor_cnpj, numero_nota,
                                    serie, chave_acesso, volumes, ordem_compra, tem_oc, xml_nome, xml_path
                                )
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    appointment_id, supplier_id, group["cnpj"], note["numero_nota"],
                                    note["serie"], note["chave_acesso"], int(note["volumes"] or 0),
                                    note["ordem_compra"], 1 if note["tem_oc"] else 0,
                                    note["xml_nome"], note["xml_path"],
                                ),
                            )
                            if not note["tem_oc"]:
                                reference = note["chave_acesso"] or f"{group['cnpj']}:{note['numero_nota']}:{note.get('serie') or ''}"
                                conn.execute("""
                                    UPDATE tratativas_oc
                                       SET status='agendado', agendamento_id=?
                                     WHERE chave_referencia=? AND status='tratado'
                                """, (appointment_id, reference))

                remaining_cnpjs = [cnpj for cnpj in all_groups if cnpj not in processed_cnpjs and cnpj not in groups]
                return jsonify({
                    "ok": True,
                    "ids": created_ids,
                    "fornecedores_pendentes": [all_groups[cnpj] for cnpj in remaining_cnpjs],
                    "ha_fornecedores_pendentes": bool(remaining_cnpjs),
                    "cnpjs_processados": sorted(processed_cnpjs | set(groups.keys())),
                    "mensagem": "Fornecedor agendado. Continue com os demais XMLs." if remaining_cnpjs else "Agendamento concluído com sucesso.",
                }), 201

            quantity = int(request.form.get("quantidade_notas", "0"))
            numbers = request.form.getlist("numero_nota[]")
            volumes = request.form.getlist("volumes_nota[]")
            if not supplier or quantity < 1 or len(numbers) != quantity or len(volumes) != quantity:
                raise ValueError("Preencha fornecedor e todas as notas antes de salvar.")
            validate_capacity_or_raise(scheduled, quantity)

            notes: list[dict[str, Any]] = []
            for index in range(quantity):
                number = numbers[index].strip()
                volume = int(volumes[index] or 0)
                if not number or volume < 0:
                    raise ValueError(f"Revise os dados da nota {index + 1}.")
                notes.append({"numero_nota": number, "serie": None, "chave_acesso": None, "volumes": volume, "ordem_compra": None, "tem_oc": False})

            saved_ocs = save_uploads(oc_files, "oc", scheduled)
            first_oc = saved_ocs[0] if saved_ocs else {}
            with get_db() as conn:
                validate_schedule_conflict(conn, scheduled, horario_inicio, horario_fim)
                cursor = conn.execute(
                    """
                    INSERT INTO agendamentos (
                        data_agendada, hora_agendada, horario_inicio, horario_fim, fornecedor,
                        numero_nota, quantidade_notas, volumes, observacao, oc_nome, oc_path,
                        tipo_agendamento, notas_json, xml_arquivos_json, oc_arquivos_json,
                        status, atualizado_em
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        scheduled.isoformat(), hora_agendada, horario_inicio, horario_fim, supplier,
                        notes[0]["numero_nota"], quantity, sum(int(note["volumes"] or 0) for note in notes),
                        observation, first_oc.get("nome"), first_oc.get("path"), "notas",
                        json.dumps(notes, ensure_ascii=False), "[]", json.dumps(saved_ocs, ensure_ascii=False),
                        "agendado", datetime.now().isoformat(timespec="seconds"),
                    ),
                )
                appointment_id = int(cursor.lastrowid)
                insert_manual_notes(conn, appointment_id, notes)
            return jsonify({"ok": True, "id": appointment_id, "mensagem": "Agendamento incluído com sucesso."}), 201

        if appointment_type == "outro":
            if not observation:
                raise ValueError("Descreva o outro tipo de agendamento.")
            saved_ocs = save_uploads(oc_files, "oc", scheduled)
            first_oc = saved_ocs[0] if saved_ocs else {}
            with get_db() as conn:
                validate_schedule_conflict(conn, scheduled, horario_inicio, horario_fim)
                cursor = conn.execute(
                    """
                    INSERT INTO agendamentos (
                        data_agendada, hora_agendada, horario_inicio, horario_fim, fornecedor,
                        numero_nota, quantidade_notas, volumes, observacao, oc_nome, oc_path,
                        tipo_agendamento, notas_json, xml_arquivos_json, oc_arquivos_json,
                        status, atualizado_em
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        scheduled.isoformat(), hora_agendada, horario_inicio, horario_fim, supplier or "N/A",
                        "N/A", 1, 0, observation, first_oc.get("nome"), first_oc.get("path"),
                        "outro", "[]", "[]", json.dumps(saved_ocs, ensure_ascii=False),
                        "agendado", datetime.now().isoformat(timespec="seconds"),
                    ),
                )
            return jsonify({"ok": True, "id": cursor.lastrowid, "mensagem": "Agendamento incluído com sucesso."}), 201

        raise ValueError("Tipo de agendamento inválido.")
    except (ValueError, TypeError, sqlite3.IntegrityError) as exc:
        return jsonify({"ok": False, "mensagem": str(exc)}), 400


@app.put("/api/agendamentos/<int:appointment_id>")
def update_appointment(appointment_id: int):
    try:
        scheduled = parse_date(request.form.get("data_agendada", ""))
        supplier = request.form.get("fornecedor", "").strip()
        observation = request.form.get("observacao", "").strip()
        status = request.form.get("status", "agendado").strip() or "agendado"
        hora_agendada, horario_inicio, horario_fim = resolve_schedule_time()
        numbers = request.form.getlist("numero_nota[]")
        volumes = request.form.getlist("volumes_nota[]")

        with get_db() as conn:
            row = conn.execute("SELECT * FROM agendamentos WHERE id = ?", (appointment_id,)).fetchone()
            if not row:
                return jsonify({"ok": False, "mensagem": "Agendamento não encontrado."}), 404

            validate_schedule_conflict(conn, scheduled, horario_inicio, horario_fim, appointment_id)

            if row["tipo_agendamento"] == "outro":
                conn.execute(
                    """
                    UPDATE agendamentos
                       SET data_agendada = ?, hora_agendada = ?, horario_inicio = ?, horario_fim = ?,
                           fornecedor = ?, observacao = ?, status = ?, atualizado_em = ?
                     WHERE id = ?
                    """,
                    (scheduled.isoformat(), hora_agendada, horario_inicio, horario_fim, supplier or "N/A", observation, status, datetime.now().isoformat(timespec="seconds"), appointment_id),
                )
                return jsonify({"ok": True, "mensagem": "Agendamento atualizado."})

            if not supplier:
                raise ValueError("Informe o fornecedor.")
            if not numbers:
                raise ValueError("Informe ao menos uma nota.")

            notes: list[dict[str, Any]] = []
            for index, number in enumerate(numbers):
                clean_number = number.strip()
                if not clean_number:
                    raise ValueError(f"Informe o número da nota {index + 1}.")
                try:
                    volume = max(0, int(volumes[index] or 0))
                except (IndexError, ValueError):
                    volume = 0
                notes.append({"numero_nota": clean_number, "serie": None, "chave_acesso": None, "volumes": volume, "ordem_compra": None, "tem_oc": False})

            old_quantity = int(row["quantidade_notas"] or 0)
            increment = max(0, len(notes) - old_quantity)
            if increment:
                validate_capacity_or_raise(scheduled, increment)

            conn.execute("DELETE FROM notas_fiscais WHERE agendamento_id = ?", (appointment_id,))
            insert_manual_notes(conn, appointment_id, notes, row["fornecedor_id"], row["fornecedor_cnpj"])
            conn.execute(
                """
                UPDATE agendamentos
                   SET data_agendada = ?, hora_agendada = ?, horario_inicio = ?, horario_fim = ?,
                       fornecedor = ?, numero_nota = ?, quantidade_notas = ?, volumes = ?,
                       observacao = ?, notas_json = ?, status = ?, atualizado_em = ?
                 WHERE id = ?
                """,
                (
                    scheduled.isoformat(), hora_agendada, horario_inicio, horario_fim,
                    supplier, notes[0]["numero_nota"], len(notes), sum(int(note["volumes"] or 0) for note in notes),
                    observation, json.dumps(notes, ensure_ascii=False), status,
                    datetime.now().isoformat(timespec="seconds"), appointment_id,
                ),
            )
        return jsonify({"ok": True, "mensagem": "Agendamento atualizado."})
    except (ValueError, TypeError, sqlite3.IntegrityError) as exc:
        return jsonify({"ok": False, "mensagem": str(exc)}), 400


@app.post("/api/agendamentos/<int:appointment_id>/arquivos")
def append_appointment_files(appointment_id: int):
    try:
        xml_files = request.files.getlist("xml")
        oc_files = request.files.getlist("oc")

        with get_db() as conn:
            row = conn.execute("SELECT * FROM agendamentos WHERE id = ?", (appointment_id,)).fetchone()
            if not row:
                return jsonify({"ok": False, "mensagem": "Agendamento não encontrado."}), 404

            scheduled = parse_date(row["data_agendada"])
            current_xmls = files_from_row(row, "xml")
            current_ocs = files_from_row(row, "oc")
            parsed_xmls = parse_xml_files(xml_files)

            if parsed_xmls and row["fornecedor_cnpj"]:
                for parsed in parsed_xmls:
                    if parsed["cnpj"] != row["fornecedor_cnpj"]:
                        raise ValueError("O XML selecionado pertence a outro CNPJ. Crie um novo agendamento para o fornecedor divergente.")

            for parsed in parsed_xmls:
                check_duplicate_invoice(conn, row["fornecedor_id"], parsed["numero_nota"], parsed["serie"], parsed["chave_acesso"], appointment_id)

            saved_xmls = save_uploads(xml_files, "xml", scheduled)
            saved_ocs = save_uploads(oc_files, "oc", scheduled)

            for index, parsed in enumerate(parsed_xmls):
                xml_file = saved_xmls[index] if index < len(saved_xmls) else {}
                conn.execute(
                    """
                    INSERT INTO notas_fiscais (
                        agendamento_id, fornecedor_id, fornecedor_cnpj, numero_nota,
                        serie, chave_acesso, volumes, ordem_compra, tem_oc, xml_nome, xml_path
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        appointment_id, row["fornecedor_id"], row["fornecedor_cnpj"], parsed["numero_nota"],
                        parsed["serie"], parsed["chave_acesso"], int(parsed["volumes"] or 0),
                        parsed["ordem_compra"], 1 if parsed["tem_oc"] else 0,
                        xml_file.get("nome"), xml_file.get("path"),
                    ),
                )

            new_xmls = current_xmls + saved_xmls
            new_ocs = current_ocs + saved_ocs
            notes = notes_from_db(appointment_id)
            conn.execute(
                """
                UPDATE agendamentos
                   SET quantidade_notas = ?, volumes = ?, xml_arquivos_json = ?,
                       oc_arquivos_json = ?, atualizado_em = ?
                 WHERE id = ?
                """,
                (
                    len(notes), sum(int(note["volumes"] or 0) for note in notes),
                    json.dumps(new_xmls, ensure_ascii=False), json.dumps(new_ocs, ensure_ascii=False),
                    datetime.now().isoformat(timespec="seconds"), appointment_id,
                ),
            )
        return jsonify({"ok": True, "mensagem": "Arquivos adicionados ao agendamento."})
    except (ValueError, TypeError, sqlite3.IntegrityError) as exc:
        return jsonify({"ok": False, "mensagem": str(exc)}), 400


@app.delete("/api/agendamentos/<int:appointment_id>")
def delete_appointment(appointment_id: int):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM agendamentos WHERE id = ?", (appointment_id,)).fetchone()
        if not row:
            return jsonify({"ok": False, "mensagem": "Agendamento não encontrado."}), 404
        files = files_from_row(row, "xml") + files_from_row(row, "oc")
        conn.execute("DELETE FROM agendamentos WHERE id = ?", (appointment_id,))
    for item in files:
        try:
            (UPLOAD_FOLDER / item["path"]).unlink(missing_ok=True)
        except OSError:
            pass
    return jsonify({"ok": True, "mensagem": "Agendamento excluído."})


@app.get("/api/fornecedores")
def list_suppliers():
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT f.id, f.cnpj, f.razao_social, f.nome_fantasia, f.criado_em, f.ultimo_agendamento_em,
                   COUNT(a.id) AS total_agendamentos,
                   COALESCE(SUM(CASE WHEN a.tipo_agendamento = 'notas' THEN a.quantidade_notas ELSE 0 END), 0) AS total_notas,
                   COALESCE(SUM(CASE WHEN a.tipo_agendamento = 'notas' THEN a.volumes ELSE 0 END), 0) AS total_volumes,
                   MIN(a.data_agendada) AS primeiro_agendamento,
                   MAX(a.data_agendada) AS ultima_data_agendada,
                   MIN(CASE WHEN a.data_agendada >= date('now') THEN a.data_agendada END) AS proximo_agendamento
            FROM fornecedores f
            LEFT JOIN agendamentos a ON a.fornecedor_id = f.id
            GROUP BY f.id
            ORDER BY f.razao_social
            """
        ).fetchall()

    return jsonify([
        {
            "id": row["id"],
            "cnpj": row["cnpj"],
            "cnpj_formatado": format_cnpj(row["cnpj"]),
            "razao_social": row["razao_social"],
            "nome_fantasia": row["nome_fantasia"],
            "total_agendamentos": int(row["total_agendamentos"] or 0),
            "total_notas": int(row["total_notas"] or 0),
            "total_volumes": int(row["total_volumes"] or 0),
            "primeiro_agendamento": row["primeiro_agendamento"],
            "ultima_data_agendada": row["ultima_data_agendada"],
            "proximo_agendamento": row["proximo_agendamento"],
            "criado_em": row["criado_em"],
        }
        for row in rows
    ])


@app.get("/api/fornecedores/<int:supplier_id>")
def supplier_profile(supplier_id: int):
    today = date.today().isoformat()
    month_start, next_month = month_bounds(date.today())
    with get_db() as conn:
        supplier = conn.execute("SELECT * FROM fornecedores WHERE id = ?", (supplier_id,)).fetchone()
        if not supplier:
            return jsonify({"ok": False, "mensagem": "Fornecedor não encontrado."}), 404
        totals = conn.execute(
            """
            SELECT COUNT(*) AS total_agendamentos,
                   COALESCE(SUM(quantidade_notas), 0) AS total_notas,
                   COALESCE(SUM(volumes), 0) AS total_volumes,
                   MIN(data_agendada) AS primeira_data,
                   MAX(data_agendada) AS ultima_data,
                   MIN(CASE WHEN data_agendada >= ? THEN data_agendada END) AS proxima_data
            FROM agendamentos
            WHERE fornecedor_id = ? AND tipo_agendamento = 'notas'
            """,
            (today, supplier_id),
        ).fetchone()
        monthly = conn.execute(
            """
            SELECT COUNT(*) AS agendamentos,
                   COALESCE(SUM(quantidade_notas), 0) AS notas,
                   COALESCE(SUM(volumes), 0) AS volumes
            FROM agendamentos
            WHERE fornecedor_id = ? AND tipo_agendamento = 'notas'
              AND data_agendada >= ? AND data_agendada < ?
            """,
            (supplier_id, month_start.isoformat(), next_month.isoformat()),
        ).fetchone()
        appointments = conn.execute(
            "SELECT * FROM agendamentos WHERE fornecedor_id = ? ORDER BY data_agendada DESC, COALESCE(hora_agendada, horario_inicio, '23:59') DESC, id DESC",
            (supplier_id,),
        ).fetchall()
        documentary = conn.execute(
            """
            SELECT COUNT(*) AS ocorrencias_sem_oc,
                   SUM(CASE WHEN status = 'pendente' THEN 1 ELSE 0 END) AS pendentes,
                   SUM(CASE WHEN status = 'tratado' THEN 1 ELSE 0 END) AS liberadas,
                   SUM(CASE WHEN status = 'agendado' THEN 1 ELSE 0 END) AS agendadas,
                   SUM(CASE WHEN status = 'recusado' THEN 1 ELSE 0 END) AS recusadas,
                   SUM(CASE WHEN status = 'excluido' THEN 1 ELSE 0 END) AS excluidas,
                   SUM(CASE WHEN solucao_tipo = 'carta_correcao' THEN 1 ELSE 0 END) AS cartas_correcao,
                   SUM(CASE WHEN solucao_tipo = 'ordem_compra' THEN 1 ELSE 0 END) AS ocs_recebidas,
                   AVG(CASE WHEN tratado_em IS NOT NULL
                       THEN (julianday(tratado_em) - julianday(criado_em)) * 24 END) AS horas_medias
            FROM tratativas_oc
            WHERE fornecedor_cnpj = ?
            """,
            (supplier["cnpj"],),
        ).fetchone()
        treatment_history = conn.execute(
            """
            SELECT numero_nota, status, solucao_tipo, solucao_detalhe,
                   responsavel, criado_em, tratado_em, motivo_encerramento
            FROM tratativas_oc
            WHERE fornecedor_cnpj = ?
            ORDER BY criado_em DESC, id DESC
            LIMIT 50
            """,
            (supplier["cnpj"],),
        ).fetchall()

    return jsonify({
        "fornecedor": {
            "id": supplier["id"],
            "cnpj": supplier["cnpj"],
            "cnpj_formatado": format_cnpj(supplier["cnpj"]),
            "razao_social": supplier["razao_social"],
            "nome_fantasia": supplier["nome_fantasia"],
            "criado_em": supplier["criado_em"],
            "ultimo_agendamento_em": supplier["ultimo_agendamento_em"],
        },
        "indicadores": {
            "total_agendamentos": int(totals["total_agendamentos"] or 0),
            "total_notas": int(totals["total_notas"] or 0),
            "total_volumes": int(totals["total_volumes"] or 0),
            "primeira_data": totals["primeira_data"],
            "ultima_data": totals["ultima_data"],
            "proxima_data": totals["proxima_data"],
            "mes": {
                "agendamentos": int(monthly["agendamentos"] or 0),
                "notas": int(monthly["notas"] or 0),
                "volumes": int(monthly["volumes"] or 0),
            },
        },
        "qualidade_documental": {
            "ocorrencias_sem_oc": int(documentary["ocorrencias_sem_oc"] or 0),
            "pendentes": int(documentary["pendentes"] or 0),
            "liberadas": int(documentary["liberadas"] or 0),
            "agendadas": int(documentary["agendadas"] or 0),
            "recusadas": int(documentary["recusadas"] or 0),
            "excluidas": int(documentary["excluidas"] or 0),
            "cartas_correcao": int(documentary["cartas_correcao"] or 0),
            "ocs_recebidas": int(documentary["ocs_recebidas"] or 0),
            "horas_medias": round(float(documentary["horas_medias"] or 0), 1),
        },
        "historico_documental": [dict(row) for row in treatment_history],
        "agendamentos": [serialize_row(row) for row in appointments],
    })



@app.get("/api/ocupacao-horarios")
def schedule_occupancy():
    target = parse_date(request.args.get("data", date.today().isoformat()))
    with get_db() as conn:
        rows = conn.execute("""
            SELECT id, fornecedor, horario_inicio, horario_fim, quantidade_notas, status
            FROM agendamentos
            WHERE data_agendada = ?
              AND COALESCE(status, 'agendado') <> 'cancelado'
              AND horario_inicio IS NOT NULL AND horario_fim IS NOT NULL
            ORDER BY horario_inicio
        """, (target.isoformat(),)).fetchall()
    slots = []
    for start_value in FIXED_SLOTS:
        end_value = slot_end(start_value)
        conflicts = [row for row in rows if row["horario_inicio"] < end_value and row["horario_fim"] > start_value]
        slots.append({
            "inicio": start_value, "fim": end_value, "ocupado": bool(conflicts),
            "agendamentos": len(conflicts),
            "notas": sum(int(row["quantidade_notas"] or 0) for row in conflicts),
            "itens": [{"id": row["id"], "fornecedor": row["fornecedor"]} for row in conflicts],
        })
    return jsonify(slots)


@app.patch("/api/agendamentos/<int:appointment_id>/reagendar")
def reschedule_appointment(appointment_id: int):
    try:
        payload = request.get_json(silent=True) or {}
        scheduled = parse_date(payload.get("data_agendada", ""))
        start_time = normalize_time(payload.get("horario_inicio"))
        end_time = normalize_time(payload.get("horario_fim"))
        if not start_time:
            raise ValueError("Informe o horário inicial.")
        if not end_time:
            end_time = (datetime.strptime(start_time, "%H:%M") + timedelta(hours=1)).strftime("%H:%M")
        if end_time <= start_time:
            raise ValueError("O horário final deve ser posterior ao horário inicial.")
        with get_db() as conn:
            row = conn.execute("SELECT * FROM agendamentos WHERE id = ?", (appointment_id,)).fetchone()
            if not row:
                return jsonify({"ok": False, "mensagem": "Agendamento não encontrado."}), 404
            validate_schedule_conflict(conn, scheduled, start_time, end_time, appointment_id)
            if scheduled != parse_date(row["data_agendada"]):
                validate_capacity_or_raise(scheduled, int(row["quantidade_notas"] or 1))
            conn.execute("""
                UPDATE agendamentos
                   SET data_agendada=?, hora_agendada=?, horario_inicio=?, horario_fim=?,
                       status='agendado', reagendamentos=COALESCE(reagendamentos,0)+1,
                       atualizado_em=?
                 WHERE id=?
            """, (scheduled.isoformat(), start_time, start_time, end_time,
                  datetime.now().isoformat(timespec="seconds"), appointment_id))
        return jsonify({"ok": True, "mensagem": "Agendamento reagendado."})
    except ValueError as exc:
        return jsonify({"ok": False, "mensagem": str(exc)}), 400


@app.patch("/api/agendamentos/<int:appointment_id>/reativar")
def reactivate_appointment(appointment_id: int):
    try:
        payload = request.get_json(silent=True) or {}
        reason = str(payload.get("motivo", "")).strip()
        if not reason:
            raise ValueError("Informe o motivo da reativação.")
        with get_db() as conn:
            row = conn.execute("SELECT * FROM agendamentos WHERE id=?", (appointment_id,)).fetchone()
            if not row:
                return jsonify({"ok": False, "mensagem": "Agendamento não encontrado."}), 404
            if row["status"] not in ("cancelado", "recebido_parcial"):
                raise ValueError("Somente agendamentos cancelados ou parciais podem ser reativados.")
            validate_schedule_conflict(conn, parse_date(row["data_agendada"]), row["horario_inicio"], row["horario_fim"], appointment_id)
            conn.execute("""
                UPDATE agendamentos SET status='agendado', reativado_em=?, motivo_reativacao=?, atualizado_em=? WHERE id=?
            """, (datetime.now().isoformat(timespec="seconds"), reason,
                  datetime.now().isoformat(timespec="seconds"), appointment_id))
        return jsonify({"ok": True, "mensagem": "Processo reativado."})
    except ValueError as exc:
        return jsonify({"ok": False, "mensagem": str(exc)}), 400


@app.get("/api/ranking-fornecedores")
def supplier_ranking():
    reference = parse_date(request.args.get("data", date.today().isoformat()))
    start, end = month_bounds(reference)
    with get_db() as conn:
        rows = conn.execute("""
            SELECT fornecedor_id, fornecedor, fornecedor_cnpj,
                   COUNT(*) agendamentos,
                   COALESCE(SUM(quantidade_notas),0) notas,
                   COALESCE(SUM(volumes),0) volumes
            FROM agendamentos
            WHERE data_agendada >= ? AND data_agendada < ?
              AND tipo_agendamento='notas' AND COALESCE(status,'agendado') <> 'cancelado'
            GROUP BY fornecedor_id, fornecedor, fornecedor_cnpj
            ORDER BY notas DESC, volumes DESC LIMIT 10
        """, (start.isoformat(), end.isoformat())).fetchall()
    return jsonify([{
        "posicao": i + 1, "fornecedor_id": row["fornecedor_id"],
        "fornecedor": row["fornecedor"], "cnpj": format_cnpj(row["fornecedor_cnpj"]),
        "agendamentos": int(row["agendamentos"]), "notas": int(row["notas"]),
        "volumes": int(row["volumes"]),
    } for i, row in enumerate(rows)])


@app.get("/api/nivelamento-semanal")
def weekly_leveling():
    reference = parse_date(request.args.get("data", date.today().isoformat()))
    loads = daily_loads(reference)
    values = [item["notas"] for item in loads]
    average = sum(values) / len(values) if values else 0
    mean_deviation = sum(abs(value-average) for value in values) / len(values) if values else 0
    return jsonify({
        "meta_diaria": DAILY_TARGET, "limite_diario": DAILY_LIMIT,
        "media": round(average, 1), "desvio_medio": round(mean_deviation, 1),
        "nivelamento": round(max(0, 100 - mean_deviation), 1),
        "dias": [{**item, "ocupacao_percentual": round(item["notas"] / DAILY_TARGET * 100, 1),
                  "excesso": max(0, item["notas"] - DAILY_TARGET)} for item in loads],
    })


@app.get("/api/validar-duplicidade")
def validate_duplicate_api():
    key = re.sub(r"\D", "", request.args.get("chave", ""))
    if not key:
        return jsonify({"duplicado": False})
    with get_db() as conn:
        row = conn.execute("""
            SELECT ag.id, ag.status, ag.data_agendada, ag.horario_inicio, ag.fornecedor
            FROM notas_fiscais nf JOIN agendamentos ag ON ag.id=nf.agendamento_id
            WHERE nf.chave_acesso=? LIMIT 1
        """, (key,)).fetchone()
    if not row:
        return jsonify({"duplicado": False})
    return jsonify({"duplicado": True, "agendamento_id": row["id"], "status": row["status"],
                    "data_agendada": row["data_agendada"], "horario_inicio": row["horario_inicio"],
                    "fornecedor": row["fornecedor"],
                    "pode_reativar": row["status"] in ("cancelado", "recebido_parcial")})


@app.get("/api/tratativas-oc")
def list_oc_treatments():
    include_closed = request.args.get("incluir_encerradas") == "1"
    query = "SELECT * FROM tratativas_oc"
    if not include_closed:
        query += " WHERE status NOT IN ('excluido', 'recusado')"
    query += " ORDER BY CASE status WHEN 'pendente' THEN 0 WHEN 'tratado' THEN 1 WHEN 'agendado' THEN 2 ELSE 3 END, criado_em"
    with get_db() as conn:
        rows = conn.execute(query).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["xml_arquivos"] = (
            [{"nome": row["xml_nome"], "path": row["xml_path"]}]
            if row["xml_path"] else []
        )
        result.append(item)
    return jsonify(result)


@app.patch("/api/tratativas-oc/<int:treatment_id>")
def treat_missing_oc(treatment_id: int):
    payload = request.get_json(silent=True) or {}
    solution_type = str(payload.get("solucao_tipo", "")).strip()
    detail = str(payload.get("solucao_detalhe", "")).strip()
    responsible = str(payload.get("responsavel", "")).strip()
    if solution_type not in {"carta_correcao", "ordem_compra"}:
        return jsonify({"ok": False, "mensagem": "Escolha Carta de Correção ou Ordem de Compra."}), 400
    if not detail:
        return jsonify({"ok": False, "mensagem": "Informe a solução aplicada."}), 400
    if not responsible:
        return jsonify({"ok": False, "mensagem": "Informe o responsável pela tratativa."}), 400
    with get_db() as conn:
        row = conn.execute("SELECT * FROM tratativas_oc WHERE id=?", (treatment_id,)).fetchone()
        if not row:
            return jsonify({"ok": False, "mensagem": "Tratativa não encontrada."}), 404
        conn.execute("""
            UPDATE tratativas_oc SET status='tratado', solucao_tipo=?, solucao_detalhe=?,
                responsavel=?, tratado_em=? WHERE id=?
        """, (solution_type, detail, responsible, datetime.now().isoformat(timespec="seconds"), treatment_id))
    return jsonify({"ok": True, "mensagem": "Tratativa concluída. A nota está liberada para agendamento."})


@app.patch("/api/tratativas-oc/<int:treatment_id>/encerrar")
def close_oc_treatment(treatment_id: int):
    payload = request.get_json(silent=True) or {}
    action = str(payload.get("acao", "")).strip()
    reason = str(payload.get("motivo", "")).strip()
    responsible = str(payload.get("responsavel", "")).strip()
    if action not in {"recusar", "excluir"}:
        return jsonify({"ok": False, "mensagem": "Escolha recusar ou excluir da fila."}), 400
    if not reason:
        return jsonify({"ok": False, "mensagem": "Informe o motivo do encerramento."}), 400
    if not responsible:
        return jsonify({"ok": False, "mensagem": "Informe o responsável pelo encerramento."}), 400
    status = "recusado" if action == "recusar" else "excluido"
    with get_db() as conn:
        row = conn.execute("SELECT * FROM tratativas_oc WHERE id=?", (treatment_id,)).fetchone()
        if not row:
            return jsonify({"ok": False, "mensagem": "Tratativa não encontrada."}), 404
        if row["status"] == "agendado":
            return jsonify({"ok": False, "mensagem": "A nota já foi agendada. Cancele o agendamento antes de encerrar a tratativa."}), 409
        conn.execute("""
            UPDATE tratativas_oc
               SET status=?, motivo_encerramento=?, encerrado_por=?, encerrado_em=?
             WHERE id=?
        """, (status, reason, responsible, datetime.now().isoformat(timespec="seconds"), treatment_id))
    return jsonify({"ok": True, "mensagem": "Nota recusada." if status == "recusado" else "Nota removida da fila com registro de auditoria."})


@app.patch("/api/tratativas-oc/<int:treatment_id>/reabrir")
def reopen_oc_treatment(treatment_id: int):
    payload = request.get_json(silent=True) or {}
    responsible = str(payload.get("responsavel", "")).strip()
    if not responsible:
        return jsonify({"ok": False, "mensagem": "Informe o responsável pela reabertura."}), 400
    with get_db() as conn:
        row = conn.execute("SELECT * FROM tratativas_oc WHERE id=?", (treatment_id,)).fetchone()
        if not row:
            return jsonify({"ok": False, "mensagem": "Tratativa não encontrada."}), 404
        if row["status"] not in ("recusado", "excluido"):
            return jsonify({"ok": False, "mensagem": "Somente notas recusadas ou excluídas podem ser reabertas."}), 409
        conn.execute("""
            UPDATE tratativas_oc
               SET status='pendente', motivo_encerramento=NULL, encerrado_por=NULL,
                   encerrado_em=NULL, solucao_tipo=NULL, solucao_detalhe=NULL,
                   responsavel=?, tratado_em=NULL
             WHERE id=?
        """, (responsible, treatment_id))
    return jsonify({"ok": True, "mensagem": "Tratativa reaberta e devolvida à fila pendente."})


@app.post("/api/tratativas-oc/<int:treatment_id>/agendar")
def schedule_treated_missing_oc(treatment_id: int):
    try:
        payload = request.get_json(silent=True) or {}
        scheduled = parse_date(str(payload.get("data_agendada", "")))
        start_time = normalize_time(str(payload.get("horario_inicio", "")))
        if not start_time:
            raise ValueError("Selecione um horário fixo.")
        end_time = slot_end(start_time)
        observation = str(payload.get("observacao", "")).strip()

        with get_db() as conn:
            treatment = conn.execute(
                "SELECT * FROM tratativas_oc WHERE id=?", (treatment_id,)
            ).fetchone()
            if not treatment:
                return jsonify({"ok": False, "mensagem": "Tratativa não encontrada."}), 404
            if treatment["status"] != "tratado":
                raise ValueError("A nota precisa estar tratada e liberada antes do agendamento.")

            validate_schedule_conflict(conn, scheduled, start_time, end_time)
            validate_capacity_or_raise(scheduled, 1)
            supplier_id = upsert_supplier(
                conn,
                treatment["fornecedor_cnpj"],
                treatment["fornecedor"],
                treatment["nome_fantasia"],
            )
            check_duplicate_invoice(
                conn,
                supplier_id,
                treatment["numero_nota"],
                treatment["serie"],
                treatment["chave_acesso"],
            )
            now = datetime.now().isoformat(timespec="seconds")
            appointment_cursor = conn.execute("""
                INSERT INTO agendamentos (
                    data_agendada, hora_agendada, horario_inicio, horario_fim,
                    fornecedor, fornecedor_id, fornecedor_cnpj,
                    quantidade_notas, numero_nota, volumes, observacao,
                    xml_arquivos_json, oc_arquivos_json, tipo_agendamento, status,
                    criado_em, atualizado_em
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, 'notas', 'agendado', ?, ?)
            """, (
                scheduled.isoformat(), start_time, start_time, end_time,
                treatment["fornecedor"], supplier_id, treatment["fornecedor_cnpj"],
                treatment["numero_nota"], int(treatment["volumes"] or 0), observation,
                json.dumps(
                    [{"nome": treatment["xml_nome"], "path": treatment["xml_path"]}]
                    if treatment["xml_path"] else [],
                    ensure_ascii=False,
                ),
                json.dumps([], ensure_ascii=False), now, now,
            ))
            appointment_id = int(appointment_cursor.lastrowid)
            conn.execute("""
                INSERT INTO notas_fiscais (
                    agendamento_id, fornecedor_id, fornecedor_cnpj, numero_nota, serie,
                    chave_acesso, volumes, tem_oc, ordem_compra, xml_nome, xml_path
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
            """, (
                appointment_id, supplier_id, treatment["fornecedor_cnpj"],
                treatment["numero_nota"], treatment["serie"], treatment["chave_acesso"],
                int(treatment["volumes"] or 0), treatment["ordem_compra"],
                treatment["xml_nome"], treatment["xml_path"],
            ))
            conn.execute("""
                UPDATE tratativas_oc
                   SET status='agendado', agendamento_id=?
                 WHERE id=?
            """, (appointment_id, treatment_id))

        return jsonify({
            "ok": True,
            "id": appointment_id,
            "mensagem": "Nota tratada agendada sem reenviar o XML.",
        }), 201
    except ValueError as exc:
        return jsonify({"ok": False, "mensagem": str(exc)}), 400
    except sqlite3.Error as exc:
        app.logger.exception("Erro ao agendar tratativa %s", treatment_id)
        return jsonify({
            "ok": False,
            "mensagem": f"Erro de banco ao agendar a tratativa: {exc}",
        }), 500


@app.get("/api/cobrancas-oc")
def list_oc_collections():
    status = request.args.get("status", "").strip()
    query = "SELECT * FROM cobrancas_oc WHERE 1=1"
    params: list[Any] = []
    if status:
        query += " AND status = ?"
        params.append(status)
    query += " ORDER BY CASE status WHEN 'pendente' THEN 0 WHEN 'cobranca_enviada' THEN 1 WHEN 'aguardando_fornecedor' THEN 2 ELSE 3 END, identificado_em"
    with get_db() as conn:
        rows = conn.execute(query, params).fetchall()
    return jsonify([dict(row) for row in rows])


@app.patch("/api/cobrancas-oc/<int:collection_id>")
def update_oc_collection(collection_id: int):
    payload = request.get_json(silent=True) or {}
    status = str(payload.get("status", "pendente")).strip()
    allowed = {"pendente", "cobranca_enviada", "aguardando_fornecedor", "oc_recebida", "resolvida", "dispensada"}
    if status not in allowed:
        return jsonify({"ok": False, "mensagem": "Status de cobrança inválido."}), 400
    resolved = datetime.now().isoformat(timespec="seconds") if status in {"resolvida", "dispensada", "oc_recebida"} else None
    last_charge = datetime.now().isoformat(timespec="seconds") if status in {"cobranca_enviada", "aguardando_fornecedor"} else None
    with get_db() as conn:
        row = conn.execute("SELECT id FROM cobrancas_oc WHERE id=?", (collection_id,)).fetchone()
        if not row:
            return jsonify({"ok": False, "mensagem": "Cobrança não encontrada."}), 404
        conn.execute("""
            UPDATE cobrancas_oc SET status=?, responsavel=?, observacao=?,
                ultima_cobranca_em=COALESCE(?, ultima_cobranca_em),
                resolvido_em=COALESCE(?, resolvido_em)
            WHERE id=?
        """, (status, payload.get("responsavel"), payload.get("observacao"), last_charge, resolved, collection_id))
    return jsonify({"ok": True, "mensagem": "Cobrança atualizada."})


@app.get("/relatorio.fornecedores.csv")
def report_suppliers_csv():
    reference = parse_date(request.args.get("data", date.today().isoformat()))
    start, end = month_bounds(reference)
    with get_db() as conn:
        rows = conn.execute("""
            SELECT fornecedor, fornecedor_cnpj, COUNT(*) agendamentos,
                   SUM(quantidade_notas) notas, SUM(volumes) volumes,
                   SUM((SELECT COUNT(*) FROM notas_fiscais nf WHERE nf.agendamento_id=agendamentos.id AND nf.tem_oc=0)) sem_oc
            FROM agendamentos
            WHERE data_agendada>=? AND data_agendada<? AND tipo_agendamento='notas'
            GROUP BY fornecedor, fornecedor_cnpj ORDER BY fornecedor
        """, (start.isoformat(), end.isoformat())).fetchall()
    output=io.StringIO(); output.write("\ufeff"); writer=csv.writer(output, delimiter=";")
    writer.writerow(["RELATÓRIO DE FORNECEDORES", reference.strftime("%m/%Y")])
    writer.writerow(["Fornecedor", "CNPJ", "Agendamentos", "Notas", "Volumes", "Notas sem OC"])
    for row in rows: writer.writerow([row["fornecedor"], format_cnpj(row["fornecedor_cnpj"]), row["agendamentos"], row["notas"], row["volumes"], row["sem_oc"]])
    return Response(output.getvalue(), mimetype="text/csv; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="fornecedores.csv"'})


@app.get("/relatorio.ranking.csv")
def report_ranking_csv():
    reference = parse_date(request.args.get("data", date.today().isoformat()))
    start, end = month_bounds(reference)
    with get_db() as conn:
        rows = conn.execute("""
            SELECT fornecedor, fornecedor_cnpj, COUNT(*) agendamentos,
                   SUM(quantidade_notas) notas, SUM(volumes) volumes
            FROM agendamentos WHERE data_agendada>=? AND data_agendada<?
              AND tipo_agendamento='notas' AND COALESCE(status,'agendado')<>'cancelado'
            GROUP BY fornecedor, fornecedor_cnpj ORDER BY notas DESC, volumes DESC
        """, (start.isoformat(), end.isoformat())).fetchall()
    total=sum(int(row["notas"] or 0) for row in rows) or 1
    output=io.StringIO(); output.write("\ufeff"); writer=csv.writer(output, delimiter=";")
    writer.writerow(["RANKING MENSAL", reference.strftime("%m/%Y")]); writer.writerow(["Posição", "Fornecedor", "CNPJ", "Notas", "Volumes", "Agendamentos", "Participação %"])
    for i,row in enumerate(rows): writer.writerow([i+1,row["fornecedor"],format_cnpj(row["fornecedor_cnpj"]),row["notas"],row["volumes"],row["agendamentos"],round(int(row["notas"] or 0)/total*100,1)])
    return Response(output.getvalue(), mimetype="text/csv; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="ranking_mensal.csv"'})


@app.get("/relatorio.agendamentos.csv")
def report_appointments_period_csv():
    inicio = request.args.get("inicio", "").strip()
    fim = request.args.get("fim", "").strip()
    supplier = request.args.get("fornecedor", "").strip()
    if inicio or fim or supplier:
        start_date = parse_date(inicio) if inicio else None
        end_date = parse_date(fim) if fim else None
        query = """
            SELECT ag.*, nf.numero_nota nf_numero, nf.volumes nf_volumes, nf.ordem_compra
            FROM agendamentos ag LEFT JOIN notas_fiscais nf ON nf.agendamento_id=ag.id
            WHERE 1=1
        """
        params: list[str] = []
        if start_date:
            query += " AND ag.data_agendada>=?"
            params.append(start_date.isoformat())
        if end_date:
            query += " AND ag.data_agendada<=?"
            params.append(end_date.isoformat())
        if supplier:
            query += " AND ag.fornecedor LIKE ?"
            params.append(f"%{supplier}%")
        query += " ORDER BY ag.data_agendada, ag.horario_inicio, ag.fornecedor"
        label = f"{inicio or '...'} a {fim or '...'}"
        with get_db() as conn:
            rows = conn.execute(query, params).fetchall()
    else:
        period = request.args.get("periodo", "mes")
        reference = parse_date(request.args.get("data", date.today().isoformat()))
        if period == "dia": start, end = reference, reference + timedelta(days=1)
        elif period == "semana": start, last = week_bounds(reference); end = last + timedelta(days=1)
        else: start, end = month_bounds(reference)
        label = period
        with get_db() as conn:
            rows = conn.execute("""
                SELECT ag.*, nf.numero_nota nf_numero, nf.volumes nf_volumes, nf.ordem_compra
                FROM agendamentos ag LEFT JOIN notas_fiscais nf ON nf.agendamento_id=ag.id
                WHERE ag.data_agendada>=? AND ag.data_agendada<?
                ORDER BY ag.data_agendada, ag.horario_inicio, ag.fornecedor
            """, (start.isoformat(), end.isoformat())).fetchall()
    output=io.StringIO(); output.write("\ufeff"); writer=csv.writer(output, delimiter=";")
    writer.writerow(["RELATÓRIO DE AGENDAMENTOS", label]); writer.writerow(["Data", "Hora", "Fornecedor", "CNPJ", "Nota", "Volumes", "OC", "Status"])
    for row in rows: writer.writerow([row["data_agendada"],row["horario_inicio"],row["fornecedor"],format_cnpj(row["fornecedor_cnpj"]),row["nf_numero"] or row["numero_nota"],row["nf_volumes"] if row["nf_volumes"] is not None else row["volumes"],row["ordem_compra"] or "SEM OC",row["status"]])
    return Response(output.getvalue(), mimetype="text/csv; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="agendamentos.csv"'})


@app.get("/relatorio.cobrancas.csv")
def report_collections_csv():
    with get_db() as conn:
        rows = conn.execute("""
            SELECT fornecedor, fornecedor_cnpj, numero_nota, status, responsavel,
                   criado_em, tratado_em, solucao_tipo, solucao_detalhe,
                   motivo_encerramento, encerrado_por, encerrado_em
            FROM tratativas_oc
            ORDER BY criado_em, id
        """).fetchall()
    output=io.StringIO(); output.write("\ufeff"); writer=csv.writer(output, delimiter=";")
    writer.writerow(["PAINEL DE COBRANÇA DE OC"]); writer.writerow(["Fornecedor", "CNPJ", "Nota", "Status", "Responsável", "Identificado em", "Tratado em", "Solução", "Detalhe / Observação", "Motivo encerramento", "Encerrado por", "Encerrado em"])
    for row in rows: writer.writerow([row["fornecedor"],format_cnpj(row["fornecedor_cnpj"]),row["numero_nota"],row["status"],row["responsavel"] or "",row["criado_em"] or "",row["tratado_em"] or "",row["solucao_tipo"] or "",row["solucao_detalhe"] or "",row["motivo_encerramento"] or "",row["encerrado_por"] or "",row["encerrado_em"] or ""])
    return Response(output.getvalue(), mimetype="text/csv; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="cobrancas_oc.csv"'})


@app.get("/uploads/<path:filename>")
def uploaded_file(filename: str):
    return send_from_directory(app.config["UPLOAD_FOLDER"], filename, as_attachment=True)


def report_items() -> list[dict[str, Any]]:
    return [
        serialize_row(row)
        for row in query_appointments(
            request.args.get("inicio", ""),
            request.args.get("fim", ""),
            request.args.get("fornecedor", "").strip(),
        )
    ]


@app.get("/relatorio.csv")
def report_csv():
    items = report_items()
    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output, delimiter=";")
    writer.writerow(["RELATÓRIO DE AGENDAMENTOS"])
    writer.writerow(["Gerado em", datetime.now().strftime("%d/%m/%Y %H:%M")])
    writer.writerow([])
    writer.writerow([
        "ID", "Data", "Hora agendada", "Horário início", "Horário fim", "Status", "Tipo", "CNPJ",
        "Fornecedor", "Nota", "Série", "Chave NF-e", "Volumes", "OC identificada",
        "Ordem de compra", "Observação", "XMLs", "OCs", "Criado em",
    ])

    total_agendamentos = len(items)
    total_notas = 0
    total_volumes = 0
    for item in items:
        notes = item["notas"] or [{"numero_nota": "", "serie": "", "chave_acesso": "", "volumes": "", "tem_oc": False, "ordem_compra": ""}]
        for index, note in enumerate(notes):
            first = index == 0
            total_notas += 1 if note.get("numero_nota") else 0
            try:
                total_volumes += int(note.get("volumes") or 0)
            except ValueError:
                pass
            data_formatada = datetime.strptime(item["data_agendada"], "%Y-%m-%d").strftime("%d/%m/%Y") if first else ""
            writer.writerow([
                item["id"] if first else "",
                data_formatada,
                item["hora_agendada"] or "" if first else "",
                item["horario_inicio"] or "" if first else "",
                item["horario_fim"] or "" if first else "",
                item["status"] if first else "",
                item["tipo_agendamento"] if first else "",
                item["fornecedor_cnpj_formatado"] if first else "",
                item["fornecedor"] or "" if first else "",
                note.get("numero_nota", ""),
                note.get("serie") or "",
                note.get("chave_acesso") or "",
                note.get("volumes", ""),
                "Sim" if note.get("tem_oc") else "Não",
                note.get("ordem_compra") or "",
                item["observacao"] or "" if first else "",
                " | ".join(file["nome"] for file in item["xml_arquivos"]) if first else "",
                " | ".join(file["nome"] for file in item["oc_arquivos"]) if first else "",
                item["criado_em"] if first else "",
            ])
    writer.writerow([])
    writer.writerow(["Resumo"])
    writer.writerow(["Total de agendamentos", total_agendamentos])
    writer.writerow(["Total de notas", total_notas])
    writer.writerow(["Total de volumes", total_volumes])
    filename = f"relatorio_agendamentos_{date.today().isoformat()}.csv"
    return Response(
        output.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/relatorio.json")
def report_json():
    items = report_items()
    payload = {
        "gerado_em": datetime.now().isoformat(timespec="seconds"),
        "filtros": {
            "inicio": request.args.get("inicio") or None,
            "fim": request.args.get("fim") or None,
            "fornecedor": request.args.get("fornecedor") or None,
        },
        "total_agendamentos": len(items),
        "total_notas": sum(len(item["notas"]) for item in items),
        "total_volumes": sum(item["total_volumes"] for item in items),
        "agendamentos": items,
    }
    filename = f"relatorio_agendamentos_{date.today().isoformat()}.json"
    return Response(
        json.dumps(payload, ensure_ascii=False, indent=2),
        mimetype="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )



@app.get("/relatorio.nivelamento.csv")
def report_leveling_csv():
    reference = parse_date(request.args.get("data", date.today().isoformat()))
    loads = daily_loads(reference)
    output = io.StringIO(); output.write("\ufeff")
    writer = csv.writer(output, delimiter=";")
    writer.writerow(["NIVELAMENTO SEMANAL DE RECEBIMENTOS"])
    writer.writerow(["Gerado em", datetime.now().strftime("%d/%m/%Y %H:%M")])
    writer.writerow([])
    writer.writerow(["Dia", "Data", "Meta", "Limite", "Notas", "Ocupação %", "Excesso", "Agendamentos"])
    for item in loads:
        writer.writerow([item["dia"], item["data"], DAILY_TARGET, DAILY_LIMIT, item["notas"],
                         round(item["notas"] / DAILY_TARGET * 100, 1), max(0, item["notas"]-DAILY_TARGET), item["agendamentos"]])
    return Response(output.getvalue(), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="nivelamento_semanal.csv"'})


@app.get("/relatorio.excecoes.csv")
def report_exceptions_csv():
    items = report_items(); output = io.StringIO(); output.write("\ufeff")
    writer = csv.writer(output, delimiter=";")
    writer.writerow(["RELATÓRIO DE EXCEÇÕES"])
    writer.writerow(["Agendamento", "Data", "Hora", "Fornecedor", "Nota", "Exceção", "Status"])
    for item in items:
        for note in item["notas"]:
            exceptions = []
            if not note.get("tem_oc"): exceptions.append("XML sem OC")
            if not note.get("volumes"): exceptions.append("Volume não identificado/zero")
            for exception in exceptions:
                writer.writerow([item["id"], item["data_agendada"], item["horario_inicio"] or "",
                                 item["fornecedor"] or "", note.get("numero_nota", ""), exception, item["status"]])
    return Response(output.getvalue(), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="excecoes_recebimento.csv"'})


@app.errorhandler(ValueError)
def invalid_input(error: ValueError):
    return jsonify({"ok": False, "mensagem": str(error)}), 400


@app.errorhandler(413)
def too_large(_error):
    return jsonify({"ok": False, "mensagem": "O conjunto de arquivos ultrapassa 32 MB."}), 413


init_db()

if __name__ == "__main__":
    app.run(
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "5050")),
        debug=os.environ.get("FLASK_DEBUG") == "1",
    )
