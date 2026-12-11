"""Popula o banco SQLite com dados fictícios de demonstração para portfólio."""

from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timedelta

import app as agenda_app


DEMO_SUPPLIERS = [
    ("11222333000181", "DISTRIBUIDORA HORIZONTE DEMO LTDA", "HORIZONTE LOG"),
    ("44555666000199", "SUPRIMENTOS ATLANTICO DEMO S.A.", "ATLANTICO DISTRIBUICAO"),
    ("77888999000155", "LOGISTICA MERIDIONAL DEMO LTDA", "MERIDIONAL"),
]


def _make_notes(prefix: str, count: int, volumes_each: int, oc_code: str | None) -> list[dict]:
    """Gera uma lista de notas fiscais fictícias."""
    return [
        {
            "numero_nota": f"{prefix}{index + 1:03d}",
            "serie": "1",
            "chave_acesso": None,
            "volumes": volumes_each,
            "ordem_compra": oc_code,
            "tem_oc": bool(oc_code),
        }
        for index in range(count)
    ]


def clear_database() -> None:
    """Remove dados existentes das tabelas principais para reinicializar a demo."""
    with agenda_app.get_db() as conn:
        for table in (
            "cobrancas_oc",
            "tratativas_oc",
            "notas_fiscais",
            "agendamentos",
            "fornecedor_historico",
            "fornecedores",
        ):
            conn.execute(f"DELETE FROM {table}")


def seed_demo(reset: bool = False) -> bool:
    """Insere fornecedores, agendamentos e tratativas fictícias na semana atual."""
    agenda_app.init_db()
    if reset:
        clear_database()

    with agenda_app.get_db() as conn:
        existing_count = conn.execute("SELECT COUNT(*) FROM agendamentos").fetchone()[0]
        if existing_count > 0:
            print(f"Banco já contém {existing_count} agendamento(s). Use --reset para recriar.")
            return False

        supplier_ids = {
            cnpj: agenda_app.upsert_supplier(conn, cnpj, razao, fantasia)
            for cnpj, razao, fantasia in DEMO_SUPPLIERS
        }

        monday, _ = agenda_app.week_bounds(date.today())
        now = datetime.now().isoformat(timespec="seconds")

        demo_appointments = [
            (monday, "08:00", "09:00", "11222333000181", "DISTRIBUIDORA HORIZONTE DEMO LTDA", "recebido", _make_notes("NF-1", 12, 5, "OC-2026-0101"), "Recebimento padrão de insumos."),
            (monday + timedelta(days=1), "09:00", "10:00", "44555666000199", "SUPRIMENTOS ATLANTICO DEMO S.A.", "agendado", _make_notes("NF-2", 28, 3, "OC-2026-0145"), "Carga paletizada."),
            (monday + timedelta(days=2), "10:00", "11:00", "77888999000155", "LOGISTICA MERIDIONAL DEMO LTDA", "agendado", _make_notes("NF-3", 104, 2, "OC-2026-0190"), "Pico operacional para demonstrar alerta acima de 100 notas."),
            (monday + timedelta(days=3), "14:00", "15:00", "11222333000181", "DISTRIBUIDORA HORIZONTE DEMO LTDA", "agendado", _make_notes("NF-4", 16, 4, "OC-2026-0210"), "Entrega programada."),
            (monday + timedelta(days=4), "11:00", "12:00", "44555666000199", "SUPRIMENTOS ATLANTICO DEMO S.A.", "agendado", _make_notes("NF-5", 8, 6, None), "Agendamento liberado após tratativa de OC."),
        ]

        for day, start_t, end_t, cnpj, supplier_name, status, notes, obs in demo_appointments:
            total_vols = sum(n["volumes"] for n in notes)
            cursor = conn.execute(
                """
                INSERT INTO agendamentos (
                    data_agendada, hora_agendada, horario_inicio, horario_fim,
                    fornecedor, numero_nota, quantidade_notas, volumes, observacao,
                    tipo_agendamento, notas_json, xml_arquivos_json, oc_arquivos_json,
                    fornecedor_id, fornecedor_cnpj, status, atualizado_em
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'notas', ?, '[]', '[]', ?, ?, ?, ?)
                """,
                (
                    day.isoformat(), start_t, start_t, end_t, supplier_name,
                    notes[0]["numero_nota"], len(notes), total_vols, obs,
                    json.dumps(notes, ensure_ascii=False), supplier_ids[cnpj], cnpj, status, now,
                ),
            )
            appointment_id = int(cursor.lastrowid)
            agenda_app.insert_manual_notes(conn, appointment_id, notes, supplier_ids[cnpj], cnpj)

        conn.execute(
            """
            INSERT INTO agendamentos (
                data_agendada, hora_agendada, horario_inicio, horario_fim,
                fornecedor, numero_nota, quantidade_notas, volumes, observacao,
                tipo_agendamento, notas_json, xml_arquivos_json, oc_arquivos_json,
                status, atualizado_em
            ) VALUES (?, '15:00', '15:00', '16:00', 'N/A', 'N/A', 1, 0,
                      'Inventário cíclico doca 02', 'outro', '[]', '[]', '[]', 'agendado', ?)
            """,
            ((monday + timedelta(days=3)).isoformat(), now),
        )

        conn.execute(
            """
            INSERT INTO tratativas_oc (
                chave_referencia, fornecedor_cnpj, fornecedor, nome_fantasia,
                numero_nota, serie, volumes, xml_nome, status
            ) VALUES (?, ?, ?, ?, ?, '1', 14, 'demo_pendente.xml', 'pendente')
            """,
            ("44555666000199:90011:1", "44555666000199", "SUPRIMENTOS ATLANTICO DEMO S.A.", "ATLANTICO DISTRIBUICAO", "90011"),
        )
        conn.execute(
            """
            INSERT INTO tratativas_oc (
                chave_referencia, fornecedor_cnpj, fornecedor, nome_fantasia,
                numero_nota, serie, volumes, xml_nome, status,
                solucao_tipo, solucao_detalhe, responsavel, tratado_em
            ) VALUES (?, ?, ?, ?, ?, '1', 22, 'demo_liberada.xml', 'tratado',
                      'ordem_compra', 'OC-2026-0399 confirmada por Compras', 'Equipe Recebimento', ?)
            """,
            ("77888999000155:90012:1", "77888999000155", "LOGISTICA MERIDIONAL DEMO LTDA", "MERIDIONAL", "90012", now),
        )

    print("Dados fictícios de demonstração inseridos com sucesso.")
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description="Popula dados de demonstração no SQLite.")
    parser.add_argument("--reset", action="store_true", help="Limpa o banco antes de popular.")
    args = parser.parse_args()
    seed_demo(reset=args.reset)


if __name__ == "__main__":
    main()
